"""Private Motion Photo scratch space and explicitly requested playback cleanup."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time

from .history import file_sha256

RETENTION_SECONDS = 7 * 24 * 60 * 60
RESERVE_BYTES = 1024 * 1024


def storage_root(base: Path | None = None) -> Path:
    base = (base or Path(tempfile.gettempdir())).expanduser().resolve()
    if not base.is_dir():
        raise ValueError('Temporary storage folder must already exist')
    root = base / f'sortmedia-motion-{os.getuid()}'
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError(f'Unsafe Motion Photo temporary storage: {root}')
    return root


def ensure_space(directory: Path, required: int) -> None:
    free = shutil.disk_usage(directory).free
    if required + RESERVE_BYTES > free:
        raise OSError(f'Insufficient temporary/export space on {directory}: need {required} bytes plus reserve, available {free}')


@contextmanager
def staging_directory(base: Path | None = None):
    root = storage_root(base)
    with tempfile.TemporaryDirectory(prefix='staging-', dir=root) as directory:
        yield Path(directory)


@contextmanager
def playback_directory(base: Path | None = None):
    """A lease protects copies while Sortmedia prepares and launches players."""
    cache = Path(tempfile.mkdtemp(prefix='playback-', dir=storage_root(base)))
    with (cache / '.active').open('xb') as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        yield cache


def record_playback(cache: Path, files: dict[str, str]) -> None:
    (cache / '.motion-playback.json').write_text(json.dumps({
        'format': 'sortmedia-motion-playback-v1', 'created': time.time(), 'files': files,
    }))


@dataclass(frozen=True)
class PlaybackCache:
    path: Path
    size: int
    manifest_digest: str


def _inspect(cache: Path, now: float) -> PlaybackCache | None:
    """Refuse unknown, modified, young or active trees rather than guessing."""
    info = cache.lstat()
    if (not cache.name.startswith('playback-') or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700):
        return None
    marker = cache / '.motion-playback.json'
    lease = cache / '.active'
    for path in (marker, lease):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            return None
    with lease.open('rb') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if marker.stat().st_size > 1024 * 1024:
            return None
        data = json.loads(marker.read_text())
        created = data.get('created')
        files = data.get('files')
        if (data.get('format') != 'sortmedia-motion-playback-v1' or type(created) not in (int, float)
                or not 0 < created <= now - RETENTION_SECONDS or not isinstance(files, dict) or not files):
            return None
        allowed_dirs = set()
        for name, digest in files.items():
            path = Path(name)
            if (path.is_absolute() or '..' in path.parts or not path.parts or path.suffix != '.mp4'
                    or not isinstance(digest, str) or len(digest) != 64):
                return None
            allowed_dirs.update(path.parents)
        size = 0
        expected = set(files) | {marker.name, lease.name}
        found = set()
        for path in cache.rglob('*'):
            relative = path.relative_to(cache)
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                if relative not in allowed_dirs:
                    return None
            elif (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                  or str(relative) not in expected):
                return None
            else:
                found.add(str(relative))
                if str(relative) in files:
                    if file_sha256(path) != files[str(relative)]:
                        return None
                    size += info.st_size
        if found != expected:
            return None
        return PlaybackCache(cache, size, file_sha256(marker))


def list_old_playback(base: Path | None = None) -> tuple[PlaybackCache, ...]:
    root = storage_root(base)
    result = []
    for path in sorted(root.iterdir()):
        try:
            cache = _inspect(path, time.time())
        except (OSError, ValueError, TypeError):
            continue
        if cache is not None:
            result.append(cache)
    return tuple(result)


def clean_old_playback(caches: tuple[PlaybackCache, ...], base: Path | None = None) -> int:
    root = storage_root(base)
    removed = 0
    for requested in caches:
        if requested.path.parent != root:
            raise ValueError('Playback cleanup path is outside managed storage')
        current = _inspect(requested.path, time.time())
        if current is None or current != requested:
            raise ValueError(f'Playback cache changed or is active: {requested.path}')
        # fd-based rmtree on Linux refuses symlink substitutions. Never fall
        # back to recursive path deletion on platforms without that protection.
        if not shutil.rmtree.avoids_symlink_attacks:
            raise OSError('Safe playback cleanup is unavailable on this platform')
        shutil.rmtree(current.path)
        removed += 1
    return removed
