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
