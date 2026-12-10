"""Lyrics normalization, source selection, and lookup lifetime."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from paraelio_backend.services import lrclib
from paraelio_backend.services.lyrics import LyricsLookup


def recording(**changes):
    return {
        "trackName": "Song",
        "artistName": "Artist",
        "albumName": "Album",
        "duration": 181,
    } | changes


TRACK = {"title": "Song", "artist": "Artist", "album": "Album", "duration": 180}


async def test_youtube_timestamps_take_precedence(monkeypatch):
    youtube = {
        "lyrics": [
            SimpleNamespace(start_time=3000, text="Second"),
            SimpleNamespace(start_time=1000, text="First"),
            SimpleNamespace(start_time=1000, text="Duplicate"),
            SimpleNamespace(start_time=-1, text="Invalid"),
        ],
        "source": "Test source",
    }
    music = SimpleNamespace(get_lyrics=AsyncMock(return_value=youtube), session_generation=0)
    lookup = AsyncMock()
    monkeypatch.setattr(lrclib, "get_lyrics", lookup)

    result = await LyricsLookup(music).get("track", 0, TRACK)

    lookup.assert_not_awaited()
    assert result == {
        "kind": "timed",
        "source": "Test source",
        "lines": [
            {"start_ms": 1000, "text": "First"},
            {"start_ms": 3000, "text": "Second"},
        ],
    }


async def test_lrclib_timing_precedes_plain_text(monkeypatch):
    youtube = {"lyrics": "Plain", "source": "YouTube Music"}
    music = SimpleNamespace(get_lyrics=AsyncMock(return_value=youtube), session_generation=0)
    lookup = AsyncMock(return_value=recording(syncedLyrics=(
        "[ar:Artist]\n[offset:+300]\n[00:02.12][00:03:125] Refrain\n"
        "[00:01] Start\n[00:02.120] duplicate\n[00:05]\n[00:67] invalid"
    )))
    monkeypatch.setattr(lrclib, "get_lyrics", lookup)

    result = await LyricsLookup(music).get("track", 0, TRACK)

    lookup.assert_awaited_once_with("Song", "Artist", "Album", 180)
    assert result["kind"] == "timed"
    assert result["source"] == "LRCLIB"
    assert result["lines"] == [
        {"start_ms": 700, "text": "Start"},
        {"start_ms": 1820, "text": "Refrain"},
        {"start_ms": 2825, "text": "Refrain"},
        {"start_ms": 4700, "text": ""},
    ]


@pytest.mark.parametrize("record", [
    recording(trackName="Song (Live)", duration=181, syncedLyrics="[00:01] Wrong"),
    recording(albumName="Other album", syncedLyrics="[00:01] Wrong"),
    recording(duration=200, syncedLyrics="[00:01] Wrong"),
])
async def test_mismatched_recording_keeps_youtube_plain_text(monkeypatch, record):
    music = SimpleNamespace(
        get_lyrics=AsyncMock(return_value={"lyrics": "Plain"}), session_generation=0
    )
    monkeypatch.setattr(lrclib, "get_lyrics", AsyncMock(return_value=record))

    assert await LyricsLookup(music).get("track", 0, TRACK) == {
        "kind": "plain", "source": "YouTube Music", "text": "Plain"
    }


async def test_provider_failure_can_be_retried(monkeypatch):
    music = SimpleNamespace(
        get_lyrics=AsyncMock(side_effect=[TimeoutError, None, None]), session_generation=0
    )
    monkeypatch.setattr(lrclib, "get_lyrics", AsyncMock(side_effect=[
        TimeoutError, recording(instrumental=True), None
    ]))
    lookup = LyricsLookup(music)

    assert (await lookup.get("track", 0, TRACK))["kind"] == "error"
    assert (await lookup.get("track", 0, TRACK))["kind"] == "instrumental"
    assert (await lookup.get("track", 0, TRACK))["kind"] == "instrumental"
    music.session_generation = 1
    assert (await lookup.get("track", 1, TRACK))["kind"] == "unavailable"
    assert music.get_lyrics.await_count == 3


async def test_waiter_cancellation_does_not_cancel_shared_lookup():
    started = asyncio.Event()
    release = asyncio.Event()

    async def youtube(_):
        started.set()
        await release.wait()
        return {"lyrics": "Text"}

    music = SimpleNamespace(get_lyrics=AsyncMock(side_effect=youtube), session_generation=0)
    lookup = LyricsLookup(music)
    first = asyncio.create_task(lookup.get("track", 0, {}))
    await started.wait()
    second = asyncio.create_task(lookup.get("track", 0, {}))
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()

    assert (await second)["kind"] == "plain"
    music.get_lyrics.assert_awaited_once_with("track")


async def test_youtube_falls_back_to_plain_with_same_account(youtube_music_service):
    music = youtube_music_service
    music._call = AsyncMock(side_effect=[
        {"lyrics": "lyrics-id"}, RuntimeError("Timed provider failed"), {"lyrics": "Plain"}
    ])

    assert await music.get_lyrics("track") == {"lyrics": "Plain"}
    assert [call.kwargs["generation"] for call in music._call.await_args_list] == [0, 0, 0]
    assert music._call.await_args_list[1].kwargs["timestamps"] is True


async def test_youtube_lyrics_are_skipped_without_a_session(youtube_music_service):
    music = youtube_music_service
    music._auth_manager = SimpleNamespace(is_authenticated=lambda: False)
    music._call = AsyncMock()

    assert await music.get_lyrics("track") is None
    music._call.assert_not_awaited()
