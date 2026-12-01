"""Migrate old data without deleting or replacing user files."""

import os

import pytest

from muse_backend.config import paths


def test_migration_copies_legacy_data_and_ignores_transient_files(tmp_path, monkeypatch):
    old_config = tmp_path / "config" / "ytm-player"
    old_cache = tmp_path / "cache" / "ytm-player"
    old_config.mkdir(parents=True)
    old_cache.mkdir(parents=True)
    (old_config / "auth.json").write_text('{"cookie":"example"}')
    (old_config / "session.json").write_text('{"queue_tracks":[]}')
    (old_config / "ytm.pid").write_text("0")
    (old_config / "ipc_token").write_text("old-token")
    (old_cache / "cache.db").write_text("cache")
    config = old_config.with_name("muse-backend")
    cache = old_cache.with_name("muse-backend")
    monkeypatch.setattr(paths, "CONFIG_DIR", config)
    monkeypatch.setattr(paths, "CACHE_DIR", cache / "audio")
    monkeypatch.setattr(paths, "LOG_DIR", config / "logs")
    monkeypatch.setattr(paths, "CRASH_DIR", config / "crashes")
    monkeypatch.setattr(paths, "_dirs_ensured", False)

    paths.ensure_dirs()

    assert (config / "auth.json").read_text() == (old_config / "auth.json").read_text()
    assert (config / "session.json").exists()
    assert (cache / "cache.db").read_text() == "cache"
    assert not (config / "ytm.pid").exists()
    assert not (config / "ipc_token").exists()
    assert (old_config / "auth.json").exists()
    assert (old_cache / "cache.db").exists()


def test_migration_does_not_replace_existing_data(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "auth.json").write_text("old")
    (new / "auth.json").write_text("new")
    paths._migrate_legacy(old, new)
    assert (new / "auth.json").read_text() == "new"
    assert (old / "auth.json").read_text() == "old"


def test_migration_refuses_live_old_instance(tmp_path, monkeypatch):
    old = tmp_path / "ytm-player"
    old.mkdir()
    (old / "ytm.pid").write_text(str(os.getpid()))
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path / "muse-backend")
    monkeypatch.setattr(paths, "_dirs_ensured", False)
    with pytest.raises(RuntimeError, match="Stop the previous backend"):
        paths.ensure_dirs()
    assert not paths.CONFIG_DIR.exists()
