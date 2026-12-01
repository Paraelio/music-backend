"""Foreground backend lifecycle."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from typing import Any

from ytm_player.backend import Backend
from ytm_player.backend_ipc import BackendCommands
from ytm_player.backend_mpris import BackendMPRIS
from ytm_player.ipc import IPCServer
from ytm_player.playback_history import PlaybackHistory
from ytm_player.playback_integrations import PlaybackIntegrations
from ytm_player.services.auth import AuthManager
from ytm_player.services.cache import CacheManager
from ytm_player.services.discord_rpc import DiscordRPC
from ytm_player.services.history import HistoryManager
from ytm_player.services.lastfm import LastFMService
from ytm_player.services.mpris import MPRISService
from ytm_player.services.player import Player
from ytm_player.services.stream import StreamResolver
from ytm_player.services.ytmusic import YTMusicService
from ytm_player.session import Session
from ytm_player.state_changes import StateChanges

logger = logging.getLogger(__name__)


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
    mpris_bridge: BackendMPRIS | None = None
    history: HistoryManager | None = None
    playback_history: PlaybackHistory | None = None
    integrations: PlaybackIntegrations | None = None
    discord: DiscordRPC | None = None
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals: list[signal.Signals] = []
    try:
        player.set_event_loop(loop)
        if settings.cache.enabled:
            cache = CacheManager()
            await cache.init()
        backend = Backend(
            player,
            StreamResolver(settings.playback.audio_quality),
            Session(),
            cache,
            music=music,
            autoplay=settings.playback.autoplay,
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
            settings.playback.sync_history_to_ytmusic,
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
        changes = StateChanges(player)
        backend.on_change = changes.publish
        if sys.platform == "linux" and settings.mpris.enabled:
            mpris = MPRISService()
            mpris_bridge = BackendMPRIS(backend, mpris, stop, changes)
            await mpris_bridge.start()
        server = IPCServer(BackendCommands(backend, music, changes, mpris_bridge).handle)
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
