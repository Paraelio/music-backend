"""Tests for paraelio_backend.services.auth."""

import hashlib
import json
from unittest.mock import MagicMock

import pytest

from paraelio_backend.services import auth
from paraelio_backend.services.auth import AuthManager, _normalize_raw_headers, _SessionOwner


class TestAutoRefresh:
    def test_reuses_cookies_found_during_browser_detection(self, tmp_path, monkeypatch):
        auth_file = tmp_path / "auth.json"
        auth_bytes = b'{"cookie": "SAPISID=x", "x-goog-authuser": "0"}'
        auth_file.write_bytes(auth_bytes)
        manager = AuthManager(config_dir=tmp_path, auth_file=auth_file)
        cookies = [MagicMock()]
        jar = [MagicMock(), MagicMock()]
        detect = MagicMock(return_value=("brave", cookies, jar))
        save = MagicMock(return_value=True)
        monkeypatch.setattr(manager, "_detect_browser", detect)
        monkeypatch.setattr(manager, "_save_youtube_cookies", save)

        assert manager.try_auto_refresh()

        detect.assert_called_once_with()
        # The snapshot taken at entry (no record → no identity) is what the
        # browser source commits against.
        save.assert_called_once_with(
            cookies,
            stream_jar=jar,
            expected_channel_id=None,
            recorded=None,
            owner=_SessionOwner(hashlib.sha256(auth_bytes).hexdigest(), None),
        )

    def test_refresh_without_a_saved_session_is_refused_before_detection(
        self, tmp_path, monkeypatch
    ):
        manager = AuthManager(config_dir=tmp_path, auth_file=tmp_path / "auth.json")
        detect = MagicMock(return_value=("brave", [MagicMock()], [MagicMock()]))
        monkeypatch.setattr(manager, "_detect_browser", detect)

        assert manager.try_auto_refresh() is False
        detect.assert_not_called()

    def test_silent_refresh_refuses_without_recorded_identity(self, tmp_path, monkeypatch, capsys):
        """No account.json (a session set up before identities were recorded):
        renewal is refused before any account is probed — see
        test_auth_identity.py for the full matrix."""
        auth_file = tmp_path / "auth.json"
        auth_file.write_text(json.dumps({"x-goog-authuser": "2"}))
        probed: list[int] = []

        class Cookie:
            name = "__Secure-3PAPISID"
            value = "test"

        def fake_youtube_music(path):
            probed.append(int(json.loads(open(path).read())["x-goog-authuser"]))
            return MagicMock()

        monkeypatch.setattr("paraelio_backend.services.auth.YTMusic", fake_youtube_music)
        manager = AuthManager(config_dir=tmp_path, auth_file=auth_file)

        assert manager._save_youtube_cookies([Cookie()]) is False
        assert probed == []
        assert json.loads(auth_file.read_text())["x-goog-authuser"] == "2"
        assert capsys.readouterr().out == ""


class TestStandardFormat:
    """Standard 'Name: Value' per line (Firefox / older Chrome)."""

    def test_standard_headers_preserved(self):
        raw = "cookie: abc=123\nauthorization: Bearer xyz"
        result = _normalize_raw_headers(raw)
        assert "cookie: abc=123" in result
        assert "authorization: Bearer xyz" in result

    def test_pseudo_headers_stripped(self):
        raw = (
            ":authority: music.youtube.com\n"
            ":method: POST\n"
            ":path: /youtubei/v1/browse\n"
            ":scheme: https\n"
            "cookie: abc=123\n"
            "authorization: Bearer xyz"
        )
        result = _normalize_raw_headers(raw)
        assert ":authority" not in result
        assert ":method" not in result
        assert ":path" not in result
        assert ":scheme" not in result
        assert "cookie: abc=123" in result
        assert "authorization: Bearer xyz" in result


class TestAlternatingLines:
    """Chrome 'Copy request headers' alternating name/value lines."""

    def test_alternating_lines_paired(self):
        raw = "cookie\nabc=123\nauthorization\nBearer xyz"
        result = _normalize_raw_headers(raw)
        assert "cookie: abc=123" in result
        assert "authorization: Bearer xyz" in result

    def test_pseudo_headers_stripped_in_alternating(self):
        raw = (
            ":authority\nmusic.youtube.com\n:method\nPOST\ncookie\nabc=123\nuser-agent\nMozilla/5.0"
        )
        result = _normalize_raw_headers(raw)
        assert ":authority" not in result
        assert ":method" not in result
        assert "cookie: abc=123" in result
        assert "user-agent: Mozilla/5.0" in result


class TestEscapeSeparated:
    """Terminal paste with ^[E separators (single line)."""

    def test_caret_escape_separated(self):
        raw = "cookie^[Eabc=123^[Eauthorization^[EBearer xyz"
        result = _normalize_raw_headers(raw)
        assert "cookie: abc=123" in result
        assert "authorization: Bearer xyz" in result

    def test_pseudo_headers_stripped_in_escape_format(self):
        raw = ":authority^[Emusic.youtube.com^[Ecookie^[Eabc=123"
        result = _normalize_raw_headers(raw)
        assert ":authority" not in result
        assert "cookie: abc=123" in result


class TestEdgeCases:
    def test_empty_input_returns_empty(self):
        assert _normalize_raw_headers("") == ""

    def test_single_standard_header(self):
        result = _normalize_raw_headers("cookie: session=abc")
        assert result == "cookie: session=abc"

    def test_whitespace_only_returns_empty(self):
        assert _normalize_raw_headers("   \n   \n  ") == ""


class TestChromeDecodedBlock:
    """Chrome annotates x-client-data with a multi-line decoded protobuf.

    The block spans an odd number of lines, so before it was stripped it
    shifted the alternating name/value pairing of every header after it and
    ``x-goog-authuser`` — required by ytmusicapi — was parsed as a value.
    """

    # Name, value, then the annotation Chrome appends underneath it.
    DECODED = (
        "x-client-data\n"
        "CIm2yQEIprbJAQipncoBCMiWywEI\n"
        "Decoded:\n"
        "message ClientVariations {\n"
        "  // Active Google-visible variation IDs on this client. These are reported for\n"
        "  // analysis, but do not directly affect any server-side behavior.\n"
        "  repeated int32 variation_id = [3300105, 3300134];\n"
        "  repeated int32 trigger_variation_id = [101003180];\n"
        "}"
    )

    def test_authuser_survives_decoded_block(self):
        raw = f"cookie\nabc=123\n{self.DECODED}\nx-goog-authuser\n0\nx-origin\nhttps://music.youtube.com"
        result = _normalize_raw_headers(raw)
        assert "x-goog-authuser: 0" in result
        assert "cookie: abc=123" in result
        assert "x-origin: https://music.youtube.com" in result

    def test_decoded_body_not_emitted_as_headers(self):
        raw = f"cookie\nabc=123\n{self.DECODED}\nx-goog-authuser\n0"
        result = _normalize_raw_headers(raw)
        assert "Decoded" not in result
        assert "ClientVariations" not in result
        assert "variation_id" not in result
        assert "x-client-data: CIm2yQEIprbJAQipncoBCMiWywEI" in result

    def test_decoded_block_in_standard_format(self):
        raw = (
            "cookie: abc=123\n"
            "x-client-data: CIm2yQEIprbJAQipncoBCMiWywEI\n"
            "Decoded:\n"
            "message ClientVariations {\n"
            "  repeated int32 variation_id = [3300105];\n"
            "}\n"
            "x-goog-authuser: 0"
        )
        result = _normalize_raw_headers(raw)
        assert "x-goog-authuser: 0" in result
        assert "ClientVariations" not in result

    def test_multiple_decoded_blocks(self):
        raw = f"cookie\nabc=123\n{self.DECODED}\n{self.DECODED}\nx-goog-authuser\n0"
        result = _normalize_raw_headers(raw)
        assert "x-goog-authuser: 0" in result
        assert "ClientVariations" not in result

    def test_unterminated_block_keeps_following_headers(self):
        """No closing brace: leave the input alone rather than truncate it."""
        raw = "cookie\nabc=123\nDecoded:\nmessage ClientVariations {\nx-goog-authuser\n0"
        result = _normalize_raw_headers(raw)
        assert "cookie: abc=123" in result
        assert "0" in result

    def test_lone_closing_brace_is_not_a_block(self):
        raw = "cookie\nabc=123\n}\nsomething\nx-goog-authuser\n0"
        result = _normalize_raw_headers(raw)
        assert "cookie: abc=123" in result
        assert "x-goog-authuser: 0" in result


class TestLibreWolf:
    @pytest.fixture(autouse=True)
    def linux_browser_discovery(self, monkeypatch):
        monkeypatch.setattr(auth.sys, "platform", "linux")

    def test_supported_browser(self):
        assert AuthManager.supports_browser("librewolf")

    def test_native_and_flatpak_profile_roots(self, tmp_path, monkeypatch):
        monkeypatch.setattr(auth.Path, "home", lambda: tmp_path)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        flatpak = tmp_path / ".var" / "app" / "io.gitlab.librewolf-community"

        assert auth._librewolf_profile_roots() == [
            tmp_path / ".librewolf",
            tmp_path / "config" / "librewolf" / "librewolf",
            tmp_path / "config" / "librewolf",
            flatpak / ".librewolf",
            flatpak / "config" / "librewolf" / "librewolf",
            flatpak / "config" / "librewolf",
        ]

    @pytest.mark.parametrize("layout", ["native", "flatpak"])
    def test_nested_profile_layout_is_searched(self, tmp_path, monkeypatch, layout):
        monkeypatch.setattr(auth.Path, "home", lambda: tmp_path)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        if layout == "native":
            nested = tmp_path / "config" / "librewolf" / "librewolf"
        else:
            nested = (
                tmp_path
                / ".var"
                / "app"
                / "io.gitlab.librewolf-community"
                / "config"
                / "librewolf"
                / "librewolf"
            )
        profile = nested / "abc123.default"
        profile.mkdir(parents=True)
        (profile / "cookies.sqlite").write_bytes(b"")
        extract = MagicMock(return_value=[])
        monkeypatch.setattr("yt_dlp.cookies.extract_cookies_from_browser", extract)

        assert auth._extract_browser_jar("librewolf") == []
        profiles = [call.kwargs["profile"] for call in extract.call_args_list]
        assert profiles[0] == str(nested)

    def test_signed_in_root_wins_over_stale_root(self, tmp_path, monkeypatch):
        first = tmp_path / "native"
        second = tmp_path / "flatpak"
        first.mkdir()
        second.mkdir()
        monkeypatch.setattr(auth, "_librewolf_profile_roots", lambda: [first, second])
        signed_in = MagicMock(domain=".youtube.com", value="test")
        signed_in.name = "__Secure-3PAPISID"
        signed_in.is_expired.return_value = False
        jar = [signed_in]
        extract = MagicMock(side_effect=[[], jar])
        monkeypatch.setattr("yt_dlp.cookies.extract_cookies_from_browser", extract)

        assert auth._extract_browser_jar("librewolf") is jar
        assert [call.args for call in extract.call_args_list] == [("firefox",), ("firefox",)]
        assert [call.kwargs["profile"] for call in extract.call_args_list] == [
            str(first), str(second)
        ]

    def test_missing_profile_is_reported(self, tmp_path, monkeypatch):
        monkeypatch.setattr(auth, "_librewolf_profile_roots", lambda: [tmp_path / "missing"])
        extract = MagicMock()
        monkeypatch.setattr("yt_dlp.cookies.extract_cookies_from_browser", extract)

        with pytest.raises(FileNotFoundError, match="librewolf"):
            auth._extract_browser_jar("librewolf")
        extract.assert_not_called()

    def test_readable_signed_out_profile_returns_no_accounts(self, tmp_path, monkeypatch):
        monkeypatch.setattr(auth, "_librewolf_profile_roots", lambda: [tmp_path])
        monkeypatch.setattr("yt_dlp.cookies.extract_cookies_from_browser", MagicMock(return_value=[]))
        manager = AuthManager(config_dir=tmp_path, auth_file=tmp_path / "auth.json")

        assert manager.list_setup_accounts("browser", browser="librewolf", slots=1) == []
        assert not (tmp_path / "auth.json").exists()


class TestSetupDiagnostics:
    def test_list_setup_accounts_reports_no_session(self, tmp_path, monkeypatch):
        manager = AuthManager(config_dir=tmp_path, auth_file=tmp_path / "auth.json")
        monkeypatch.setattr(manager, "_get_setup_source", MagicMock(return_value=([], [])))

        assert manager.list_setup_accounts(
            "browser", browser="firefox", slots=1, diagnostics=True
        ) == {"accounts": [], "outcome": "no_session"}

    def test_list_setup_accounts_reports_extraction_failure(self, tmp_path, monkeypatch):
        manager = AuthManager(config_dir=tmp_path, auth_file=tmp_path / "auth.json")
        monkeypatch.setattr(
            manager, "_get_setup_source", MagicMock(side_effect=FileNotFoundError("private"))
        )

        assert manager.list_setup_accounts(
            "browser", browser="firefox", slots=1, diagnostics=True
        ) == {"accounts": [], "outcome": "extraction_failed"}

    def test_list_setup_accounts_reports_found_accounts(self, tmp_path, monkeypatch):
        manager = AuthManager(config_dir=tmp_path, auth_file=tmp_path / "auth.json")
        account = auth._ProbedAccount(slot=0, name="Account", handle="@account", channel_id="c")
        monkeypatch.setattr(manager, "_get_setup_source", MagicMock(return_value=([], [])))
        monkeypatch.setattr(manager, "_cookie_headers", MagicMock(return_value={"cookie": "x"}))
        monkeypatch.setattr(manager, "_probe_payload", MagicMock(return_value=account))

        assert manager.list_setup_accounts(
            "browser", browser="firefox", slots=1, diagnostics=True
        ) == {
            "accounts": [
                {"slot": 0, "name": "Account", "handle": "@account", "channel_id": "c"}
            ],
            "outcome": "ok",
        }

    def test_setup_from_source_reports_failure_codes(self, tmp_path, monkeypatch):
        manager = AuthManager(config_dir=tmp_path, auth_file=tmp_path / "auth.json")
        monkeypatch.setattr(
            manager, "_get_setup_source", MagicMock(side_effect=FileNotFoundError("private"))
        )
        assert manager.setup_from_source(
            "browser", browser="firefox", slot=0, diagnose=True
        ) == (False, "extraction_failed")

        monkeypatch.setattr(manager, "_get_setup_source", MagicMock(return_value=([], [])))
        assert manager.setup_from_source(
            "browser", browser="firefox", slot=0, diagnose=True
        ) == (False, "no_session")

        monkeypatch.setattr(
            manager, "_get_setup_source", MagicMock(side_effect=ValueError("not configured"))
        )
        assert manager.setup_from_source(
            "browser", browser="firefox", slot=0, diagnose=True
        ) == (False, "configuration_error")
