from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable
import uuid

from .companions import group_members
from .motion import motion_photo_evidence, motion_basename
from .exclusions import iter_source_paths
from .locking import locked_directory
from .filename_dates import parse_filename_date
from .config import JobConfig
from .core import (
    IMAGE_EXTENSIONS,
    MEDIA_EXTENSIONS,
    metadata_for_files,
    recorded_date,
)
from .fileops import move_no_replace
from .history import RunJournal, file_sha256


@dataclass(frozen=True)
class RenamePlan:
    source: Path
    destination: Path
    date_source: str


def clean_original_stem(stem: str, filename_date_order: str = "ymd") -> str:
    """Remove validated date prefixes using the same rules as date selection."""
    cleaned = stem
    while True:
        parsed = parse_filename_date(cleaned, filename_date_order, anchored=True)
        if parsed is None or parsed.start != 0:
            break
        remainder = cleaned[parsed.end:]
        if not remainder or remainder[0] not in " _-":
            break
        cleaned = remainder.lstrip(" _-")
    return cleaned or stem


def _render_base(path: Path, recorded: datetime, config: JobConfig) -> str:
    values = {
        "year": recorded.strftime("%Y"),
        "month": recorded.strftime("%m"),
        "day": recorded.strftime("%d"),
        "date": recorded.strftime("%Y-%m-%d"),
        "time": recorded.strftime("%H-%M-%S"),
        "original": clean_original_stem(path.stem, config.filename_date_order),
        "extension": path.suffix.lower().lstrip("."),
    }
    rendered = config.filename.format(**values)
    if Path(rendered).name != rendered or rendered in {"", ".", ".."}:
        raise ValueError(f"Unsafe filename result: {rendered}")
    return rendered




@locked_directory
def plan_filename_normalization(
    root: Path,
    config: JobConfig,
    recursive: bool = True,
    progress: Callable[[str, int, int], None] | None = None,
    on_excluded: Callable[[Path, str], None] | None = None,
) -> tuple[list[RenamePlan], int]:
    root = root.resolve()
    if progress:
        progress("Scanning files", 0, 0)
    iterator = iter_source_paths(root, recursive, config.exclude_folders, on_excluded=on_excluded)
    media: list[Path] = []
    for path in iterator:
        if (
            path.is_file()
            and path.suffix.lower() in MEDIA_EXTENSIONS
            and ".sortmedia" not in path.relative_to(root).parts
        ):
            media.append(path.resolve())
            if progress and len(media) % 250 == 0:
                progress("Scanning files", len(media), 0)
    if progress:
        progress("Scanning files", len(media), len(media))
    metadata: dict[Path, dict[str, object]] = {}
    batch_size = 250
    if not media and progress:
        progress("Reading metadata", 0, 0)
    for offset in range(0, len(media), batch_size):
        batch = media[offset : offset + batch_size]
        metadata.update(metadata_for_files(batch))
        if progress:
            progress("Reading metadata", min(offset + len(batch), len(media)), len(media))
    groups: dict[tuple[Path, str], list[Path]] = {}
    for path in media:
        groups.setdefault((path.parent, path.stem.casefold()), []).append(path)

    plans: list[RenamePlan] = []
    considered: set[Path] = set()
    for group_number, paths in enumerate(groups.values(), start=1):
        primary = min(
            paths,
            key=lambda path: (0 if path.suffix.lower() in IMAGE_EXTENSIONS else 1, path.name.lower()),
        )
        recorded, date_source = recorded_date(
            primary, config.timezone, metadata.get(primary.resolve(), {}), config.filename_date_order
        )
        protected = any(path.suffix.lower() in IMAGE_EXTENSIONS and motion_photo_evidence(metadata.get(path.resolve(), {})) for path in paths)
        target_base = motion_basename(_render_base(primary, recorded, config), protected)
        members = group_members(paths)
        for member in members:
            source = member.source
            if source in considered:
                continue
            considered.add(source)
            destination = source.with_name(target_base + member.suffix)
            if destination != source:
                plans.append(RenamePlan(source, destination, date_source))
        if progress:
            progress("Planning renames", group_number, len(groups))

    sources = {plan.source for plan in plans}
    destinations: set[Path] = set()
    for plan in plans:
        if plan.destination in destinations:
            raise ValueError(f"Multiple files would receive the same name: {plan.destination}")
        destinations.add(plan.destination)
        if plan.destination.exists() and plan.destination not in sources:
            raise ValueError(f"Rename would overwrite an existing file: {plan.destination}")
    return sorted(plans, key=lambda plan: plan.source), len(considered)


@locked_directory
def apply_filename_normalization(
    root: Path,
    plans: list[RenamePlan],
    progress: Callable[[str, int, int], None] | None = None,
) -> tuple[str, int]:
    root = root.resolve()
    journal = RunJournal(root / ".sortmedia", "filename-normalize")
    staged: list[tuple[RenamePlan, Path, str]] = []
    try:
        total_steps = len(plans) * 2
        for number, plan in enumerate(plans, start=1):
            temporary = plan.source.with_name(
                f".sortmedia-rename-{uuid.uuid4().hex}{plan.source.suffix}"
            )
            digest = file_sha256(plan.source)
            journal.perform("move", plan.source, temporary, digest, move_no_replace)
            staged.append((plan, temporary, digest))
            if progress:
                progress("Preparing renames", number, total_steps)
        for number, (plan, temporary, digest) in enumerate(staged, start=1):
            journal.perform("move", temporary, plan.destination, digest, move_no_replace)
            if progress:
                progress("Renaming files", len(plans) + number, total_steps)
        journal.finish()
    except BaseException:
        try:
            journal.rollback_since(0)
        except (OSError, ValueError):
            pass  # Occupied paths remain untouched; the journal retains recovery locations.
        journal.finish("failed")
        raise
    return journal.run_id, len(plans)
