"""Look up lyrics by recording metadata through LRCLIB."""

from __future__ import annotations

import asyncio
from typing import Any

import requests

from paraelio_backend import __version__

_BASE_URL = "https://lrclib.net/api/get"
_TIMEOUT = 5


async def get_lyrics(
    title: str, artist: str, album: str, duration: int
) -> dict[str, Any] | None:
    """Return the matching record or None when LRCLIB has no match."""
    params = {"track_name": title, "artist_name": artist, "duration": str(duration)}
    if album:
        params["album_name"] = album

    def fetch() -> dict[str, Any] | None:
        with requests.get(
            _BASE_URL,
            params=params,
            headers={
                "User-Agent": f"paraelio-backend/{__version__} (https://github.com/Paraelio/paraelio-backend)"
            },
            timeout=_TIMEOUT,
        ) as response:
            if response.status_code == 404:
                return None
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("Invalid LRCLIB response")
            return data

    return await asyncio.to_thread(fetch)
