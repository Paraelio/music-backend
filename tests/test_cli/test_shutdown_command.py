"""`paraelio-backend shutdown` requests a cooperative service stop."""

from click.testing import CliRunner

from paraelio_backend.cli import main


def test_shutdown_sends_the_lifecycle_command(monkeypatch):
    calls: list[tuple] = []

    def request(command, args=None):
        calls.append((command, args))
        return {"ok": True}

    monkeypatch.setattr("paraelio_backend.cli.is_backend_running", lambda: True)
    monkeypatch.setattr("paraelio_backend.cli.ipc_request", request)

    result = CliRunner().invoke(main, ["shutdown"])

    assert result.exit_code == 0, result.output
    assert "Backend stopped." in result.output
    assert calls == [("shutdown", None)]


def test_shutdown_reports_a_rejected_request(monkeypatch):
    monkeypatch.setattr("paraelio_backend.cli.is_backend_running", lambda: True)
    monkeypatch.setattr(
        "paraelio_backend.cli.ipc_request",
        lambda command, args=None: {"ok": False, "error": "shutdown unavailable"},
    )

    result = CliRunner().invoke(main, ["shutdown"])

    assert result.exit_code == 1
    assert "shutdown unavailable" in result.stderr
