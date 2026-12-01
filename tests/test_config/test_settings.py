"""Tests for Settings TOML serialization, atomic writes, and load behavior."""

from __future__ import annotations

import sys

import pytest

if sys.version_info >= (3, 11):
    import tomllib
else:
    # Python 3.10 backport via PyPI
    import tomli as tomllib  # pyright: ignore[reportMissingImports]

from muse_backend.config.settings import Settings


class TestDefaultValues:
    def test_defaults(self):
        s = Settings()
        assert s.general.region == "ZZ"
        assert s.playback.audio_quality == "high"
        assert s.playback.default_volume == 80
        assert s.playback.autoplay is True
        assert s.search.default_mode == "music"
        assert s.yt_dlp.use_session_cookies is False
        assert s.yt_dlp.cookie_browser == ""
        assert s.cache.enabled is True
        assert s.cache.max_size_mb == 1024
        assert s.mpris.enabled is True


def test_settings_migrates_legacy_region(tmp_config_dir):
    config_file = tmp_config_dir / "config.toml"
    config_file.write_text('[ui]\nregion = "BR"\ntheme = "old"\n', encoding="utf-8")
    s = Settings.load(config_file)
    assert s.general.region == "BR"
    assert '[ui]\nregion = "BR"\ntheme = "old"\n' == config_file.read_text()
    s.save(config_file)
    assert "[ui]" not in config_file.read_text()
    assert Settings.load(config_file).general.region == "BR"


def test_settings_load_respects_cookie_browser(tmp_config_dir):
    """cookie_browser in [yt_dlp] is honoured as the selected cookie source."""
    config_file = tmp_config_dir / "config.toml"
    config_file.write_text('[yt_dlp]\ncookie_browser = "brave"\n', encoding="utf-8")

    s = Settings.load(config_file)

    assert s.yt_dlp.cookie_browser == "brave"


def test_current_region_overrides_legacy_region(tmp_config_dir):
    path = tmp_config_dir / "config.toml"
    path.write_text('[ui]\nregion = "BR"\n[general]\nregion = "US"\n')
    assert Settings.load(path).general.region == "US"


class TestSaveLoadRoundTrip:
    @pytest.mark.parametrize(
        "value",
        [
            "{title}\n{artist}",
            "\r\n\t\b\f",
            "".join(chr(code) for code in range(32)) + "\x7f",
            '"quoted" \\ path \\n literal',
            "Björk 日本語 🎵 \u0085\u2028\u2029",
            '"\n[ui]\ntheme = "unexpected"\n#',
            "",
        ],
    )
    def test_string_values_round_trip_without_reset(self, tmp_path, value):
        path = tmp_path / "config.toml"
        original = Settings()
        original.general.brand_account_id = value
        original.playback.default_volume = 37
        original.save(path)

        # Parse directly too: Settings.load recovers invalid TOML with defaults.
        with path.open("rb") as source:
            assert tomllib.load(source)["general"]["brand_account_id"] == value
        loaded = Settings.load(path)
        assert loaded.general.brand_account_id == value
        assert loaded.playback.default_volume == 37
        assert not path.with_suffix(".toml.bak").exists()

    def test_list_strings_use_the_same_escaping(self):
        from muse_backend.config.settings import _format_toml_value

        values = ["a\nb", "\x00\x7f", '"quoted"', "🎵", "C:\\path"]
        assert tomllib.loads(f"values = {_format_toml_value(values)}")["values"] == values

    def test_round_trip(self, tmp_config_dir):
        path = tmp_config_dir / "config.toml"

        original = Settings()
        original.playback.default_volume = 50
        original.general.region = "BR"
        original.cache.max_size_mb = 2048
        original.save(path)

        loaded = Settings.load(path)
        assert loaded.playback.default_volume == 50
        assert loaded.general.region == "BR"
        assert loaded.cache.max_size_mb == 2048
        # Other defaults preserved.
        assert loaded.playback.audio_quality == "high"

    def test_save_creates_file(self, tmp_config_dir):
        path = tmp_config_dir / "new_config.toml"
        assert not path.exists()
        Settings().save(path)
        assert path.exists()


class TestPartialToml:
    def test_partial_preserves_defaults(self, tmp_config_dir):
        path = tmp_config_dir / "config.toml"
        path.write_text("[playback]\ndefault_volume = 42\n")

        loaded = Settings.load(path)
        assert loaded.playback.default_volume == 42
        # All other fields should be defaults.
        assert loaded.playback.audio_quality == "high"
        assert loaded.general.region == "ZZ"

    def test_missing_file_creates_default(self, tmp_config_dir):
        path = tmp_config_dir / "nonexistent.toml"
        loaded = Settings.load(path)
        assert loaded.playback.default_volume == 80
        assert path.exists()  # Default file should be created.


class TestAtomicWrites:
    """Settings.save must use atomic writes — no partial files left
    on the user's disk if the process is killed mid-write."""

    def test_save_does_not_leave_temp_file_on_success(self, tmp_path):
        config_path = tmp_path / "config.toml"
        s = Settings()
        s.save(config_path)

        # No leftover .tmp file.
        leftover = list(tmp_path.glob("*.tmp"))
        assert leftover == [], f"Atomic write left temp files: {leftover}"

        # The actual config file should exist and be valid TOML.
        assert config_path.exists()
        with open(config_path, "rb") as f:
            data = tomllib.load(f)
        assert "general" in data

    def test_save_uses_replace_not_direct_write(self, tmp_path, monkeypatch):
        """The implementation should call os.replace (atomic) at some
        point during save, not just path.write_text."""
        import os

        config_path = tmp_path / "config.toml"
        replace_calls: list = []
        original_replace = os.replace

        def tracking_replace(src, dst):
            replace_calls.append((str(src), str(dst)))
            original_replace(src, dst)

        monkeypatch.setattr("os.replace", tracking_replace)

        s = Settings()
        s.save(config_path)

        # At least one os.replace into the final config_path.
        targets = [dst for _src, dst in replace_calls]
        assert str(config_path) in targets, (
            f"expected os.replace into {config_path}, got replace calls: {replace_calls}"
        )

    def test_save_falls_back_to_direct_write_when_replace_is_denied(self, tmp_path, monkeypatch):
        """Windows may deny os.replace when config.toml is held by another process."""
        import os

        config_path = tmp_path / "config.toml"
        config_path.write_text("stale", encoding="utf-8")

        def denied_replace(_src, _dst):
            raise PermissionError("access denied")

        monkeypatch.setattr(os, "replace", denied_replace)

        s = Settings()
        s.general.region = "BR"
        s.save(config_path)

        with open(config_path, "rb") as f:
            data = tomllib.load(f)
        assert data["general"]["region"] == "BR"
        assert not config_path.with_suffix(config_path.suffix + ".tmp").exists()
