"""Interface-independent playback coordination."""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Callable

from muse_backend.services.player import PlayerEvent
from muse_backend.services.queue import QueueManager
from muse_backend.session import Session

logger = logging.getLogger(__name__)


class Backend:
    """Coordinate queue navigation, stream resolution and player events."""

    def __init__(
        self,
        player: Any,
        resolver: Any,
        session: Session,
        cache: Any = None,
        music: Any = None,
        autoplay: bool = False,
    ) -> None:
        self.player = player
        self.resolver = resolver
        self.session = session
        self.cache = cache
        self.music = music
        self.autoplay = autoplay
        self.queue = QueueManager()
        self._generation = 0
        self._active_attempt: int | None = None
        self._pending = False
        self._play_lock = asyncio.Lock()
        self._closed = False
        self.staged = False
        self.detached_track: dict[str, Any] | None = None
        self.last_error: dict[str, Any] | None = None
        self.on_change: Callable[[], None] | None = None
        self.player.on(PlayerEvent.TRACK_END, self._on_track_end)
        self.player.on(PlayerEvent.ERROR, self._on_player_error)

    async def restore(self, default_volume: int) -> None:
        await self.session.restore(self.queue, self.player, default_volume)
        resume = self.session.resume or {}
        if self.queue.current_track is None and isinstance(resume.get("track"), dict):
            self.detached_track = resume["track"]
        self.staged = self.detached_track is not None or self.queue.current_track is not None

    def begin_play_request(self) -> int:
        self._generation += 1
        self._pending = True
        self.last_error = None
        return self._generation

    def cancel_play_request(self, generation: int) -> None:
        if generation == self._generation:
            self._pending = False

    def cancel_pending(self) -> None:
        if self._pending:
            self._generation += 1
            self._pending = False

    def _notify_change(self) -> None:
        if self.on_change is not None:
            self.on_change()

    async def play_track(
        self,
        track: dict[str, Any],
        *,
        resume: bool = False,
        generation: int | None = None,
        entry_id: int | None = None,
    ) -> None:
        video_id = track.get("video_id")
        if not isinstance(video_id, str) or not video_id:
            raise ValueError("track has no video ID")
        if generation is None:
            generation = self.begin_play_request()
        elif generation != self._generation:
            raise RuntimeError("playback request was superseded")
        try:
            cached = await self.cache.get(video_id) if self.cache else None
            if cached:
                url = str(cached)
            else:
                stream = await self.resolver.resolve(video_id)
                if stream is None:
                    raise RuntimeError(f"could not resolve stream for {video_id}")
                url = stream.url
            async with self._play_lock:
                if generation != self._generation or self._closed:
                    raise RuntimeError("playback request was superseded")
                if entry_id is not None and not any(
                    key == entry_id for key, _ in self.queue.entries
                ):
                    raise RuntimeError("queue entry no longer exists")
                accepted = await self.player.play(url, track, attempt=generation)
                if generation != self._generation or self._closed:
                    raise RuntimeError("playback request was superseded")
                if accepted is False:
                    self._active_attempt = None
                    raise RuntimeError(f"player could not load {video_id}")
                if entry_id is not None and not any(
                    key == entry_id for key, _ in self.queue.entries
                ):
                    self._active_attempt = None
                    await self.player.stop()
                    raise RuntimeError("queue entry no longer exists")
                self._active_attempt = generation
                self.staged = False
                self.detached_track = None
                if (
                    resume
                    and self.session.resume
                    and self.session.resume.get("video_id") == video_id
                ):
                    try:
                        position = float(self.session.resume.get("position", 0))
                    except (TypeError, ValueError):
                        position = 0
                    if position > 0:
                        await self.player.seek_absolute(position)
                self.session.resume = None
        except Exception as exc:
            if generation == self._generation and not self._closed:
                self.last_error = {
                    "video_id": video_id,
                    "reason": "load",
                    "message": str(exc),
                }
                self._notify_change()
            raise
        finally:
            self.cancel_play_request(generation)

    async def play(self) -> None:
        if self.player.current_track:
            self.cancel_pending()
            await self.player.resume()
            return
        track = self.detached_track or self.queue.current_track
        if track is None:
            track = self.queue.next_track()
            if track is not None:
                self._notify_change()
        if track is None:
            raise RuntimeError("queue is empty")
        await self.play_track(track, resume=True)

    async def pause(self) -> None:
        self.cancel_pending()
        generation = self._generation
        async with self._play_lock:
            if generation != self._generation or self._closed:
                return
            await self.player.pause()
            track = self.player.current_track
            attempt = self.player.current_attempt
            if track and type(attempt) is int:
                self._active_attempt = attempt
                if self.staged and self.session.resume:
                    resume = self.session.resume
                    if resume.get("video_id") == track.get("video_id"):
                        position = resume.get("position", 0)
                        if isinstance(position, (int, float)) and position > 0:
                            await self.player.seek_absolute(position)
                self.staged = False
                self.detached_track = None
                self.session.resume = None

    async def seek(self, seconds: float, *, relative: bool = False) -> float | None:
        """Seek loaded audio or update a restored track before it is loaded."""
        if not math.isfinite(seconds):
            raise ValueError("invalid seek position")
        track = (
            (self.detached_track or self.queue.current_track)
            if self.staged and not self.player.current_track
            else None
        )
        if track is None:
            if relative:
                await self.player.seek(seconds)
            else:
                await self.player.seek_absolute(seconds)
            return None
        resume = self.session.resume or {}
        position = (
            resume.get("position", 0) if resume.get("video_id") == track.get("video_id") else 0
        )
        target = max(0.0, position + seconds if relative else seconds)
        duration = track.get("duration")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration > 0:
            target = min(target, float(duration))
        self.session.resume = {
            **(self.session.resume or {}),
            "video_id": track["video_id"],
            "position": target,
            "playlist_id": self.queue.current_context_id,
        }
        return target

    async def next(self) -> None:
        track = self.queue.next_track()
        self._notify_change()
        if track is None:
            await self.stop()
        else:
            await self.play_track(track)

    async def previous(self) -> None:
        track = self.queue.previous_track()
        if track is not None:
            self._notify_change()
            await self.play_track(track)

    async def stop(self) -> None:
        self._generation += 1
        self._pending = False
        self._active_attempt = None
        self.staged = False
        self.detached_track = None
        self.session.resume = None
        async with self._play_lock:
            await self.player.stop()

    async def _on_track_end(self, event: Any = None) -> None:
        if self._closed:
            return
        attempt = event.get("attempt") if isinstance(event, dict) else None
        if attempt is not None and attempt != self._active_attempt:
            return
        self._active_attempt = None
        if self._pending:
            return
        try:
            track = self.queue.next_track()
            self._notify_change()
            seed = event.get("track") if isinstance(event, dict) else None
            if track is None and self.autoplay and self.music and isinstance(seed, dict):
                video_id = seed.get("video_id")
                if isinstance(video_id, str) and video_id:
                    generation = self.begin_play_request()
                    queue_generation = self.queue.generation
                    try:
                        recommendations = await self.music.get_radio(video_id)
                        if (
                            self._closed
                            or generation != self._generation
                            or queue_generation != self.queue.generation
                        ):
                            return
                        if self.queue.peek_next() is None:
                            self.queue.set_radio_tracks(recommendations)
                        track = self.queue.next_track()
                        self._notify_change()
                        if track is None:
                            await self.stop()
                        else:
                            await self.play_track(track, generation=generation)
                    except Exception as exc:
                        if (
                            generation == self._generation
                            and not self._closed
                            and not self.last_error
                        ):
                            self.last_error = {
                                "video_id": video_id,
                                "reason": "radio",
                                "message": str(exc),
                            }
                            self._notify_change()
                        raise
                    finally:
                        self.cancel_play_request(generation)
                    return
            if track is None:
                await self.stop()
            else:
                await self.play_track(track)
        except Exception:
            logger.exception("Failed to advance queue")

    def _on_player_error(self, event: Any = None) -> None:
        if not isinstance(event, dict):
            return
        attempt = event.get("attempt")
        if attempt != self._generation and (self._pending or attempt != self._active_attempt):
            return
        if attempt == self._active_attempt:
            self._active_attempt = None
        self.staged = False
        track = event.get("track")
        self.last_error = {
            "video_id": track.get("video_id") if isinstance(track, dict) else None,
            "reason": str(event.get("reason") or "playback"),
            "message": str(event.get("error") or "Playback failed"),
        }

    async def close(self) -> None:
        self._closed = True
        self._generation += 1
        async with self._play_lock:
            try:
                self.session.save(self.queue, self.player)
            finally:
                self.player.clear_callbacks()
                self.player.shutdown()
