"""Publish files without replacing an existing destination (Linux only)."""
from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path
import shutil
import tempfile
from typing import Callable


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


def copy_no_replace(source: Path, destination: Path, *, before_publish: Callable[[Path], None] | None = None) -> None:
    """Copy to a private staging file, then publish with RENAME_NOREPLACE.

    No destination name is reserved by a partial copy. Existing files,
    directories and symlinks cause failure, even if created during copying.
    Unsupported filesystems fail closed rather than using an unsafe rename.
    """
    descriptor, name = tempfile.mkstemp(prefix=".sortmedia-copy-", suffix=".tmp", dir=destination.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, output)
            output.flush()
            shutil.copystat(source, temporary)
            os.fsync(output.fileno())
        if before_publish:
            before_publish(temporary)
        _rename_no_replace(temporary, destination)
        sync_directory(destination.parent)
    finally:
        temporary.unlink(missing_ok=True)


def move_no_replace(source: Path, destination: Path, *, before_publish: Callable[[Path], None] | None = None) -> None:
    """Move atomically on one filesystem; copy without replacement across devices."""
    if before_publish:
        before_publish(source)
    try:
        _rename_no_replace(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        copy_no_replace(source, destination, before_publish=before_publish)
        source.unlink()
        sync_directory(source.parent)
    else:
        sync_directory(source.parent)
        if source.parent != destination.parent:
            sync_directory(destination.parent)
