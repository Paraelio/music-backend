"""Local history, cache, and settings shared by CLI and IPC."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import Any, get_type_hints

from paraelio_backend.config.paths import CACHE_DB, CONFIG_FILE, HISTORY_DB
from paraelio_backend.config.settings import (
    SECTION_MAP,
    Settings,
    _value_matches_type,
)
from paraelio_backend.services.cache import CacheManager
from paraelio_backend.utils.formatting import format_size

_HISTORY_SQL = {
    "history": "SELECT * FROM play_history ORDER BY played_at DESC LIMIT ?",
    "history_search": "SELECT * FROM search_history ORDER BY last_searched DESC LIMIT ?",
}
_SECRET_SETTINGS = {"api_key", "api_secret", "session_key", "password_hash"}


def read_history(command: str, limit: int, path: Path = HISTORY_DB) -> list[dict]:
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(_HISTORY_SQL[command], (limit,))]


def read_stats(path: Path = HISTORY_DB) -> dict[str, Any]:
    if not path.exists():
        return {"total_plays": 0, "total_seconds": 0, "unique_tracks": 0, "top_tracks": []}
    with closing(sqlite3.connect(path)) as db:
        total, seconds, unique = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(listened_seconds), 0), COUNT(DISTINCT video_id) "
            "FROM play_history"
        ).fetchone()
        db.row_factory = sqlite3.Row
        top = db.execute(
            "SELECT video_id, title, artist, COUNT(*) AS play_count "
            "FROM play_history GROUP BY video_id ORDER BY play_count DESC LIMIT 10"
        )
        return {
            "total_plays": total,
            "total_seconds": seconds,
            "unique_tracks": unique,
            "top_tracks": [dict(row) for row in top],
        }


def cache_status(cache_dir: Path, db_path: Path = CACHE_DB) -> dict[str, Any]:
    file_count = total_bytes = 0
    if cache_dir.is_dir():
        for path in cache_dir.iterdir():
            if path.is_file():
                try:
                    total_bytes += path.stat().st_size
                except FileNotFoundError:
                    continue
                file_count += 1
    db_size = db_path.stat().st_size if db_path.exists() else 0
    return {
        "cache_dir": str(cache_dir),
        "file_count": file_count,
        "total_bytes": total_bytes,
        "total_human": format_size(total_bytes),
        "db_size_bytes": db_size,
        "db_size_human": format_size(db_size),
    }


async def clear_cache(cache_dir: Path, manager: CacheManager | None = None) -> int:
    if manager is not None:
        return await manager.clear()
    if not CACHE_DB.exists():
        return 0
    manager = CacheManager(cache_dir=cache_dir)
    try:
        await manager.init()
        return await manager.clear()
    finally:
        await manager.close()


def config_get(path: Path = CONFIG_FILE) -> dict[str, Any]:
    values = asdict(Settings.load(path))
    for key in _SECRET_SETTINGS:
        values["lastfm"].pop(key)
    return {"path": str(path), "settings": values}


def config_update(changes: Any, path: Path = CONFIG_FILE) -> None:
    if not isinstance(changes, dict) or not changes:
        raise ValueError("settings must be a non-empty object")
    settings = Settings.load(path)
    for section, values in changes.items():
        if section not in SECTION_MAP or not isinstance(values, dict) or not values:
            raise ValueError("unknown or invalid settings section")
        types = get_type_hints(SECTION_MAP[section])
        target = getattr(settings, section)
        for key, value in values.items():
            if (
                key not in types
                or not _value_matches_type(value, types[key])
                or isinstance(value, list)
                and not all(isinstance(item, str) for item in value)
            ):
                raise ValueError("unknown setting or invalid value type")
            setattr(target, key, value)
    settings.save(path)
