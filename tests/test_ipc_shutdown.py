"""In-flight requests must finish before backend services are closed."""

import asyncio
import json

from paraelio_backend.ipc import IPCServer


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
