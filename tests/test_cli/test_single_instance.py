"""Single-instance protection for the foreground service."""

import os
from unittest.mock import AsyncMock, MagicMock

import pytest
from click.testing import CliRunner

from paraelio_backend import file_lock, instance
from paraelio_backend.cli import main
from paraelio_backend.file_security import ensure_private_directory


def test_second_instance_is_refused(monkeypatch):
    monkeypatch.setattr("paraelio_backend.instance.acquire", lambda: 12345)
    initialize = MagicMock()
    monkeypatch.setattr("paraelio_backend.cli.ensure_dirs", initialize)
    result = CliRunner().invoke(main, ["serve"])
    assert result.exit_code == 1
    assert "already running (PID 12345;" in result.stderr
    initialize.assert_called_once()


def test_second_instance_without_metadata_is_refused(monkeypatch):
    monkeypatch.setattr("paraelio_backend.instance.acquire", lambda: 0)
    monkeypatch.setattr("paraelio_backend.cli.ensure_dirs", MagicMock())
    result = CliRunner().invoke(main, ["serve"])
    assert result.exit_code == 1
    assert "already running for this profile" in result.stderr


def test_launch_releases_ownership_on_exit(monkeypatch):
    import paraelio_backend.server as server

    monkeypatch.setattr("paraelio_backend.instance.acquire", lambda: None)
    monkeypatch.setattr("paraelio_backend.cli.setup_logging", lambda **kwargs: None)
    monkeypatch.setattr("paraelio_backend.cli.install_excepthooks", lambda **kwargs: None)
    release = MagicMock()
    monkeypatch.setattr("paraelio_backend.instance.release", release)
    run = AsyncMock()
    monkeypatch.setattr(server, "run_server", run)
    result = CliRunner().invoke(main, ["serve"])
    assert result.exit_code == 0, result.output
    run.assert_awaited_once()
    release.assert_called_once()


def test_legacy_exec_marker_is_not_used_outside_linux(monkeypatch):
    import paraelio_backend.cli as cli
    import paraelio_backend.server as server

    spy = MagicMock()
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cli.os, "execv", spy)
    monkeypatch.setattr("paraelio_backend.instance.acquire", lambda: None)
    monkeypatch.setattr("paraelio_backend.instance.release", MagicMock())
    monkeypatch.setattr("paraelio_backend.cli.ensure_dirs", MagicMock())
    monkeypatch.setattr("paraelio_backend.cli.setup_logging", lambda **kwargs: None)
    monkeypatch.setattr("paraelio_backend.cli.install_excepthooks", lambda **kwargs: None)
    monkeypatch.setattr(server, "run_server", AsyncMock())

    result = CliRunner().invoke(main, ["serve"], obj={"process_entry": True})

    assert result.exit_code == 0, result.output
    spy.assert_not_called()


@pytest.fixture
def simulated_windows(monkeypatch, tmp_path):
    runtime = tmp_path / "runtime"
    monkeypatch.setattr(instance, "_is_windows", lambda: True)
    monkeypatch.setattr(instance.paths, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(instance, "_windows_pid_alive", lambda pid: True)
    monkeypatch.setattr(instance, "_held_fd", None)
    return instance


def test_windows_lifetime_lock_excludes_a_second_owner(simulated_windows):
    guard = simulated_windows
    assert guard.acquire() is None
    assert guard._read_metadata_pid() == os.getpid()

    other = file_lock.open_lock_file(guard.lock_path())
    try:
        assert file_lock.try_lock(other) is False
    finally:
        os.close(other)

    guard.release()
    free = file_lock.open_lock_file(guard.lock_path())
    try:
        assert file_lock.try_lock(free) is True
    finally:
        file_lock.release_lock(free)
    assert guard.running_pid() is None


def test_windows_profiles_own_independent_locks(simulated_windows, tmp_path):
    guard = simulated_windows
    assert guard.acquire() is None
    other_runtime = tmp_path / "other-profile"
    ensure_private_directory(other_runtime)

    other_lock = other_runtime / "instance.lock"
    fd = file_lock.open_lock_file(other_lock)
    try:
        assert file_lock.try_lock(fd) is True
    finally:
        file_lock.release_lock(fd)

    guard.release()


def test_windows_abandoned_lock_is_reclaimed_after_crash(simulated_windows):
    guard = simulated_windows
    assert guard.acquire() is None
    crashed_fd = guard._held_fd
    assert crashed_fd is not None
    os.close(crashed_fd)  # process died without releasing its metadata
    guard._held_fd = None

    assert guard.acquire() is None
    assert guard._read_metadata_pid() == os.getpid()
    guard.release()


def test_windows_ownership_never_probes_with_kill(simulated_windows, monkeypatch):
    guard = simulated_windows
    calls: list[tuple] = []

    def forbidden_kill(*args):
        calls.append(args)
        raise AssertionError("os.kill must not be used on Windows")

    monkeypatch.setattr(guard.os, "kill", forbidden_kill)

    assert guard.acquire() is None
    assert guard.running_pid() == os.getpid()
    guard.release()

    assert calls == []
