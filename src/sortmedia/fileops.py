"""Publish files without replacing an existing destination (Linux only)."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import hashlib
import errno
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import BinaryIO, Callable


_AT_FDCWD = -100
_RENAME_NOREPLACE = 1
_libc = ctypes.CDLL(None, use_errno=True)
_renameat2 = getattr(_libc, "renameat2", None)
if _renameat2 is not None:
    _renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    _renameat2.restype = ctypes.c_int


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _rename_no_replace(source: Path, destination: Path) -> None:
    if _renameat2 is None:
        raise OSError(errno.ENOTSUP, "Atomic no-replace rename is unavailable", str(destination))
    result = _renameat2(
        _AT_FDCWD, os.fsencode(source), _AT_FDCWD, os.fsencode(destination), _RENAME_NOREPLACE,
    )
    if result:
        code = ctypes.get_errno()
        message = os.strerror(code)
        if code in {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP}:
            message = "Filesystem does not support atomic no-replace rename"
        raise OSError(code, message, str(destination))


class IntegrityError(OSError):
    def __init__(self, message: str, path: Path) -> None:
        super().__init__(errno.EIO, f"Integrity check failed: {message}", str(path))


# Access time is intentionally excluded: reading a file can change it.
def _signature(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _check_path(path: Path, signature: tuple[int, ...]) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError as error:
        raise IntegrityError("file disappeared", path) from error
    if not stat.S_ISREG(info.st_mode) or _signature(info) != signature:
        raise IntegrityError("file changed or was replaced", path)


def _digest(stream: BinaryIO) -> str:
    stream.seek(0)
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    stream.seek(0)
    return digest.hexdigest()


def _verify_stream(stream: BinaryIO, path: Path, signature: tuple[int, ...], digest: str) -> None:
    _check_path(path, signature)
    if _digest(stream) != digest:
        raise IntegrityError("SHA-256 mismatch", path)
    if _signature(os.fstat(stream.fileno())) != signature:
        raise IntegrityError("file changed while being verified", path)
    _check_path(path, signature)


def _verify_file(path: Path, signature: tuple[int, ...], digest: str) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb", buffering=0) as stream:
        if _signature(os.fstat(stream.fileno())) != signature:
            raise IntegrityError("file changed before verification", path)
        _verify_stream(stream, path, signature, digest)


@dataclass(frozen=True)
class VerifiedCopy:
    digest: str
    source_signature: tuple[int, ...]
    destination_signature: tuple[int, ...]


def copy_no_replace(
    source: Path, destination: Path, *,
    before_publish: Callable[[Path], None] | None = None,
    expected_digest: str | None = None,
) -> VerifiedCopy:
    """Stage, flush and verify bytes before atomic publication; verify again afterward.

    Failures before publication remove only our scratch file. Failures after
    publication retain the source and destination for inspection/recovery.
    """
    descriptor, name = tempfile.mkstemp(prefix=".sortmedia-copy-", suffix=".tmp", dir=destination.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w+b", buffering=0) as output:
            source_signature = _signature(source.lstat())
            _check_path(source, source_signature)
            source_descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(source_descriptor, "rb", buffering=0) as stream:
                if _signature(os.fstat(stream.fileno())) != source_signature:
                    raise IntegrityError("source replaced before copying", source)
                _check_path(source, source_signature)
                digest = expected_digest if expected_digest is not None else _digest(stream)
                _check_path(source, source_signature)
                shutil.copyfileobj(stream, output)
                output.flush()
                _check_path(source, source_signature)
                shutil.copystat(source, temporary)
                os.fsync(output.fileno())
                staging_signature = _signature(os.fstat(output.fileno()))
                _verify_stream(output, temporary, staging_signature, digest)
                if before_publish:
                    before_publish(temporary)
                # Hash again rather than trusting timestamps: some filesystems
                # cannot distinguish same-size edits made within one clock tick.
                _verify_stream(stream, source, source_signature, digest)
                _verify_stream(output, temporary, staging_signature, digest)
                _rename_no_replace(temporary, destination)
                sync_directory(destination.parent)
                # Rename can change ctime; retain the open descriptor as identity proof.
                destination_signature = _signature(os.fstat(output.fileno()))
                _verify_stream(output, destination, destination_signature, digest)
                _verify_stream(stream, source, source_signature, digest)
                return VerifiedCopy(digest, source_signature, destination_signature)
    finally:
        temporary.unlink(missing_ok=True)


def move_no_replace(
    source: Path, destination: Path, *,
    before_publish: Callable[[Path], None] | None = None,
    expected_digest: str | None = None,
) -> None:
    """Rename on one filesystem; verify copies before deleting cross-device sources."""
    source_signature = _signature(source.lstat())
    _check_path(source, source_signature)
    if expected_digest is not None:
        _verify_file(source, source_signature, expected_digest)
    if before_publish:
        before_publish(source)
    if expected_digest is not None:
        _verify_file(source, source_signature, expected_digest)
    else:
        _check_path(source, source_signature)
    try:
        _rename_no_replace(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        _check_path(source, source_signature)
        verified = copy_no_replace(source, destination, before_publish=before_publish, expected_digest=expected_digest)
        # Re-read both files immediately before retiring the original. Path and
        # stat checks also reject replacements/edits while either hash is read.
        _verify_file(source, verified.source_signature, verified.digest)
        _verify_file(destination, verified.destination_signature, verified.digest)
        _verify_file(source, verified.source_signature, verified.digest)
        source.unlink()
        sync_directory(source.parent)
    else:
        sync_directory(source.parent)
        if source.parent != destination.parent:
            sync_directory(destination.parent)
