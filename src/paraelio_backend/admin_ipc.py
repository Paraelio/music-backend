"""Headless counterparts for administrative CLI commands."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

import requests.exceptions

from paraelio_backend.config.settings import Settings
from paraelio_backend.local_operations import (
    cache_status,
    clear_cache,
    config_get,
    config_update,
    read_history,
    read_stats,
)
from paraelio_backend.services.auth import (
    DEFAULT_ACCOUNT_PROBE_SLOTS,
    MAX_ACCOUNT_PROBE_SLOTS,
    SUPPORTED_BROWSERS,
    AuthManager,
)
from paraelio_backend.services.cache import CacheManager
from paraelio_backend.services.youtube_music import YouTubeMusicService
from paraelio_backend.utils.doctor import gather_diagnostics
from paraelio_backend.utils.formatting import VALID_VIDEO_ID


class AuthError(RuntimeError):
    """Authentication failure with a stable, non-sensitive reason code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AdminCommands:
    def __init__(
        self,
        auth: AuthManager,
        music: YouTubeMusicService,
        settings: Settings,
        cache: CacheManager | None,
        *,
        on_session_change: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.auth = auth
        self.music = music
        self.settings = settings
        self.cache = cache
        self._on_session_change = on_session_change
        self._auth_lock = asyncio.Lock()
        self._cache_lock = asyncio.Lock()

    async def handle(self, command: str, args: dict[str, Any]) -> Any:
        if command in {"history", "history_search"}:
            return await asyncio.to_thread(read_history, command, args.get("limit", 50))
        if command == "stats":
            return await asyncio.to_thread(read_stats)
        if command == "cache_status":
            async with self._cache_lock:
                return await asyncio.to_thread(cache_status, self.settings.cache_dir)
        if command == "cache_clear":
            if args.get("confirm") is not True:
                raise ValueError("cache_clear requires confirm: true")
            async with self._cache_lock:
                return {"removed_files": await clear_cache(self.settings.cache_dir, self.cache)}
        if command == "config_get":
            return config_get()
        if command == "config_update":
            config_update(args.get("settings"))
            return {"restart_required": True}
        if command == "doctor":
            report = await asyncio.to_thread(gather_diagnostics, running_here=True)
            return {"report": report}
        if command == "auth_status":
            verify = args.get("verify", False)
            if type(verify) is not bool:
                raise ValueError("verify must be a boolean")
            async with self._auth_lock:
                configured = self.auth.is_authenticated()
                browsers = list(SUPPORTED_BROWSERS)
                if not verify:
                    return {"configured": configured, "valid": None, "browsers": browsers}
                try:
                    status = await asyncio.to_thread(self.auth.verify_session) if configured else "absent"
                except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
                    status = "network_error"
                valid = {"valid": True, "expired": False}.get(status)
                return {
                    "configured": status != "absent",
                    "valid": valid,
                    "status": status,
                    "browsers": browsers,
                }
        if command == "auth_accounts":
            method = args.get("method")
            if method not in ("browser", "cookies_file"):
                raise ValueError("method must be browser or cookies_file")
            browser = self._setup_browser(method, args)
            slots = args.get("slots", DEFAULT_ACCOUNT_PROBE_SLOTS)
            if type(slots) is not int or not 1 <= slots <= MAX_ACCOUNT_PROBE_SLOTS:
                raise ValueError(f"slots must be an integer from 1 to {MAX_ACCOUNT_PROBE_SLOTS}")
            diagnostics = args.get("diagnostics", False)
            if type(diagnostics) is not bool:
                raise ValueError("diagnostics must be a boolean")
            async with self._auth_lock:
                try:
                    return await asyncio.to_thread(
                        self.auth.list_setup_accounts,
                        method,
                        browser=browser,
                        slots=slots,
                        diagnostics=diagnostics,
                    )
                except AuthError:
                    raise
                except ValueError as exc:
                    raise AuthError("configuration_error", str(exc)) from None
                except Exception:
                    raise AuthError(
                        "extraction_failed",
                        "Could not read cookies from the selected browser",
                    ) from None
        if command in {"auth_setup", "auth_logout"}:
            operation = self._setup_auth(args) if command == "auth_setup" else self._logout(args)
            task = asyncio.create_task(operation)
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                # A cancelled IPC client cannot cancel the filesystem worker.
                # Finish updating the in-memory session before letting go.
                await asyncio.gather(task, return_exceptions=True)
                raise
        if command == "spotify_preview":
            return await self._spotify_preview(args.get("url"))
        if command == "spotify_import":
            title, ids = args.get("title"), args.get("video_ids")
            description = args.get("description", "")
            if not isinstance(title, str) or not title.strip() or not isinstance(description, str):
                raise ValueError("provide a non-empty title and a string description")
            if (
                not isinstance(ids, list)
                or not ids
                or any(not isinstance(i, str) or not VALID_VIDEO_ID.fullmatch(i) for i in ids)
            ):
                raise ValueError("video_ids must contain valid YouTube video IDs")
            result, playlist_id = await self.music.create_playlist(
                title, description, video_ids=ids
            )
            if result != "success":
                raise RuntimeError(result)
            return {"playlist_id": playlist_id}
        raise ValueError("unknown administrative command")

    def _setup_browser(self, method: str, args: dict[str, Any]) -> str:
        if method == "cookies_file":
            return ""
        browser = args.get("browser", self.settings.yt_dlp.cookie_browser)
        if not isinstance(browser, str) or not self.auth.supports_browser(browser):
            raise AuthError("unsupported_browser", "select a supported browser")
        return browser

    async def _setup_auth(self, args: dict[str, Any]) -> dict:
        method = args.get("method")
        if method == "headers":
            headers = args.get("headers")
            if not isinstance(headers, str) or not headers.strip():
                raise ValueError("headers must be a non-empty string")
        elif method in ("browser", "cookies_file"):
            slot = args.get("slot", 0)
            if type(slot) is not int or not 0 <= slot < MAX_ACCOUNT_PROBE_SLOTS:
                raise ValueError(f"slot must be an integer from 0 to {MAX_ACCOUNT_PROBE_SLOTS - 1}")
            browser = self._setup_browser(method, args)
            channel_id = args.get("channel_id")
            if channel_id is not None and (not isinstance(channel_id, str) or not channel_id):
                raise ValueError("channel_id must be a non-empty string or null")
        else:
            raise ValueError("method must be headers, browser, or cookies_file")

        async with self._auth_lock:
            if self.auth.is_authenticated() and args.get("replace") is not True:
                raise ValueError(
                    "auth_setup requires replace: true to replace existing credentials"
                )
            try:
                if method == "headers":
                    await asyncio.to_thread(
                        self.auth.setup_from_headers, headers, require_verified=True
                    )
                else:
                    saved, code = await asyncio.to_thread(
                        self.auth.setup_from_source,
                        method,
                        browser=browser,
                        slot=slot,
                        expected_channel_id=channel_id,
                        diagnose=True,
                    )
                    if not saved:
                        raise AuthError(
                            code or "verification_failed",
                            "Could not verify or save the YouTube Music session. Check the sign-in and selected account.",
                        )
            except AuthError:
                raise
            except Exception:
                raise AuthError(
                    "setup_failed",
                    "Could not verify or save the YouTube Music session. Check the sign-in and selected account.",
                ) from None
            await self._session_changed()
        return {"configured": True, "valid": True}

    async def _logout(self, args: dict[str, Any]) -> dict:
        if args.get("confirm") is not True:
            raise ValueError("auth_logout requires confirm: true")
        async with self._auth_lock:
            try:
                await asyncio.to_thread(self.auth.logout)
            except (OSError, RuntimeError):
                raise RuntimeError("Could not clear the saved YouTube Music session") from None
            await self._session_changed()
        return {"configured": False, "valid": None}

    async def _session_changed(self) -> None:
        self.music.reset_client()
        if self._on_session_change is not None:
            await self._on_session_change()

    async def _spotify_preview(self, url: Any) -> dict:
        from paraelio_backend.services import spotify_import

        if not isinstance(url, str) or not re.fullmatch(
            r"https?://open\.spotify\.com/(?:playlist|album)/[A-Za-z0-9]+/?(?:\?[^#\s]*)?(?:#[^\s]*)?",
            url,
        ):
            raise ValueError("url must be a public Spotify playlist or album URL")
        if not spotify_import._HAS_SPOTIFY_DEPS:
            raise RuntimeError("Spotify preview requires the spotify extra")
        name, tracks = await asyncio.to_thread(spotify_import.extract_spotify_tracks, url)
        # Resolve a client once, then preserve source order while matching in parallel.
        matches = await asyncio.to_thread(
            spotify_import.match_tracks, self.music.client, tracks, None
        )
        return {
            "title": name,
            "tracks": [
                {
                    "source": match.spotify_track,
                    "match": match.match_type.value,
                    "candidates": match.candidates,
                    "selected_video_id": (match.selected or {}).get("videoId"),
                }
                for match in matches
            ],
        }
