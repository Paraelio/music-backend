"""In-flight requests must finish before backend services are closed."""

import asyncio
import json

from muse_backend.ipc import IPCServer


async def test_stop_cancels_inflight_request(tmp_path, monkeypatch):
    import muse_backend.config.paths as paths

    monkeypatch.setattr(paths, "IPC_PORT_FILE", tmp_path / "port")
    entered = asyncio.Event()
    finished = asyncio.Event()

    async def handler(_command, _args):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    server = IPCServer(handler)
    await server._start_tcp()
    port = server._server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write((json.dumps({"command": "events", "token": server._token}) + "\n").encode())
    await writer.drain()
    await asyncio.wait_for(entered.wait(), 2)
    await asyncio.wait_for(server.stop(), 2)
    assert finished.is_set()
    assert await reader.read() == b""
    writer.close()
    await writer.wait_closed()
