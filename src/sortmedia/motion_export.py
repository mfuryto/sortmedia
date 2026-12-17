"""Explicit, non-destructive export using ExifTool's dedicated binary tags."""
from pathlib import Path
import struct
import subprocess
import tempfile
import shutil
import xml.etree.ElementTree as ET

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
