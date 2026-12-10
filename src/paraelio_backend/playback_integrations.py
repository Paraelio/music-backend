"""Forward playback events to optional external integrations."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from paraelio_backend.services.player import PlayerEvent

logger = logging.getLogger(__name__)


class PlaybackIntegrations:
    """Serialize external calls while coalescing frequent position updates."""

    def __init__(self, player: Any, history: Any, lastfm: Any, discord: Any) -> None:
        self.player = player
        self.history = history
        self.lastfm = lastfm
        self.discord = discord
        self._queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self._position_queued: Any = None
        self._worker = asyncio.create_task(self._run())
        player.on(PlayerEvent.TRACK_CHANGE, self._track_changed)
        player.on(PlayerEvent.POSITION_CHANGE, self._position_changed)
        player.on(PlayerEvent.PAUSE_CHANGE, self._pause_changed)
        player.on(PlayerEvent.TRACK_END, self._ended)
        player.on(PlayerEvent.STOP, self._ended)
        player.on(PlayerEvent.ERROR, self._ended)

    def _track_changed(self, track: dict) -> None:
        if track.get("source") == "local":
            self._queue.put_nowait(("end", None))
        else:
            self._queue.put_nowait(("track", dict(track)))

    def _position_changed(self, _position: float) -> None:
        if self.history.current is None:
            return
        play = self.history.current
        if self._position_queued is not play:
            self._position_queued = play
            self._queue.put_nowait(("position", play))

    def _pause_changed(self, paused: bool) -> None:
        self._queue.put_nowait(("pause", paused))

    def _ended(self, _event: Any = None) -> None:
        current = self.history.current
        if (
            current is not None
            and isinstance(_event, dict)
            and _event.get("attempt") is not None
            and _event["attempt"] != current.attempt
        ):
            return
        self._queue.put_nowait(("end", None))

    async def _update_discord(self, track: dict) -> None:
        if self.discord:
            await self.discord.update(
                track.get("title") or "",
                track.get("artist") or "",
                track.get("album") or "",
                track.get("duration") or 0,
                self.player.position,
                track.get("thumbnail_url") or "",
            )

    async def _run(self) -> None:
        track: dict | None = None
        while True:
            event, value = await self._queue.get()
            try:
                if event == "close":
                    return
                if event == "track":
                    track = value
                    if self.lastfm:
                        await self.lastfm.now_playing(
                            track.get("title") or "",
                            track.get("artist") or "",
                            track.get("album") or "",
                            track.get("duration") or 0,
                        )
                    await self._update_discord(track)
                elif event == "position":
                    if self._position_queued is value:
                        self._position_queued = None
                    if self.lastfm and track:
                        await self.lastfm.check_scrobble(value.listened)
                elif event == "pause" and self.discord:
                    if value or track is None:
                        await self.discord.clear()
                    else:
                        await self._update_discord(track)
                elif event == "end":
                    track = None
                    if self.discord:
                        await self.discord.clear()
            except Exception:
                logger.exception("Could not update playback integration")
            finally:
                self._queue.task_done()

    async def close(self) -> None:
        self._queue.put_nowait(("close", None))
        try:
            await asyncio.wait_for(self._worker, timeout=5)
        except asyncio.TimeoutError:
            logger.warning("Timed out while closing playback integrations")
        if self.discord:
            await self.discord.disconnect()
