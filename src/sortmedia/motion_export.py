"""Explicit, non-destructive export using ExifTool's dedicated binary tags."""
from pathlib import Path
from contextlib import contextmanager
from dataclasses import dataclass
import struct
import subprocess
import tempfile
import shutil
import xml.etree.ElementTree as ET

from .exclusions import iter_source_paths
from .fileops import copy_no_replace
from .history import RunJournal, file_sha256
from .locking import lock_directories
from .motion import motion_photo_evidence


def validate_mp4(path: Path) -> None:
    """Check complete ISO BMFF framing, not codec playability."""
    size = path.stat().st_size
    boxes = set()
    with path.open('rb') as stream:
        position = 0
        while position < size:
            stream.seek(position)
            header = stream.read(8)
            if len(header) != 8:
                raise ValueError('Truncated video box header')
            length, kind = struct.unpack('>I4s', header)
            minimum = 8
            if length == 1:
                extended = stream.read(8)
                if len(extended) != 8:
                    raise ValueError('Truncated extended video box')
                length = struct.unpack('>Q', extended)[0]
                minimum = 16
            elif length == 0:
                length = size - position
            if length < minimum or position + length > size:
                raise ValueError('Invalid video box length')
            if position == 0 and (kind != b'ftyp' or length < minimum + 8):
                raise ValueError('Export is not an MP4 video')
            if kind == b'mdat' and length <= minimum:
                raise ValueError('Empty video data')
            boxes.add(kind)
            position += length
    if not {b'ftyp', b'moov', b'mdat'} <= boxes:
        raise ValueError('Missing MP4 video structures')


def _jpeg_video_length(source: Path) -> int:
    """Read only bounded JPEG APP1 XMP packets; never scan for video magic."""
    camera = '{http://ns.google.com/photos/1.0/camera/}'
    container = '{http://ns.google.com/photos/1.0/container/}'
    item = '{http://ns.google.com/photos/1.0/container/item/}'
    lengths = set()
    with source.open('rb') as stream:
        if stream.read(2) != b'\xff\xd8':
            raise ValueError('No dedicated video field; offset fallback supports JPEG only')
        while True:
            marker = stream.read(2)
            if len(marker) != 2 or marker[0] != 255:
                raise ValueError('Invalid JPEG marker framing')
            if marker[1] in (0xda, 0xd9):
                break
            if marker[1] == 255:
                stream.seek(-1, 1)
                continue
            if marker[1] in (0x01, *range(0xd0, 0xd8)):
                continue
            header = stream.read(2)
            if len(header) != 2:
                raise ValueError('Truncated JPEG segment')
            length = int.from_bytes(header, 'big') - 2
            if length < 0:
                raise ValueError('Invalid JPEG segment length')
            data = stream.read(length)
            if len(data) != length:
                raise ValueError('Truncated JPEG segment')
            prefix = b'http://ns.adobe.com/xap/1.0/\0'
            if marker[1] != 0xe1 or not data.startswith(prefix):
                continue
            packet = data[len(prefix):]
            if b'<!DOCTYPE' in packet or b'<!ENTITY' in packet:
                raise ValueError('Unsupported XMP declarations')
            try:
                tree = ET.fromstring(packet)
            except ET.ParseError as error:
                raise ValueError('Invalid Motion Photo XMP') from error
            for node in tree.iter():
                offset = node.get(camera+'MicroVideoOffset')
                if offset is not None:
                    lengths.add(_length(offset))
            for directory in tree.iter(container+'Directory'):
                entries = list(directory.iter(container+'Item'))
                if len(entries) != 2:
                    raise ValueError('Unsupported Motion Photo container item layout')
                primary, video = entries
                if (primary.get(item+'Semantic') != 'Primary' or
                    video.get(item+'Semantic') != 'MotionPhoto' or
                    video.get(item+'Mime') != 'video/mp4' or
                    video.get(item+'Padding', '0') != '0'):
                    raise ValueError('Unsupported Motion Photo container layout')
                lengths.add(_length(video.get(item+'Length', '')))
    if len(lengths) != 1:
        raise ValueError('Missing or conflicting Motion Photo video lengths')
    return lengths.pop()


def _length(value: str) -> int:
    if not value.isascii() or not value.isdigit() or len(value) > 18 or int(value) <= 0:
        raise ValueError('Invalid Motion Photo video length')
    return int(value)


def _extract_offset(source: Path, output: Path) -> None:
    length = _jpeg_video_length(source)
    size = source.stat().st_size
    if length >= size - 2:
        raise ValueError('Motion Photo video length exceeds image bounds')
    with source.open('rb') as stream, output.open('wb') as target:
        stream.seek(size - length - 2)
        if stream.read(2) != b'\xff\xd9':
            raise ValueError('Unsupported padding or invalid JPEG/video boundary')
        shutil.copyfileobj(stream, target, 1024 * 1024)
    validate_mp4(output)


def _extract(source: Path, output: Path) -> None:
    for tag in ('MotionPhotoVideo', 'EmbeddedVideoFile'):
        with output.open('wb') as stream:
            result = subprocess.run(['exiftool', '-b', f'-{tag}', str(source)], stdout=stream,
                                    stderr=subprocess.PIPE, timeout=120, check=False)
        if result.returncode or result.stderr.strip():
            raise ValueError('ExifTool video extraction failed: ' + result.stderr.decode(errors='replace').strip())
        if output.stat().st_size:
            validate_mp4(output)
            return
    _extract_offset(source, output)


def export_motion_video(source: Path, destination: Path, state_root: Path, *, apply: bool = False) -> Path:
    from .core import IMAGE_EXTENSIONS, metadata_for
    if source.is_symlink() or not source.is_file():
        raise ValueError('Motion Photo source must be a regular file, not a symbolic link')
    source = source.resolve()
    destination = destination.expanduser().resolve()
    if not destination.is_dir():
        raise ValueError('Export destination must be an existing directory')
    target = destination / (source.stem + '.mp4')
    with lock_directories((source.parent, destination, state_root.resolve())):
        if target.exists() or target.is_symlink():
            raise FileExistsError(f'Export destination already exists: {target}')
        if source.suffix.lower() not in IMAGE_EXTENSIONS or not motion_photo_evidence(metadata_for(source)):
            raise ValueError('Source has no recognized Motion Photo metadata')
        original_digest = file_sha256(source)
        # Preview uses only system scratch space, never writes into the library.
        with tempfile.TemporaryDirectory(prefix='sortmedia-motion-') as scratch:
            staged = Path(scratch) / 'video.mp4'
            try:
                _extract(source, staged)
            except subprocess.TimeoutExpired as error:
                raise ValueError('Motion Photo extraction timed out') from error
            if source.is_symlink() or file_sha256(source) != original_digest:
                raise ValueError('Motion Photo source changed during export')
            if not apply:
                return target
            digest = file_sha256(staged)
            journal = RunJournal(state_root.resolve(), 'copy')
            try:
                journal.perform('copy', staged, target, digest, copy_no_replace)
                journal.finish()
            except BaseException:
                journal.finish('failed')
                raise
    return target


# Keep staged exports alive throughout preview and application so a folder is
# fully checked before its first output is published.
@dataclass(frozen=True)
class MotionExport:
    source: Path
    relative: Path
    staged: Path
    source_digest: str
    digest: str


@contextmanager
def prepare_motion_exports(source: Path, destination: Path | None, state_root: Path, *,
                           recursive: bool = False, exclude_folders: tuple[str, ...] = ()):
    from .core import IMAGE_EXTENSIONS, metadata_for_files
    source = source.expanduser().absolute()
    if source.is_symlink() or not (source.is_file() or source.is_dir()):
        raise ValueError('Choose a regular photo or a directory, not a symbolic link')
    source = source.resolve()
    root = source if source.is_dir() else source.parent
    if destination is not None:
        destination = destination.expanduser().resolve()
        if not destination.is_dir():
            raise ValueError('Export destination must be an existing directory')
    roots = (root, state_root.resolve()) + ((destination,) if destination else ())
    with lock_directories(roots), tempfile.TemporaryDirectory(prefix='sortmedia-motion-plan-') as scratch:
        paths = ([source] if source.is_file() else sorted(
            p for p in iter_source_paths(root, recursive, exclude_folders)
            if '.sortmedia' not in p.relative_to(root).parts and p.suffix.lower() in IMAGE_EXTENSIONS
        ))
        if source.is_file() and source.suffix.lower() not in IMAGE_EXTENSIONS:
            raise ValueError('Choose a supported Motion Photo image')
        metadata = {}
        for offset in range(0, len(paths), 250):
            metadata.update(metadata_for_files(paths[offset:offset+250]))
        exports = []
        reserved = set()
        for path in paths:
            if not motion_photo_evidence(metadata.get(path.resolve(), {})):
                if source.is_file():
                    raise ValueError('Source has no recognized Motion Photo metadata')
                continue
            relative = path.relative_to(root).with_suffix('.mp4')
            if relative in reserved:
                raise ValueError(f'Multiple photos would export to the same filename: {relative}')
            reserved.add(relative)
            if destination:
                target = destination / relative
                if target.exists() or target.is_symlink():
                    raise FileExistsError(f'Export destination already exists: {target}')
                parent = target.parent
                while parent != destination:
                    if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                        raise ValueError(f'Unsafe export directory: {parent}')
                    parent = parent.parent
            original_digest = file_sha256(path)
            staged = Path(scratch) / f'{len(exports)}.mp4'
            try:
                _extract(path, staged)
            except subprocess.TimeoutExpired as error:
                raise ValueError(f'Motion Photo extraction timed out: {path}') from error
            if path.is_symlink() or file_sha256(path) != original_digest:
                raise ValueError(f'Motion Photo changed during extraction: {path}')
            exports.append(MotionExport(path, relative, staged, original_digest, file_sha256(staged)))
        if destination and sum(e.staged.stat().st_size for e in exports) > shutil.disk_usage(destination).free:
            raise OSError('Insufficient space for Motion Photo exports')
        yield tuple(exports)


def apply_motion_exports(exports: tuple[MotionExport, ...], destination: Path, state_root: Path) -> str | None:
    """Call while prepare_motion_exports holds its locks and staging directory."""
    destination = destination.resolve()
    for export in exports:
        if export.source.is_symlink() or file_sha256(export.source) != export.source_digest:
            raise ValueError(f'Motion Photo changed since export plan: {export.source}')
        target = destination / export.relative
        if target.exists() or target.is_symlink():
            raise FileExistsError(f'Export destination already exists: {target}')
        parent = target.parent
        while parent != destination:
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise ValueError(f'Unsafe export directory: {parent}')
            parent = parent.parent
    if not exports:
        return None
    journal = RunJournal(state_root.resolve(), 'copy')
    try:
        for export in exports:
            target = destination / export.relative
            target.parent.mkdir(parents=True, exist_ok=True)
            journal.perform('copy', export.staged, target, export.digest, copy_no_replace)
        journal.finish()
    except BaseException:
        try:
            journal.rollback_since(0)
        finally:
            journal.finish('failed')
        raise
    return journal.run_id


def open_motion_exports(exports: tuple[MotionExport, ...]) -> Path | None:
    """Retain private temporary videos because desktop openers return early."""
    if not exports:
        return None
    opener = shutil.which('xdg-open')
    if opener is None:
        raise ValueError('No desktop video opener found (xdg-open); use Export videos instead')
    cache = Path(tempfile.mkdtemp(prefix='sortmedia-motion-player-'))
    launched = False
    try:
        for export in exports:
            target = cache / export.relative
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_no_replace(export.staged, target, expected_digest=export.digest)
        for export in exports:
            try:
                result = subprocess.run([opener, str(cache / export.relative)], capture_output=True, timeout=30)
            except subprocess.TimeoutExpired as error:
                # A player may already have started; leave its file available.
                launched = True
                raise ValueError(f'Video player opening timed out; temporary videos: {cache}') from error
            if result.returncode:
                raise ValueError(f'Could not open video player: {result.stderr.decode(errors="replace").strip()}; temporary videos: {cache}')
            launched = True
    except BaseException:
        if not launched:
            shutil.rmtree(cache)
        raise
    return cache
