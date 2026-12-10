"""Optional integrations receive ordered playback updates."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from paraelio_backend.playback_integrations import PlaybackIntegrations


async def test_forwarding_and_shutdown():
    player = MagicMock(position=12)
    history = SimpleNamespace(current=SimpleNamespace(listened=20))
    lastfm = MagicMock(now_playing=AsyncMock(), check_scrobble=AsyncMock())
    discord = MagicMock(update=AsyncMock(), clear=AsyncMock(), disconnect=AsyncMock())
    bridge = PlaybackIntegrations(player, history, lastfm, discord)
    bridge._track_changed({"title": "Song", "artist": "Artist", "duration": 100})
    bridge._position_changed(12)
    bridge._pause_changed(True)
    await bridge.close()
    lastfm.now_playing.assert_awaited_once_with("Song", "Artist", "", 100)
    lastfm.check_scrobble.assert_awaited_once_with(20)
    discord.update.assert_awaited_once_with("Song", "Artist", "", 100, 12, "")
    discord.clear.assert_awaited_once()
    discord.disconnect.assert_awaited_once()


async def test_old_end_does_not_clear_new_track():
    player = MagicMock()
    history = SimpleNamespace(current=SimpleNamespace(attempt=2))
    discord = MagicMock(update=AsyncMock(), clear=AsyncMock(), disconnect=AsyncMock())
    bridge = PlaybackIntegrations(player, history, None, discord)
    bridge._ended({"attempt": 1})
    await bridge.close()
    discord.clear.assert_not_awaited()
