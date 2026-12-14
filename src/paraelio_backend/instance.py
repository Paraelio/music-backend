"""Per-profile single-instance ownership.

Linux keeps the historical PID-file guard (including its recycled-PID
protection). Windows owns a private, non-inheritable file handle locked for
the whole service lifetime (ADR-04); the PID metadata is diagnostic only and
is never used to terminate or probe a foreign process with ``os.kill``.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

from paraelio_backend.config import paths

logger = logging.getLogger(__name__)

_LOCK_NAME = "instance.lock"
_METADATA_NAME = "instance.json"
UNKNOWN_OWNER_PID = 0

# Held service-lifetime lock descriptor on Windows (None on Linux).
_held_fd: int | None = None


def _is_windows() -> bool:
    return sys.platform == "win32" or os.name == "nt"


def lock_path() -> Path:
    return paths.RUNTIME_DIR / _LOCK_NAME


def metadata_path() -> Path:
    return paths.RUNTIME_DIR / _METADATA_NAME


def _write_metadata(pid: int | None) -> None:
    from paraelio_backend import file_security

    file_security.ensure_private_directory(paths.RUNTIME_DIR)
    payload = json.dumps({"pid": pid}) if pid else "{}"
    fd = file_security.secure_open(
        metadata_path(),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        file_security.SECURE_FILE_MODE,
    )
    try:
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)


def _read_metadata_pid() -> int:
    from paraelio_backend import file_security

    path = metadata_path()
    try:
        file_security.validate_private_path(path)
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return UNKNOWN_OWNER_PID
    if isinstance(data, dict):
        pid = data.get("pid")
        if isinstance(pid, int) and pid > 0:
            return pid
    return UNKNOWN_OWNER_PID


def _windows_pid_alive(pid: int) -> bool:
    """Check process existence without os.kill (which can terminate on Windows)."""
    if pid <= 0:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        process_query_limited_information = 0x1000
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        # Access denied still means the process exists; only "no such process" is dead.
        error_access_denied = 5
        return int(ctypes.get_last_error()) == error_access_denied  # type: ignore[attr-defined]
    except (AttributeError, OSError, ValueError):
        return False


def _lock_is_held() -> bool:
    from paraelio_backend import file_lock

    path = lock_path()
    try:
        if not path.parent.is_dir():
            return False
        fd = file_lock.open_lock_file(path)
    except OSError:
        return False
    try:
        if file_lock.try_lock(fd):
            file_lock.release_lock(fd)
            return False
        os.close(fd)
        return True
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        # An unreadable or contended lock is not proof that the profile is free.
        return True


def _acquire_windows() -> int | None:
    global _held_fd
    if _held_fd is not None:
        return None
    from paraelio_backend import file_lock, file_security

    file_security.ensure_private_directory(paths.RUNTIME_DIR)
    fd = file_lock.open_lock_file(lock_path())
    try:
        acquired = file_lock.try_lock(fd)
    except BaseException:
        os.close(fd)
        raise
    if not acquired:
        os.close(fd)
        return _read_metadata_pid() or UNKNOWN_OWNER_PID
    try:
        _write_metadata(os.getpid())
    except BaseException:
        file_lock.release_lock(fd)
        raise
    _held_fd = fd
    return None


def _release_windows() -> None:
    global _held_fd
    fd, _held_fd = _held_fd, None
    if fd is None:
        return
    from paraelio_backend import file_lock

    try:
        _write_metadata(None)
    except OSError:
        logger.debug("Could not clear instance metadata", exc_info=True)
    file_lock.release_lock(fd)


def acquire() -> int | None:
    """Claim ownership of this profile.

    Returns None when this process owns the profile, otherwise the owning PID
    (or ``UNKNOWN_OWNER_PID`` when Windows metadata is unavailable while the
    lifetime lock is held).
    """
    if _is_windows():
        return _acquire_windows()
    from paraelio_backend.ipc import try_claim_pid

    return try_claim_pid()


def release() -> None:
    """Release ownership claimed by this process."""
    if _is_windows():
        _release_windows()
        return
    from paraelio_backend.ipc import remove_pid

    remove_pid()


def running_pid() -> int | None:
    """Return the owning PID, or None when the profile is free.

    Windows uses the lifetime lock as authority; metadata only supplies the
    PID for diagnostics.
    """
    if not _is_windows():
        from paraelio_backend.ipc import get_running_pid

        return get_running_pid()
    pid = _read_metadata_pid()
    if pid and not _windows_pid_alive(pid):
        return None
    if not _lock_is_held():
        return None
    return pid or UNKNOWN_OWNER_PID


def is_running() -> bool:
    return running_pid() is not None
