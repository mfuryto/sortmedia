"""Host-wide advisory locks for overlapping directory trees."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
from functools import wraps
import hashlib
import os
from pathlib import Path
import stat
from typing import Iterable


# Deliberately independent of TMPDIR, config locations and user accounts.
# Tokens stay in place: unlinking a flock file can create two independent locks.
LOCK_DIRECTORY = Path('/tmp/sortmedia-directory-locks-v1')


class DirectoryBusyError(OSError):
    pass


def _registry() -> int:
    created = False
    try:
        LOCK_DIRECTORY.mkdir(mode=0o1777)
        created = True
    except FileExistsError:
        pass
    descriptor = os.open(LOCK_DIRECTORY, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        if created:
            os.fchmod(descriptor, 0o1777)
        if stat.S_IMODE(os.fstat(descriptor).st_mode) != 0o1777:
            raise OSError(f'Unsafe directory lock registry permissions: {LOCK_DIRECTORY}')
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@contextmanager
def lock_directories(directories: Iterable[Path]):
    """Exclusive roots, shared ancestors: siblings coexist, nested jobs cannot.

    No destination directories are created, including during preview. Locks are
    nonblocking and the kernel releases them when descriptors or processes exit.
    """
    roots = {Path(path).resolve() for path in directories}
    roots = {root for root in roots if not any(parent in roots for parent in root.parents)}
    modes: dict[Path, int] = {}
    for root in roots:
        for parent in root.parents:
            modes.setdefault(parent, fcntl.LOCK_SH)
        modes[root] = fcntl.LOCK_EX
    if not modes:
        yield
        return
    registry = _registry()
    descriptors: list[int] = []
    try:
        for path in sorted(modes):
            token = hashlib.sha256(os.fsencode(path)).hexdigest() + '.lock'
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
            created = False
            try:
                descriptor = os.open(token, flags | os.O_CREAT | os.O_EXCL, 0o444, dir_fd=registry)
                created = True
            except FileExistsError:
                # No O_CREAT when opening another user's token: Linux protects
                # existing files against O_CREAT opens in shared sticky directories.
                descriptor = os.open(token, flags, dir_fd=registry)
            descriptors.append(descriptor)
            if created:
                os.fchmod(descriptor, 0o444)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError(f'Unsafe directory lock token for {path}')
            try:
                fcntl.flock(descriptor, modes[path] | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise DirectoryBusyError(
                    f'Another Sortmedia job is using an overlapping directory: {path}. '
                    'Wait for that job to finish and retry.'
                ) from error
            current = os.stat(token, dir_fd=registry, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                raise OSError(f'Directory lock token changed for {path}')
        yield
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)
        os.close(registry)


def locked_directory(function):
    """Protect a maintenance operation whose first argument is its library root."""
    @wraps(function)
    def locked(root: Path, *args, **kwargs):
        root = root.resolve()
        with lock_directories([root]):
            return function(root, *args, **kwargs)
    return locked
