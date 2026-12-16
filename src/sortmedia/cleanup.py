from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .core import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, content_identifier, metadata_for_files
from .exclusions import iter_source_paths
from .locking import locked_directory
from .fileops import move_no_replace
from .history import RunJournal, file_sha256


def format_size(size: int) -> str:
    value = float(size)
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if value < 1000 or unit == units[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    return f"{size} B"


@dataclass(frozen=True)
class LivePhotoCandidate:
    image: Path
    video: Path
    size: int
    duration: str | None
    content_identifier: str


@dataclass(frozen=True)
class LivePhotoScan:
    candidates: list[LivePhotoCandidate]
    videos_scanned: int
    videos_with_identifier: int
    images_with_identifier: int


def _duration(metadata: dict[str, object]) -> str | None:
    for key, value in metadata.items():
        if key.rsplit(":", 1)[-1] == "Duration" and value not in (None, ""):
            return str(value)
    return None


def find_live_photo_videos(
    root: Path, recursive: bool = True, *, exclude_folders: tuple[str, ...] = ()
) -> list[LivePhotoCandidate]:
    matches, _ = find_live_photo_videos_with_total(root, recursive, exclude_folders=exclude_folders)
    return matches


def find_live_photo_videos_with_total(
    root: Path, recursive: bool = True, *, exclude_folders: tuple[str, ...] = ()
) -> tuple[list[LivePhotoCandidate], int]:
    """Return confirmed Live Photo clips and the number of videos inspected."""
    scan = scan_live_photo_videos(root, recursive, exclude_folders=exclude_folders)
    return scan.candidates, scan.videos_scanned


@locked_directory
def scan_live_photo_videos(
    root: Path,
    recursive: bool = True,
    progress: Callable[[str, int, int], None] | None = None,
    *, exclude_folders: tuple[str, ...] = (),
    on_excluded: Callable[[Path, str], None] | None = None,
) -> LivePhotoScan:
    """Inspect media and report enough detail to explain unmatched libraries."""
    root = root.resolve()
    media: list[Path] = []
    iterator = iter_source_paths(root, recursive, exclude_folders, on_excluded=on_excluded)
    for path in iterator:
        relative = path.relative_to(root)
        if ".sortmedia" in relative.parts or not path.is_file():
            continue
        if path.suffix.lower() in IMAGE_EXTENSIONS | VIDEO_EXTENSIONS:
            media.append(path.resolve())
            if progress and len(media) % 250 == 0:
                progress("Scanning media", len(media), 0)

    if progress:
        progress("Scanning media", len(media), len(media))
    metadata: dict[Path, dict[str, object]] = {}
    batch_size = 250
    for offset in range(0, len(media), batch_size):
        batch = media[offset : offset + batch_size]
        metadata.update(metadata_for_files(batch))
        if progress:
            progress("Reading metadata", min(offset + len(batch), len(media)), len(media))
    images_by_id: dict[tuple[Path, str], Path] = {}
    for image in media:
        if image.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        identifier = content_identifier(metadata.get(image, {}))
        if identifier:
            images_by_id[(image.parent, identifier)] = image

    matches: list[LivePhotoCandidate] = []
    for video in media:
        if video.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        video_metadata = metadata.get(video, {})
        identifier = content_identifier(video_metadata)
        image = images_by_id.get((video.parent, identifier)) if identifier else None
        if image is None or identifier is None:
            continue
        matches.append(
            LivePhotoCandidate(
                image=image,
                video=video,
                size=video.stat().st_size,
                duration=_duration(video_metadata),
                content_identifier=identifier,
            )
        )
    videos = [path for path in media if path.suffix.lower() in VIDEO_EXTENSIONS]
    return LivePhotoScan(
        candidates=sorted(matches, key=lambda candidate: candidate.video),
        videos_scanned=len(videos),
        videos_with_identifier=sum(
            content_identifier(metadata.get(path, {})) is not None for path in videos
        ),
        images_with_identifier=len(images_by_id),
    )


@locked_directory
def trash_live_photo_videos(root: Path, videos: list[Path]) -> tuple[str, int]:
    root = root.resolve()
    journal = RunJournal(root / ".sortmedia", "live-photo-cleanup")
    moved = 0
    try:
        for source in videos:
            source = source.resolve()
            relative = source.relative_to(root)
            destination = root / ".sortmedia" / "trash" / journal.run_id / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            digest = file_sha256(source)
            journal.perform("move", source, destination, digest, move_no_replace)
            moved += 1
        journal.finish()
    except BaseException:
        journal.finish("failed")
        raise
    return journal.run_id, moved


def trash_stats(root: Path) -> tuple[int, int]:
    trash = root.resolve() / ".sortmedia" / "trash"
    files = [path for path in trash.rglob("*") if path.is_file()] if trash.is_dir() else []
    return len(files), sum(path.stat().st_size for path in files)


@locked_directory
def purge_trash(root: Path) -> tuple[int, int]:
    trash = root.resolve() / ".sortmedia" / "trash"
    if not trash.is_dir():
        return 0, 0
    files = [path for path in trash.rglob("*") if path.is_file()]
    total_size = sum(path.stat().st_size for path in files)
    for path in files:
        path.unlink()
    directories = sorted(
        (path for path in trash.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    )
    for directory in directories:
        directory.rmdir()
    trash.rmdir()
    return len(files), total_size
