"""Connect player events and backend controls to MPRIS."""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from paraelio_backend.services.player import PlayerEvent


class BackendMPRIS:
    def __init__(self, backend: Any, service: Any, stop: Any, changes: Any = None) -> None:
        self.backend = backend
        self.service = service
        self.stop = stop
        self.changes = changes
        self._instance_token = secrets.token_hex(8)

    async def start(self) -> None:
        player = self.backend.player
        callbacks = {
            "play": self.backend.play,
            "pause": self.backend.pause,
            "play_pause": self.play_pause,
            "stop": self.stop_playback,
            "next": self.backend.next,
            "previous": self.backend.previous,
            "seek": self.seek,
            "set_position": self.set_position,
            "set_volume": self.set_volume,
            "quit": self.quit,
        }
        await self.service.start(callbacks)
        player.on(PlayerEvent.TRACK_CHANGE, self.track_changed)
        player.on(PlayerEvent.PAUSE_CHANGE, self.pause_changed)
        player.on(PlayerEvent.POSITION_CHANGE, self.position_changed)
        player.on(PlayerEvent.VOLUME_CHANGE, self.volume_changed)
        player.on(PlayerEvent.SEEK, self.seeked)
        player.on(PlayerEvent.STOP, self.stopped)
        self.service.update_volume(player.volume / 100)
        track = (
            player.current_track or self.backend.detached_track or self.backend.queue.current_track
        )
        if track:
            await self._metadata(track)
            await self.service.update_playback_status("Playing" if player.is_playing else "Paused")
            resume = self.backend.session.resume or {}
            self.service.update_position(int(float(resume.get("position", 0)) * 1_000_000))

    async def _metadata(self, track: dict) -> None:
        video_id = str(track.get("video_id") or "")
        digest = hashlib.sha256(video_id.encode("utf-8")).hexdigest()[:16]
        attempt = self.backend.player.current_attempt
        if type(attempt) is not int:
            attempt = self.backend._generation
        track_id = f"/org/mpris/MediaPlayer2/TrackList/t{attempt}_{self._instance_token}_{digest}"
        await self.service.update_metadata(
            track.get("title") or "",
            track.get("artist") or "",
            track.get("album") or "",
            track.get("thumbnail_url") or "",
            int((track.get("duration") or 0) * 1_000_000),
            track_id,
        )

    async def track_changed(self, track: dict) -> None:
        await self._metadata(track)
        await self.service.update_playback_status("Playing")

    async def pause_changed(self, paused: bool) -> None:
        await self.service.update_playback_status("Paused" if paused else "Playing")

    async def stopped(self, event: Any = None) -> None:
        if self.backend.player.current_track is not None:
            return
        if self.backend._active_attempt is not None:
            return
        if self.backend.staged and (
            self.backend.detached_track or self.backend.queue.current_track
        ):
            await self.staged_track()
            return
        await self.service.update_playback_status("Stopped")

    async def staged_track(self) -> None:
        track = self.backend.detached_track or self.backend.queue.current_track
        if track is not None:
            await self._metadata(track)
            self.service.update_position(0)
            await self.service.update_playback_status("Paused")

    async def clear_staged_track(self) -> None:
        await self.service.update_metadata(
            "", "", "", "", 0, "/org/mpris/MediaPlayer2/TrackList/NoTrack"
        )
        self.service.update_position(0)
        await self.service.update_playback_status("Stopped")

    def position_changed(self, position: float) -> None:
        self.service.update_position(int(position * 1_000_000))

    def volume_changed(self, volume: int) -> None:
        self.service.update_volume(volume / 100)

    def seeked(self, position: float) -> None:
        self.service.emit_seeked(int(position * 1_000_000))

    async def play_pause(self) -> None:
        if self.backend.player.is_playing:
            await self.backend.pause()
        else:
            await self.backend.play()

    async def stop_playback(self) -> None:
        await self.backend.stop()
        await self.service.update_playback_status("Stopped")

    async def seek(self, offset: int) -> None:
        position = await self.backend.seek(offset / 1_000_000, relative=True)
        self._staged_seek(position)

    async def set_position(self, position: int) -> None:
        target = await self.backend.seek(position / 1_000_000)
        self._staged_seek(target)

    def _staged_seek(self, position: float | None) -> None:
        if position is not None:
            self.seeked(position)
            if self.changes:
                self.changes.publish()

    async def set_volume(self, volume: float) -> None:
        await self.backend.player.set_volume(round(volume * 100))

    async def quit(self) -> None:
        self.stop.set()
