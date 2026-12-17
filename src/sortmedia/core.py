from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import os
import shutil
import uuid

from .companions import (MEDIA_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, SIDECAR_EXTENSIONS, CompanionMember, group_members, allocate_names, numbered_basename)
from .exclusions import iter_source_paths
from .filename_dates import parse_filename_date, validate_date_order
from .fileops import IntegrityError, copy_no_replace, move_no_replace
from .config import JobConfig
from .metadata import MetadataError, metadata_for_files
from .motion import motion_photo_evidence, motion_basename
from .locking import lock_directories
from .history import RunJournal
from .reporting import ConsoleReporter, Reporter



DATE_FIELDS = (
    "DateTimeOriginal",
    "CreateDate",
    "MediaCreateDate",
    "TrackCreateDate",
    "QuickTime:CreateDate",
)



@dataclass(frozen=True)
class PlannedFile:
    source: Path
    destination: Path
    date_source: str


def content_identifier(metadata: dict[str, object]) -> str | None:
    """Return Apple's Live Photo pairing identifier from ExifTool metadata."""
    for key, value in metadata.items():
        if key.rsplit(":", 1)[-1] not in {"ContentIdentifier", "MediaGroupUUID"}:
            continue
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def confirmed_live_photo_videos(
    paths: list[Path],
    metadata: dict[Path, dict[str, object]],
) -> set[Path]:
    """Return only videos whose Apple pairing ID matches an image in the group."""
    image_ids = {
        identifier
        for path in paths
        if path.suffix.lower() in IMAGE_EXTENSIONS
        if (identifier := content_identifier(metadata.get(path.resolve(), {})))
    }
    return {
        path
        for path in paths
        if path.suffix.lower() in VIDEO_EXTENSIONS
        and content_identifier(metadata.get(path.resolve(), {})) in image_ids
    }


def _group_priority(path: Path) -> tuple[int, str]:
    # Prefer an image as the date and naming source for RAW+JPEG and Live Photo
    # groups. The remaining files inherit the same date and base filename.
    return (0 if path.suffix.lower() in IMAGE_EXTENSIONS else 1, path.name.lower())


def _sidecars_for(media: list[Path]) -> list[Path]:
    sources = set(media)
    return [member.source for member in group_members(media) if member.source not in sources]


def media_files(config: JobConfig, reporter: Reporter | None = None) -> Iterable[Path]:
    def report_excluded(path: Path, pattern: str) -> None:
        if reporter:
            reporter.event("excluded_directory", path=str(path), pattern=pattern)

    source_root = config.source.resolve()
    iterator = iter_source_paths(
        source_root, config.recursive, config.exclude_folders,
        max_depth=config.max_depth, on_excluded=report_excluded,
    )
    destination = config.destination.resolve()
    for path in iterator:
        try:
            relative_parts = path.relative_to(source_root).parts
        except ValueError:
            relative_parts = ()
        if ".sortmedia" in relative_parts:
            continue
        depth = max(0, len(relative_parts) - 1)
        if config.max_depth is not None and depth > config.max_depth:
            continue
        if not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
            continue
        if config.recursive and destination != config.source.resolve() and destination in path.resolve().parents:
            continue
        yield path


def _parse_metadata_date(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().replace(":", "-", 2)
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    for candidate in (normalized, normalized.split("+")[0].strip()):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            pass
    return None


def metadata_for(path: Path) -> dict[str, object]:
    return metadata_for_files([path]).get(path.resolve(), {})


def _configured_timezone(name: str):
    if name == "local":
        return datetime.now().astimezone().tzinfo
    if name.upper() == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"Unknown timezone: {name}") from error


def recorded_date(
    path: Path,
    timezone_name: str = "local",
    metadata: dict[str, object] | None = None,
    filename_date_order: str = "ymd",
) -> tuple[datetime, str]:
    validate_date_order(filename_date_order)
    target_timezone = _configured_timezone(timezone_name)
    metadata = metadata if metadata is not None else metadata_for(path)
    for field in DATE_FIELDS:
        parsed = _parse_metadata_date(metadata.get(field))
        if parsed is not None:
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(target_timezone)
            return parsed, field

    filename_date = parse_filename_date(path.stem, filename_date_order)
    if filename_date is not None:
        return filename_date.value, "filename" if filename_date.has_time else "filename-date"

    # ExifTool exposes the filesystem timestamp separately from embedded media
    # dates. It is deliberately considered only after all recording dates.
    file_created = _parse_metadata_date(metadata.get("FileCreateDate"))
    if file_created is not None:
        if file_created.tzinfo is not None:
            file_created = file_created.astimezone(target_timezone)
        return file_created, "FileCreateDate"

    stat = path.stat()
    birthtime = getattr(stat, "st_birthtime", None)
    if birthtime is not None:
        return datetime.fromtimestamp(birthtime), "filesystem-created"
    return datetime.fromtimestamp(stat.st_mtime), "filesystem-modified"


def _available_destination(path: Path, duplicate_mode: str, preserve_mp: bool = False) -> Path | None:
    if not os.path.lexists(path):
        return path
    if duplicate_mode == "skip":
        return None
    if duplicate_mode == "hash":
        # Content comparison is performed immediately before the operation.
        return path
    counter = 2
    while True:
        candidate = path.with_name(numbered_basename(path.stem, counter, preserve_mp) + path.suffix)
        if not os.path.lexists(candidate):
            return candidate
        counter += 1


def plan_file(
    path: Path,
    config: JobConfig,
    metadata: dict[str, object] | None = None,
) -> PlannedFile | None:
    metadata = metadata_for(path) if metadata is None else metadata
    protected = path.suffix.lower() in IMAGE_EXTENSIONS and bool(motion_photo_evidence(metadata))
    recorded, source = recorded_date(path, config.timezone, metadata, config.filename_date_order)
    values = {
        "year": recorded.strftime("%Y"),
        "month": recorded.strftime("%m"),
        "day": recorded.strftime("%d"),
        "date": recorded.strftime("%Y-%m-%d"),
        "time": recorded.strftime("%H-%M-%S"),
        "original": path.stem,
        "extension": path.suffix.lower().lstrip("."),
    }
    folder = config.layout.format(**values)
    filename = motion_basename(config.filename.format(**values), protected) + path.suffix.lower()
    folder_path = Path(folder)
    if folder_path.is_absolute() or ".." in folder_path.parts:
        raise ValueError(f"Unsafe directory layout result: {folder}")
    if Path(filename).name != filename or filename in {".", ".."}:
        raise ValueError(f"Unsafe filename result: {filename}")
    root = config.destination.resolve()
    parent = (root / folder_path).resolve()
    candidate = parent / filename
    if not parent.is_relative_to(root):
        raise ValueError(f"Destination escapes configured directory: {candidate}")
    destination = _available_destination(candidate, config.duplicates, protected)
    if destination is None:
        return None
    return PlannedFile(path, destination, source)


def plan_group(
    paths: list[Path], config: JobConfig,
    metadata_cache: dict[Path, dict[str, object]] | None = None,
    *, reserved: set[Path] | None = None,
    members: list[CompanionMember] | None = None,
) -> list[PlannedFile]:
    primary = min(paths, key=_group_priority)
    metadata_cache = metadata_for_files(paths) if metadata_cache is None else metadata_cache
    metadata = metadata_cache.get(primary.resolve(), {})
    protected = any(path.suffix.lower() in IMAGE_EXTENSIONS and motion_photo_evidence(metadata_cache.get(path.resolve(), {})) for path in paths)
    # Render an unsuffixed name first; collisions are resolved for all roles together.
    primary_plan = plan_file(primary, replace(config, duplicates="hash"), metadata)
    assert primary_plan is not None
    members = group_members(paths) if members is None else members
    base = motion_basename(primary_plan.destination.name[:-len(primary.suffix)], protected)
    targets = allocate_names(primary_plan.destination.parent, base, members, config.duplicates, reserved, preserve_mp=protected)
    if targets is None:
        return []
    return [PlannedFile(member.source, target, primary_plan.date_source) for member, target in zip(members, targets)]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ContentIndex:
    def __init__(self, root: Path, excluded: set[Path], relevant_sizes: set[int]) -> None:
        self._by_size: dict[int, list[Path]] = {}
        self._digests: dict[Path, str] = {}
        if not root.is_dir():
            return
        supported = MEDIA_EXTENSIONS | SIDECAR_EXTENSIONS
        for path in root.rglob("*"):
            if ".sortmedia" in path.relative_to(root).parts:
                continue
            resolved = path.resolve()
            if path.is_file() and path.suffix.lower() in supported and resolved not in excluded and path.stat().st_size in relevant_sizes:
                self._by_size.setdefault(path.stat().st_size, []).append(path)
        candidates = [path for paths in self._by_size.values() for path in paths]
        if candidates:
            workers = min(32, (os.cpu_count() or 1) + 4)
            with ThreadPoolExecutor(max_workers=workers) as executor:
                self._digests.update(zip(candidates, executor.map(_sha256, candidates)))

    def find(self, path: Path) -> tuple[str, Path | None]:
        digest = _sha256(path)
        for candidate in self._by_size.get(path.stat().st_size, []):
            candidate_digest = self._digests.get(candidate)
            if candidate_digest is None:
                candidate_digest = _sha256(candidate)
                self._digests[candidate] = candidate_digest
            if candidate_digest == digest:
                return digest, candidate
        return digest, None

    def find_group(self, members: list[CompanionMember], digests: dict[Path, str]) -> Path | None:
        if len(members) == 1:
            return self.find(members[0].source)[1]
        primary = members[0]
        digest = digests[primary.source]
        for candidate in self._by_size.get(primary.source.stat().st_size, []):
            if candidate.suffix.lower() != primary.suffix or not candidate.is_file() or candidate.is_symlink():
                continue
            if self._digests.get(candidate) != digest:
                continue
            base = candidate.name[:-len(candidate.suffix)]
            entries: dict[str, list[Path]] = {}
            for path in candidate.parent.iterdir():
                entries.setdefault(path.name.casefold(), []).append(path)
            complete = True
            for member in members:
                paths = entries.get((base + member.suffix).casefold(), [])
                if len(paths) != 1 or paths[0].is_symlink() or not paths[0].is_file() or _sha256(paths[0]) != digests[member.source]:
                    complete = False
                    break
            if complete:
                return candidate
        return None

    def add(self, path: Path, digest: str, size: int) -> None:
        self._by_size.setdefault(size, []).append(path)
        self._digests[path] = digest


def _image_fingerprint(path: Path) -> tuple[int, int, tuple[int, int, int]] | None:
    try:
        from PIL import Image
        with Image.open(path) as image:
            rgb = image.convert("RGB").resize((8, 8))
            gray_pixels = list(rgb.convert("L").tobytes())
            diff_pixels = list(image.convert("L").resize((9, 8)).tobytes())
            raw_rgb = rgb.tobytes()
            rgb_pixels = list(zip(raw_rgb[0::3], raw_rgb[1::3], raw_rgb[2::3]))
        difference_hash = 0
        for row in range(8):
            for column in range(8):
                difference_hash = (difference_hash << 1) | (
                    diff_pixels[row * 9 + column] > diff_pixels[row * 9 + column + 1]
                )
        average = sum(gray_pixels) / len(gray_pixels)
        average_hash = 0
        for pixel in gray_pixels:
            average_hash = (average_hash << 1) | (pixel >= average)
        color = tuple(sum(pixel[channel] for pixel in rgb_pixels) // len(rgb_pixels) for channel in range(3))
        return difference_hash, average_hash, color
    except Exception:
        return None


class PerceptualIndex:
    def __init__(self, root: Path, excluded: set[Path], metadata_cache: dict[Path, dict[str, object]] | None = None) -> None:
        self.metadata = dict(metadata_cache or {})
        paths = [] if not root.is_dir() else [
            path for path in root.rglob("*")
            if ".sortmedia" not in path.relative_to(root).parts
            and not path.is_symlink() and path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS and path.resolve() not in excluded
        ]
        for offset in range(0, len(paths), 250):
            self.metadata.update(metadata_for_files(paths[offset:offset+250]))
        protected_groups = {(path.parent, path.stem.casefold()) for path in paths
                            if motion_photo_evidence(self.metadata.get(path.resolve(), {}))}
        paths = [path for path in paths if (path.parent, path.stem.casefold()) not in protected_groups]
        workers = min(32, (os.cpu_count() or 1) + 4)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            hashes = list(executor.map(_image_fingerprint, paths))
        self.items = [(path, value) for path, value in zip(paths, hashes) if value is not None]

    def protected(self, path: Path) -> bool:
        key = path.resolve()
        if key not in self.metadata:
            self.metadata.update(metadata_for_files([path]))
        return bool(motion_photo_evidence(self.metadata.get(key, {})))

    def find(self, path: Path, threshold: int = 5) -> Path | None:
        if self.protected(path):
            return None
        value = _image_fingerprint(path)
        if value is None:
            return None
        difference_hash, average_hash, color = value
        for candidate, other in self.items:
            other_difference, other_average, other_color = other
            color_distance = sum(abs(left - right) for left, right in zip(color, other_color))
            if (
                (difference_hash ^ other_difference).bit_count() <= threshold
                and (average_hash ^ other_average).bit_count() <= threshold
                and color_distance <= 60
            ):
                return candidate
        return None

    def add(self, path: Path) -> None:
        if self.protected(path):
            return
        value = _image_fingerprint(path)
        if value is not None:
            self.items.append((path, value))


def _rollback_group(
    completed: list[tuple[PlannedFile, Path, str]],
    operation: str,
) -> None:
    for planned, destination, digest in reversed(completed):
        if not destination.exists() or _sha256(destination) != digest:
            continue
        if operation == "copy":
            destination.unlink()
        elif operation == "move" and not planned.source.exists():
            planned.source.parent.mkdir(parents=True, exist_ok=True)
            try:
                move_no_replace(destination, planned.source)
            except FileExistsError:
                # A concurrent file owns the original name; retain both files.
                continue


@dataclass(frozen=True)
class PlannedAction:
    file: PlannedFile
    operation: str
    digest: str
    size: int
    identity: tuple[int, int, int, int]
    trash: bool = False


@dataclass(frozen=True)
class PlannedGroup:
    actions: tuple[PlannedAction, ...]


@dataclass(frozen=True)
class JobPlan:
    groups: tuple[PlannedGroup, ...]
    skipped: int
    events: tuple[tuple[str, tuple[tuple[str, object], ...]], ...]
    state_root: Path | None
    run_id: str
    operation: str
    lock_roots: tuple[Path, ...]


def _source_identity(path: Path) -> tuple[int, int, int, int]:
    info = path.lstat()
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Source is no longer a regular file: {path}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _existing_directory(path: Path) -> Path:
    current = path
    while not current.exists():
        if current.is_symlink():
            raise ValueError(f"Dangling directory symlink: {current}")
        current = current.parent
    if not current.is_dir():
        raise ValueError(f"Not a directory: {current}")
    return current


def validate_job_plan(plan: JobPlan) -> None:
    """Read-only preflight. Runtime no-replace and integrity checks remain required."""
    all_targets = {action.file.destination for group in plan.groups for action in group.actions}
    for target in all_targets:
        if any(parent in all_targets for parent in target.parents):
            raise ValueError(f"Planned file is also needed as a directory: {target}")
    capacity: dict[int, tuple[Path, int]] = {}
    destinations: set[tuple[Path, str]] = set()
    existing_names: dict[Path, set[str]] = {}
    for group in plan.groups:
        for action in group.actions:
            source, destination = action.file.source, action.file.destination
            if _source_identity(source) != action.identity or _sha256(source) != action.digest:
                raise ValueError(f"Source changed after planning: {source}")
            if not os.access(source, os.R_OK):
                raise PermissionError(f"Source is not readable: {source}")
            if action.operation == "move" and not os.access(source.parent, os.W_OK | os.X_OK):
                raise PermissionError(f"Source directory is not writable: {source.parent}")
            parent = _existing_directory(destination.parent)
            if not os.access(parent, os.W_OK | os.X_OK):
                raise PermissionError(f"Destination directory is not writable: {parent}")
            # Resolving again detects a redirected parent between planning and execution.
            if destination.parent.resolve() != destination.parent:
                raise ValueError(f"Destination directory changed or contains a symlink: {destination.parent}")
            key = (destination.parent, destination.name.casefold())
            if key in destinations or os.path.lexists(destination):
                raise FileExistsError(f"Planned destination is occupied: {destination}")
            if destination.parent not in existing_names:
                existing_names[destination.parent] = {
                    path.name.casefold() for path in destination.parent.iterdir()
                } if destination.parent.is_dir() else set()
            if destination.name.casefold() in existing_names[destination.parent]:
                raise FileExistsError(f"Planned destination is occupied: {destination}")
            destinations.add(key)
            name_max = os.pathconf(parent, "PC_NAME_MAX")
            path_max = os.pathconf(parent, "PC_PATH_MAX")
            if any(len(os.fsencode(part)) > name_max for part in destination.relative_to(parent).parts) or len(os.fsencode(destination)) >= path_max:
                raise ValueError(f"Destination exceeds filesystem name or path limits: {destination}")
            device = parent.stat().st_dev
            required = action.size if action.operation == "copy" or action.identity[0] != device else 0
            location, total = capacity.get(device, (parent, 0))
            capacity[device] = location, total + required
    if plan.state_root is not None and any(group.actions for group in plan.groups):
        parent = _existing_directory(plan.state_root / "history")
        if not os.access(parent, os.W_OK | os.X_OK):
            raise PermissionError(f"History directory is not writable: {parent}")
    for location, required in capacity.values():
        free = shutil.disk_usage(location).free
        if required > free:
            raise OSError(f"Insufficient space on {location}: need {required} bytes, available {free}")


def _plan_job(
    config: JobConfig,
    state_root: Path | None = None,
    reporter: Reporter | None = None,
) -> JobPlan:
    if not config.source.is_dir():
        raise ValueError(f"Source directory does not exist: {config.source}")
    skipped = 0
    planned_groups: list[PlannedGroup] = []
    events: list[tuple[str, dict[str, object]]] = []
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    reporter = reporter or ConsoleReporter()
    groups: dict[tuple[Path, str], list[Path]] = {}
    sources = list(media_files(config, reporter))
    metadata_cache: dict[Path, dict[str, object]] = {}
    metadata_batch_size = 250
    if not sources:
        reporter.stage_progress("Reading metadata", 0, 0)
    for offset in range(0, len(sources), metadata_batch_size):
        batch = sources[offset : offset + metadata_batch_size]
        metadata_cache.update(metadata_for_files(batch))
        reporter.stage_progress(
            "Reading metadata",
            min(offset + len(batch), len(sources)),
            len(sources),
        )
    for source in sources:
        groups.setdefault((source.parent, source.stem.casefold()), []).append(source)
    input_paths = sources + [
        sidecar
        for paths in groups.values()
        for sidecar in _sidecars_for(paths)
    ]
    excluded = {path.resolve() for path in input_paths}
    relevant_sizes = {path.stat().st_size for path in input_paths}
    content_index = ContentIndex(config.destination, excluded, relevant_sizes) if config.duplicates == "hash" else None
    perceptual_index = PerceptualIndex(config.destination, excluded, metadata_cache) if config.perceptual_duplicates else None
    reserved: set[Path] = set()
    known_groups: dict[tuple, Path] = {}
    for group_number, paths in enumerate(groups.values(), start=1):
        reporter.stage_progress("Planning groups", group_number, len(groups))
        live_videos = confirmed_live_photo_videos(paths, metadata_cache)
        planned_paths = (
            [path for path in paths if path not in live_videos]
            if config.live_photo_videos in {"leave", "trash"}
            else paths
        )
        protected = False
        for path in planned_paths:
            evidence = motion_photo_evidence(metadata_cache.get(path.resolve(), {})) if path.suffix.lower() in IMAGE_EXTENSIONS else ()
            if evidence:
                protected = True
                events.append(("motion_photo", dict(source=str(path), evidence=evidence, detection="metadata-only")))
        members = group_members(planned_paths)
        included = {member.source for member in members}
        excluded_companions = [member for member in group_members(paths) if member.source not in included]
        digests = {member.source: _sha256(member.source) for member in members}
        fingerprint = tuple(sorted((member.suffix, digests[member.source]) for member in members))
        duplicate = None
        method = "sha256-group" if len(members) > 1 else "sha256"
        if content_index is not None:
            duplicate = known_groups.get(fingerprint) or content_index.find_group(members, digests)
        # Similarity alone cannot justify splitting or dropping a companion group.
        if duplicate is None and not protected and perceptual_index is not None and len(members) == 1 and members[0].source.suffix.lower() in IMAGE_EXTENSIONS:
            duplicate = perceptual_index.find(members[0].source)
            method = "perceptual"
        if duplicate is not None:
            events.append(("duplicate", dict(method=method, source=str(members[0].source), existing=str(duplicate))))
            skipped += len(members)
            plans = []
        else:
            plans = plan_group(planned_paths, config, metadata_cache, reserved=reserved, members=members)
            if not plans:
                skipped += len(members) + len(excluded_companions)
                continue
        actions: list[PlannedAction] = []
        for planned in plans:
            if planned.destination == planned.source:
                skipped += 1
                continue
            identity = _source_identity(planned.source)
            actions.append(PlannedAction(planned, "copy" if config.operation == "preview" else config.operation,
                                         digests[planned.source], identity[2], identity))
            if content_index is not None:
                content_index.add(planned.destination, digests[planned.source], identity[2])
            if not protected and perceptual_index is not None and planned.source.suffix.lower() in IMAGE_EXTENSIONS:
                perceptual_index.add(planned.source)
        if plans and content_index is not None:
            known_groups[fingerprint] = plans[0].destination
        for member in excluded_companions:
            source = member.source
            if config.live_photo_videos == "leave":
                events.append(("live_photo_video", dict(action="leave", source=str(source))))
                skipped += 1
                continue
            if state_root is None:
                raise ValueError("Live Photo trash handling requires run history")
            destination = state_root.resolve() / "trash" / run_id / source.relative_to(config.source.resolve())
            identity = _source_identity(source)
            actions.append(PlannedAction(PlannedFile(source, destination, "live-photo"), "move",
                                         _sha256(source), identity[2], identity, trash=True))
        planned_groups.append(PlannedGroup(tuple(actions)))
    plan = JobPlan(tuple(planned_groups), skipped, tuple((kind, tuple(values.items())) for kind, values in events),
                   state_root.resolve() if state_root is not None else None, run_id, config.operation, _job_lock_roots(config, state_root))
    validate_job_plan(plan)
    return plan


def _execute_job_plan(plan: JobPlan, reporter: Reporter | None = None) -> tuple[int, int]:
    reporter = reporter or ConsoleReporter()
    # Revalidate the entire plan before creating the journal or changing any media.
    validate_job_plan(plan)
    for kind, values in plan.events:
        reporter.event(kind, **dict(values))
    processed = 0
    journal = None
    if plan.operation != "preview" and plan.state_root is not None:
        journal = RunJournal(plan.state_root, plan.operation, run_id=plan.run_id)
    try:
        for number, group in enumerate(plan.groups, start=1):
            reporter.progress(number, len(plan.groups))
            group_start = len(journal.data["entries"]) if journal is not None else 0
            completed: list[tuple[PlannedFile, Path, str]] = []
            try:
                for action in group.actions:
                    planned = action.file
                    if action.trash:
                        reporter.event("live_photo_video", action="trash", source=str(planned.source), destination=str(planned.destination))
                    else:
                        reporter.event("file", date_source=planned.date_source, source=str(planned.source), destination=str(planned.destination))
                    if plan.operation != "preview":
                        planned.destination.parent.mkdir(parents=True, exist_ok=True)
                        transfer = move_no_replace if action.operation == "move" else copy_no_replace
                        if journal is not None:
                            journal.perform(action.operation, planned.source, planned.destination, action.digest, transfer)
                        else:
                            transfer(planned.source, planned.destination, expected_digest=action.digest)
                        completed.append((planned, planned.destination, action.digest))
                    processed += 1
            except BaseException as error:
                if not isinstance(error, IntegrityError):
                    if journal is not None:
                        try:
                            journal.rollback_since(group_start)
                        except (OSError, ValueError):
                            pass  # Retain journal entries if an original path is occupied.
                    else:
                        _rollback_group(completed, plan.operation)
                raise
        if journal is not None:
            journal.finish()
        reporter.finish()
    except BaseException:
        if journal is not None:
            journal.finish("failed")
        raise
    return processed, plan.skipped


def _job_lock_roots(config: JobConfig, state_root: Path | None) -> tuple[Path, ...]:
    roots = {config.destination.resolve()}
    if config.operation == "move" or config.live_photo_videos == "trash":
        roots.add(config.source.resolve())
    if config.live_photo_videos == "trash" and state_root is not None:
        roots.add(state_root.resolve() / "trash")
    return tuple(sorted(roots))


def _resolved_config(config: JobConfig) -> JobConfig:
    return replace(config, source=config.source.resolve(), destination=config.destination.resolve())


def plan_job(config: JobConfig, state_root: Path | None = None,
             reporter: Reporter | None = None) -> JobPlan:
    config = _resolved_config(config)
    state_root = state_root.resolve() if state_root is not None else None
    with lock_directories(_job_lock_roots(config, state_root)):
        return _plan_job(config, state_root, reporter)


def execute_job_plan(plan: JobPlan, reporter: Reporter | None = None) -> tuple[int, int]:
    with lock_directories(plan.lock_roots):
        return _execute_job_plan(plan, reporter)


def run_job(config: JobConfig, state_root: Path | None = None,
            reporter: Reporter | None = None) -> tuple[int, int]:
    reporter = reporter or ConsoleReporter()
    config = _resolved_config(config)
    state_root = state_root.resolve() if state_root is not None else None
    # Keep one uninterrupted lock from discovery through rollback/journal finish.
    with lock_directories(_job_lock_roots(config, state_root)):
        return _execute_job_plan(_plan_job(config, state_root, reporter), reporter)
