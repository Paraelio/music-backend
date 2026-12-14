"""Centralized path definitions for paraelio-backend.

Single source of truth for all filesystem paths used across the application.

Linux keeps the XDG layout and the historical ``muse-backend`` namespace.
Windows uses the per-user ``%LOCALAPPDATA%\\muse-backend`` profile proposed in
``docs/windows-port/ARCHITECTURE.md`` (ADR-03); an existing roaming
``%APPDATA%\\muse-backend`` profile is detected and reported but never copied,
merged or overwritten. Resolution is pure: importing this module or resolving
a layout creates no directories.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

SECURE_FILE_MODE = 0o600
SECURE_DIR_MODE = 0o700

# Keep the on-disk namespace shared with earlier versions, including during rollback.
_PROFILE_NAME = "muse-backend"

# Known Folder GUID for FOLDERID_LocalAppData. Used only when the environment
# variable is absent or unsuitable on Windows.
_FOLDERID_LOCAL_APP_DATA = "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"


def _absolute_env_path(value: str | None) -> Path | None:
    """Return *value* as an absolute path, or None when absent/relative.

    The XDG base directory specification and the Windows profile policy both
    require absolute locations. A relative or empty value is ignored instead
    of silently resolving against the current working directory.
    """
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        return None
    return path


def _windows_known_folder() -> Path | None:
    """Resolve FOLDERID_LocalAppData without depending on the environment."""
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        guid = _GUID()
        if ctypes.windll.ole32.CLSIDFromString(  # type: ignore[attr-defined]
            ctypes.c_wchar_p(_FOLDERID_LOCAL_APP_DATA), ctypes.byref(guid)
        ) != 0:
            return None
        out = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        result = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            if result != 0 or not out.value:
                return None
            return Path(out.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)  # type: ignore[attr-defined]
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _windows_local_app_data(home: Path, environ: dict[str, str]) -> Path:
    configured = _absolute_env_path(environ.get("LOCALAPPDATA"))
    if configured is not None:
        return configured
    known = _windows_known_folder()
    if known is not None and known.is_absolute():
        return known
    return home / "AppData" / "Local"


def _windows_roaming_app_data(home: Path, environ: dict[str, str]) -> Path:
    configured = _absolute_env_path(environ.get("APPDATA"))
    if configured is not None:
        return configured
    return home / "AppData" / "Roaming"


@dataclass(frozen=True)
class ProfileLayout:
    """Resolved paths for one per-user profile.

    ``legacy_config_dir`` is populated on Windows when the historical roaming
    namespace is known. It is diagnostic only: callers must never copy from or
    write to it implicitly.
    """

    config_dir: Path
    cache_dir: Path
    cache_db: Path
    offline_dir: Path
    runtime_dir: Path
    socket_path: Path
    pid_file: Path
    legacy_config_dir: Path | None = None


def resolve_profile_layout(
    *,
    platform: str | None = None,
    home: Path | None = None,
    environ: dict[str, str] | None = None,
) -> ProfileLayout:
    """Resolve the profile layout for *platform* without touching the disk.

    Parameters are injectable for tests; production callers omit them and get
    the current platform, home directory and environment.
    """
    current_platform = platform if platform is not None else sys.platform
    current_home = home if home is not None else Path.home()
    current_environ = dict(os.environ) if environ is None else environ
    return _resolve(current_platform, current_home, current_environ)


def _resolve(platform: str, home: Path, environ: dict[str, str]) -> ProfileLayout:
    if platform == "win32":
        local_root = _windows_local_app_data(home, environ) / _PROFILE_NAME
        legacy = _windows_roaming_app_data(home, environ) / _PROFILE_NAME
        runtime_dir = local_root / "runtime"
        return ProfileLayout(
            config_dir=local_root,
            cache_dir=local_root / "audio",
            cache_db=local_root / "cache.db",
            offline_dir=local_root / "downloads",
            runtime_dir=runtime_dir,
            socket_path=runtime_dir / f"{_PROFILE_NAME}.sock",
            pid_file=local_root / f"{_PROFILE_NAME}.pid",
            legacy_config_dir=legacy,
        )

    config_root = _absolute_env_path(environ.get("XDG_CONFIG_HOME")) or home / ".config"
    cache_root = _absolute_env_path(environ.get("XDG_CACHE_HOME")) or home / ".cache"
    data_root = _absolute_env_path(environ.get("XDG_DATA_HOME")) or home / ".local" / "share"
    runtime_root = (
        _absolute_env_path(environ.get("XDG_RUNTIME_DIR")) or config_root / _PROFILE_NAME
    )
    return ProfileLayout(
        config_dir=config_root / _PROFILE_NAME,
        cache_dir=cache_root / _PROFILE_NAME / "audio",
        cache_db=cache_root / _PROFILE_NAME / "cache.db",
        offline_dir=data_root / _PROFILE_NAME / "downloads",
        runtime_dir=runtime_root,
        socket_path=runtime_root / f"{_PROFILE_NAME}.sock",
        pid_file=config_root / _PROFILE_NAME / f"{_PROFILE_NAME}.pid",
        legacy_config_dir=None,
    )


_LAYOUT = resolve_profile_layout()

CONFIG_DIR = _LAYOUT.config_dir
CACHE_DIR = _LAYOUT.cache_dir
CACHE_DB = _LAYOUT.cache_db
OFFLINE_DIR = _LAYOUT.offline_dir
RUNTIME_DIR = _LAYOUT.runtime_dir
SOCKET_PATH = _LAYOUT.socket_path
PID_FILE = _LAYOUT.pid_file
LEGACY_CONFIG_DIR = _LAYOUT.legacy_config_dir

CONFIG_FILE = CONFIG_DIR / "config.toml"
AUTH_FILE = CONFIG_DIR / "auth.json"
ACCOUNT_FILE = CONFIG_DIR / "account.json"  # identity of the auth.json session
STREAM_COOKIES_FILE = CONFIG_DIR / "stream_cookies.txt"
SPOTIFY_CREDS_FILE = CONFIG_DIR / "spotify.json"

KEYMAP_FILE = CONFIG_DIR / "keymap.toml"
THEME_FILE = CONFIG_DIR / "theme.toml"
RECENT_PLAYLISTS_FILE = CONFIG_DIR / "recent_playlists.json"
SESSION_STATE_FILE = CONFIG_DIR / "session.json"
SHUFFLE_PREFS_FILE = CONFIG_DIR / "shuffle_prefs.json"
HISTORY_DB = CONFIG_DIR / "history.db"

# Log files (rotated by RotatingFileHandler).
LOG_DIR = CONFIG_DIR / "logs"
LOG_FILE = LOG_DIR / "muse-backend.log"

# Crash tracebacks (kept indefinitely; pruned to last 10 by setup_logging).
CRASH_DIR = CONFIG_DIR / "crashes"

# CRASH_LOG kept for backwards-compatibility with anything that imports it,
# but new crash files are written to CRASH_DIR/muse-backend-crash-<timestamp>.log
# via install_excepthooks().  Do not append to this file in new code.
CRASH_LOG = CRASH_DIR / "muse-backend-crash.log"


def profile_conflicts() -> tuple[str, ...]:
    """Report profile-layout conflicts without reading or changing user data.

    A Windows install that has both a legacy roaming profile and a new local
    profile cannot be classified automatically. The caller must decide which
    profile to use; this function only produces a diagnostic.
    """
    if LEGACY_CONFIG_DIR is None:
        return ()
    conflicts: list[str] = []
    try:
        legacy_exists = LEGACY_CONFIG_DIR.is_dir()
    except OSError:
        legacy_exists = False
    if not legacy_exists:
        return ()
    conflicts.append(
        f"legacy profile detected at {LEGACY_CONFIG_DIR}; the backend uses "
        f"{CONFIG_DIR} and does not copy, merge or delete the legacy profile"
    )
    try:
        local_has_auth = (CONFIG_DIR / "auth.json").is_file()
        legacy_has_auth = (LEGACY_CONFIG_DIR / "auth.json").is_file()
    except OSError:
        return tuple(conflicts)
    if legacy_has_auth and not local_has_auth:
        conflicts.append(
            "the legacy profile contains sign-in data that the selected local "
            "profile does not; run `paraelio-backend setup` to sign in again"
        )
    return tuple(conflicts)


_dirs_ensured = False


def secure_chmod(path: Path | str, mode: int) -> None:
    """Apply private storage to an app-owned path.

    POSIX applies the mode bits; Windows applies and verifies a protected
    owner-only DACL through :mod:`paraelio_backend.file_security`.
    """
    from paraelio_backend import file_security

    file_security.secure_chmod(path, mode)


def ensure_dirs() -> None:
    """Create config and cache directories with private storage.

    Called lazily on first invocation (not at import time) so that merely
    importing the module does not create directories on disk — important
    for test isolation. On Windows unsafe existing roots are rejected before
    any credential or database is written.
    """
    global _dirs_ensured
    if _dirs_ensured:
        return
    from paraelio_backend import file_security

    for _dir in (CONFIG_DIR, CACHE_DIR, LOG_DIR, CRASH_DIR):
        file_security.ensure_private_directory(_dir, SECURE_DIR_MODE)
    _dirs_ensured = True
