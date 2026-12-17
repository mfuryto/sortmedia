"""Explicit, non-destructive export using ExifTool's dedicated binary tags."""
from pathlib import Path
import struct
import subprocess
import tempfile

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
    raise ValueError('No extractable Motion Photo video found; metadata alone is insufficient')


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
