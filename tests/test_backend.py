"""Tests for interface-independent playback coordination."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from ytm_player.backend import Backend
from ytm_player.session import Session


def make_backend(tmp_path):
    player = MagicMock(current_track=None, position=0, volume=80)
    player.set_volume = AsyncMock()
    player.play = AsyncMock()
    player.resume = AsyncMock()
    player.stop = AsyncMock()
    player.seek_absolute = AsyncMock()
    resolver = MagicMock()
    resolver.resolve = AsyncMock(return_value=SimpleNamespace(url="stream"))
    return Backend(player, resolver, Session(tmp_path / "session.json"))


async def test_restore_stages_track_and_resume_loads_it(tmp_path):
    backend = make_backend(tmp_path)
    backend.session.path.write_text(
        '{"schema_version":1,"queue_tracks":[{"video_id":"a"}],"queue_index":0,"resume":{"video_id":"a","position":15}}'
    )
    await backend.restore(80)
    backend.player.play.assert_not_awaited()
    await backend.play()
    backend.player.play.assert_awaited_once()
    backend.player.seek_absolute.assert_awaited_once_with(15)
    await backend.close()


async def test_newer_play_supersedes_slow_resolution(tmp_path):
    backend = make_backend(tmp_path)
    started, release = asyncio.Event(), asyncio.Event()

    async def resolve(video_id):
        if video_id == "first":
            started.set()
            await release.wait()
        return SimpleNamespace(url=video_id)

    backend.resolver.resolve.side_effect = resolve
    first = asyncio.create_task(backend.play_track({"video_id": "first"}))
    await started.wait()
    await backend.play_track({"video_id": "second"})
    release.set()
    await first
    backend.player.play.assert_awaited_once_with("second", {"video_id": "second"}, attempt=2)


async def test_unresolved_stream_is_an_explicit_error(tmp_path):
    backend = make_backend(tmp_path)
    backend.resolver.resolve.return_value = None
    with pytest.raises(RuntimeError, match="could not resolve"):
        await backend.play_track({"video_id": "missing"})
    backend.player.play.assert_not_awaited()


async def test_load_failure_is_reported_and_preserves_resume(tmp_path):
    backend = make_backend(tmp_path)
    backend.session.resume = {"video_id": "a", "position": 15}
    backend.player.play.return_value = False
    with pytest.raises(RuntimeError, match="player could not load"):
        await backend.play_track({"video_id": "a"}, resume=True)
    assert backend.session.resume["position"] == 15
    backend.player.seek_absolute.assert_not_awaited()


async def test_only_current_player_error_is_exposed(tmp_path):
    backend = make_backend(tmp_path)
    await backend.play_track({"video_id": "a"})
    backend._on_player_error({"attempt": 0, "error": "old"})
    assert backend.last_error is None
    backend._on_player_error(
        {"attempt": 1, "reason": "load", "error": OSError("broken"), "track": {"video_id": "a"}}
    )
    assert backend.last_error == {"video_id": "a", "reason": "load", "message": "broken"}


async def test_failed_resolution_does_not_disable_current_track_end(tmp_path):
    backend = make_backend(tmp_path)
    backend.queue.add_multiple([{"video_id": "a"}, {"video_id": "b"}])
    backend.queue.jump_to(0)
    await backend.play_track({"video_id": "a"})
    backend.resolver.resolve.return_value = None
    with pytest.raises(RuntimeError, match="could not resolve"):
        await backend.play_track({"video_id": "missing"})
    backend.resolver.resolve.return_value = SimpleNamespace(url="next")
    await backend._on_track_end({"attempt": 1})
    assert backend.queue.current_track["video_id"] == "b"
    assert backend.player.play.await_args.args[0] == "next"
