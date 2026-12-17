"""Conservative Android Motion Photo metadata protection, without extraction.

Metadata can survive removal of the embedded video. Evidence protects an image
from pixel-only deduplication; it is not proof of playable video contents.
"""
from __future__ import annotations


def _one(value: object) -> bool:
    return (type(value) is int and value == 1) or (isinstance(value, str) and value.strip() == '1')


def _positive(value: object) -> bool:
    if type(value) is int:
        return value > 0
    return isinstance(value, str) and value.strip().isascii() and value.strip().isdigit() and bool(value.strip().lstrip('0'))


def _semantic(value: object, depth: int = 0) -> bool:
    if depth > 6:
        return False
    if isinstance(value, str):
        return value == 'MotionPhoto'
    if isinstance(value, (tuple, list)):
        return any(_semantic(item, depth+1) for item in value)
    if isinstance(value, dict):
        return any(key.rsplit(':', 1)[-1] in {'Item', 'Semantic'} and _semantic(item, depth+1)
                   for key, item in value.items())
    return False


def motion_photo_evidence(metadata: dict[str, object]) -> tuple[str, ...]:
    evidence = []
    for key, value in metadata.items():
        parts = key.split(':')
        name = parts[-1]
        # Bare names are ExifTool's default JSON output. Recognize its grouped
        # output too, without confusing unrelated namespaces with Google tags.
        groups = set(parts[:-1])
        google = not groups or bool(groups & {'XMP', 'XMP-GCamera', 'GCamera', 'Camera'})
        container = not groups or bool(groups & {'XMP', 'XMP-GContainer', 'GContainer', 'Container'})
        native = not groups or bool(groups & {'Samsung', 'SamsungTrailer', 'MakerNotes', 'Google', 'Trailer', 'QuickTime'})
        marked = google and name in {'MotionPhoto', 'MicroVideo'} and _one(value)
        marked |= google and name == 'MicroVideoOffset' and _positive(value)
        marked |= container and name in {'DirectoryItemSemantic', 'ContainerDirectory'} and _semantic(value)
        marked |= native and name == 'EmbeddedVideoType' and value == 'MotionPhoto_Data'
        marked |= native and name == 'SamsungMotionPhotoVersion' and _positive(value)
        # These are dedicated extracted metadata fields, not generic video or
        # gain-map tags. Even uncertain/stale values merit protection.
        marked |= native and name in {'MotionPhotoVideo', 'MotionPhotoAutoPlayVideo'} and isinstance(value, str) and bool(value.strip())
        if marked:
            evidence.append(key)
    return tuple(sorted(evidence))


def motion_basename(base: str, protected: bool) -> str:
    if protected and ((base and base[0].isspace()) or '/' in base or '\\' in base):
        raise ValueError('Motion Photo filename cannot start with whitespace or contain path separators')
    return base + '_MP' if protected and not base.endswith('MP') else base
