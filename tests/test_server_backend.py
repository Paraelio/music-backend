"""Foreground startup and failure cleanup."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from click.testing import CliRunner

from paraelio_backend.cli import main
from paraelio_backend.server import run_server


def test_no_arguments_show_help_without_starting_services():
    result = CliRunner().invoke(main, [])
    assert result.exit_code == 0
    assert "serve" in result.output


async def test_failed_restore_cleans_up_without_overwriting_session(tmp_path):
    settings = SimpleNamespace(
        yt_dlp=SimpleNamespace(cookies_file="", cookie_browser=""),
        general=SimpleNamespace(brand_account_id=""),
        cache=SimpleNamespace(enabled=False),
        mpris=SimpleNamespace(enabled=False),
        lastfm=SimpleNamespace(enabled=False),
        discord=SimpleNamespace(enabled=False),
        playback=SimpleNamespace(
            audio_quality="high",
            default_volume=80,
            autoplay=False,
            history_min_listen_seconds=5,
            sync_history_to_youtube_music=False,
        ),
    )
    auth = MagicMock(is_authenticated=MagicMock(return_value=True), auth_file=tmp_path / "auth")
    player = MagicMock(current_track=None, volume=80)
    player.set_volume = AsyncMock()
    ipc = MagicMock(start=AsyncMock(side_effect=RuntimeError("socket failed")), stop=AsyncMock())
    session = MagicMock(
        restored=False, restore=AsyncMock(side_effect=RuntimeError("restore failed"))
    )
    with (
        patch("paraelio_backend.server.AuthManager", return_value=auth),
        patch("paraelio_backend.server.Player", return_value=player),
        patch("paraelio_backend.server.Session", return_value=session),
        patch("paraelio_backend.server.IPCServer", return_value=ipc),
    ):
        with pytest.raises(RuntimeError, match="restore failed"):
            await run_server(settings)
    player.shutdown.assert_called_once()
    session.save.assert_not_called()
    ipc.stop.assert_not_awaited()


async def test_cancelled_server_closes_resources(tmp_path):
    settings = SimpleNamespace(
        yt_dlp=SimpleNamespace(cookies_file="", cookie_browser=""),
        general=SimpleNamespace(brand_account_id=""),
        cache=SimpleNamespace(enabled=False),
        mpris=SimpleNamespace(enabled=False),
        lastfm=SimpleNamespace(enabled=False),
        discord=SimpleNamespace(enabled=False),
        playback=SimpleNamespace(
            audio_quality="high",
            default_volume=80,
            autoplay=False,
            history_min_listen_seconds=5,
            sync_history_to_youtube_music=False,
        ),
    )
    auth = MagicMock(is_authenticated=MagicMock(return_value=True), auth_file=tmp_path / "auth")
    player = MagicMock(current_track=None, volume=80)
    player.set_volume = AsyncMock()
    started = asyncio.Event()

    async def start():
        started.set()

    ipc = MagicMock(start=AsyncMock(side_effect=start), stop=AsyncMock())
    from paraelio_backend.session import Session

    session = Session(tmp_path / "session.json")
    with (
        patch("paraelio_backend.server.AuthManager", return_value=auth),
        patch("paraelio_backend.server.Player", return_value=player),
        patch("paraelio_backend.server.Session", return_value=session),
        patch("paraelio_backend.server.IPCServer", return_value=ipc),
        patch(
            "paraelio_backend.server.HistoryManager",
            return_value=MagicMock(init=AsyncMock(), close=AsyncMock()),
        ),
    ):
        task = asyncio.create_task(run_server(settings))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    ipc.stop.assert_awaited_once()
    player.shutdown.assert_called_once()
    assert session.path.exists()


async def test_shutdown_callback_stops_the_running_service(tmp_path):
    settings = SimpleNamespace(
        yt_dlp=SimpleNamespace(cookies_file="", cookie_browser=""),
        general=SimpleNamespace(brand_account_id=""),
        cache=SimpleNamespace(enabled=False),
        mpris=SimpleNamespace(enabled=False),
        lastfm=SimpleNamespace(enabled=False),
        discord=SimpleNamespace(enabled=False),
        playback=SimpleNamespace(
            audio_quality="high",
            default_volume=80,
            autoplay=False,
            history_min_listen_seconds=5,
            sync_history_to_youtube_music=False,
        ),
    )
    auth = MagicMock(is_authenticated=MagicMock(return_value=True), auth_file=tmp_path / "auth")
    player = MagicMock(current_track=None, volume=80)
    player.set_volume = AsyncMock()
    started = asyncio.Event()
    captured: dict = {}

    async def start():
        started.set()

    ipc = MagicMock(start=AsyncMock(side_effect=start), stop=AsyncMock())

    def make_server(handler, **kwargs):
        captured.update(kwargs)
        return ipc

    from paraelio_backend.session import Session

    session = Session(tmp_path / "session.json")
    with (
        patch("paraelio_backend.server.AuthManager", return_value=auth),
        patch("paraelio_backend.server.Player", return_value=player),
        patch("paraelio_backend.server.Session", return_value=session),
        patch("paraelio_backend.server.IPCServer", side_effect=make_server),
        patch(
            "paraelio_backend.server.HistoryManager",
            return_value=MagicMock(init=AsyncMock(), close=AsyncMock()),
        ),
    ):
        task = asyncio.create_task(run_server(settings))
        await started.wait()
        assert callable(captured.get("on_shutdown"))
        captured["on_shutdown"]()
        await asyncio.wait_for(task, 2)

    ipc.stop.assert_awaited_once()
    player.shutdown.assert_called_once()


def test_windows_console_handler_is_absent_off_windows():
    import sys

    import paraelio_backend.server as server

    if sys.platform == "win32":
        pytest.skip("Windows uses the native console handler")

    stop = asyncio.Event()
    assert server._install_windows_console_handler(MagicMock(), stop) is None
    server._remove_windows_console_handler(None)
