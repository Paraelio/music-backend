"""Read and write the playback session independently of any interface."""

from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
from typing import Any

from ytm_player.config.paths import SECURE_FILE_MODE, SESSION_STATE_FILE, secure_chmod
from ytm_player.services.queue import QueueManager, RepeatMode
from ytm_player.utils.formatting import normalize_tracks

logger = logging.getLogger(__name__)


class Session:
    """Persist the existing session schema and stage playback for resumption."""

    def __init__(self, path: Path = SESSION_STATE_FILE) -> None:
        self.path = path
        self.state: dict[str, Any] = {}
        self.resume: dict[str, Any] | None = None
        self.restored = False

    async def restore(self, queue: QueueManager, player: Any, default_volume: int) -> None:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        except (OSError, ValueError):
            logger.warning("Could not read session state", exc_info=True)
            state = {}
        if not isinstance(state, dict) or state.get("schema_version", 1) != 1:
            logger.warning("Ignoring unsupported session state")
            state = {}
        self.state = state

        volume = state.get("volume", default_volume)
        if (
            isinstance(volume, bool)
            or not isinstance(volume, (int, float))
            or not math.isfinite(volume)
        ):
            volume = default_volume
        await player.set_volume(int(max(0, min(100, volume))))
        try:
            queue.set_repeat(RepeatMode(state.get("repeat", "off")))
        except (ValueError, TypeError):
            queue.set_repeat(RepeatMode.OFF)

        tracks = state.get("queue_tracks", [])
        if isinstance(tracks, list):
            queue.add_multiple(
                normalize_tracks([track for track in tracks if isinstance(track, dict)])
            )
        index = state.get("queue_index")
        if type(index) is int:
            queue.jump_to(index)
        if state.get("shuffle") is True:
            queue.toggle_shuffle()
        context = state.get("queue_context_id")
        if isinstance(context, str) and context:
            queue.set_context(context)

        resume = state.get("resume")
        if isinstance(resume, dict) and isinstance(resume.get("video_id"), str):
            self.resume = dict(resume)
        self.restored = True

    def save(self, queue: QueueManager, player: Any) -> None:
        if not self.restored:
            raise RuntimeError("Cannot save a session before restoration completes")
        resume = self.resume
        if player.current_track and player.current_track.get("video_id"):
            resume = {
                "video_id": player.current_track["video_id"],
                "position": player.position,
                "playlist_id": queue.current_context_id,
            }
        state = {
            **self.state,
            "schema_version": 1,
            "volume": player.volume,
            "repeat": queue.repeat_mode.value,
            "shuffle": queue.shuffle_enabled,
            "queue_tracks": list(queue.tracks),
            "queue_index": queue.current_index,
            "queue_context_id": queue.current_context_id,
            "resume": resume,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            temporary.write_text(json.dumps(state), encoding="utf-8")
            secure_chmod(temporary, SECURE_FILE_MODE)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
