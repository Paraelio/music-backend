"""Tests for interface-independent playback coordination."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from muse_backend.backend import Backend
from muse_backend.session import Session
from muse_backend.state_changes import StateChanges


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
    with pytest.raises(RuntimeError, match="superseded"):
        await first
    backend.player.play.assert_awaited_once_with("second", {"video_id": "second"}, attempt=2)


async def test_pause_cancels_pending_stream_resolution(tmp_path):
    backend = make_backend(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()

    async def resolve(_video_id):
        entered.set()
        await release.wait()
        return SimpleNamespace(url="stream")

    backend.resolver.resolve.side_effect = resolve
    backend.player.pause = AsyncMock()
    pending = asyncio.create_task(backend.play_track({"video_id": "a"}))
    await entered.wait()
    await backend.pause()
    release.set()
    with pytest.raises(RuntimeError, match="superseded"):
        await pending
    backend.player.play.assert_not_awaited()
    backend.player.pause.assert_awaited_once()


async def test_pause_waits_for_inflight_load_and_restores_staged_position(tmp_path):
    backend = make_backend(tmp_path)
    track = {"video_id": "a"}
    backend.queue.add(track)
    backend.queue.jump_to(0)
    backend.staged = True
    backend.session.resume = {"video_id": "a", "position": 15}
    backend.player.pause = AsyncMock()
    entered, release = asyncio.Event(), asyncio.Event()

    async def load(_url, loaded_track, attempt):
        entered.set()
        await release.wait()
        backend.player.current_track = loaded_track
        backend.player.current_attempt = attempt
        return True

    backend.player.play.side_effect = load
    playing = asyncio.create_task(backend.play())
    await entered.wait()
    pausing = asyncio.create_task(backend.pause())
    await asyncio.sleep(0)
    backend.player.pause.assert_not_awaited()
    release.set()
    with pytest.raises(RuntimeError, match="superseded"):
        await playing
    await pausing
    backend.player.pause.assert_awaited_once()
    backend.player.seek_absolute.assert_awaited_once_with(15)
    assert backend._active_attempt == 1
    assert backend.staged is False
    assert backend.session.resume is None


async def test_pause_does_not_override_newer_play_request(tmp_path):
    backend = make_backend(tmp_path)
    backend.player.pause = AsyncMock()
    entered, release = asyncio.Event(), asyncio.Event()

    async def load(_url, _track, attempt):
        if attempt == 1:
            entered.set()
            await release.wait()
        return True

    backend.player.play.side_effect = load
    first = asyncio.create_task(backend.play_track({"video_id": "a"}))
    await entered.wait()
    pause = asyncio.create_task(backend.pause())
    await asyncio.sleep(0)
    second = asyncio.create_task(backend.play_track({"video_id": "b"}))
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(RuntimeError, match="superseded"):
        await first
    await asyncio.gather(pause, second)
    backend.player.pause.assert_not_awaited()


async def test_seek_updates_staged_resume_before_playback(tmp_path):
    backend = make_backend(tmp_path)
    backend.queue.add({"video_id": "a", "duration": 30})
    backend.queue.jump_to(0)
    backend.staged = True
    backend.session.resume = {"video_id": "a", "position": 10}
    assert await backend.seek(8, relative=True) == 18
    assert await backend.seek(100) == 30
    assert backend.session.resume["position"] == 30
    backend.player.seek_absolute.assert_not_awaited()
    await backend.play()
    backend.player.seek_absolute.assert_awaited_once_with(30)


@pytest.mark.parametrize("shuffle", [False, True])
async def test_removed_playing_track_restores_without_reinserting_it(tmp_path, shuffle):
    backend = make_backend(tmp_path)
    await backend.restore(80)
    tracks = [{"video_id": "a"}, {"video_id": "b", "duration": 60}, {"video_id": "c"}]
    backend.queue.add_multiple(tracks)
    backend.queue.jump_to(1)
    if shuffle:
        backend.queue.restore_shuffle_order()
    backend.player.current_track = tracks[1]
    backend.player.position = 23
    backend.queue.remove(1)
    backend.session.save(backend.queue, backend.player)

    restored = make_backend(tmp_path)
    await restored.restore(80)
    assert restored.detached_track == tracks[1]
    assert list(restored.queue.tracks) == [tracks[0], tracks[2]]
    assert restored.queue.current_track is None
    assert await restored.seek(5, relative=True) == 28
    restored.session.save(restored.queue, restored.player)
    restarted = make_backend(tmp_path)
    await restarted.restore(80)
    assert restarted.session.resume["position"] == 28
    await restarted.play()
    restarted.player.play.assert_awaited_once_with("stream", tracks[1], attempt=1)
    restarted.player.seek_absolute.assert_awaited_once_with(28)
    await restarted.next()
    assert restarted.queue.current_track == tracks[2]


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


async def test_failed_automatic_advance_notifies_clients_and_exposes_error(tmp_path):
    backend = make_backend(tmp_path)
    changes = StateChanges(backend.player)
    backend.on_change = changes.publish
    backend.queue.add_multiple([{"video_id": "a"}, {"video_id": "b"}])
    backend.queue.jump_to(0)
    await backend.play_track({"video_id": "a"})
    backend.resolver.resolve.return_value = None
    await backend._on_track_end({"attempt": 1})
    assert backend.queue.current_track["video_id"] == "b"
    assert changes.revision >= 2
    assert backend.last_error == {
        "video_id": "b",
        "reason": "load",
        "message": "could not resolve stream for b",
    }


async def test_next_notifies_clients_before_stream_resolution_finishes(tmp_path):
    backend = make_backend(tmp_path)
    changes = StateChanges(backend.player)
    backend.on_change = changes.publish
    backend.queue.add_multiple([{"video_id": "a"}, {"video_id": "b"}])
    backend.queue.jump_to(0)
    entered, release = asyncio.Event(), asyncio.Event()

    async def resolve(_video_id):
        entered.set()
        await release.wait()
        return SimpleNamespace(url="stream")

    backend.resolver.resolve.side_effect = resolve
    waiter = asyncio.create_task(changes.wait(0, changes.instance, 1))
    await asyncio.sleep(0)
    advance = asyncio.create_task(backend.next())
    await entered.wait()
    assert (await waiter)["revision"] == 1
    assert backend.queue.current_track["video_id"] == "b"
    release.set()
    await advance


async def test_failed_radio_lookup_notifies_clients(tmp_path):
    backend = make_backend(tmp_path)
    changes = StateChanges(backend.player)
    backend.on_change = changes.publish
    backend.autoplay = True
    backend.music = MagicMock(get_radio=AsyncMock(side_effect=RuntimeError("network unavailable")))
    backend.queue.add({"video_id": "a"})
    backend.queue.jump_to(0)
    await backend.play_track({"video_id": "a"})
    await backend._on_track_end({"attempt": 1, "track": {"video_id": "a"}})
    assert backend.last_error == {
        "video_id": "a",
        "reason": "radio",
        "message": "network unavailable",
    }
    assert changes.revision >= 2


async def test_autoplay_adds_radio_after_the_last_track(tmp_path):
    backend = make_backend(tmp_path)
    backend.autoplay = True
    backend.music = MagicMock(
        get_radio=AsyncMock(return_value=[{"video_id": "a"}, {"video_id": "b"}])
    )
    backend.queue.add({"video_id": "a"})
    backend.queue.jump_to(0)
    await backend.play_track({"video_id": "a"})
    await backend._on_track_end({"attempt": 1, "track": {"video_id": "a"}})
    backend.music.get_radio.assert_awaited_once_with("a")
    assert [track["video_id"] for track in backend.queue.tracks] == ["a", "b"]
    assert backend.queue.current_track["video_id"] == "b"


async def test_late_autoplay_result_cannot_replace_a_new_queue(tmp_path):
    backend = make_backend(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()

    async def radio(_video_id):
        entered.set()
        await release.wait()
        return [{"video_id": "radio"}]

    backend.autoplay = True
    backend.music = MagicMock(get_radio=AsyncMock(side_effect=radio))
    backend.queue.add({"video_id": "a"})
    backend.queue.jump_to(0)
    await backend.play_track({"video_id": "a"})
    ended = asyncio.create_task(backend._on_track_end({"attempt": 1, "track": {"video_id": "a"}}))
    await entered.wait()
    backend.queue.clear()
    backend.queue.add({"video_id": "new"})
    release.set()
    await ended
    assert [track["video_id"] for track in backend.queue.tracks] == ["new"]


async def test_pause_cancels_autoplay_recommendations(tmp_path):
    backend = make_backend(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()

    async def radio(_video_id):
        entered.set()
        await release.wait()
        return [{"video_id": "radio"}]

    backend.autoplay = True
    backend.music = MagicMock(get_radio=AsyncMock(side_effect=radio))
    backend.player.pause = AsyncMock()
    backend.queue.add({"video_id": "a"})
    backend.queue.jump_to(0)
    await backend.play_track({"video_id": "a"})
    ended = asyncio.create_task(backend._on_track_end({"attempt": 1, "track": {"video_id": "a"}}))
    await entered.wait()
    await backend.pause()
    release.set()
    await ended
    assert [track["video_id"] for track in backend.queue.tracks] == ["a"]
    assert backend.player.play.await_count == 1
