"""Foreground backend lifecycle."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from typing import Any

from paraelio_backend.admin_ipc import AdminCommands
from paraelio_backend.backend import Backend
from paraelio_backend.backend_ipc import BackendCommands
from paraelio_backend.config.paths import OFFLINE_DIR
from paraelio_backend.ipc import IPCServer
from paraelio_backend.playback_history import PlaybackHistory
from paraelio_backend.playback_integrations import PlaybackIntegrations
from paraelio_backend.services.auth import AuthManager
from paraelio_backend.services.cache import CacheManager
from paraelio_backend.services.discord_rpc import DiscordRPC
from paraelio_backend.services.history import HistoryManager
from paraelio_backend.services.lastfm import LastFMService
from paraelio_backend.services.offline_library import OfflineLibrary
from paraelio_backend.services.player import Player
from paraelio_backend.services.stream import StreamResolver
from paraelio_backend.services.youtube_music import YouTubeMusicService
from paraelio_backend.session import Session
from paraelio_backend.state_changes import StateChanges

if sys.platform == "linux":
    from paraelio_backend.backend_mpris import BackendMPRIS
    from paraelio_backend.services.mpris import MPRISService
else:  # MPRIS is a Linux D-Bus integration and is not constructed elsewhere.
    BackendMPRIS = None  # type: ignore[assignment,misc]
    MPRISService = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)


def _install_windows_console_handler(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> Any:
    """Stop the service from supported Windows console control events.

    The callback runs on a system thread, so the stop event is signalled on the
    owning loop. Returns the callback that must stay alive until removal.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

        def handle(_control: int) -> bool:
            loop.call_soon_threadsafe(stop.set)
            return True

        callback = handler_type(handle)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.SetConsoleCtrlHandler.argtypes = [handler_type, wintypes.BOOL]
        kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
        if not kernel32.SetConsoleCtrlHandler(callback, True):
            logger.warning("Windows console shutdown handler could not be installed")
            return None
        return callback
    except (AttributeError, OSError, ValueError):
        logger.warning("Windows console shutdown handler is unavailable", exc_info=True)
        return None


def _remove_windows_console_handler(callback: Any) -> None:
    if callback is None or sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.SetConsoleCtrlHandler.argtypes = [handler_type, wintypes.BOOL]
        kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
        kernel32.SetConsoleCtrlHandler(callback, False)
    except (AttributeError, OSError, ValueError):
        logger.debug("Windows console shutdown handler could not be removed", exc_info=True)


async def run_server(settings: Any) -> None:
    """Initialize services, serve requests, and shut down on SIGINT or SIGTERM."""
    auth = AuthManager(
        cookies_file=settings.yt_dlp.cookies_file,
        cookie_browser=settings.yt_dlp.cookie_browser,
    )
    music = YouTubeMusicService(
        auth.auth_file, auth_manager=auth, user=settings.general.brand_account_id
    )
    player = Player()
    backend: Backend | None = None
    cache: CacheManager | None = None
    server: IPCServer | None = None
    server_started = False
    commands: BackendCommands | None = None
    downloads: OfflineLibrary | None = None
    mpris: MPRISService | None = None
    mpris_bridge: BackendMPRIS | None = None
    history: HistoryManager | None = None
    playback_history: PlaybackHistory | None = None
    integrations: PlaybackIntegrations | None = None
    discord: DiscordRPC | None = None
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals: list[signal.Signals] = []
    console_handler = _install_windows_console_handler(loop, stop)
    try:
        player.set_event_loop(loop)
        if settings.cache.enabled:
            cache = CacheManager()
            await cache.init()
        changes = StateChanges(player)
        downloads = OfflineLibrary(OFFLINE_DIR, changes.publish)
        downloads.load()
        backend = Backend(
            player,
            StreamResolver(settings.playback.audio_quality),
            Session(),
            cache,
            music=music,
            autoplay=settings.playback.autoplay,
            downloads=downloads,
        )
        await backend.restore(settings.playback.default_volume)
        history = HistoryManager()
        try:
            await history.init()
        except RuntimeError:
            logger.exception("Local history is unavailable")
            history = None
        playback_history = PlaybackHistory(
            player,
            history,
            music,
            settings.playback.history_min_listen_seconds,
            settings.playback.sync_history_to_youtube_music,
        )
        lastfm = None
        if settings.lastfm.enabled:
            lastfm = LastFMService(
                api_key=settings.lastfm.api_key,
                api_secret=settings.lastfm.api_secret,
                session_key=settings.lastfm.session_key,
                username=settings.lastfm.username,
                password_hash=settings.lastfm.password_hash,
            )
            await lastfm.connect()
        if settings.discord.enabled:
            discord = DiscordRPC(client_id=settings.discord.client_id)
            await discord.connect()
        if lastfm is not None or discord is not None:
            integrations = PlaybackIntegrations(player, playback_history, lastfm, discord)
        backend.on_change = changes.publish
        if settings.mpris.enabled and sys.platform == "linux":
            assert MPRISService is not None and BackendMPRIS is not None
            mpris = MPRISService()
            mpris_bridge = BackendMPRIS(backend, mpris, stop, changes)
            await mpris_bridge.start()
        admin = AdminCommands(auth, music, settings, cache, on_session_change=backend.account_session_changed)
        commands = BackendCommands(
            backend, music, changes, mpris_bridge, admin=admin, history=history
        )
        server = IPCServer(commands.handle, on_shutdown=stop.set)
        await server.start()
        server_started = True
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
                signals.append(sig)
            except (NotImplementedError, RuntimeError):
                pass
        await stop.wait()
    finally:
        _remove_windows_console_handler(console_handler)
        for sig in signals:
            loop.remove_signal_handler(sig)
        try:
            try:
                if server_started and server is not None:
                    await server.stop()
            finally:
                try:
                    if commands is not None:
                        await commands.lyrics.close()
                    if downloads is not None:
                        await downloads.close()
                finally:
                    if mpris is not None:
                        await mpris.stop()
        finally:
            try:
                if integrations is not None:
                    await integrations.close()
                elif discord is not None:
                    await discord.disconnect()
            finally:
                try:
                    if playback_history is not None:
                        await playback_history.close()
                finally:
                    try:
                        if server_started and backend is not None and backend.session.restored:
                            await backend.close()
                        else:
                            player.clear_callbacks()
                            player.shutdown()
                    finally:
                        try:
                            if history is not None:
                                await history.close()
                        finally:
                            if cache is not None:
                                await cache.close()
