"""Exercise a real libmpv instance without an audio device or network."""

from __future__ import annotations

import asyncio
import ctypes.util
import sys
import wave

import pytest

from paraelio_backend.services import player as player_module
from paraelio_backend.services.player import Player, PlayerEvent


@pytest.mark.skipif(
    sys.platform != "linux" or not ctypes.util.find_library("mpv"),
    reason="requires Linux and libmpv",
)
async def test_local_audio_with_real_mpv(tmp_path, monkeypatch):
    source = tmp_path / "silence.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 8000 * 3)

    original_mpv = player_module.mpv.MPV

    def null_audio_mpv(*args, **kwargs):
        return original_mpv(*args, ao="null", **kwargs)

    monkeypatch.setattr(player_module.mpv, "MPV", null_audio_mpv)
    player = Player()
    player.set_event_loop(asyncio.get_running_loop())
    ended = asyncio.Event()
    player.on(PlayerEvent.TRACK_END, lambda _event: ended.set())
    try:
        assert await player.play(str(source), {"video_id": "local-test"}, attempt=1)
        assert player.current_track["video_id"] == "local-test"
        await asyncio.wait_for(ended.wait(), timeout=8)
        assert player.current_track is None
    finally:
        player.clear_callbacks()
        player.shutdown()
