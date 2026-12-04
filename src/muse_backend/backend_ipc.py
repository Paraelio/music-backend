"""Language-neutral JSON command dispatch for the backend."""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

from muse_backend.admin_ipc import AdminCommands, AuthError
from muse_backend.ipc import ADMIN_COMMANDS, DISCOVERY_COMMANDS, DOWNLOAD_COMMANDS, GOOGLE_COMMANDS
from muse_backend.library_ipc import dispatch_library
from muse_backend.services.google_oauth import GoogleConnection
from muse_backend.services.lyrics import LyricsLookup
from muse_backend.services.offline_library import LOCAL_PREFIX
from muse_backend.services.queue import RepeatMode
from muse_backend.utils.formatting import normalize_tracks

logger = logging.getLogger(__name__)


class BackendCommands:
    def __init__(
        self,
        backend: Any,
        music: Any,
        changes: Any = None,
        mpris: Any = None,
        *,
        admin: AdminCommands | None = None,
        history: Any = None,
        google: GoogleConnection | None = None,
    ) -> None:
        self.backend = backend
        self.music = music
        self.changes = changes
        self.mpris = mpris
        self.admin = admin
        self.history = history
        self.google = google
        self.lyrics = LyricsLookup(music)

    def _playback_track(self) -> dict | None:
        if self.backend.player.current_track is not None:
            return self.backend.player.current_track
        if self.backend.staged:
            return self.backend.detached_track or self.backend.queue.current_track
        return None

    def _lyrics_identity(self, track: dict | None) -> dict | None:
        video_id = track.get("video_id") if track else None
        if (self.changes is None or not isinstance(video_id, str) or not video_id
            or video_id.startswith(LOCAL_PREFIX)):
            return None
        attempt = self.backend.player.current_attempt
        return {
            "instance": self.changes.instance,
            "video_id": video_id,
            "generation": attempt if type(attempt) is int else 0,
            "account_generation": self.music.session_generation,
        }

    async def _current_lyrics(self, args: dict) -> dict:
        track = self._playback_track()
        identity = self._lyrics_identity(track)
        expected = args.get("playback")
        if (
            not isinstance(expected, dict)
            or type(expected.get("generation")) is not int
            or type(expected.get("account_generation")) is not int
        ):
            raise ValueError("lyrics requires a playback identity from status")
        if identity is None or track is None or expected != identity:
            return {"kind": "stale", "playback": identity}
        duration = self.backend.player.duration
        if track.get("duration") in (None, 0) and type(duration) in (int, float) and duration > 0:
            track = {**track, "duration": duration}
        result = await self.lyrics.get(identity["video_id"], identity["account_generation"], track)
        current = self._lyrics_identity(self._playback_track())
        if current != identity:
            return {"kind": "stale", "playback": current}
        return {**result, "playback": identity}

    def _require_instance(self, args: dict[str, Any]) -> None:
        if self.changes is None or args.get("instance") != self.changes.instance:
            raise ValueError("backend instance changed; refresh the queue")

    async def _clear_unselected_stage(self) -> None:
        if (
            self.backend.staged
            and self.backend.detached_track is None
            and self.backend.queue.current_track is None
        ):
            self.backend.staged = False
            self.backend.session.resume = None
            if self.mpris:
                await self.mpris.clear_staged_track()

    async def handle(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        read_only = {
            "events",
            "now",
            "status",
            "lyrics",
            "download_list",
            "download_preview",
            "google_status",
            "google_playlists",
            "google_playlist_items",
            "queue",
            "search",
            "library_playlists",
            "library_albums",
            "library_artists",
            "library_songs",
            "album",
            "artist",
            "playlist",
        } | DISCOVERY_COMMANDS | (
            ADMIN_COMMANDS - {"auth_setup", "auth_logout", "config_update", "cache_clear", "spotify_import"}
        )
        try:
            if command in ADMIN_COMMANDS:
                if self.admin is None:
                    raise RuntimeError("administrative commands unavailable")
                return {"ok": True, "data": await self.admin.handle(command, args)}
            response = await self._dispatch(command, args)
            return {"ok": True, **response}
        except (TimeoutError, asyncio.TimeoutError):
            return {"ok": False, "error": "request timed out"}
        except AuthError as exc:
            return {"ok": False, "error": str(exc) or "authentication failed", "code": exc.code}
        except Exception as exc:
            return {"ok": False, "error": str(exc) or type(exc).__name__}
        finally:
            # A command may fail after changing the queue or player. Wake
            # observers so they do not keep an obsolete state snapshot.
            if self.changes and command not in read_only:
                self.changes.publish()

    async def _resolve_track(self, video_id: Any) -> dict[str, Any]:
        if not isinstance(video_id, str) or not video_id.strip():
            raise ValueError("video_id must be a non-empty string")
        tracks = normalize_tracks(await self.music.get_watch_playlist(video_id, raise_errors=True))
        track = next((track for track in tracks if track["video_id"] == video_id), None)
        if track is None:
            raise ValueError(f"track not found: {video_id}")
        return track

    async def _offline(self, command: str, args: dict) -> dict:
        backend = self.backend
        library = backend.downloads
        if library is None:
            raise RuntimeError("Offline library is unavailable")
        item_id = args.get("id")
        if command == "download_list":
            return {"data": library.snapshot()}
        if command == "download_preview":
            return {"data": await library.preview(args.get("url"))}
        if command == "download_start":
            return {"data": library.start(item_id)}
        if command == "download_cancel":
            return {"data": library.cancel(item_id)}
        if command == "download_retry":
            return {"data": library.retry(item_id)}
        if command == "download_remove":
            video_id = f"{LOCAL_PREFIX}{item_id}"
            track = self._playback_track() or {}
            pending = backend.queue.current_track or {}
            if track.get("video_id") == video_id or (
                backend._pending and pending.get("video_id") == video_id
            ):
                raise ValueError("Stop the recording before removing it")
            library.remove(item_id)
            return {}
        track = library.track(item_id)
        video_id = track["video_id"]
        queue = backend.queue
        if not any(item.get("video_id") == video_id for _, item in queue.entries):
            queue.add(track)
        entry_id = next(key for key, item in queue.entries if item.get("video_id") == video_id)
        selected = queue.jump_to_entry(entry_id)
        if selected is None:
            raise ValueError("Offline queue entry changed")
        await backend.play_track(selected, entry_id=entry_id)
        return {}

    async def _google(self, command: str, args: dict) -> dict:
        google = self.google
        if google is None:
            raise RuntimeError("Google connection unavailable")
        if command == "google_status":
            data = google.status()
        elif command == "google_start":
            data = await google.start()
        elif command == "google_cancel":
            attempt_id = args.get("attempt_id")
            if not isinstance(attempt_id, str) or not 1 <= len(attempt_id) <= 128:
                raise ValueError("A Google connection attempt ID is required")
            data = google.cancel(attempt_id)
        elif command == "google_disconnect":
            data = await google.disconnect()
        else:
            data = await google.playlists(args, items=command == "google_playlist_items")
        return {"data": data}

    async def _dispatch(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        backend = self.backend
        player = backend.player
        queue = backend.queue
        if command in GOOGLE_COMMANDS:
            return await self._google(command, args)
        if command in DOWNLOAD_COMMANDS:
            return await self._offline(command, args)
        if command == "events":
            if self.changes is None:
                raise RuntimeError("events unavailable")
            return {
                "data": await self.changes.wait(
                    args.get("after", 0), args.get("instance"), args.get("timeout", 25)
                )
            }
        if command == "play":
            if "video_id" in args:
                generation = backend.begin_play_request()
                try:
                    track = await self._resolve_track(args["video_id"])
                    if generation != backend._generation:
                        raise RuntimeError("playback request was superseded")
                    queue.clear()
                    queue.add(track)
                    queue.jump_to(0)
                    await backend.play_track(
                        track, generation=generation, entry_id=queue.entries[0][0]
                    )
                finally:
                    backend.cancel_play_request(generation)
            else:
                await backend.play()
        elif command == "pause":
            await backend.pause()
        elif command == "stop":
            if self.mpris:
                await self.mpris.stop_playback()
            else:
                await backend.stop()
        elif command == "next":
            await backend.next()
        elif command == "prev":
            await backend.previous()
        elif command == "play_index":
            if "entry_id" in args:
                self._require_instance(args)
                entry_id = args["entry_id"]
                if type(entry_id) is not int or (track := queue.jump_to_entry(entry_id)) is None:
                    raise ValueError("queue entry no longer exists")
            else:
                index = args.get("index")
                entries = queue.entries
                if type(index) is not int or not 0 <= index < len(entries):
                    raise ValueError(f"invalid index: {index}")
                entry_id = entries[index][0]
                track = queue.jump_to_entry(entry_id)
                if track is None:
                    raise ValueError("queue entry no longer exists")
            await backend.play_track(track, entry_id=entry_id)
        elif command == "seek":
            offset = args.get("offset")
            if not isinstance(offset, str) or not offset:
                raise ValueError("missing offset")
            parts = offset.split(":")
            if len(parts) > 3:
                raise ValueError("invalid time format")
            try:
                seconds = sum(float(part) * 60**i for i, part in enumerate(reversed(parts)))
            except ValueError as exc:
                raise ValueError("invalid offset") from exc
            if not math.isfinite(seconds):
                raise ValueError("invalid offset")
            if offset.startswith(("+", "-")) and len(parts) == 1:
                position = await backend.seek(seconds, relative=True)
            else:
                position = await backend.seek(seconds)
            if position is not None and self.mpris:
                self.mpris.seeked(position)
        elif command == "volume":
            volume = args.get("volume")
            if type(volume) is not int or not 0 <= volume <= 100:
                raise ValueError("volume must be an integer from 0 to 100")
            await player.set_volume(volume)
        elif command == "shuffle":
            enabled = args.get("enabled")
            if type(enabled) is not bool:
                raise ValueError("enabled must be a boolean")
            if enabled != queue.shuffle_enabled:
                queue.toggle_shuffle()
        elif command == "repeat":
            queue.set_repeat(RepeatMode(args.get("mode")))
        elif command == "queue_add":
            generation = queue.generation
            track = await self._resolve_track(args.get("video_id"))
            if generation != queue.generation:
                raise RuntimeError("queue changed while resolving track")
            queue.add(track)
        elif command in {"queue_set", "queue_extend"}:
            raw_tracks = args.get("tracks")
            if not isinstance(raw_tracks, list) or not raw_tracks:
                raise ValueError("tracks must be a non-empty array")
            if any(not isinstance(track, dict) for track in raw_tracks):
                raise ValueError("each track must be an object")
            tracks = []
            for raw in raw_tracks:
                video_id = raw.get("videoId") or raw.get("video_id")
                if not isinstance(video_id, str) or not video_id.strip():
                    raise ValueError("each track must have a video ID")
                if "video_id" in raw and "videoId" not in raw:
                    track = dict(raw)
                else:
                    track = normalize_tracks([raw])[0]
                for field in ("title", "artist", "album", "thumbnail_url"):
                    if (
                        field in track
                        and track[field] is not None
                        and not isinstance(track[field], str)
                    ):
                        raise ValueError(f"track {field} must be a string or null")
                duration = track.get("duration")
                if duration is not None and (
                    type(duration) not in (int, float)
                    or not math.isfinite(duration)
                    or duration < 0
                ):
                    raise ValueError("track duration must be a non-negative number or null")
                tracks.append(track)
            if command == "queue_extend":
                queue.add_multiple(tracks)
                return {}
            index = args.get("index", 0)
            if type(index) is not int or not 0 <= index < len(tracks):
                raise ValueError("invalid queue index")
            generation = backend._generation + 1
            await backend.stop()
            if backend._generation != generation:
                raise RuntimeError("queue replacement was superseded")
            queue.clear()
            queue.add_multiple(tracks)
            queue.jump_to_real(index)
            backend.staged = True
            if self.mpris:
                await self.mpris.staged_track()
        elif command == "queue_clear":
            backend.clear_queue()
            await self._clear_unselected_stage()
        elif command == "queue_remove":
            if "entry_id" in args:
                self._require_instance(args)
                entry_id = args["entry_id"]
                if type(entry_id) is not int or not queue.remove_entry(entry_id):
                    raise ValueError("queue entry no longer exists")
            else:
                index = args.get("index")
                if type(index) is not int or not 0 <= index < queue.length:
                    raise ValueError("invalid queue index")
                queue.remove(index)
            await self._clear_unselected_stage()
        elif command == "queue_move":
            source, destination = args.get("from_index"), args.get("to_index")
            if (
                type(source) is not int
                or type(destination) is not int
                or not 0 <= source < queue.length
                or not 0 <= destination < queue.length
            ):
                raise ValueError("invalid queue index")
            if "from_entry_id" in args or "to_entry_id" in args:
                self._require_instance(args)
                entries = queue.entries
                if (
                    type(args.get("from_entry_id")) is not int
                    or type(args.get("to_entry_id")) is not int
                    or source >= len(entries)
                    or destination >= len(entries)
                    or entries[source][0] != args["from_entry_id"]
                    or entries[destination][0] != args["to_entry_id"]
                ):
                    raise ValueError("queue changed; refresh the queue")
            queue.move(source, destination)
        elif command == "queue":
            entries = queue.entries
            return {
                "data": {
                    "tracks": [track for _, track in entries],
                    "entry_ids": [entry_id for entry_id, _ in entries],
                    "instance": self.changes.instance if self.changes else None,
                    "current_index": queue.current_index,
                    "length": queue.length,
                    "repeat": queue.repeat_mode.value,
                    "shuffle": queue.shuffle_enabled,
                }
            }
        elif command == "lyrics":
            return {"data": await self._current_lyrics(args)}
        elif command in {"now", "status"}:
            track = self._playback_track()
            staged = player.current_track is None and backend.staged and track is not None
            position = 0.0
            if (
                staged
                and backend.session.resume
                and backend.session.resume.get("video_id") == track.get("video_id")
            ):
                position = backend.session.resume.get("position", 0)
            elif not staged:
                position = player.position
            data = {
                "track": track,
                "position": position,
                "duration": (track.get("duration") or 0) if staged else player.duration,
                "is_playing": player.is_playing,
                "is_paused": staged or bool(player.current_track and player.is_paused),
            }
            if self.changes is not None:
                data["lyrics_playback"] = self._lyrics_identity(track)
            if command == "now":
                return {"data": data if track else None}
            return {
                "data": {
                    **data,
                    "volume": player.volume,
                    "repeat": queue.repeat_mode.value,
                    "shuffle": queue.shuffle_enabled,
                    "queue_length": queue.length,
                    "last_error": backend.last_error,
                }
            }
        elif command in {"like", "dislike", "unlike"}:
            track = player.current_track or backend.detached_track or queue.current_track
            if not track or not track.get("video_id"):
                raise ValueError("no track is playing")
            if track["video_id"].startswith(LOCAL_PREFIX):
                raise ValueError("Ratings are unavailable for offline recordings")
            rating = {"like": "LIKE", "dislike": "DISLIKE", "unlike": "INDIFFERENT"}[command]
            result = await self.music.rate_song(track["video_id"], rating)
            if result != "success":
                raise RuntimeError(result)
            track["likeStatus"] = rating
        elif command in {
            "library_playlists",
            "library_albums",
            "library_artists",
            "library_songs",
            "album",
            "artist",
            "playlist",
            "search",
            "playlist_create",
            "playlist_edit",
            "playlist_delete",
            "playlist_add",
            "playlist_remove",
        } | DISCOVERY_COMMANDS:
            result = await dispatch_library(self.music, command, args)
            if command == "search" and self.history is not None:
                try:
                    await self.history.log_search(
                        args["query"], args.get("filter") or "", len(result)
                    )
                except RuntimeError:
                    logger.warning("Could not record the search in local history", exc_info=True)
            return {"data": result}
        else:
            raise ValueError(f"unknown command: {command}")
        return {}
