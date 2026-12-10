"""Single-instance protection for the foreground service."""

from unittest.mock import AsyncMock, MagicMock

from click.testing import CliRunner

from paraelio_backend.cli import main


def test_second_instance_is_refused(monkeypatch):
    monkeypatch.setattr("paraelio_backend.cli.try_claim_pid", lambda: 12345)
    initialize = MagicMock()
    monkeypatch.setattr("paraelio_backend.cli.ensure_dirs", initialize)
    result = CliRunner().invoke(main, ["serve"])
    assert result.exit_code == 1
    assert "already running (PID 12345;" in result.stderr
    initialize.assert_called_once()


def test_launch_releases_pid_on_exit(monkeypatch):
    import paraelio_backend.ipc as ipc
    import paraelio_backend.server as server

    monkeypatch.setattr("paraelio_backend.cli.try_claim_pid", lambda: None)
    monkeypatch.setattr("paraelio_backend.cli.setup_logging", lambda **kwargs: None)
    monkeypatch.setattr("paraelio_backend.cli.install_excepthooks", lambda **kwargs: None)
    cleanup = MagicMock()
    monkeypatch.setattr(ipc, "remove_pid", cleanup)
    run = AsyncMock()
    monkeypatch.setattr(server, "run_server", run)
    result = CliRunner().invoke(main, ["serve"])
    assert result.exit_code == 0, result.output
    run.assert_awaited_once()
    cleanup.assert_called_once()
