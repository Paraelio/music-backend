"""Protocol behaviour with simulated player and music services."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from paraelio_backend.admin_ipc import AuthError
from paraelio_backend.backend import Backend
from paraelio_backend.backend_ipc import BackendCommands
from paraelio_backend.session import Session
from paraelio_backend.state_changes import StateChanges


def make_commands(tmp_path):
    player = MagicMock(
        current_track=None, position=0, duration=0, volume=80, is_playing=False, is_paused=False
    )
    player.play = AsyncMock()
    player.set_volume = AsyncMock()
    player.seek = AsyncMock()
    player.seek_absolute = AsyncMock()
    resolver = MagicMock(resolve=AsyncMock(return_value=SimpleNamespace(url="audio")))
    backend = Backend(player, resolver, Session(tmp_path / "session.json"))
    music = MagicMock()
    music.get_watch_playlist = AsyncMock(return_value=[{"videoId": "a", "title": "Song"}])
    music.rate_song = AsyncMock(return_value="success")
    return BackendCommands(backend, music)


async def test_play_id_replaces_queue_and_exposes_existing_formats(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.queue.add({"video_id": "old"})
    assert (await commands.handle("play", {"video_id": "a"}))["ok"]
    response = await commands.handle("queue", {})
    assert [t["video_id"] for t in response["data"]["tracks"]] == ["a"]
    assert response["data"]["current_index"] == 0
    assert (await commands.handle("status", {}))["data"]["queue_length"] == 1


async def test_auth_errors_expose_a_stable_code(tmp_path):
    commands = make_commands(tmp_path)

    class Admin:
        async def handle(self, command, args):
            raise AuthError("no_session", "Could not verify the session")

    commands.admin = Admin()
    assert await commands.handle("auth_setup", {}) == {
        "ok": False,
        "error": "Could not verify the session",
        "code": "no_session",
    }


async def test_invalid_controls_return_explicit_errors(tmp_path):
    commands = make_commands(tmp_path)
    for command, args in [
        ("volume", {"volume": True}),
        ("shuffle", {"enabled": "on"}),
        ("repeat", {"mode": "bad"}),
        ("seek", {"offset": "nan"}),
        ("play_index", {"index": 0}),
    ]:
        assert not (await commands.handle(command, args))["ok"]


async def test_rating_error_is_returned(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.queue.add({"video_id": "a"})
    commands.backend.queue.jump_to(0)
    commands.music.rate_song.return_value = "auth_expired"
    assert await commands.handle("like", {}) == {"ok": False, "error": "auth_expired"}


async def test_track_lookup_reports_network_error_without_replacing_queue(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.queue.add({"video_id": "old"})
    commands.music.get_watch_playlist.side_effect = RuntimeError("network unavailable")
    assert await commands.handle("play", {"video_id": "a"}) == {
        "ok": False,
        "error": "network unavailable",
    }
    assert commands.backend.queue.tracks[0]["video_id"] == "old"
    commands.music.get_watch_playlist.assert_awaited_once_with("a", raise_errors=True)


async def test_library_timeout_is_explicit_and_following_requests_work(tmp_path):
    commands = make_commands(tmp_path)
    commands.music._call = AsyncMock(side_effect=TimeoutError())
    assert await commands.handle("library_albums", {}) == {
        "ok": False,
        "error": "request timed out",
    }
    commands.music._call = AsyncMock(return_value=[{"title": "Album"}])
    assert await commands.handle("library_albums", {}) == {
        "ok": True,
        "data": [{"title": "Album"}],
    }


async def test_discovery_returns_bounded_results_without_touching_playback(
    tmp_path, youtube_music_service
):
    commands = make_commands(tmp_path)
    commands.changes = StateChanges(commands.backend.player)
    commands.backend.queue.add({"video_id": "old"})
    queued = commands.backend.queue.entries
    commands.music = youtube_music_service
    contents = [{"playlistId": f"PL{index}"} for index in range(22)]
    youtube_music_service._call = AsyncMock(side_effect=[
        [{"title": "Mixes", "contents": [None, *contents]}, {"title": "Another shelf"}],
        {"tracks": [{"videoId": "seed"}, {"videoId": "seed"}, {"videoId": "next"}]},
    ])

    assert await commands.handle("home", {"limit": 1}) == {
        "ok": True,
        "data": [{"title": "Mixes", "contents": contents[:20]}],
    }
    radio = await commands.handle("radio", {"video_id": "seed", "limit": 2})
    assert radio["ok"]
    assert [track["video_id"] for track in radio["data"]] == ["seed", "next"]
    youtube_music_service._call.assert_awaited_with(
        youtube_music_service.client.get_watch_playlist, videoId="seed", radio=True, limit=2
    )
    assert commands.backend.queue.entries == queued
    assert commands.changes.revision == 0


async def test_discovery_distinguishes_empty_results_and_sanitizes_failures(
    tmp_path, youtube_music_service
):
    commands = make_commands(tmp_path)
    commands.music = youtube_music_service
    youtube_music_service._call = AsyncMock(side_effect=[
        [],
        {"tracks": []},
        RuntimeError("upstream request details"),
        RuntimeError("upstream request details"),
    ])
    assert await commands.handle("home", {}) == {"ok": True, "data": []}
    assert await commands.handle("radio", {"video_id": "seed"}) == {"ok": True, "data": []}

    assert await commands.handle("home", {}) == {
        "ok": False, "error": "Could not load home recommendations"
    }
    assert await commands.handle("radio", {"video_id": "seed"}) == {
        "ok": False, "error": "Could not load track radio"
    }


async def test_discovery_rejects_invalid_limits_and_seed_before_service_calls(tmp_path):
    commands = make_commands(tmp_path)
    commands.music.get_home = AsyncMock()
    commands.music.get_radio = AsyncMock()
    for command, args in [
        ("home", {"limit": 11}),
        ("home", {"limit": True}),
        ("radio", {"video_id": "seed", "limit": 101}),
        ("radio", {"video_id": "seed", "limit": None}),
        ("radio", {"video_id": "invalid seed"}),
        ("radio", {}),
    ]:
        assert not (await commands.handle(command, args))["ok"]
    commands.music.get_home.assert_not_awaited()
    commands.music.get_radio.assert_not_awaited()


async def test_music_service_strict_lookup_propagates_failure(youtube_music_service):
    youtube_music_service._call = AsyncMock(side_effect=RuntimeError("network unavailable"))
    try:
        await youtube_music_service.get_watch_playlist("a", raise_errors=True)
    except RuntimeError as exc:
        assert str(exc) == "network unavailable"
    else:
        raise AssertionError("strict lookup must propagate failures")


async def test_queue_remove_and_move_use_visible_order_with_shuffle(tmp_path):
    commands = make_commands(tmp_path)
    queue = commands.backend.queue
    queue.add_multiple([{"video_id": str(i)} for i in range(3)])
    queue.jump_to(1)
    queue.toggle_shuffle()
    before = list(queue.tracks)
    assert (await commands.handle("queue_move", {"from_index": 0, "to_index": 2}))["ok"]
    assert list(queue.tracks) == before[1:] + before[:1]
    assert (await commands.handle("queue_remove", {"index": 0}))["ok"]
    assert list(queue.tracks) == [before[2], before[0]]
    assert not (await commands.handle("queue_move", {"from_index": True, "to_index": 0}))["ok"]
    assert not (await commands.handle("queue_remove", {"index": 2}))["ok"]


async def test_status_does_not_treat_stopped_queue_as_paused(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.queue.add({"video_id": "a"})
    commands.backend.queue.jump_to(0)
    commands.backend.staged = True
    assert (await commands.handle("status", {}))["data"]["is_paused"] is True
    commands.backend.player.stop = AsyncMock()
    await commands.backend.stop()
    status = (await commands.handle("status", {}))["data"]
    assert status["track"] is None
    assert status["is_paused"] is False
    assert status["queue_length"] == 1


async def test_stop_discards_staged_position_but_retains_queue(tmp_path):
    commands = make_commands(tmp_path)
    backend = commands.backend
    backend.player.stop = AsyncMock()
    backend.queue.add({"video_id": "a"})
    backend.queue.jump_to(0)
    backend.staged = True
    backend.session.resume = {"video_id": "a", "position": 12}
    assert await commands.handle("stop", {}) == {"ok": True}
    status = (await commands.handle("status", {}))["data"]
    assert status["track"] is None
    assert status["queue_length"] == 1
    assert backend.session.resume is None
    backend.player.stop.assert_awaited_once()


async def test_removing_staged_track_clears_resume_and_mpris(tmp_path):
    commands = make_commands(tmp_path)
    commands.mpris = MagicMock(clear_staged_track=AsyncMock())
    commands.backend.queue.add_multiple([{"video_id": "a"}, {"video_id": "b"}])
    commands.backend.queue.jump_to(0)
    commands.backend.staged = True
    commands.backend.session.resume = {"video_id": "a", "position": 12}
    assert (await commands.handle("queue_remove", {"index": 0}))["ok"]
    assert commands.backend.staged is False
    assert commands.backend.session.resume is None
    assert (await commands.handle("status", {}))["data"]["track"] is None
    commands.mpris.clear_staged_track.assert_awaited_once()


async def test_clearing_active_queue_does_not_clear_playing_metadata(tmp_path):
    commands = make_commands(tmp_path)
    commands.mpris = MagicMock(clear_staged_track=AsyncMock())
    commands.backend.player.current_track = {"video_id": "a"}
    commands.backend.queue.add({"video_id": "a"})
    assert (await commands.handle("queue_clear", {}))["ok"]
    commands.mpris.clear_staged_track.assert_not_awaited()


async def test_clearing_staged_queue_discards_resume_position(tmp_path):
    commands = make_commands(tmp_path)
    commands.mpris = MagicMock(clear_staged_track=AsyncMock())
    commands.backend.queue.add({"video_id": "a"})
    commands.backend.queue.jump_to(0)
    commands.backend.staged = True
    commands.backend.session.resume = {"video_id": "a", "position": 12}
    assert (await commands.handle("queue_clear", {}))["ok"]
    assert commands.backend.session.resume is None
    assert commands.backend.staged is False
    commands.mpris.clear_staged_track.assert_awaited_once()


async def test_detached_restored_track_survives_queue_changes(tmp_path):
    commands = make_commands(tmp_path)
    backend = commands.backend
    await backend.restore(80)
    track = {"video_id": "a", "title": "Song", "duration": 60}
    backend.player.current_track = track
    backend.player.position = 12
    backend.session.save(backend.queue, backend.player)
    restored = make_commands(tmp_path)
    await restored.backend.restore(80)
    assert (await restored.handle("queue_extend", {"tracks": [{"video_id": "b"}]}))["ok"]
    assert (await restored.handle("queue_clear", {}))["ok"]
    status = (await restored.handle("status", {}))["data"]
    assert status["track"] == track
    assert status["position"] == 12
    assert status["is_paused"] is True
    assert (await restored.handle("seek", {"offset": "+5"}))["ok"]
    assert (await restored.handle("status", {}))["data"]["position"] == 17


async def test_seek_staged_track_updates_status_and_mpris(tmp_path):
    commands = make_commands(tmp_path)
    commands.mpris = MagicMock()
    commands.backend.queue.add({"video_id": "a", "duration": 60})
    commands.backend.queue.jump_to(0)
    commands.backend.staged = True
    assert (await commands.handle("seek", {"offset": "0:45"}))["ok"]
    status = (await commands.handle("status", {}))["data"]
    assert status["position"] == 45
    assert status["duration"] == 60
    commands.mpris.seeked.assert_called_once_with(45)


async def test_queue_set_stages_collection_and_validates_before_stopping(tmp_path):
    commands = make_commands(tmp_path)
    commands.mpris = MagicMock(staged_track=AsyncMock())
    commands.backend.player.stop = AsyncMock()
    commands.backend.queue.add({"video_id": "old"})
    invalid = await commands.handle("queue_set", {"tracks": [{"title": "Missing ID"}]})
    assert invalid["ok"] is False
    assert commands.backend.queue.tracks[0]["video_id"] == "old"
    commands.backend.player.stop.assert_not_awaited()
    tracks = [
        {"videoId": "a", "title": "A"},
        {"video_id": "b", "title": "B", "thumbnail_url": "art"},
    ]
    assert (await commands.handle("queue_set", {"tracks": tracks, "index": 1}))["ok"]
    assert [track["video_id"] for track in commands.backend.queue.tracks] == ["a", "b"]
    assert commands.backend.queue.current_track["thumbnail_url"] == "art"
    assert (await commands.handle("status", {}))["data"]["is_paused"] is True
    commands.backend.player.stop.assert_awaited_once()
    commands.mpris.staged_track.assert_awaited_once()


async def test_queue_set_keeps_album_cover_for_tracks_without_thumbnails(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.player.stop = AsyncMock()
    cover = [{"url": "http://img/cover"}]

    response = await commands.handle(
        "queue_set",
        {"tracks": [{"videoId": "a", "title": "A", "thumbnails": cover}]},
    )

    assert response["ok"]
    assert commands.backend.queue.current_track["thumbnail_url"] == "http://img/cover"
    status = await commands.handle("status", {})
    assert status["data"]["track"]["thumbnail_url"] == "http://img/cover"
    snapshot = await commands.handle("queue", {})
    assert snapshot["data"]["tracks"][0]["thumbnail_url"] == "http://img/cover"


async def test_queue_set_does_not_replace_a_newer_play_request(tmp_path):
    commands = make_commands(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()

    async def stop():
        entered.set()
        await release.wait()

    commands.backend.player.stop = AsyncMock(side_effect=stop)
    task = asyncio.create_task(commands.handle("queue_set", {"tracks": [{"video_id": "old"}]}))
    await entered.wait()
    newer = asyncio.create_task(commands.backend.play_track({"video_id": "new"}))
    await asyncio.sleep(0)
    release.set()
    response = await task
    await newer
    assert response == {"ok": False, "error": "queue replacement was superseded"}
    assert commands.backend.queue.is_empty


async def test_queue_extend_appends_without_interrupting_and_validates_batch(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.player.stop = AsyncMock()
    commands.backend.queue.add({"video_id": "first"})
    commands.backend.queue.jump_to(0)
    invalid = await commands.handle("queue_extend", {"tracks": [{"video_id": "second"}, {}]})
    assert invalid["ok"] is False
    assert commands.backend.queue.length == 1
    result = await commands.handle(
        "queue_extend",
        {
            "tracks": [{"videoId": "second", "title": "Second"}, {"video_id": "third"}],
        },
    )
    assert result == {"ok": True}
    assert [track["video_id"] for track in commands.backend.queue.tracks] == [
        "first",
        "second",
        "third",
    ]
    assert commands.backend.queue.current_index == 0
    commands.backend.player.stop.assert_not_awaited()


async def test_slow_track_lookup_does_not_override_newer_selection(tmp_path):
    commands = make_commands(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()

    async def lookup(video_id, **_kwargs):
        if video_id == "first":
            entered.set()
            await release.wait()
        return [{"videoId": video_id, "title": video_id}]

    commands.music.get_watch_playlist.side_effect = lookup
    first = asyncio.create_task(commands.handle("play", {"video_id": "first"}))
    await entered.wait()
    assert (await commands.handle("play", {"video_id": "second"}))["ok"]
    release.set()
    assert await first == {"ok": False, "error": "playback request was superseded"}
    assert commands.backend.queue.tracks[0]["video_id"] == "second"


async def test_pause_cancels_track_lookup_before_queue_replacement(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.player.pause = AsyncMock()
    commands.backend.queue.add({"video_id": "current"})
    entered, release = asyncio.Event(), asyncio.Event()

    async def lookup(_video_id, **_kwargs):
        entered.set()
        await release.wait()
        return [{"videoId": "new"}]

    commands.music.get_watch_playlist.side_effect = lookup
    pending = asyncio.create_task(commands.handle("play", {"video_id": "new"}))
    await entered.wait()
    assert (await commands.handle("pause", {}))["ok"]
    release.set()
    assert await pending == {"ok": False, "error": "playback request was superseded"}
    assert commands.backend.queue.tracks[0]["video_id"] == "current"


async def test_removed_queue_entry_is_not_played_after_stream_resolution(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.queue.add({"video_id": "a"})
    entered, release = asyncio.Event(), asyncio.Event()

    async def resolve(_video_id):
        entered.set()
        await release.wait()
        return SimpleNamespace(url="stream")

    commands.backend.resolver.resolve.side_effect = resolve
    pending = asyncio.create_task(commands.handle("play_index", {"index": 0}))
    await entered.wait()
    assert (await commands.handle("queue_remove", {"index": 0}))["ok"]
    release.set()
    assert await pending == {"ok": False, "error": "queue entry no longer exists"}
    commands.backend.player.play.assert_not_awaited()


async def test_removed_entry_during_native_load_is_stopped(tmp_path):
    commands = make_commands(tmp_path)
    commands.backend.queue.add({"video_id": "a"})
    entered, release = asyncio.Event(), asyncio.Event()

    async def load(*_args, **_kwargs):
        entered.set()
        await release.wait()
        return True

    commands.backend.player.play.side_effect = load
    commands.backend.player.stop = AsyncMock()
    pending = asyncio.create_task(commands.handle("play_index", {"index": 0}))
    await entered.wait()
    assert (await commands.handle("queue_remove", {"index": 0}))["ok"]
    release.set()
    assert await pending == {"ok": False, "error": "queue entry no longer exists"}
    commands.backend.player.stop.assert_awaited_once()


async def test_delayed_queue_add_does_not_modify_replaced_queue(tmp_path):
    commands = make_commands(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()

    async def lookup(_video_id, **_kwargs):
        entered.set()
        await release.wait()
        return [{"videoId": "old"}]

    commands.music.get_watch_playlist.side_effect = lookup
    pending = asyncio.create_task(commands.handle("queue_add", {"video_id": "old"}))
    await entered.wait()
    await commands.handle("queue_clear", {})
    release.set()
    assert await pending == {"ok": False, "error": "queue changed while resolving track"}
    assert commands.backend.queue.is_empty


async def test_failed_play_notifies_observers_if_queue_changed(tmp_path):
    commands = make_commands(tmp_path)
    commands.changes = MagicMock()
    commands.backend.resolver.resolve.return_value = None
    response = await commands.handle("play", {"video_id": "a"})
    assert response["ok"] is False
    assert commands.backend.queue.tracks[0]["video_id"] == "a"
    commands.changes.publish.assert_called_once()


async def test_occurrence_id_survives_reordering_and_rejects_stale_instance(tmp_path):
    commands = make_commands(tmp_path)
    commands.changes = StateChanges(commands.backend.player)
    queue = commands.backend.queue
    queue.add_multiple([{"video_id": "same"}, {"video_id": "same"}, {"video_id": "other"}])
    snapshot = (await commands.handle("queue", {}))["data"]
    first_id, second_id, _ = snapshot["entry_ids"]
    assert first_id != second_id
    queue.move(1, 2)
    args = {"entry_id": second_id, "instance": snapshot["instance"]}
    assert (await commands.handle("queue_remove", args))["ok"]
    assert [entry_id for entry_id, _ in queue.entries] == [first_id, snapshot["entry_ids"][2]]
    assert not (await commands.handle("queue_remove", args))["ok"]
    assert not (await commands.handle("play_index", {"entry_id": first_id, "instance": "old"}))[
        "ok"
    ]
    assert (
        await commands.handle(
            "play_index", {"entry_id": first_id, "instance": snapshot["instance"]}
        )
    )["ok"]


async def test_guarded_move_detects_queue_change(tmp_path):
    commands = make_commands(tmp_path)
    commands.changes = StateChanges(commands.backend.player)
    commands.backend.queue.add_multiple([{"video_id": "a"}, {"video_id": "b"}, {"video_id": "c"}])
    snapshot = (await commands.handle("queue", {}))["data"]
    commands.backend.queue.remove(0)
    response = await commands.handle(
        "queue_move",
        {
            "from_index": 0,
            "to_index": 1,
            "from_entry_id": snapshot["entry_ids"][0],
            "to_entry_id": snapshot["entry_ids"][1],
            "instance": snapshot["instance"],
        },
    )
    assert response == {"ok": False, "error": "queue changed; refresh the queue"}
    assert [track["video_id"] for track in commands.backend.queue.tracks] == ["b", "c"]


async def test_lyrics_rejects_stale_playback_and_account(tmp_path):
    commands = make_commands(tmp_path)
    player = commands.backend.player
    player.current_track = {"video_id": "track"}
    player.current_attempt = 1
    commands.changes = StateChanges(player)
    commands.music.session_generation = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def youtube(_):
        started.set()
        await release.wait()
        return {"lyrics": "Plain text"}

    commands.music.get_lyrics = AsyncMock(side_effect=youtube)
    status = await commands.handle("status", {})
    identity = status["data"]["lyrics_playback"]
    request = asyncio.create_task(commands.handle("lyrics", {"playback": identity}))
    await asyncio.wait_for(started.wait(), 1)

    # Other requests stay responsive during the lookup. Replay keeps the video ID.
    player.current_attempt = 2
    replay = await asyncio.wait_for(commands.handle("status", {}), 1)
    assert replay["data"]["lyrics_playback"]["generation"] == 2
    release.set()
    reply = await request
    assert reply["data"] == {"kind": "stale", "playback": replay["data"]["lyrics_playback"]}

    commands.music.session_generation = 1
    reply = await commands.handle("lyrics", {"playback": replay["data"]["lyrics_playback"]})
    assert reply["data"]["kind"] == "stale"
    assert reply["data"]["playback"]["account_generation"] == 1
    successful = await commands.handle("lyrics", {"playback": reply["data"]["playback"]})
    assert successful["data"]["kind"] == "plain"
    assert commands.music.get_lyrics.await_count == 2


async def test_offline_play_uses_local_path_and_preserves_the_queue(tmp_path):
    commands = make_commands(tmp_path)
    player = commands.backend.player
    player.on = MagicMock()
    item = "a" * 32
    track = {"video_id": "local:" + item, "source": "local", "title": "Saved audio"}
    commands.backend.downloads = MagicMock(
        track=MagicMock(return_value=track), path_for=MagicMock(return_value=tmp_path / "audio")
    )
    commands.backend.queue.add({"video_id": "online-track"})
    reply = await commands.handle("download_play", {"id": item})

    assert reply["ok"], reply
    commands.backend.resolver.resolve.assert_not_awaited()
    player.play.assert_awaited_once_with(str(tmp_path / "audio"), track, attempt=1)
    assert [queued["video_id"] for queued in commands.backend.queue.tracks] == [
        "online-track", track["video_id"]
    ]
    player.current_track = track
    reply = await commands.handle("download_remove", {"id": item})
    assert not reply["ok"]
    commands.backend.downloads.remove.assert_not_called()
