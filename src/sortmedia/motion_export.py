"""Explicit, non-destructive export using ExifTool's dedicated binary tags."""
from pathlib import Path
from contextlib import contextmanager
from dataclasses import dataclass, field
import struct
import subprocess
import shutil
import xml.etree.ElementTree as ET

from .exclusions import iter_source_paths
from .fileops import copy_no_replace
from .history import RunJournal, file_sha256
from .locking import lock_directories
from .motion import motion_photo_evidence
from .metadata import MetadataError
from .motion_storage import staging_directory, playback_directory, ensure_space, record_playback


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
                if len(entries) < 2:
                    raise ValueError('Unsupported Motion Photo container item layout')
                primary, video = entries[0], entries[-1]
                for extra in entries[1:-1]:
                    if extra.get(item+'Semantic') != 'GainMap' or extra.get(item+'Mime') != 'image/jpeg':
                        raise ValueError('Unsupported Motion Photo auxiliary item')
                    _length(extra.get(item+'Length', ''))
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


def _extract_range(source: Path, output: Path, offset: int, length: int) -> None:
    if offset < 2 or length <= 0 or offset + length > source.stat().st_size:
        raise ValueError('Samsung video range exceeds source bounds')
    with source.open('rb') as stream, output.open('wb') as target:
        stream.seek(offset)
        remaining = length
        while remaining:
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ValueError('Truncated Samsung video range')
            target.write(chunk)
            remaining -= len(chunk)


def _extract(source: Path, output: Path) -> None:
    # Native Samsung's Google field may include SEF padding/trailer bytes.
    # Prefer the dedicated native payload; old ExifTool may return an mpv2
    # offset/size record instead of resolving that payload.
    for tag in ('EmbeddedVideoFile', 'MotionPhotoVideo'):
        with output.open('wb') as stream:
            result = subprocess.run(['exiftool', '-b', f'-{tag}', str(source)], stdout=stream,
                                    stderr=subprocess.PIPE, timeout=120, check=False)
        if result.returncode or result.stderr.strip():
            raise ValueError('ExifTool video extraction failed: ' + result.stderr.decode(errors='replace').strip())
        if output.stat().st_size:
            if output.stat().st_size > source.stat().st_size:
                raise ValueError('Extracted video exceeds source size')
            if output.stat().st_size == 12 and output.read_bytes()[:4] == b'mpv2':
                offset, length = struct.unpack('>II', output.read_bytes()[4:])
                _extract_range(source, output, offset, length)
            validate_mp4(output)
            return
    _extract_offset(source, output)


def export_motion_video(source: Path, destination: Path, state_root: Path, *, apply: bool = False, temp_directory: Path | None = None) -> Path:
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
        with staging_directory(temp_directory) as scratch:
            ensure_space(scratch, source.stat().st_size)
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
            journal = RunJournal(state_root.resolve(), 'copy', purpose='motion-photo-export')
            try:
                journal.perform('copy', staged, target, digest, copy_no_replace, original_photo=source)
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


@dataclass
class MotionExportReport:
    ordinary: list[Path] = field(default_factory=list)
    problems: list[tuple[Path, str]] = field(default_factory=list)


@contextmanager
def prepare_motion_exports(source: Path, destination: Path | None, state_root: Path, *,
                           recursive: bool = False, exclude_folders: tuple[str, ...] = (),
                           temp_directory: Path | None = None, report: MotionExportReport | None = None):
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
    with lock_directories(roots), staging_directory(temp_directory) as scratch:
        paths = ([source] if source.is_file() else sorted(
            p for p in iter_source_paths(root, recursive, exclude_folders)
            if '.sortmedia' not in p.relative_to(root).parts and p.suffix.lower() in IMAGE_EXTENSIONS
        ))
        if source.is_file() and source.suffix.lower() not in IMAGE_EXTENSIONS:
            raise ValueError('Choose a supported Motion Photo image')
        # Reporting is opt-in. Existing callers retain fail-closed behavior.
        def problem(path, error):
            if report is None or source.is_file():
                raise error
            report.problems.append((path, str(error)))

        metadata = {}
        for offset in range(0, len(paths), 250):
            batch = paths[offset:offset+250]
            try:
                metadata.update(metadata_for_files(batch))
            except MetadataError:
                if report is None or source.is_file():
                    raise
                # Isolate bad records without treating unreadable metadata as
                # ordinary photos or weakening the strict metadata reader.
                for path in batch:
                    try:
                        metadata.update(metadata_for_files([path]))
                    except MetadataError as error:
                        problem(path, error)
        candidates = []
        for path in paths:
            if path.resolve() not in metadata:
                continue
            if motion_photo_evidence(metadata[path.resolve()]):
                candidates.append(path)
            elif source.is_file():
                raise ValueError('Source has no recognized Motion Photo metadata')
            elif report is not None:
                report.ordinary.append(path)
        # A whole-source-size estimate is conservative: extracted video cannot
        # exceed its original. Check before starting the first extraction.
        if candidates:
            ensure_space(scratch, sum(path.stat().st_size for path in candidates))
        names = {}
        for path in candidates:
            names.setdefault(path.relative_to(root).with_suffix('.mp4'), []).append(path)
        exports = []
        for number, path in enumerate(candidates):
            relative = path.relative_to(root).with_suffix('.mp4')
            if len(names[relative]) != 1:
                problem(path, ValueError(f'Multiple photos would export to the same filename: {relative}'))
                continue
            if destination:
                try:
                    _check_target(destination, relative)
                except (FileExistsError, ValueError) as error:
                    problem(path, error)
                    continue
            original_digest = file_sha256(path)
            staged = scratch / f'{number}.mp4'
            ensure_space(scratch, path.stat().st_size)
            try:
                _extract(path, staged)
            except (ValueError, subprocess.TimeoutExpired) as error:
                staged.unlink(missing_ok=True)
                if path.is_symlink() or file_sha256(path) != original_digest:
                    raise ValueError(f'Motion Photo changed during extraction: {path}') from error
                problem(path, ValueError(f'Cannot extract video: {error}'))
                continue
            if path.is_symlink() or file_sha256(path) != original_digest:
                raise ValueError(f'Motion Photo changed during extraction: {path}')
            exports.append(MotionExport(path, relative, staged, original_digest, file_sha256(staged)))
        if destination and exports:
            ensure_space(destination, sum(e.staged.stat().st_size for e in exports))
        yield tuple(exports)


def _check_target(destination: Path, relative: Path) -> None:
    if relative.is_absolute() or '..' in relative.parts or not relative.parts:
        raise ValueError('Unsafe export relative path')
    target = destination / relative
    if target.exists() or target.is_symlink():
        raise FileExistsError(f'Export destination already exists: {target}')
    parent = target.parent
    while parent != destination:
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError(f'Unsafe export directory: {parent}')
        parent = parent.parent


def apply_motion_exports(exports: tuple[MotionExport, ...], destination: Path, state_root: Path) -> str | None:
    """Call while prepare_motion_exports holds its locks and staging directory."""
    destination = destination.resolve()
    for export in exports:
        if export.source.is_symlink() or file_sha256(export.source) != export.source_digest:
            raise ValueError(f'Motion Photo changed since export plan: {export.source}')
        _check_target(destination, export.relative)
    if not exports:
        return None
    ensure_space(destination, sum(e.staged.stat().st_size for e in exports))
    journal = RunJournal(state_root.resolve(), 'copy', purpose='motion-photo-export')
    try:
        for export in exports:
            target = destination / export.relative
            target.parent.mkdir(parents=True, exist_ok=True)
            journal.perform('copy', export.staged, target, export.digest, copy_no_replace, original_photo=export.source)
        journal.finish()
    except BaseException:
        try:
            journal.rollback_since(0)
        finally:
            journal.finish('failed')
        raise
    return journal.run_id


def open_motion_exports(exports: tuple[MotionExport, ...], *, temp_directory: Path | None = None) -> Path | None:
    """Retain private temporary videos because desktop openers return early."""
    if not exports:
        return None
    opener = shutil.which('xdg-open')
    if opener is None:
        raise ValueError('No desktop video opener found (xdg-open); use Export videos instead')
    with playback_directory(temp_directory) as cache:
        launched = False
        try:
            ensure_space(cache, sum(export.staged.stat().st_size for export in exports))
            for export in exports:
                _check_target(cache, export.relative)
                target = cache / export.relative
                target.parent.mkdir(parents=True, exist_ok=True)
                copy_no_replace(export.staged, target, expected_digest=export.digest)
            record_playback(cache, {str(export.relative): export.digest for export in exports})
            for export in exports:
                try:
                    result = subprocess.run([opener, str(cache / export.relative)], capture_output=True, timeout=30)
                except subprocess.TimeoutExpired as error:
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
