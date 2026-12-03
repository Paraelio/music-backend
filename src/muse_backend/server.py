"""Foreground backend lifecycle."""

from __future__ import annotations

import asyncio
import logging
import signal
from typing import Any

from muse_backend.admin_ipc import AdminCommands
from muse_backend.backend import Backend
from muse_backend.backend_ipc import BackendCommands
from muse_backend.backend_mpris import BackendMPRIS
from muse_backend.config.paths import CONFIG_DIR, OFFLINE_DIR
from muse_backend.ipc import IPCServer
from muse_backend.playback_history import PlaybackHistory
from muse_backend.playback_integrations import PlaybackIntegrations
from muse_backend.services.auth import AuthManager
from muse_backend.services.cache import CacheManager
from muse_backend.services.discord_rpc import DiscordRPC
from muse_backend.services.google_oauth import GoogleConnection
from muse_backend.services.history import HistoryManager
from muse_backend.services.lastfm import LastFMService
from muse_backend.services.mpris import MPRISService
from muse_backend.services.offline_library import OfflineLibrary
from muse_backend.services.player import Player
from muse_backend.services.stream import StreamResolver
from muse_backend.services.youtube_music import YouTubeMusicService
from muse_backend.session import Session
from muse_backend.state_changes import StateChanges

logger = logging.getLogger(__name__)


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
    google: GoogleConnection | None = None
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
        if settings.mpris.enabled:
            mpris = MPRISService()
            mpris_bridge = BackendMPRIS(backend, mpris, stop, changes)
            await mpris_bridge.start()
        admin = AdminCommands(auth, music, settings, cache, on_session_change=backend.account_session_changed)
        google = GoogleConnection(CONFIG_DIR, changes.publish)
        commands = BackendCommands(
            backend, music, changes, mpris_bridge, admin=admin, history=history, google=google
        )
        server = IPCServer(commands.handle)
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
                try:
                    if commands is not None:
                        await commands.lyrics.close()
                    if google is not None:
                        await google.close()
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
