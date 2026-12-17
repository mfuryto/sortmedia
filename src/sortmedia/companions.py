"""Companion roles and complete-group destination naming."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


MEDIA_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".webp",
    ".dng", ".cr2", ".cr3", ".nef", ".arw", ".orf", ".rw2",
    ".mp4", ".mov", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".3gp", ".webm",
}

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".webp",
    ".dng", ".cr2", ".cr3", ".nef", ".arw", ".orf", ".rw2",
}
VIDEO_EXTENSIONS = MEDIA_EXTENSIONS - IMAGE_EXTENSIONS
SIDECAR_EXTENSIONS = {".xmp", ".aae", ".thm"}


@dataclass(frozen=True)
class CompanionMember:
    source: Path
    suffix: str


def group_members(media: list[Path]) -> list[CompanionMember]:
    if not media:
        return []
    directory = media[0].parent
    if any(path.parent != directory for path in media):
        raise ValueError("Companion media must be in one directory")
    sources = set(media)
    stems = {path.stem.casefold() for path in media}
    entries = list(directory.iterdir())
    owners: dict[str, list[Path]] = {}
    for path in entries:
        if not path.is_symlink() and path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS:
            owners.setdefault(path.name.casefold(), []).append(path)
    result = [CompanionMember(path, path.suffix.lower()) for path in sorted(media)]
    for path in sorted(entries):
        extension = path.suffix.lower()
        if path.is_symlink() or not path.is_file() or extension not in SIDECAR_EXTENSIONS:
            continue
        base = path.name[:-len(path.suffix)].casefold()
        matches = owners.get(base, [])
        if len(matches) > 1:
            raise ValueError(f"Ambiguous sidecar owner: {path}")
        if matches:
            # An exact media filename takes precedence over another group's stem.
            owner = matches[0]
            if owner in sources:
                result.append(CompanionMember(path, owner.suffix.lower() + extension))
        elif base in stems:
            result.append(CompanionMember(path, extension))
    roles: dict[str, Path] = {}
    for member in result:
        if member.suffix in roles:
            raise ValueError(f"Ambiguous companion role {member.suffix}: {roles[member.suffix]} and {member.source}")
        roles[member.suffix] = member.source
    return result


def numbered_basename(base: str, counter: int, preserve_mp: bool = False) -> str:
    if counter == 1:
        return base
    if preserve_mp and base.endswith('MP'):
        marker = '.MP' if base.endswith('.MP') else '_MP' if base.endswith('_MP') else 'MP'
        return f"{base[:-len(marker)]}_{counter}{marker}"
    return f"{base}_{counter}"


def allocate_names(
    directory: Path, base: str, members: list[CompanionMember], mode: str,
    reserved: set[Path] | None = None, *, preserve_mp: bool = False,
) -> list[Path] | None:
    """Choose one basename for the entire group, considering every member."""
    reserved = reserved if reserved is not None else set()
    existing: dict[str, list[Path]] = {}
    if directory.is_dir():
        for path in directory.iterdir():
            existing.setdefault(path.name.casefold(), []).append(path)
    reserved_names = {path.name.casefold() for path in reserved if path.parent == directory}
    counter = 1
    while True:
        name = numbered_basename(base, counter, preserve_mp)
        targets = [directory / (name + member.suffix) for member in members]
        collision = False
        for member, target in zip(members, targets):
            occupants = existing.get(target.name.casefold(), [])
            own_unchanged = occupants == [member.source] and target == member.source
            if target.name.casefold() in reserved_names or (occupants and not own_unchanged) or (os.path.lexists(target) and not own_unchanged):
                collision = True
                break
        if not collision:
            reserved.update(targets)
            return targets
        if mode == "skip":
            return None
        counter += 1
