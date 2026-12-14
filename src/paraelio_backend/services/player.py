"""Audio playback control using python-mpv."""

from __future__ import annotations

import asyncio
import contextvars
import ctypes.util as _ctypes_util
import locale
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from paraelio_backend.utils.compat import StrEnum, auto

logger = logging.getLogger(__name__)

# Linuxbrew can install libmpv outside the system linker search path.
_BREW_LIB_DIRS = (
    Path("/home/linuxbrew/.linuxbrew/lib"),  # Linuxbrew (Bazzite etc.)
    Path.home() / ".linuxbrew" / "lib",
)

# The pinned Windows distribution ships an x64 libmpv next to the executable.
_WINDOWS_LIBMPV_NAMES = ("libmpv-2.dll", "mpv-2.dll")
_PE_MACHINE_AMD64 = 0x8664
_WINDOWS_LIB_DIRS: tuple[Path, ...] | None = None
_dll_directory_handles: list[Any] = []
_MPV_LIBRARY_PATH: str | None = None


def _find_brew_libmpv() -> str | None:
    """Return a libmpv path from a known Homebrew prefix, or None."""
    patterns = ("libmpv.so", "libmpv.so.*")
    if sys.platform == "win32":
        patterns = ("libmpv-2.dll", "libmpv.dll")
    for lib_dir in _BREW_LIB_DIRS:
        try:
            if not lib_dir.is_dir():
                continue
            for pattern in patterns:
                hits = sorted(lib_dir.glob(pattern))
                if hits:
                    return str(hits[0])
        except OSError:
            continue
    return None


def _pe_machine(path: Path) -> int | None:
    """Read the COFF machine type from a Windows PE file, or None if invalid."""
    try:
        with path.open("rb") as handle:
            dos_header = handle.read(64)
            if len(dos_header) < 64 or dos_header[:2] != b"MZ":
                return None
            pe_offset = int.from_bytes(dos_header[60:64], "little")
            if pe_offset < 64 or pe_offset > 1024 * 1024:
                return None
            handle.seek(pe_offset)
            header = handle.read(6)
            if len(header) < 6 or header[:4] != b"PE\0\0":
                return None
            return int.from_bytes(header[4:6], "little")
    except OSError:
        return None


def _windows_libmpv_dirs() -> tuple[Path, ...]:
    """Trusted absolute directories searched for the Windows libmpv DLL.

    The current working directory and relative/empty entries are never
    considered. Source checkouts may place the DLL in ``libmpv/``; frozen
    builds load it from the executable's own directory.
    """
    if _WINDOWS_LIB_DIRS is not None:
        return _WINDOWS_LIB_DIRS
    if getattr(sys, "frozen", False):
        candidates = [Path(sys.executable).resolve().parent]
    else:
        repository = Path(__file__).resolve().parents[3]
        candidates = [
            repository / "libmpv",
            Path(sys.prefix) / "Library" / "bin",
        ]
    return tuple(directory for directory in candidates if directory.is_absolute())


def _find_windows_libmpv(dirs: tuple[Path, ...] | None = None) -> str | None:
    """Return an x64 libmpv DLL from trusted directories, or None."""
    search = _windows_libmpv_dirs() if dirs is None else dirs
    for lib_dir in search:
        try:
            if not lib_dir.is_absolute():
                continue
        except (OSError, TypeError):
            continue
        for name in _WINDOWS_LIBMPV_NAMES:
            candidate = lib_dir / name
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                machine = _pe_machine(candidate)
                if machine != _PE_MACHINE_AMD64:
                    logger.warning("Ignoring non-x64 libmpv library: %s", candidate)
                    continue
                return str(candidate.resolve())
            except OSError:
                continue
    return None


# python-mpv calls ctypes.find_library("mpv") at import time. If libmpv
# isn't discoverable (no system mpv, or a CI-runner environment quirk),
# that raises OSError before any of OUR code runs — meaning the module
# can't even be imported for test discovery, IPC subcommands, or the
# `paraelio-backend doctor` command. We keep the import soft: substitute a stub when
# it fails so the module loads, and surface the real install instructions
# only when something actually tries to construct a Player.
class _MpvUnavailableError(RuntimeError):
    """Raised when python-mpv tried to load libmpv at module import and failed."""


def _import_mpv() -> Any:
    global _MPV_LIBRARY_PATH
    if sys.platform == "win32":
        selected = _find_windows_libmpv()
        if selected is not None:
            add_dll_directory = getattr(os, "add_dll_directory", None)
            if add_dll_directory is not None:
                try:
                    _dll_directory_handles.append(
                        add_dll_directory(str(Path(selected).parent))
                    )
                except OSError:
                    logger.warning(
                        "Could not add the libmpv DLL directory", exc_info=True
                    )
    else:
        selected = (
            _find_brew_libmpv() if _ctypes_util.find_library("mpv") is None else None
        )
    if selected is None:
        import mpv  # type: ignore[import-not-found]

        return mpv
    _MPV_LIBRARY_PATH = selected
    # Patch find_library only for the duration of the mpv import.
    original = _ctypes_util.find_library

    def _find_library_with_mpv(name: str) -> str | None:
        if name == "mpv":
            return selected
        return original(name)

    _ctypes_util.find_library = _find_library_with_mpv
    try:
        import mpv  # type: ignore[import-not-found]

        return mpv
    finally:
        _ctypes_util.find_library = original


try:
    mpv = _import_mpv()
except OSError as _exc:
    if sys.platform == "win32":
        _IMPORT_ERROR_MSG = (
            "Cannot load libmpv. Place the pinned x64 libmpv-2.dll next to "
            "paraelio-backend.exe (or in the project libmpv/ directory for "
            "source checkouts).\n"
            f"Original ctypes error: {_exc}"
        )
    else:
        _IMPORT_ERROR_MSG = (
            "Cannot load libmpv. Install mpv:\n"
            "  Linux:   sudo apt install mpv libmpv-dev   (or your distro equivalent)\n"
            f"Original ctypes error: {_exc}"
        )

    def _stub_mpv(*_args: Any, **_kwargs: Any) -> Any:
        raise _MpvUnavailableError(_IMPORT_ERROR_MSG)

    from types import SimpleNamespace as _SimpleNamespace

    mpv = _SimpleNamespace(MPV=_stub_mpv, ShutdownError=_MpvUnavailableError)  # type: ignore[assignment]


def _set_numeric_locale() -> None:
    """Force the C numeric locale required by libmpv.

    Windows uses the Python C-runtime call; POSIX also sets the locale in libc
    because libmpv may be linked against a different C runtime.
    """
    try:
        locale.setlocale(locale.LC_NUMERIC, "C")
    except locale.Error:
        logger.warning("Could not set the C numeric locale", exc_info=True)
    if sys.platform == "win32":
        return
    import ctypes
    import ctypes.util

    libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
    libc.setlocale.restype = ctypes.c_char_p
    libc.setlocale.argtypes = [ctypes.c_int, ctypes.c_char_p]
    libc.setlocale(locale.LC_NUMERIC, b"C")


class PlayerEvent(StrEnum):
    """Events emitted by the Player."""

    TRACK_CHANGE = auto()
    TRACK_END = auto()
    STOP = auto()
    POSITION_CHANGE = auto()
    ERROR = auto()
    VOLUME_CHANGE = auto()
    PAUSE_CHANGE = auto()
    SEEK = auto()


# Type alias for callback functions.
PlayerCallback = Callable[..., Any]


class Player:
    """Singleton audio player wrapping python-mpv.

    Configured for audio-only YouTube Music playback. Stream URLs are
    resolved externally (via StreamResolver) and passed directly to mpv.
    """

    _instance: Player | None = None
    _lock = threading.Lock()

    def __new__(cls) -> Player:
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
                cls._instance._init_lock = threading.Lock()
            return cls._instance

    def __init__(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            self._current_track: dict | None = None
            self._current_attempt: int | None = None
            self._callbacks: dict[PlayerEvent, list[PlayerCallback]] = {
                event: [] for event in PlayerEvent
            }
            self._loop: asyncio.AbstractEventLoop | None = None
            self._dispatch_context: contextvars.Context | None = None
            self._skip_lock = threading.Lock()
            # The gate belongs to the native worker, not its cancellable awaiter.
            self._command_lock = threading.Lock()
            self._command_generation = 0
            self._current_entry_id: int | None = None
            self._loading = False
            self._pending_end_events: list[tuple[Any, Any, Any, Any]] = []
            self._last_position_dispatch: float = 0.0
            self._background_tasks: set[asyncio.Task] = set()
            self._mpv = self._init_mpv()
            self._initialized = True

    def _init_mpv(self) -> Any:
        """Create and configure a new mpv instance.

        Sets LC_NUMERIC locale, creates the MPV process, enables gapless
        audio if configured, and registers property observers and the
        end-file event callback.

        Prerequisites: ``_end_file_skip``, ``_skip_lock``, and ``_callbacks``
        must already be initialised on *self* before calling this method.
        """
        _set_numeric_locale()

        from paraelio_backend.config.settings import get_settings

        settings = get_settings()

        def _on_mpv_log(level: str, prefix: str, message: str) -> None:
            """Route mpv's internal log messages into our Python logger.

            python-mpv level strings: fatal / error / warn / info / v / debug / trace.
            We construct with loglevel='warn' so info/debug/trace are filtered
            out at the C side; this map handles the levels we actually receive.
            """
            py_level = {
                "fatal": logging.CRITICAL,
                "error": logging.ERROR,
                "warn": logging.WARNING,
                "info": logging.INFO,
            }.get(level, logging.DEBUG)
            logger.log(py_level, "mpv[%s]: %s", prefix, message.rstrip())

        instance = mpv.MPV(
            ytdl=False,
            video=False,
            terminal=False,
            input_default_bindings=False,
            input_vo_keyboard=False,
            log_handler=_on_mpv_log,
            loglevel="warn",
        )

        # Enable gapless playback if configured.
        if settings.playback.gapless:
            try:
                instance["gapless-audio"] = "yes"
            except Exception:
                logger.debug("Failed to enable gapless-audio")

        # Register mpv property observers and event handlers.
        instance.observe_property("time-pos", self._on_time_pos_change)
        instance.observe_property("pause", self._on_pause_change)

        @instance.event_callback("end-file")
        def _on_end_file(event: Any) -> None:
            self._handle_end_file(instance, event)

        return instance

    def _handle_end_file(self, instance: Any, event: Any) -> None:
        """Match native events by entry ID, never by an expected event count."""
        data = getattr(event, "data", None)
        reason = getattr(data, "reason", None)
        entry_id = getattr(data, "playlist_entry_id", None)
        self._end_file_data(instance, reason, entry_id, getattr(data, "error", None))

    def _end_file_data(self, instance: Any, reason: Any, entry_id: Any, error: Any) -> None:
        with self._skip_lock:
            if instance is not self._mpv:
                return
            if self._loading:
                # loadfile's reply and its end-file can arrive in either order.
                # Copy scalar fields; the native event's storage is temporary.
                self._pending_end_events.append((instance, reason, entry_id, error))
                return
            if (
                not isinstance(entry_id, int)
                or entry_id != self._current_entry_id
                or self._current_track is None
                or reason not in (0, 4)
            ):
                return
            payload = {
                "reason": reason,
                "track": self._current_track,
                "attempt": self._current_attempt,
            }
            self._current_track = None
            self._current_attempt = None
            self._current_entry_id = None
        if reason == 4:
            payload["error"] = error
            self._dispatch(PlayerEvent.ERROR, payload)
        else:
            self._dispatch(PlayerEvent.TRACK_END, payload)

    def _get_loop(self) -> asyncio.AbstractEventLoop | None:
        """Get the event loop, using the cached reference.

        Only ``set_event_loop()`` should write ``self._loop``.  If the
        cached loop is closed we return None but never clobber the field
        — otherwise a transient closed-loop check from mpv's callback
        thread would permanently destroy the reference.
        """
        loop = self._loop
        if loop is None or loop.is_closed():
            return None
        return loop

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Explicitly set the asyncio event loop for callback dispatch.

        Also snapshots the current contextvars context. This is called from
        inside the running Textual app, so the snapshot carries Textual's
        ``active_app`` ContextVar; dispatching callbacks within it lets the
        timers/workers they spawn (history reporting, etc.) run correctly
        even though the event originates on mpv's callback thread.
        """
        self._loop = loop
        try:
            self._dispatch_context = contextvars.copy_context()
        except Exception:
            self._dispatch_context = None

    # ── Callback registration ───────────────────────────────────────

    def on(self, event: PlayerEvent, callback: PlayerCallback) -> None:
        """Register a callback for a player event (no duplicates)."""
        if callback not in self._callbacks[event]:
            self._callbacks[event].append(callback)

    def off(self, event: PlayerEvent, callback: PlayerCallback) -> None:
        """Unregister a callback for a player event."""
        try:
            self._callbacks[event].remove(callback)
        except ValueError:
            pass

    def clear_callbacks(self) -> None:
        """Remove all registered callbacks."""
        for event in PlayerEvent:
            self._callbacks[event].clear()

    def _dispatch(self, event: PlayerEvent, *args: Any, command: int | None = None) -> None:
        """Dispatch an event to all registered callbacks.

        If an asyncio event loop is available, callbacks are scheduled
        via call_soon_threadsafe to bridge from mpv's thread.
        """
        loop = self._get_loop()

        def still_current() -> bool:
            with self._skip_lock:
                return command is None or (
                    command == self._command_generation and self._current_track is not None
                )

        def _schedule_async(coro_fn: Any, call_args: tuple) -> None:
            """Create a task for an async callback with error handling."""

            async def _safe_wrapper() -> None:
                try:
                    if still_current():
                        await coro_fn(*call_args)
                except Exception:
                    logger.exception("Async callback failed (event=%s)", event)

            task = asyncio.create_task(_safe_wrapper())
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

        def _safe_sync(sync_fn: Any, call_args: tuple) -> None:
            """Run a sync callback with error handling on the event loop."""
            try:
                if still_current():
                    sync_fn(*call_args)
            except Exception:
                logger.exception("Sync callback failed (event=%s)", event)

        for cb in list(self._callbacks[event]):
            try:
                if loop is not None and not loop.is_closed():
                    ctx = self._dispatch_context
                    if asyncio.iscoroutinefunction(cb):
                        if ctx is not None:
                            loop.call_soon_threadsafe(_schedule_async, cb, args, context=ctx)
                        else:
                            loop.call_soon_threadsafe(_schedule_async, cb, args)
                    elif ctx is not None:
                        loop.call_soon_threadsafe(_safe_sync, cb, args, context=ctx)
                    else:
                        loop.call_soon_threadsafe(_safe_sync, cb, args)
                else:
                    # No loop: only sync callbacks can run; skip async ones.
                    if asyncio.iscoroutinefunction(cb):
                        logger.warning(
                            "Dropping async %s callback — no event loop available", event
                        )
                    else:
                        if still_current():
                            cb(*args)
            except Exception:
                logger.exception("Failed to schedule %s callback", event)

    # ── mpv observers ───────────────────────────────────────────────

    def _on_time_pos_change(self, _name: str, value: float | None) -> None:
        if value is not None:
            # Throttle position dispatches to ~2 per second (lyrics + UI).
            now = time.monotonic()
            if now - self._last_position_dispatch < 0.4:
                return
            self._last_position_dispatch = now
            self._dispatch(PlayerEvent.POSITION_CHANGE, value)

    def _on_pause_change(self, _name: str, value: bool | None) -> None:
        if value is not None:
            self._dispatch(PlayerEvent.PAUSE_CHANGE, value)

    # ── Properties ──────────────────────────────────────────────────

    @property
    def is_playing(self) -> bool:
        """True if a track is loaded and not paused."""
        try:
            return not self._mpv.pause and not self._mpv.idle_active
        except mpv.ShutdownError:
            return False

    @property
    def is_paused(self) -> bool:
        try:
            return bool(self._mpv.pause)
        except mpv.ShutdownError:
            return False

    @property
    def current_track(self) -> dict | None:
        return self._current_track

    @property
    def current_attempt(self) -> int | None:
        return self._current_attempt

    @property
    def position(self) -> float:
        """Current playback position in seconds."""
        try:
            pos = self._mpv.time_pos
            return float(pos) if pos is not None else 0.0
        except mpv.ShutdownError:
            return 0.0

    @property
    def duration(self) -> float:
        """Duration of the current track in seconds."""
        try:
            dur = self._mpv.duration
            return float(dur) if dur is not None else 0.0
        except mpv.ShutdownError:
            return 0.0

    @property
    def volume(self) -> int:
        """Current volume level (0-100)."""
        try:
            vol = self._mpv.volume
            return int(vol) if vol is not None else 0
        except mpv.ShutdownError:
            return 0

    # ── Playback control ────────────────────────────────────────────

    async def play(
        self, url: str, track_info: dict, attempt: int | None = None, *, start: float = 0
    ) -> bool:
        """Play a stream URL with associated track metadata.

        Return whether the load was accepted. A load failure and a later
        stream failure are also reported as ERROR events carrying ``attempt``.
        """
        with self._skip_lock:
            self._command_generation += 1
            command = self._command_generation
            self._current_track = None
            self._current_attempt = None
            self._current_entry_id = None
        try:
            await asyncio.to_thread(self._load_owned, command, url, track_info, attempt, start)
            with self._skip_lock:
                return command == self._command_generation and self._current_track is not None
        except asyncio.CancelledError:
            with self._skip_lock:
                if command != self._command_generation:
                    raise
                self._command_generation += 1
                stopped = self._command_generation
                self._current_track = None
                self._current_attempt = None
                self._current_entry_id = None
            # Cancellation cannot release a native worker's gate. A stop
            # follows that worker, unless a newer command supersedes it.
            task = asyncio.create_task(asyncio.to_thread(self._stop_owned, stopped))
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
            raise

    def _load_owned(
        self, command: int, url: str, track: dict, attempt: int | None, start: float
    ) -> None:
        # Lock order: native gate, then short state lock. Native calls never
        # hold the state lock; callbacks take only the state lock.
        with self._command_lock:
            with self._skip_lock:
                if command != self._command_generation:
                    return
                self._loading = True
                self._pending_end_events.clear()
            self._finish_load(command, url, track, attempt, start)

    def _finish_load(
        self, command: int, url: str, track: dict, attempt: int | None, start: float
    ) -> None:
        try:
            entry_id = self._play_sync(url, start) if start else self._play_sync(url)
        except Exception as exc:
            with self._skip_lock:
                self._loading = False
                self._pending_end_events.clear()
                if command != self._command_generation:
                    return
            logger.exception("Failed to play %s", track.get("video_id", "?"))
            self._dispatch(
                PlayerEvent.ERROR,
                {"reason": "load", "error": exc, "track": track, "attempt": attempt},
            )
            return
        with self._skip_lock:
            self._loading = False
            pending = self._pending_end_events
            self._pending_end_events = []
            if command != self._command_generation:
                return
            self._current_track = track
            self._current_attempt = attempt
            self._current_entry_id = entry_id
        for instance, reason, entry, error in pending:
            self._end_file_data(instance, reason, entry, error)
        with self._skip_lock:
            accepted = command == self._command_generation and self._current_track is not None
        if accepted:
            self._dispatch(PlayerEvent.TRACK_CHANGE, track, command=command)

    def _play_sync(self, url: str, start: float = 0) -> int:
        """Load and retain mpv's ID (python-mpv's play helper discards it)."""
        def load() -> Any:
            if start:
                # Named options work with mpv versions before and after the
                # loadfile command gained a playlist index argument.
                return self._mpv.command("loadfile", url=url, options=f"start={start}")
            return self._mpv.command("loadfile", url)

        try:
            result = load()
        except mpv.ShutdownError:
            logger.warning("mpv crashed, attempting recovery...")
            if self._try_recover():
                result = load()
            else:
                raise RuntimeError("mpv recovery failed")
        entry_id = result.get("playlist_entry_id") if isinstance(result, dict) else None
        if not isinstance(entry_id, int):
            # Older mpv versions don't return command result data. The gate
            # still owns the command, so the single loaded entry is ours.
            entry_id = self._mpv.playlist[0]["id"]
        if not isinstance(entry_id, int):
            raise RuntimeError("mpv did not identify the loaded playlist entry")
        self._mpv.pause = False
        return entry_id

    async def pause(self) -> None:
        try:
            self._mpv.pause = True
        except mpv.ShutdownError:
            pass

    async def resume(self) -> None:
        try:
            self._mpv.pause = False
        except mpv.ShutdownError:
            pass

    async def toggle_pause(self) -> None:
        try:
            self._mpv.pause = not self._mpv.pause
        except mpv.ShutdownError:
            pass

    async def stop(self) -> None:
        with self._skip_lock:
            attempt = self._current_attempt
            self._command_generation += 1
            command = self._command_generation
            self._current_track = None
            self._current_attempt = None
            self._current_entry_id = None
        await asyncio.to_thread(self._stop_owned, command)
        with self._skip_lock:
            current = command == self._command_generation
        if current:
            self._dispatch(PlayerEvent.STOP, {"attempt": attempt})

    def _stop_owned(self, command: int) -> None:
        with self._command_lock:
            with self._skip_lock:
                if command != self._command_generation:
                    return
            try:
                self._mpv.stop()
            except mpv.ShutdownError:
                pass

    def _clamp_seek_target(self, target: float) -> float:
        """Clamp a seek target to [0, duration] (duration 0.0 = unknown)."""
        duration = self.duration
        if duration > 0:
            target = min(target, duration)
        return max(0.0, target)

    async def seek(self, seconds: float) -> None:
        """Seek relative to the current position."""
        try:
            # mpv applies the seek asynchronously — dispatch the clamped
            # requested target; the position poll corrects any drift.
            target = self._clamp_seek_target(self.position + seconds)
            self._mpv.seek(seconds, reference="relative")
            self._dispatch(PlayerEvent.SEEK, target)
        except mpv.ShutdownError:
            pass

    async def seek_absolute(self, seconds: float) -> None:
        """Seek to an absolute position in seconds."""
        try:
            target = self._clamp_seek_target(seconds)
            self._mpv.seek(target, reference="absolute")
            self._dispatch(PlayerEvent.SEEK, target)
        except mpv.ShutdownError:
            pass

    async def seek_start(self) -> None:
        """Seek to the beginning of the track."""
        await self.seek_absolute(0.0)

    async def set_volume(self, level: int) -> None:
        """Set volume to a specific level (clamped to 0-100)."""
        level = max(0, min(100, level))
        try:
            self._mpv.volume = level
        except mpv.ShutdownError:
            return
        self._dispatch(PlayerEvent.VOLUME_CHANGE, level)

    async def change_volume(self, delta: int) -> None:
        """Adjust volume by a relative amount."""
        await self.set_volume(self.volume + delta)

    async def mute(self) -> None:
        """Toggle mute state."""
        try:
            self._mpv.mute = not self._mpv.mute
        except mpv.ShutdownError:
            pass

    # ── Health & Recovery ────────────────────────────────────────────

    @property
    def is_healthy(self) -> bool:
        """Check if the mpv instance is responsive."""
        try:
            _ = self._mpv.idle_active
            return True
        except (mpv.ShutdownError, OSError):
            return False

    def _try_recover(self) -> bool:
        """Attempt to re-create the mpv instance after a crash."""
        try:
            logger.info("Re-initializing mpv instance...")
            with self._skip_lock:
                self._current_entry_id = None
                self._pending_end_events.clear()
            self._mpv = self._init_mpv()

            # Restore volume if possible.
            if self._loop and not self._loop.is_closed():
                try:
                    from paraelio_backend.config.settings import get_settings

                    self._mpv.volume = get_settings().playback.default_volume
                except Exception:
                    self._mpv.volume = 80

            logger.info("mpv recovery successful")
            return True
        except Exception:
            logger.exception("mpv recovery failed")
            return False

    # ── Lifecycle ───────────────────────────────────────────────────

    def shutdown(self) -> None:
        """Terminate the mpv instance. Call on application exit."""
        try:
            self._mpv.terminate()
        except mpv.ShutdownError:
            pass
        with Player._lock:
            Player._instance = None
