"""Foreground backend lifecycle."""

from __future__ import annotations

import asyncio
import signal
import sys
from typing import Any

from ytm_player.backend import Backend
from ytm_player.backend_ipc import BackendCommands
from ytm_player.backend_mpris import BackendMPRIS
from ytm_player.ipc import IPCServer
from ytm_player.services.auth import AuthManager
from ytm_player.services.cache import CacheManager
from ytm_player.services.mpris import MPRISService
from ytm_player.services.player import Player
from ytm_player.services.stream import StreamResolver
from ytm_player.services.ytmusic import YTMusicService
from ytm_player.session import Session
from ytm_player.state_changes import StateChanges


async def run_server(settings: Any) -> None:
    """Initialize services, serve requests, and shut down on SIGINT or SIGTERM."""
    auth = AuthManager(
        cookies_file=settings.yt_dlp.cookies_file,
        cookie_browser=settings.yt_dlp.cookie_browser,
    )
    if not auth.is_authenticated():
        raise RuntimeError("Not authenticated. Run `muse-backend setup` first.")
    music = YTMusicService(
        auth.auth_file, auth_manager=auth, user=settings.general.brand_account_id
    )
    player = Player()
    backend: Backend | None = None
    cache: CacheManager | None = None
    server: IPCServer | None = None
    server_started = False
    mpris: MPRISService | None = None
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals: list[signal.Signals] = []
    try:
        player.set_event_loop(loop)
        if settings.cache.enabled:
            cache = CacheManager()
            await cache.init()
        backend = Backend(player, StreamResolver(settings.playback.audio_quality), Session(), cache)
        await backend.restore(settings.playback.default_volume)
        if sys.platform == "linux" and settings.mpris.enabled:
            mpris = MPRISService()
            await BackendMPRIS(backend, mpris, stop).start()
        server = IPCServer(BackendCommands(backend, music, StateChanges(player)).handle)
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
        for sig in signals:
            loop.remove_signal_handler(sig)
        try:
            try:
                if server_started and server is not None:
                    await server.stop()
            finally:
                if mpris is not None:
                    await mpris.stop()
        finally:
            try:
                if server_started and backend is not None and backend.session.restored:
                    await backend.close()
                else:
                    player.clear_callbacks()
                    player.shutdown()
            finally:
                if cache is not None:
                    await cache.close()
