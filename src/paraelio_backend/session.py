"""Read and write the playback session independently of any interface."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from paraelio_backend.config.paths import SECURE_FILE_MODE, SESSION_STATE_FILE, secure_chmod
from paraelio_backend.file_security import replace_file, unlink_file
from paraelio_backend.services.queue import QueueManager, RepeatMode
from paraelio_backend.utils.formatting import normalize_tracks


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
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Could not read session state: {exc}") from exc
        if not isinstance(state, dict) or state.get("schema_version", 1) != 1:
            raise RuntimeError("Unsupported session state")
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
            restored_tracks = []
            for track in tracks:
                if not isinstance(track, dict):
                    continue
                if isinstance(track.get("video_id"), str) and track["video_id"]:
                    restored_tracks.append(dict(track))
                else:
                    restored_tracks.extend(normalize_tracks([track]))
            queue.add_multiple(restored_tracks)
        index = state.get("queue_index")
        if type(index) is int:
            queue.jump_to(index)
        if state.get("shuffle") is True:
            queue.restore_shuffle_order()
        context = state.get("queue_context_id")
        if isinstance(context, str) and context:
            queue.set_context(context)

        resume = state.get("resume")
        if isinstance(resume, dict) and isinstance(resume.get("video_id"), str):
            position = resume.get("position", 0)
            if isinstance(position, (int, float)) and math.isfinite(position) and position >= 0:
                self.resume = dict(resume)
                track = resume.get("track")
                next_index = resume.get("next_index")
                if (
                    isinstance(track, dict)
                    and track.get("video_id") == resume["video_id"]
                    and type(next_index) is int
                    and 0 <= next_index <= queue.length
                ):
                    queue.restore_detached(next_index)
                else:
                    self.resume.pop("track", None)
                    self.resume.pop("next_index", None)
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
            if queue.current_track is not player.current_track:
                resume["track"] = dict(player.current_track)
                resume["next_index"] = queue.detached_next_index
        elif resume and isinstance(resume.get("track"), dict):
            resume = {**resume, "next_index": queue.detached_next_index}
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
        temporary = self.path.with_name(
            f".{self.path.name}.tmp-{os.getpid()}-{os.urandom(4).hex()}"
        )
        try:
            temporary.write_text(json.dumps(state), encoding="utf-8")
            secure_chmod(temporary, SECURE_FILE_MODE)
            replace_file(temporary, self.path)
        finally:
            unlink_file(temporary, missing_ok=True)
