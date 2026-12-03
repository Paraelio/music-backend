"""Desktop Google OAuth for read-only YouTube playlist access."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
_YOUTUBE_URL = "https://www.googleapis.com/youtube/v3"
_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
_CLIENT_FILE = "google_oauth_client.json"
_TOKEN_FILE = "google_oauth_tokens.json"
_ATTEMPT_TIMEOUT = 180
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")


class GoogleConnectionError(Exception):
    """An error safe to display in an IPC client."""


class _GoogleHTTPError(GoogleConnectionError):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__("Google request failed")
        self.status = status
        self.reason = reason


def _json_request(method: str, url: str, **options: Any) -> dict:
    try:
        with requests.request(method, url, allow_redirects=False, timeout=(4, 6),
                              **options) as response:
            if url == _REVOKE_URL and response.status_code == 200:
                return {}
            try:
                data = response.json()
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            if response.status_code != 200:
                error = data.get("error")
                reason = error if isinstance(error, str) else ""
                if isinstance(error, dict) and isinstance(error.get("errors"), list):
                    reason = next((item.get("reason", "") for item in error["errors"]
                                   if isinstance(item, dict)), "")
                raise _GoogleHTTPError(response.status_code, reason)
            return data
    except requests.RequestException as error:
        raise GoogleConnectionError("Could not connect to Google") from error


def _load_object(path: Path) -> dict:
    try:
        if path.stat().st_size > 16_384:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@dataclass
class _Attempt:
    id: str
    state: str
    verifier: str
    client: dict
    server: asyncio.AbstractServer
    address: str
    timeout: asyncio.TimerHandle | None = None


class GoogleConnection:
    def __init__(self, directory: Path, changed: Callable[[], None]) -> None:
        self._directory = directory
        self._changed = changed
        self._tokens = _load_object(directory / _TOKEN_FILE)
        self._epoch = 0
        self._attempt: _Attempt | None = None
        self._state = "disconnected"
        self._message = ""
        self._starting = False
        self._revoking = False
        self._closed = False
        self._refresh_lock = asyncio.Lock()
        self._clients: set[asyncio.Task] = set()

    def _client(self) -> dict:
        settings = _load_object(self._directory / _CLIENT_FILE).get("installed")
        if not isinstance(settings, dict):
            return {}
        client_id, secret = settings.get("client_id"), settings.get("client_secret")
        if (isinstance(client_id, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,180}\.apps\.googleusercontent\.com", client_id)
            and isinstance(secret, str) and 1 <= len(secret) <= 300):
            return {"client_id": client_id, "client_secret": secret}
        return {}

    def _connected(self, client: dict) -> bool:
        return bool(client and self._tokens.get("client_id") == client["client_id"]
                    and isinstance(self._tokens.get("refresh_token"), str)
                    and self._tokens["refresh_token"])

    def status(self) -> dict:
        client = self._client()
        state = self._state
        if not client:
            state = "unconfigured"
        elif state in {"connected", "disconnected"}:
            state = "connected" if self._connected(client) else "disconnected"
        return {
            "state": state, "message": self._message,
            "attempt_id": self._attempt.id if self._attempt is not None else None,
            "generation": self._epoch,
        }

    def _set_state(self, state: str, message: str = "") -> None:
        self._state = state
        self._message = message
        self._changed()

    def _stop_listener(self, attempt: _Attempt) -> None:
        attempt.server.close()
        if attempt.timeout is not None:
            attempt.timeout.cancel()

    def _finish(self, attempt: _Attempt, state: str, message: str = "") -> None:
        self._stop_listener(attempt)
        if self._attempt is attempt:
            self._attempt = None
            self._set_state(state, message)

    async def start(self) -> dict:
        client = self._client()
        if not client:
            raise GoogleConnectionError("A Google Desktop OAuth client must be configured")
        if self._closed or self._starting or self._attempt is not None or self._revoking:
            raise GoogleConnectionError("A Google connection change is already in progress")
        if self._connected(client):
            raise GoogleConnectionError("Disconnect the existing Google connection first")

        self._starting = True
        try:
            epoch = self._epoch
            server = await asyncio.start_server(self._callback, host="127.0.0.1", port=0, limit=8192)
            if self._closed or epoch != self._epoch:
                server.close()
                await server.wait_closed()
                raise GoogleConnectionError("The Google connection attempt was cancelled")
            address = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
            attempt = _Attempt(
                secrets.token_urlsafe(16), secrets.token_urlsafe(32), secrets.token_urlsafe(64),
                client, server, address,
            )
            self._attempt = attempt
            attempt.timeout = asyncio.get_running_loop().call_later(
                _ATTEMPT_TIMEOUT, self._finish, attempt, "timed_out"
            )
            self._set_state("awaiting_browser")
        except OSError as error:
            raise GoogleConnectionError("Could not open the local Google consent callback") from error
        finally:
            self._starting = False

        challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest())
        url = _AUTHORIZE_URL + "?" + urlencode({
            "client_id": client["client_id"], "redirect_uri": address, "response_type": "code",
            "scope": _SCOPE, "access_type": "offline", "prompt": "consent",
            "state": attempt.state, "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        })
        return {**self.status(), "authorization_url": url}

    def cancel(self, attempt_id: object) -> dict:
        attempt = self._attempt
        if attempt is not None and attempt.id == attempt_id:
            self._finish(attempt, "cancelled")
        return self.status()

    async def _callback(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is None or len(self._clients) >= 8:
            writer.close()
            return
        self._clients.add(task)
        try:
            await self._receive_callback(reader, writer)
        except (OSError, TimeoutError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            self._clients.discard(task)
            writer.close()

    async def _receive_callback(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=3)
        lines = raw.decode("ascii").split("\r\n")
        verb, target, version = lines[0].split(" ")
        hosts = [line.split(":", 1)[1].strip() for line in lines[1:]
                 if line.lower().startswith("host:")]
        attempt = self._attempt
        parsed = urlsplit(target)
        values = parse_qs(parsed.query, max_num_fields=20)
        states = values.get("state", [])
        valid = (
            self._state == "awaiting_browser" and attempt is not None and verb == "GET"
            and version in {"HTTP/1.0", "HTTP/1.1"} and not parsed.netloc
            and not parsed.scheme and parsed.path == "/" and len(states) == 1
            and secrets.compare_digest(states[0].encode(), attempt.state.encode())
            and hosts == [urlsplit(attempt.address).netloc]
        )
        if not valid or attempt is None:
            await self._respond(writer, False)
            return
        self._stop_listener(attempt)
        codes = values.get("code", [])
        if len(codes) != 1 or not 1 <= len(codes[0]) <= 4096 or "error" in values:
            self._finish(attempt, "denied" if "error" in values else "error")
            await self._respond(writer, False)
            return
        self._set_state("exchanging")
        try:
            await self._respond(writer, True)
        except OSError:
            pass
        await self._exchange(attempt, codes[0])

    @staticmethod
    async def _respond(writer: asyncio.StreamWriter, accepted: bool) -> None:
        body = (b"You can close this tab and return to QuickMusic."
                if accepted else b"Google connection was not completed. Return to QuickMusic.")
        status = b"200 OK" if accepted else b"400 Bad Request"
        writer.write(b"HTTP/1.1 " + status + b"\r\nConnection: close\r\n"
                     b"Content-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\n"
                     b"Referrer-Policy: no-referrer\r\nContent-Length: "
                     + str(len(body)).encode() + b"\r\n\r\n" + body)
        try:
            await asyncio.wait_for(writer.drain(), timeout=1)
        finally:
            writer.close()

    async def _exchange(self, attempt: _Attempt, code: str) -> None:
        try:
            data = await asyncio.to_thread(_json_request, "POST", _TOKEN_URL, data={
                **attempt.client, "code": code, "code_verifier": attempt.verifier,
                "grant_type": "authorization_code", "redirect_uri": attempt.address,
            })
            if self._attempt is not attempt:
                return
            self._save_tokens(attempt.client, data)
            self._epoch += 1
            self._finish(attempt, "connected")
        except GoogleConnectionError as error:
            if self._attempt is attempt:
                self._finish(attempt, "error", str(error))

    def _save_tokens(self, client: dict, data: dict, previous: str = "") -> str:
        access = data.get("access_token")
        refresh = data.get("refresh_token", previous)
        expiry = data.get("expires_in")
        scopes = data.get("scope", _SCOPE)
        if (not isinstance(access, str) or not access or not isinstance(refresh, str) or not refresh
            or type(expiry) is not int or not 0 < expiry <= 86400
            or not isinstance(scopes, str) or set(scopes.split()) != {_SCOPE}):
            raise GoogleConnectionError("Google did not grant persistent read-only access")
        record = {
            "client_id": client["client_id"], "access_token": access, "refresh_token": refresh,
            "expires_at": time.time() + expiry,
        }
        temporary = None
        try:
            self._directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._directory,
                                             prefix=".google-tokens-", delete=False) as output:
                temporary = Path(output.name)
                json.dump(record, output)
            temporary.replace(self._directory / _TOKEN_FILE)
        except OSError as error:
            raise GoogleConnectionError("Could not store the Google connection locally") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self._tokens = record
        return access

    def _forget_tokens(self) -> None:
        try:
            (self._directory / _TOKEN_FILE).unlink(missing_ok=True)
        except OSError as error:
            raise GoogleConnectionError("Could not remove the stored Google connection") from error
        self._tokens = {}
        self._epoch += 1

    async def disconnect(self) -> dict:
        if self._revoking:
            raise GoogleConnectionError("Google disconnect is already in progress")
        attempt = self._attempt
        if attempt is not None:
            self._finish(attempt, "cancelled")
        token = self._tokens.get("refresh_token")
        self._forget_tokens()
        self._set_state("disconnected")
        if not isinstance(token, str) or not token:
            return {**self.status(), "revoked": None}
        self._revoking = True
        try:
            await asyncio.to_thread(_json_request, "POST", _REVOKE_URL, data={"token": token})
        except GoogleConnectionError:
            return {**self.status(), "revoked": False}
        finally:
            self._revoking = False
        return {**self.status(), "revoked": True}

    async def _access_token(self, epoch: int, rejected: str = "") -> str:
        async with self._refresh_lock:
            client = self._client()
            if epoch != self._epoch or not self._connected(client):
                raise GoogleConnectionError("Connect Google before reading YouTube playlists")
            token, expires = self._tokens.get("access_token"), self._tokens.get("expires_at")
            if (isinstance(token, str) and token != rejected and type(expires) in (float, int)
                and expires > time.time() + 45):
                return token
            refresh = self._tokens["refresh_token"]
            try:
                response = await asyncio.to_thread(_json_request, "POST", _TOKEN_URL, data={
                    **client, "refresh_token": refresh, "grant_type": "refresh_token",
                })
            except _GoogleHTTPError as error:
                if epoch == self._epoch and error.reason == "invalid_grant":
                    self._forget_tokens()
                    self._set_state("expired")
                    raise GoogleConnectionError("Google access expired; reconnect the account") from error
                raise
            if epoch != self._epoch or client != self._client():
                raise GoogleConnectionError("Google connection changed")
            return self._save_tokens(client, response, refresh)

    async def playlists(self, args: dict, *, items: bool = False) -> dict:
        page = args.get("page_token", "")
        size = args.get("page_size", 25)
        if not isinstance(page, str) or len(page) > 512 or type(size) is not int or not 1 <= size <= 50:
            raise GoogleConnectionError("Invalid playlist pagination")
        params = {"part": "snippet", "maxResults": size}
        if page:
            params["pageToken"] = page
        if items:
            playlist = args.get("playlist_id")
            if not isinstance(playlist, str) or _IDENTIFIER.fullmatch(playlist) is None:
                raise GoogleConnectionError("A valid YouTube playlist ID is required")
            params["playlistId"] = playlist
        else:
            params["mine"] = "true"
        resource = "playlistItems" if items else "playlists"
        epoch = self._epoch
        client = self._client()
        token = await self._access_token(epoch)
        try:
            try:
                result = await self._read(resource, params, token)
            except _GoogleHTTPError as error:
                if error.status != 401:
                    raise
                token = await self._access_token(epoch, rejected=token)
                result = await self._read(resource, params, token)
        except _GoogleHTTPError as error:
            if error.status == 429 or error.reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}:
                raise GoogleConnectionError("YouTube playlist quota exceeded") from error
            if error.reason in {"youtubeSignupRequired", "channelNotFound"}:
                raise GoogleConnectionError("The Google account has no accessible YouTube channel") from error
            if error.status in {403, 404}:
                raise GoogleConnectionError("YouTube playlist data is unavailable for this account") from error
            raise
        if epoch != self._epoch or client != self._client():
            raise GoogleConnectionError("Google connection changed")
        return _playlist_page(result, items)

    @staticmethod
    async def _read(resource: str, params: dict, token: str) -> dict:
        return await asyncio.to_thread(
            _json_request, "GET", f"{_YOUTUBE_URL}/{resource}",
            params=params, headers={"Authorization": f"Bearer {token}"},
        )

    async def close(self) -> None:
        self._closed = True
        attempt = self._attempt
        if attempt is not None:
            self._finish(attempt, "cancelled")
        tasks = list(self._clients)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _playlist_page(result: dict, items: bool) -> dict:
    entries = result.get("items", [])
    if not isinstance(entries, list):
        raise GoogleConnectionError("YouTube returned an invalid playlist list")
    records = []
    for item in entries[:50]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        snippet = item.get("snippet")
        if not isinstance(snippet, dict):
            continue
        title = snippet.get("title")
        entry = {"id": item["id"][:128], "title": title[:300] if isinstance(title, str) else ""}
        if items:
            resource = snippet.get("resourceId")
            video_id = resource.get("videoId") if isinstance(resource, dict) else None
            entry["video_id"] = video_id if isinstance(video_id, str) and _IDENTIFIER.fullmatch(video_id) else None
            entry["unavailable"] = entry["video_id"] is None or entry["title"] in {
                "Deleted video", "Private video"
            } and not snippet.get("videoOwnerChannelId")
        records.append(entry)
    next_page = result.get("nextPageToken")
    return {"items": records, "next_page_token": next_page if isinstance(next_page, str) else None}
