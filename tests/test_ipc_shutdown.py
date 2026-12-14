"""In-flight requests must finish before backend services are closed."""

import asyncio
import json
import sys

import pytest

from paraelio_backend.ipc import IPCServer

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX Unix-socket fixture; named-pipe shutdown is covered in tests/test_ipc_windows.py",
)


async def test_stop_cancels_inflight_request(tmp_path, monkeypatch):
    import paraelio_backend.config.paths as paths

    # Linux Unix socket paths are limited to about 108 bytes.
    sock = tmp_path.parent / f"{tmp_path.name[-4:]}-shutdown.sock"
    monkeypatch.setattr(paths, "SOCKET_PATH", sock)
    entered = asyncio.Event()
    finished = asyncio.Event()

    async def handler(_command, _args):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    server = IPCServer(handler)
    await server.start()
    reader, writer = await asyncio.open_unix_connection(str(sock))
    writer.write((json.dumps({"command": "events"}) + "\n").encode())
    await writer.drain()
    await asyncio.wait_for(entered.wait(), 2)
    await asyncio.wait_for(server.stop(), 2)
    assert finished.is_set()
    assert await reader.read() == b""
    writer.close()
    await writer.wait_closed()


async def _lifecycle_env(monkeypatch, handler, on_shutdown=None):
    import tempfile
    from pathlib import Path

    import paraelio_backend.config.paths as paths

    tmp_dir = Path(tempfile.mkdtemp(prefix="music-shutdown-"))
    sock = tmp_dir / "s"
    monkeypatch.setattr(paths, "SOCKET_PATH", sock)
    server = IPCServer(handler, on_shutdown=on_shutdown)
    await server.start()
    return server, sock, tmp_dir


async def _shutdown_request(sock):
    reader, writer = await asyncio.open_unix_connection(str(sock))
    try:
        writer.write(b'{"command": "shutdown"}\n')
        await writer.drain()
        return json.loads(await asyncio.wait_for(reader.readline(), 2))
    finally:
        writer.close()
        await writer.wait_closed()


async def test_shutdown_is_acknowledged_before_playback_dispatch(monkeypatch):
    handled: list[str] = []
    requested: list[bool] = []

    async def handler(command, _args):
        handled.append(command)
        return {"ok": True}

    server, sock, tmp_dir = await _lifecycle_env(
        monkeypatch, handler, on_shutdown=lambda: requested.append(True)
    )
    try:
        reply = await _shutdown_request(sock)
    finally:
        await server.stop()
        try:
            tmp_dir.rmdir()
        except OSError:
            pass

    assert reply == {"ok": True}
    assert requested == [True]
    assert handled == []


async def test_repeated_shutdown_requests_stay_idempotent(monkeypatch):
    requested: list[bool] = []

    async def handler(_command, _args):
        return {"ok": True}

    server, sock, tmp_dir = await _lifecycle_env(
        monkeypatch, handler, on_shutdown=lambda: requested.append(True)
    )
    try:
        first = await _shutdown_request(sock)
        second = await _shutdown_request(sock)
    finally:
        await server.stop()
        try:
            tmp_dir.rmdir()
        except OSError:
            pass

    assert first == second == {"ok": True}
    assert requested == [True, True]


async def test_shutdown_without_a_service_owner_is_rejected(monkeypatch):
    async def handler(_command, _args):
        return {"ok": True}

    server, sock, tmp_dir = await _lifecycle_env(monkeypatch, handler)
    try:
        reply = await _shutdown_request(sock)
    finally:
        await server.stop()
        try:
            tmp_dir.rmdir()
        except OSError:
            pass

    assert reply == {"ok": False, "error": "shutdown unavailable"}
