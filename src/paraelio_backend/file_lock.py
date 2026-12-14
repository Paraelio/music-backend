"""Cross-platform exclusive locks for short-lived application files.

The sign-in lock must exclude writers across threads and processes while
letting readers fail fast. POSIX uses ``flock``; Windows uses
``msvcrt.locking`` on a fixed one-byte range at offset zero. The lock file is
never unlinked while it can be held: removing it would let another opener lock
a different inode and defeat the exclusion.
"""

from __future__ import annotations

import errno
import logging
import os
import sys
from pathlib import Path

from paraelio_backend import file_security

logger = logging.getLogger(__name__)

_LOCK_BYTES = 1

# msvcrt.locking reports a held range, and a few related contention errors,
# through OSError. Everything else is a real failure and must not be mistaken
# for "the lock is free".
_CONTENTION_ERRNOS = frozenset(
    value
    for value in (
        errno.EACCES,
        errno.EAGAIN,
        getattr(errno, "EWOULDBLOCK", None),
        getattr(errno, "EDEADLK", None),
        getattr(errno, "EDEADLOCK", None),
    )
    if value is not None
)


def open_lock_file(lock_path: Path | str) -> int:
    """Open the private lock file without following links or reparse points."""
    fd = file_security.secure_open(
        lock_path,
        os.O_RDWR | os.O_CREAT,
        file_security.SECURE_FILE_MODE,
    )
    try:
        fchmod = getattr(os, "fchmod", None)
        if fchmod is not None:
            fchmod(fd, file_security.SECURE_FILE_MODE)
    except OSError:
        os.close(fd)
        raise
    except BaseException:
        os.close(fd)
        raise
    return fd


def try_lock(fd: int) -> bool:
    """Take one non-blocking exclusive lock on *fd*.

    Returns True when this process now holds the lock. Contention returns
    False; any other error propagates so callers never treat an unavailable
    lock as a free one.
    """
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, _LOCK_BYTES)
            return True
        except OSError as exc:
            if exc.errno in _CONTENTION_ERRNOS or getattr(exc, "winerror", None) == 33:
                return False
            raise
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as exc:
        if exc.errno in _CONTENTION_ERRNOS:
            return False
        raise


def release_lock(fd: int) -> None:
    """Release the lock on *fd* and always close it."""
    try:
        if sys.platform == "win32":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, _LOCK_BYTES)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        logger.debug("Could not release the lock cleanly", exc_info=True)
    finally:
        os.close(fd)
