"""Publish files without replacing an existing destination (Linux only)."""
from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path
import shutil
import tempfile


_AT_FDCWD = -100
_RENAME_NOREPLACE = 1
_libc = ctypes.CDLL(None, use_errno=True)
_renameat2 = getattr(_libc, "renameat2", None)
if _renameat2 is not None:
    _renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    _renameat2.restype = ctypes.c_int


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


def copy_no_replace(source: Path, destination: Path) -> None:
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
        shutil.copystat(source, temporary)
        _rename_no_replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def move_no_replace(source: Path, destination: Path) -> None:
    """Move atomically on one filesystem; copy without replacement across devices."""
    try:
        _rename_no_replace(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        copy_no_replace(source, destination)
        source.unlink()
