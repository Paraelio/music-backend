"""Centralized path definitions for muse-backend.

Single source of truth for all filesystem paths used across the application.
Respects $XDG_CONFIG_HOME and $XDG_CACHE_HOME when set.
"""

from __future__ import annotations

import os
from pathlib import Path

SECURE_FILE_MODE = 0o600
SECURE_DIR_MODE = 0o700

# --- Platform-aware base directories ---

_xdg_config = os.environ.get("XDG_CONFIG_HOME")
_xdg_cache = os.environ.get("XDG_CACHE_HOME")
_xdg_data = os.environ.get("XDG_DATA_HOME")
CONFIG_DIR = (Path(_xdg_config) if _xdg_config else Path.home() / ".config") / "muse-backend"
_cache_root = (Path(_xdg_cache) if _xdg_cache else Path.home() / ".cache") / "muse-backend"
CACHE_DIR = _cache_root / "audio"
CACHE_DB = _cache_root / "cache.db"
_data_root = Path(_xdg_data) if _xdg_data else Path.home() / ".local" / "share"
OFFLINE_DIR = _data_root / "muse-backend" / "downloads"

CONFIG_FILE = CONFIG_DIR / "config.toml"
AUTH_FILE = CONFIG_DIR / "auth.json"
ACCOUNT_FILE = CONFIG_DIR / "account.json"  # identity of the auth.json session
STREAM_COOKIES_FILE = CONFIG_DIR / "stream_cookies.txt"
OAUTH_FILE = CONFIG_DIR / "oauth.json"
OAUTH_CREDS_FILE = CONFIG_DIR / "oauth_creds.json"
SPOTIFY_CREDS_FILE = CONFIG_DIR / "spotify.json"
PID_FILE = CONFIG_DIR / "muse-backend.pid"

# Prefer the short, per-user runtime directory for the Unix socket.
_xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
SOCKET_PATH = (Path(_xdg_runtime) if _xdg_runtime else CONFIG_DIR) / "muse-backend.sock"

KEYMAP_FILE = CONFIG_DIR / "keymap.toml"
THEME_FILE = CONFIG_DIR / "theme.toml"
RECENT_PLAYLISTS_FILE = CONFIG_DIR / "recent_playlists.json"
SESSION_STATE_FILE = CONFIG_DIR / "session.json"
SHUFFLE_PREFS_FILE = CONFIG_DIR / "shuffle_prefs.json"
UPDATE_CHECK_CACHE = CONFIG_DIR / "update_check.json"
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

_dirs_ensured = False


def secure_chmod(path: Path | str, mode: int) -> None:
    """Set file permissions."""
    os.chmod(path, mode)


def ensure_dirs() -> None:
    """Create config and cache directories with secure permissions.

    Called lazily on first invocation (not at import time) so that merely
    importing the module does not create directories on disk — important
    for test isolation.
    """
    global _dirs_ensured
    if _dirs_ensured:
        return
    for _dir in (CONFIG_DIR, CACHE_DIR, LOG_DIR, CRASH_DIR):
        _dir.mkdir(parents=True, exist_ok=True)
        secure_chmod(_dir, SECURE_DIR_MODE)
    _dirs_ensured = True
