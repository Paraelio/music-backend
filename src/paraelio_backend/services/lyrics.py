"""Normalize lyrics providers and share bounded lookups across IPC requests."""

from __future__ import annotations

import asyncio
import re
from collections import OrderedDict
from time import monotonic
from typing import Any

from paraelio_backend.services import lrclib

_TIMESTAMP = re.compile(r"\[(\d{1,3}):([0-5]\d)(?:[.:](\d{1,3}))?\]")
_OFFSET = re.compile(r"\[offset:\s*([+-]?\d{1,8})\]", re.IGNORECASE)
_CACHE_SIZE = 64
_CACHE_TTL = 300
_MAX_PENDING = 8
_MAX_LINES = 500
_MAX_TEXT = 20_000


def _lrc_lines(text: str) -> list[tuple[int, str]]:
    text = text[:_MAX_TEXT]
    offset = _OFFSET.search(text)
    delta = int(offset[1]) if offset else 0
    result = []
    for line in text.splitlines():
        marks = []
        rest = line.strip()
        while match := _TIMESTAMP.match(rest):
            fraction = (match[3] or "").ljust(3, "0")
            marks.append((int(match[1]) * 60 + int(match[2])) * 1000 + int(fraction))
            rest = rest[match.end():]
        for stamp in marks:
            result.append((max(0, stamp - delta), rest.strip()))
    return result


def _timed(lines: list[tuple[int, str]], source: str) -> dict[str, Any] | None:
    # Keep the first nonempty line at each timestamp. Empty cues clear the highlight.
    by_time: dict[int, str] = {}
    for stamp, text in lines:
        if stamp not in by_time or not by_time[stamp]:
            by_time[stamp] = text[:1000]
    if not any(by_time.values()):
        return None
    return {
        "kind": "timed",
        "source": source,
        "lines": [
            {"start_ms": stamp, "text": by_time[stamp]} for stamp in sorted(by_time)[:_MAX_LINES]
        ],
    }


def _youtube_lines(lines: list) -> list[tuple[int, str]]:
    result = []
    for line in lines[:_MAX_LINES]:
        stamp = getattr(line, "start_time", None)
        text = getattr(line, "text", None)
        if type(stamp) is int and 0 <= stamp < 3_600_000 and isinstance(text, str):
            result.append((stamp, text.strip()))
    return result


def _same_text(left: Any, right: str) -> bool:
    return isinstance(left, str) and " ".join(left.casefold().split()) == (
        " ".join(right.casefold().split())
    )


def _matches(record: dict, title: str, artist: str, album: str, duration: int) -> bool:
    length = record.get("duration")
    return (
        type(length) in (int, float)
        and abs(length - duration) <= 2
        and _same_text(record.get("trackName"), title)
        and _same_text(record.get("artistName"), artist)
        and (not album or _same_text(record.get("albumName"), album))
    )


class LyricsLookup:
    def __init__(self, music: Any) -> None:
        self.music = music
        self._cache: OrderedDict[tuple, tuple[float, dict[str, Any]]] = OrderedDict()
        self._pending: dict[tuple, asyncio.Task[dict[str, Any]]] = {}

    async def get(self, video_id: str, account: int, track: dict) -> dict[str, Any]:
        title = track.get("title")
        artist = track.get("artist")
        album = track.get("album")
        duration = track.get("duration")
        key = (
            account,
            video_id,
            title if isinstance(title, str) else "",
            artist if isinstance(artist, str) else "",
            album if isinstance(album, str) else "",
            int(duration) if type(duration) in (float, int) and 1 <= duration <= 3600 else 0,
        )
        cached = self._cache.pop(key, None)
        if cached is not None and cached[0] > monotonic():
            self._cache[key] = cached
            return cached[1]
        task = self._pending.get(key)
        if task is None:
            if len(self._pending) >= _MAX_PENDING:
                return {"kind": "error", "message": "Lyrics service is busy"}
            task = asyncio.create_task(self._fetch(key))
            self._pending[key] = task
        return await asyncio.shield(task)

    async def _fetch(self, key: tuple) -> dict[str, Any]:
        try:
            result = await self._resolve(*key[1:])
            if result["kind"] != "error" and self.music.session_generation == key[0]:
                self._cache[key] = (monotonic() + _CACHE_TTL, result)
                if len(self._cache) > _CACHE_SIZE:
                    self._cache.popitem(last=False)
            return result
        finally:
            self._pending.pop(key, None)

    async def close(self) -> None:
        tasks = list(self._pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _resolve(self, video_id: str, title: str, artist: str, album: str, duration: int) -> dict:
        plain = None
        failed = False
        instrumental = False
        try:
            youtube = await asyncio.wait_for(self.music.get_lyrics(video_id), timeout=7)
        except Exception:
            youtube = None
            failed = True
        if isinstance(youtube, dict):
            source = youtube.get("source")
            source = source[:200] if isinstance(source, str) and source.strip() else "YouTube Music"
            lines = youtube.get("lyrics")
            if isinstance(lines, list):
                parsed = _youtube_lines(lines)
                if result := _timed(parsed, source):
                    return result
            elif isinstance(lines, str) and lines.strip():
                plain = {"kind": "plain", "source": source, "text": lines[:_MAX_TEXT]}

        if title.strip() and artist.strip() and artist != "Unknown" and duration:
            try:
                record = await asyncio.wait_for(
                    lrclib.get_lyrics(title, artist, album, duration), timeout=6
                )
            except Exception:
                record = None
                failed = True
            if record is not None and _matches(record, title, artist, album, duration):
                timed = record.get("syncedLyrics")
                if isinstance(timed, str) and (result := _timed(_lrc_lines(timed), "LRCLIB")):
                    return result
                text = record.get("plainLyrics")
                if plain is None and isinstance(text, str) and text.strip():
                    plain = {"kind": "plain", "source": "LRCLIB", "text": text[:_MAX_TEXT]}
                instrumental = record.get("instrumental") is True

        if plain is not None:
            return plain
        if instrumental:
            return {"kind": "instrumental", "source": "LRCLIB"}
        if failed:
            return {"kind": "error", "message": "Could not load lyrics"}
        return {"kind": "unavailable"}
