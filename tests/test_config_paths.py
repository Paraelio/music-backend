"""Configuration and cache directories are created on demand."""

import os

from paraelio_backend.config import paths


def test_ensure_dirs_creates_private_directories(tmp_path, monkeypatch):
    config = tmp_path / "config" / "muse-backend"
    cache = tmp_path / "cache" / "muse-backend" / "audio"
    monkeypatch.setattr(paths, "CONFIG_DIR", config)
    monkeypatch.setattr(paths, "CACHE_DIR", cache)
    monkeypatch.setattr(paths, "LOG_DIR", config / "logs")
    monkeypatch.setattr(paths, "CRASH_DIR", config / "crashes")
    monkeypatch.setattr(paths, "_dirs_ensured", False)

    paths.ensure_dirs()

    for directory in (config, cache, config / "logs", config / "crashes"):
        assert directory.is_dir()
        if os.name != "nt":
            assert directory.stat().st_mode & 0o777 == 0o700


def test_linux_layout_respects_absolute_xdg_variables(tmp_path):
    home = tmp_path / "Música 日本語"
    environ = {
        "XDG_CONFIG_HOME": str(tmp_path / "cfg dir"),
        "XDG_CACHE_HOME": str(tmp_path / "cache dir"),
        "XDG_DATA_HOME": str(tmp_path / "data dir"),
        "XDG_RUNTIME_DIR": str(tmp_path / "run"),
    }

    layout = paths.resolve_profile_layout(platform="linux", home=home, environ=environ)

    assert layout.config_dir == tmp_path / "cfg dir" / "muse-backend"
    assert layout.cache_dir == tmp_path / "cache dir" / "muse-backend" / "audio"
    assert layout.cache_db == tmp_path / "cache dir" / "muse-backend" / "cache.db"
    assert layout.offline_dir == tmp_path / "data dir" / "muse-backend" / "downloads"
    assert layout.runtime_dir == tmp_path / "run"
    assert layout.socket_path == tmp_path / "run" / "muse-backend.sock"
    assert layout.legacy_config_dir is None


def test_linux_layout_ignores_relative_and_blank_xdg_variables(tmp_path):
    home = tmp_path / "home"

    layout = paths.resolve_profile_layout(
        platform="linux",
        home=home,
        environ={"XDG_CONFIG_HOME": "relative", "XDG_CACHE_HOME": "", "XDG_DATA_HOME": ""},
    )

    assert layout.config_dir == home / ".config" / "muse-backend"
    assert layout.cache_dir == home / ".cache" / "muse-backend" / "audio"
    assert layout.offline_dir == home / ".local" / "share" / "muse-backend" / "downloads"
    assert layout.socket_path == home / ".config" / "muse-backend" / "muse-backend.sock"


def test_windows_layout_uses_local_profile_and_detects_legacy(tmp_path):
    home = tmp_path / "profile"
    local = tmp_path / "Local AppData"
    roaming = tmp_path / "Roaming AppData"

    layout = paths.resolve_profile_layout(
        platform="win32",
        home=home,
        environ={"LOCALAPPDATA": str(local), "APPDATA": str(roaming)},
    )

    root = local / "muse-backend"
    assert layout.config_dir == root
    assert layout.cache_dir == root / "audio"
    assert layout.cache_db == root / "cache.db"
    assert layout.offline_dir == root / "downloads"
    assert layout.runtime_dir == root / "runtime"
    assert layout.pid_file == root / "muse-backend.pid"
    assert layout.legacy_config_dir == roaming / "muse-backend"


def test_windows_layout_ignores_relative_environment_root(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    monkeypatch.setattr(paths, "_windows_known_folder", lambda: None)

    layout = paths.resolve_profile_layout(
        platform="win32",
        home=home,
        environ={"LOCALAPPDATA": "relative", "APPDATA": "relative"},
    )

    assert layout.config_dir == home / "AppData" / "Local" / "muse-backend"
    assert layout.legacy_config_dir == home / "AppData" / "Roaming" / "muse-backend"


def test_resolution_creates_no_directories(tmp_path):
    home = tmp_path / "fresh"

    layout = paths.resolve_profile_layout(
        platform="linux", home=home, environ={"XDG_CONFIG_HOME": str(tmp_path / "cfg")}
    )

    assert not layout.config_dir.exists()
    assert not layout.cache_dir.exists()
    assert not layout.offline_dir.exists()
    assert not layout.runtime_dir.exists()


def test_profile_conflict_reports_without_copying(tmp_path, monkeypatch):
    config = tmp_path / "local" / "muse-backend"
    legacy = tmp_path / "roaming" / "muse-backend"
    legacy.mkdir(parents=True)
    (legacy / "auth.json").write_text('{"legacy": true}', encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_DIR", config)
    monkeypatch.setattr(paths, "LEGACY_CONFIG_DIR", legacy)

    conflicts = paths.profile_conflicts()

    assert len(conflicts) == 2
    assert all("legacy" in message for message in conflicts)
    assert not config.exists()
    assert (legacy / "auth.json").read_text(encoding="utf-8") == '{"legacy": true}'
