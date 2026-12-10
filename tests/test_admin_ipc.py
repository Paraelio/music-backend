"""Administrative IPC behavior that needs no external accounts."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import requests

from paraelio_backend.admin_ipc import AdminCommands, AuthError
from paraelio_backend.config.settings import Settings
from paraelio_backend.local_operations import config_get, config_update
from paraelio_backend.services import spotify_import
from paraelio_backend.services.auth import SUPPORTED_BROWSERS


@pytest.mark.parametrize(
    ("configured", "verification", "valid", "status"),
    [
        (False, None, None, "absent"),
        (True, "valid", True, "valid"),
        (True, "expired", False, "expired"),
        (True, "verification_error", None, "verification_error"),
        (True, requests.ConnectionError("private request"), None, "network_error"),
        (True, requests.Timeout("private request"), None, "network_error"),
    ],
)
async def test_auth_status_preserves_default_shape_and_classifies_verified_session(
    configured, verification, valid, status
):
    auth = Mock()
    auth.is_authenticated.return_value = configured
    if isinstance(verification, Exception):
        auth.verify_session.side_effect = verification
    else:
        auth.verify_session.return_value = verification
    commands = AdminCommands(auth, Mock(), Settings(), None)
    browsers = list(SUPPORTED_BROWSERS)
    assert await commands.handle("auth_status", {}) == {
        "configured": configured, "valid": None, "browsers": browsers,
    }
    auth.verify_session.assert_not_called()
    assert await commands.handle("auth_status", {"verify": True}) == {
        "configured": configured, "valid": valid, "status": status, "browsers": browsers,
    }
    assert auth.verify_session.call_count == int(configured)


async def test_logout_requires_confirmation_and_clears_runtime_state():
    auth, music, changed = Mock(), Mock(), AsyncMock()
    commands = AdminCommands(auth, music, Settings(), None, on_session_change=changed)
    with pytest.raises(ValueError, match="confirm"):
        await commands.handle("auth_logout", {"confirm": 1})
    auth.logout.assert_not_called()
    auth.logout.side_effect = OSError("private session details")
    with pytest.raises(RuntimeError, match="^Could not clear the saved YouTube Music session$"):
        await commands.handle("auth_logout", {"confirm": True})
    music.reset_client.assert_not_called()
    changed.assert_not_awaited()
    auth.logout.side_effect = None
    assert await commands.handle("auth_logout", {"confirm": True}) == {
        "configured": False, "valid": None,
    }
    music.reset_client.assert_called_once()
    changed.assert_awaited_once()


async def test_auth_setup_requires_confirmation_and_never_returns_credentials():
    auth = Mock()
    auth.is_authenticated.return_value = True
    music = Mock()
    commands = AdminCommands(auth, music, Settings(), None)
    request = {"method": "headers", "headers": "example"}
    with pytest.raises(ValueError, match="replace"):
        await commands.handle("auth_setup", request)
    auth.setup_from_headers.assert_not_called()
    request["replace"] = True
    auth.setup_from_headers.side_effect = RuntimeError("example secret")
    with pytest.raises(RuntimeError, match="Could not verify or save") as failure:
        await commands.handle("auth_setup", request)
    assert "secret" not in str(failure.value)
    music.reset_client.assert_not_called()

    auth.setup_from_headers.side_effect = None
    assert await commands.handle("auth_setup", request) == {"configured": True, "valid": True}
    auth.setup_from_headers.assert_called_with("example", require_verified=True)
    music.reset_client.assert_called_once()


async def test_auth_account_picker_uses_verified_selection():
    accounts = [{"slot": 2, "name": "Account", "handle": "@account", "channel_id": "channel"}]
    auth = Mock()
    auth.is_authenticated.return_value = False
    auth.list_setup_accounts.return_value = accounts
    auth.setup_from_source.return_value = (True, None)
    commands = AdminCommands(auth, Mock(), Settings(), None)
    source = {"method": "browser", "browser": "firefox"}
    assert await commands.handle("auth_accounts", source) == accounts
    auth.setup_from_source.assert_not_called()
    await commands.handle("auth_setup", {**source, "slot": 2, "channel_id": "channel"})
    auth.setup_from_source.assert_called_once_with(
        "browser", browser="firefox", slot=2, expected_channel_id="channel", diagnose=True
    )


async def test_auth_accounts_reports_diagnostics_and_typed_failures():
    auth = Mock()
    auth.is_authenticated.return_value = False
    auth.supports_browser.side_effect = lambda browser: browser in SUPPORTED_BROWSERS
    auth.list_setup_accounts.return_value = {"accounts": [], "outcome": "no_session"}
    commands = AdminCommands(auth, Mock(), Settings(), None)
    source = {"method": "browser", "browser": "firefox", "diagnostics": True}
    assert await commands.handle("auth_accounts", source) == {
        "accounts": [], "outcome": "no_session",
    }
    auth.list_setup_accounts.assert_called_once_with(
        "browser", browser="firefox", slots=10, diagnostics=True
    )

    with pytest.raises(AuthError) as unsupported:
        await commands.handle("auth_accounts", {"method": "browser", "browser": "unknown"})
    assert unsupported.value.code == "unsupported_browser"

    auth.list_setup_accounts.side_effect = OSError("private profile path")
    with pytest.raises(AuthError) as extraction:
        await commands.handle("auth_accounts", {"method": "browser", "browser": "firefox"})
    assert extraction.value.code == "extraction_failed"
    assert "private" not in str(extraction.value)


async def test_auth_setup_reports_failure_codes_without_details():
    auth = Mock()
    auth.is_authenticated.return_value = False
    commands = AdminCommands(auth, Mock(), Settings(), None)
    source = {"method": "browser", "browser": "firefox", "slot": 0}

    auth.setup_from_source.return_value = (False, "no_session")
    with pytest.raises(AuthError) as no_session:
        await commands.handle("auth_setup", source)
    assert no_session.value.code == "no_session"

    auth.setup_from_source.return_value = (False, "channel_mismatch")
    with pytest.raises(AuthError) as mismatch:
        await commands.handle("auth_setup", source)
    assert mismatch.value.code == "channel_mismatch"

    auth.setup_from_source.side_effect = RuntimeError("private cookie value")
    with pytest.raises(AuthError) as unexpected:
        await commands.handle("auth_setup", source)
    assert unexpected.value.code == "setup_failed"
    assert "private" not in str(unexpected.value)


def test_config_patches_validate_before_saving_and_do_not_return_secrets(tmp_path):
    config = tmp_path / "config.toml"
    config_update({"lastfm": {"api_secret": "private"}, "playback": {"autoplay": False}}, config)
    before = config.read_bytes()
    with pytest.raises(ValueError, match="invalid value"):
        config_update({"playback": {"autoplay": True, "default_volume": "wrong"}}, config)
    assert config.read_bytes() == before
    values = config_get(config)["settings"]
    assert values["playback"]["autoplay"] is False
    assert "api_secret" not in values["lastfm"]
    assert Settings.load(config).lastfm.api_secret == "private"


async def test_spotify_preview_is_read_only_and_import_uses_selected_ids(monkeypatch):
    music = Mock(create_playlist=AsyncMock(return_value=("success", "playlist-id")))
    commands = AdminCommands(Mock(), music, Settings(), None)
    monkeypatch.setattr(spotify_import, "_HAS_SPOTIFY_DEPS", True)
    source = {"name": "Song"}
    candidates = [{"videoId": "abcdefghijk"}]
    match = SimpleNamespace(
        spotify_track=source,
        match_type=spotify_import.MatchType.EXACT,
        candidates=candidates,
        selected=candidates[0],
    )
    monkeypatch.setattr(spotify_import, "extract_spotify_tracks", lambda _: ("List", [source]))
    monkeypatch.setattr(spotify_import, "match_tracks", lambda *_: [match])
    result = await commands.handle("spotify_preview", {"url": "https://open.spotify.com/album/123"})
    assert result["tracks"][0]["selected_video_id"] == "abcdefghijk"
    music.create_playlist.assert_not_awaited()
    result = await commands.handle("spotify_import", {"title": "Mine", "video_ids": ["abcdefghijk"]})
    assert result == {"playlist_id": "playlist-id"}
    music.create_playlist.assert_awaited_once_with("Mine", "", video_ids=["abcdefghijk"])
