"""MPRIS forwards controls and receives player state."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from paraelio_backend.backend_mpris import BackendMPRIS
from paraelio_backend.services import mpris as mpris_module
from paraelio_backend.services.player import PlayerEvent


async def test_mpris_start_is_noop_outside_linux(monkeypatch):
    """Windows installs must not require or construct a D-Bus session."""
    monkeypatch.setattr(mpris_module.sys, "platform", "win32")
    service = mpris_module.MPRISService()
    await service.start({})
    assert service._running is False
    assert service._bus is None


async def test_mpris_forwards_controls_and_player_events():
    player = MagicMock(volume=30, current_track=None, current_attempt=None, is_playing=False)
    player.pause = AsyncMock()
    player.seek = AsyncMock()
    player.seek_absolute = AsyncMock()
    player.set_volume = AsyncMock()
    track = {"video_id": "a", "title": "Song", "artist": "Artist", "duration": 100}
    backend = SimpleNamespace(
        player=player,
        queue=SimpleNamespace(current_track=track),
        detached_track=None,
        session=SimpleNamespace(resume={"position": 12}),
        _generation=0,
        play=AsyncMock(),
        pause=AsyncMock(),
        seek=AsyncMock(return_value=None),
        next=AsyncMock(),
        previous=AsyncMock(),
        stop=AsyncMock(),
    )
    service = MagicMock(
        start=AsyncMock(), update_metadata=AsyncMock(), update_playback_status=AsyncMock()
    )
    stop = asyncio.Event()
    bridge = BackendMPRIS(backend, service, stop)
    await bridge.start()
    callbacks = service.start.await_args.args[0]
    args = service.update_metadata.await_args.args
    assert args[:5] == ("Song", "Artist", "", "", 100_000_000)
    assert args[5].startswith("/org/mpris/MediaPlayer2/TrackList/t0_")
    service.update_position.assert_called_once_with(12_000_000)
    service.update_playback_status.assert_awaited_once_with("Paused")
    await callbacks["seek"](2_000_000)
    backend.seek.assert_awaited_once_with(2, relative=True)
    await callbacks["set_volume"](0.5)
    player.set_volume.assert_awaited_once_with(50)
    await callbacks["quit"]()
    assert stop.is_set()
    assert PlayerEvent.TRACK_CHANGE in [call.args[0] for call in player.on.call_args_list]


async def test_mpris_staged_seek_notifies_clients():
    backend = SimpleNamespace(seek=AsyncMock(return_value=42.0))
    service = MagicMock()
    changes = MagicMock()
    bridge = BackendMPRIS(backend, service, asyncio.Event(), changes)
    await bridge.set_position(42_000_000)
    backend.seek.assert_awaited_once_with(42.0)
    service.emit_seeked.assert_called_once_with(42_000_000)
    changes.publish.assert_called_once()


async def test_mpris_track_ids_change_on_new_attempt_and_server_instance():
    player = MagicMock(current_attempt=1)
    backend = SimpleNamespace(player=player, _generation=1)
    first_service = MagicMock(update_metadata=AsyncMock())
    bridge = BackendMPRIS(backend, first_service, asyncio.Event())
    track = {"video_id": "same"}
    await bridge._metadata(track)
    first_id = first_service.update_metadata.await_args.args[5]
    player.current_attempt = 2
    await bridge._metadata(track)
    assert first_service.update_metadata.await_args.args[5] != first_id
    player.current_attempt = 1
    second_service = MagicMock(update_metadata=AsyncMock())
    await BackendMPRIS(backend, second_service, asyncio.Event())._metadata(track)
    assert second_service.update_metadata.await_args.args[5] != first_id
