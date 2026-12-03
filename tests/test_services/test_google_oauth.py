"""Real loopback callbacks with simulated Google OAuth and YouTube endpoints."""

import asyncio
import base64
import hashlib
import json
import stat
from threading import Event
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from muse_backend.services import google_oauth
from muse_backend.services.google_oauth import GoogleConnection, GoogleConnectionError


@pytest.fixture
def config(tmp_path):
    (tmp_path / "google_oauth_client.json").write_text(json.dumps({"installed": {
        "client_id": "desktop.apps.googleusercontent.com", "client_secret": "fixture-client",
    }}))
    return tmp_path


def token_response(**overrides):
    return {"access_token": "fixture-access", "refresh_token": "fixture-refresh",
            "expires_in": 3600} | overrides


async def callback(start, **params):
    google = urlsplit(start["authorization_url"])
    query = parse_qs(google.query)
    redirect = urlsplit(query["redirect_uri"][0])
    params.setdefault("state", query["state"][0])
    reader, writer = await asyncio.open_connection(redirect.hostname, redirect.port)
    writer.write(f"GET /?{urlencode(params)} HTTP/1.1\r\nHost: {redirect.netloc}\r\n\r\n".encode())
    await writer.drain()
    try:
        return await reader.read()
    finally:
        writer.close()
        await writer.wait_closed()


async def state_is(service, desired):
    for _ in range(100):
        status = service.status()
        if status["state"] == desired:
            return status
        await asyncio.sleep(.01)
    pytest.fail(f"Expected Google state {desired}, got {service.status()['state']}")


async def test_google_grant_pkce_restart_playlist_and_disconnect(config, monkeypatch):
    calls = []

    def http(method, url, **options):
        calls.append((method, url, options))
        if url == google_oauth._TOKEN_URL:
            return token_response()
        if url == google_oauth._REVOKE_URL:
            return {}
        if url.endswith("/playlistItems"):
            return {"items": [{"id": "item", "snippet": {
                "title": "Deleted video", "resourceId": {"videoId": "old"},
            }}]}
        return {"items": [{"id": "PL-example", "snippet": {"title": "Playlist"}}],
                "nextPageToken": "page2"}

    monkeypatch.setattr(google_oauth, "_json_request", http)
    service = GoogleConnection(config, lambda: None)
    try:
        started = await service.start()
        params = parse_qs(urlsplit(started["authorization_url"]).query)
        assert params["scope"] == [google_oauth._SCOPE]
        assert params["code_challenge_method"] == ["S256"]
        assert "client_secret" not in params
        assert not calls
        assert b"400 Bad Request" in await callback(started, state="wrong", code="fixture-code")
        assert service.status()["state"] == "awaiting_browser"
        assert b"200 OK" in await callback(started, code="fixture-code")
        await state_is(service, "connected")
        with pytest.raises(OSError):
            await callback(started, code="replay")

        sent = calls[0][2]["data"]
        decoded = hashlib.sha256(sent["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(decoded).decode().rstrip("=") == params["code_challenge"][0]
        assert sent["redirect_uri"] == params["redirect_uri"][0]
        assert not any(secret in json.dumps(service.status())
                       for secret in ("fixture-access", "fixture-refresh", "fixture-client"))
    finally:
        await service.close()

    path = config / "google_oauth_tokens.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    restarted = GoogleConnection(config, lambda: None)
    try:
        assert restarted.status()["state"] == "connected"
        page = await restarted.playlists({"page_size": 2, "page_token": "first"})
        assert page["next_page_token"] == "page2"
        assert calls[-1][2]["params"] == {"part": "snippet", "maxResults": 2,
                                         "pageToken": "first", "mine": "true"}
        items = await restarted.playlists({"playlist_id": "PL-example"}, items=True)
        assert items["items"][0]["unavailable"] is True
        result = await restarted.disconnect()
        assert result["state"] == "disconnected" and result["revoked"] is True
        assert not path.exists()
    finally:
        await restarted.close()


async def test_denial_timeout_and_shutdown(config, monkeypatch):
    service = GoogleConnection(config, lambda: None)
    started = await service.start()
    assert b"400 Bad Request" in await callback(started, error="access_denied")
    await state_is(service, "denied")

    monkeypatch.setattr(google_oauth, "_ATTEMPT_TIMEOUT", .01)
    started = await service.start()
    await state_is(service, "timed_out")
    with pytest.raises(OSError):
        await callback(started, code="late")

    monkeypatch.setattr(google_oauth, "_ATTEMPT_TIMEOUT", 180)
    started = await service.start()
    await service.close()
    with pytest.raises(OSError):
        await callback(started, code="closed")


async def test_cancel_during_exchange_discards_the_token(config, monkeypatch):
    arrived = Event()
    release = Event()

    def exchange(*_args, **_kwargs):
        arrived.set()
        release.wait(timeout=3)
        return token_response()

    monkeypatch.setattr(google_oauth, "_json_request", exchange)
    service = GoogleConnection(config, lambda: None)
    try:
        started = await service.start()
        await callback(started, code="fixture-code")
        assert await asyncio.to_thread(arrived.wait, 2)
        assert service.cancel("another-attempt")["state"] == "exchanging"
        assert service.cancel(started["attempt_id"])["state"] == "cancelled"
        release.set()
        await asyncio.gather(*service._clients)
        assert not (config / "google_oauth_tokens.json").exists()
    finally:
        release.set()
        await service.close()


async def test_refresh_retry_quota_and_revocation_errors(config, monkeypatch):
    reads = []
    refreshes = []

    def http(method, url, **options):
        if url == google_oauth._REVOKE_URL:
            raise GoogleConnectionError("Unavailable")
        if method == "POST":
            refreshes.append(options["data"]["grant_type"])
            return token_response(access_token="new-fixture")
        reads.append(options["headers"]["Authorization"])
        if len(reads) == 1:
            raise google_oauth._GoogleHTTPError(401, "authError")
        if len(reads) == 2:
            return {"items": []}
        raise google_oauth._GoogleHTTPError(403, "quotaExceeded")

    monkeypatch.setattr(google_oauth, "_json_request", http)
    service = GoogleConnection(config, lambda: None)
    service._save_tokens(service._client(), token_response())
    assert await service.playlists({}) == {"items": [], "next_page_token": None}
    assert refreshes == ["refresh_token"]
    assert reads == ["Bearer fixture-access", "Bearer new-fixture"]
    with pytest.raises(GoogleConnectionError, match="quota"):
        await service.playlists({})
    with pytest.raises(GoogleConnectionError, match="pagination"):
        await service.playlists({"page_size": True})
    assert (await service.disconnect())["revoked"] is False
    assert service.status()["state"] == "disconnected"
    assert not (config / "google_oauth_tokens.json").exists()


async def test_disconnect_cannot_be_undone_by_inflight_refresh(config, monkeypatch):
    waiting = Event()
    release = Event()

    def http(method, url, **options):
        if url == google_oauth._REVOKE_URL:
            return {}
        waiting.set()
        release.wait(timeout=3)
        return token_response(access_token="late")

    monkeypatch.setattr(google_oauth, "_json_request", http)
    service = GoogleConnection(config, lambda: None)
    service._save_tokens(service._client(), token_response(expires_in=1))
    read = asyncio.create_task(service.playlists({}))
    try:
        assert await asyncio.to_thread(waiting.wait, 2)
        assert (await service.disconnect())["revoked"] is True
        release.set()
        with pytest.raises(GoogleConnectionError, match="connection changed"):
            await read
        assert not (config / "google_oauth_tokens.json").exists()
        assert service.status()["state"] == "disconnected"
    finally:
        release.set()
        await service.close()


async def test_revoked_refresh_token_requires_reconnect(config, monkeypatch):
    def revoked(*_args, **_kwargs):
        raise google_oauth._GoogleHTTPError(400, "invalid_grant")

    monkeypatch.setattr(google_oauth, "_json_request", revoked)
    service = GoogleConnection(config, lambda: None)
    service._save_tokens(service._client(), token_response(expires_in=1))

    with pytest.raises(GoogleConnectionError, match="reconnect"):
        await service.playlists({})
    assert service.status()["state"] == "expired"
    assert not (config / "google_oauth_tokens.json").exists()
