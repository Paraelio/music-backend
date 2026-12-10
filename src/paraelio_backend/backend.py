"""Interface-independent playback coordination."""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Callable

from paraelio_backend.services.offline_library import LOCAL_PREFIX, OfflineLibrary
from paraelio_backend.services.player import PlayerEvent
from paraelio_backend.services.queue import QueueManager, RepeatMode
from paraelio_backend.session import Session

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
        downloads: OfflineLibrary | None = None,
    ) -> None:
        self.player = player
        self.resolver = resolver
        self.session = session
        self.cache = cache
        self.music = music
        self.autoplay = autoplay
        self.downloads = downloads
        self.queue = QueueManager()
        self._generation = 0
        self._active_attempt: int | None = None
        self._pending = False
        self._loading = False
        self._play_lock = asyncio.Lock()
        self._radio_task: asyncio.Task[Exception | None] | None = None
        # A cancelled lookup can still be winding down after a replacement starts.
        self._radio_tasks: set[asyncio.Task[Exception | None]] = set()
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
        self._cancel_radio()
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

    async def account_session_changed(self) -> None:
        """Discard account-specific work while keeping the local queue."""
        self._cancel_radio()
        self.cancel_pending()
        self.resolver.clear_cache()
        if self._loading:
            await self.player.stop()

    def _notify_change(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def _cancel_radio(self) -> None:
        task, self._radio_task = self._radio_task, None
        if task is not None and not task.done():
            task.cancel()

    def _start_radio(
        self, track: dict[str, Any] | None, *, at_end: bool = False
    ) -> asyncio.Task[Exception | None] | None:
        video_id = track.get("video_id") if isinstance(track, dict) else None
        repeat = self.queue.repeat_mode
        if (
            self._closed
            or not self.autoplay
            or not self.music
            or not isinstance(video_id, str)
            or not video_id
            or video_id.startswith(LOCAL_PREFIX)
            or (repeat != RepeatMode.OFF and not at_end)
            or self.queue.peek_next() is not None
        ):
            return None
        if self._radio_task is None:
            task = asyncio.create_task(self._fetch_radio(video_id, self.queue.generation, repeat))
            self._radio_task = task
            self._radio_tasks.add(task)
            task.add_done_callback(self._radio_tasks.discard)
        return self._radio_task

    async def _fetch_radio(
        self, video_id: str, queue_generation: int, repeat: RepeatMode
    ) -> Exception | None:
        try:
            recommendations = await self.music.get_radio(video_id)
            if (
                asyncio.current_task() is self._radio_task
                and queue_generation == self.queue.generation
                and self.queue.repeat_mode == repeat
                and self.queue.peek_next() is None
                and self.queue.set_radio_tracks(recommendations)
            ):
                self._notify_change()
        except Exception as exc:
            return exc
        return None

    def _resume_position(self, video_id: str) -> float:
        resume = self.session.resume
        if not resume or resume.get("video_id") != video_id:
            return 0
        try:
            position = float(resume.get("position", 0))
        except (TypeError, ValueError):
            return 0
        return position if math.isfinite(position) and position > 0 else 0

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
        local = video_id.startswith(LOCAL_PREFIX)
        account_generation = getattr(self.music, "session_generation", None) if not local else None
        try:
            if local:
                if self.downloads is None:
                    raise RuntimeError("Offline library is unavailable")
                url = str(self.downloads.path_for(video_id))
            elif self.cache and (cached := await self.cache.get(video_id)):
                url = str(cached)
            else:
                stream = await self.resolver.resolve(video_id)
                if stream is None:
                    raise RuntimeError(f"could not resolve stream for {video_id}")
                url = stream.url
            async with self._play_lock:
                if generation != self._generation or self._closed:
                    raise RuntimeError("playback request was superseded")
                if not local and account_generation != getattr(self.music, "session_generation", None):
                    raise RuntimeError("YouTube Music session changed")
                if entry_id is not None and not any(
                    key == entry_id for key, _ in self.queue.entries
                ):
                    raise RuntimeError("queue entry no longer exists")
                position = self._resume_position(video_id) if resume else 0
                self._loading = True
                try:
                    if local and position:
                        accepted = await self.player.play(url, track, attempt=generation, start=position)
                    else:
                        accepted = await self.player.play(url, track, attempt=generation)
                    if (
                        not local
                        and generation == self._generation
                        and account_generation != getattr(self.music, "session_generation", None)
                    ):
                        await self.player.stop()
                        raise RuntimeError("YouTube Music session changed")
                finally:
                    self._loading = False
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
                if position and not local:
                    await self.player.seek_absolute(position)
                self.session.resume = None
                if generation == self._generation == self._active_attempt:
                    self._start_radio(track)
        except Exception as exc:
            if (
                generation == self._generation
                and not self._closed
                and (local or account_generation == getattr(self.music, "session_generation", None))
            ):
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
        current = self.player.current_track
        if current:
            self.cancel_pending()
            generation = self._generation
            async with self._play_lock:
                if generation != self._generation or self._closed:
                    return
                await self.player.resume()
                if generation == self._generation and current is self.player.current_track:
                    self._start_radio(current)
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
        self._cancel_radio()
        self.cancel_pending()
        generation = self._generation
        async with self._play_lock:
            if generation != self._generation or self._closed:
                return
            self._cancel_radio()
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

    def clear_queue(self) -> None:
        self._cancel_radio()
        self.cancel_pending()
        self.queue.clear()

    async def stop(self) -> None:
        self._cancel_radio()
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
            if track is None:
                seed = event.get("track") if isinstance(event, dict) else None
                task = self._radio_task
                if task is None or task.done():
                    # With no successor, a completed prefetch yielded no usable tracks.
                    self._cancel_radio()
                    task = self._start_radio(seed, at_end=True)
                if task is not None:
                    queue_generation = self.queue.generation
                    self.last_error = None
                    # Wait for the lookup without propagating cancellation either way.
                    await asyncio.wait((task,))
                    if task is not self._radio_task or queue_generation != self.queue.generation:
                        return
                    track = self.queue.next_track()
                    self._notify_change()
                    if track is None and (error := task.result()) is not None:
                        self.last_error = {
                            "video_id": seed.get("video_id") if isinstance(seed, dict) else None,
                            "reason": "radio",
                            "message": str(error),
                        }
                        self._notify_change()
                        raise error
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
            self._cancel_radio()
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
        self._cancel_radio()
        await asyncio.gather(*self._radio_tasks, return_exceptions=True)
        async with self._play_lock:
            try:
                self.session.save(self.queue, self.player)
            finally:
                self.player.clear_callbacks()
                self.player.shutdown()
