"""Record listening time from player events without a UI timer."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from paraelio_backend.services.offline_library import LOCAL_PREFIX
from paraelio_backend.services.player import PlayerEvent

logger = logging.getLogger(__name__)


@dataclass
class _Play:
    track: dict
    attempt: int | None = None
    session_generation: int | None = None
    last_position: float | None = None
    last_time: float = 0.0
    listened: float = 0.0
    row_id: int | None = None
    recording: bool = False
    finished: bool = False


class PlaybackHistory:
    """Count each play once after actual progress crosses the threshold."""

    def __init__(self, player: Any, history: Any, music: Any, threshold: int, sync: bool) -> None:
        self.history = history
        self.player = player
        self.music = music
        self.threshold = max(0, threshold)
        self.sync = sync
        self.current: _Play | None = None
        self.tasks: set[asyncio.Task] = set()
        player.on(PlayerEvent.TRACK_CHANGE, self.track_changed)
        player.on(PlayerEvent.POSITION_CHANGE, self.position_changed)
        player.on(PlayerEvent.SEEK, self.seeked)
        player.on(PlayerEvent.TRACK_END, self.ended)
        player.on(PlayerEvent.STOP, self.ended)
        player.on(PlayerEvent.ERROR, self.ended)

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def track_changed(self, track: dict) -> None:
        self.ended()
        generation = self.music.session_generation if self.sync else None
        self.current = _Play(dict(track), self.player.current_attempt, generation)

    def position_changed(self, position: float) -> None:
        play = self.current
        if play is None:
            return
        now = time.monotonic()
        if play.last_position is not None:
            progress = max(0.0, position - play.last_position)
            play.listened += min(progress, max(0.0, now - play.last_time) + 1)
        play.last_position = position
        play.last_time = now
        if not play.recording and int(play.listened) > self.threshold:
            play.recording = True
            self._spawn(self._record(play))

    def seeked(self, _position: float) -> None:
        if self.current:
            self.current.last_position = None

    def ended(self, _event: Any = None) -> None:
        play = self.current
        if (
            play is not None
            and isinstance(_event, dict)
            and _event.get("attempt") is not None
            and _event["attempt"] != play.attempt
        ):
            return
        self.current = None
        if play is None:
            return
        play.finished = True
        if play.row_id is not None:
            self._spawn(self._update(play))

    async def _record(self, play: _Play) -> None:
        if self.history is not None:
            try:
                play.row_id = await self.history.log_play(
                    play.track, int(play.listened), "backend", min_listen_seconds=self.threshold
                )
                if play.finished and play.row_id is not None:
                    await self._update(play)
            except Exception:
                logger.exception("Could not record local play history")
        if (
            self.sync
            and play.session_generation == self.music.session_generation
            and play.track.get("video_id")
            and not play.track["video_id"].startswith(LOCAL_PREFIX)
        ):
            try:
                await self.music.add_history_item(play.track["video_id"])
            except Exception:
                logger.warning("Could not report play to YouTube Music")

    async def _update(self, play: _Play) -> None:
        try:
            await self.history.update_play_listened_seconds(play.row_id, int(play.listened))
        except Exception:
            logger.exception("Could not update local play history")

    async def close(self) -> None:
        self.ended()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
