# ruff: noqa: N802
"""Windows named-pipe transport: shared tests and a native round trip."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import sys
import threading

import pytest

from paraelio_backend import file_security, ipc, ipc_windows
from paraelio_backend.config import paths
from paraelio_backend.ipc import (
    IPCServer,
    decode_request,
    dispatch_request,
    encode_frame,
    reply_now,
)


class FakeKernel32:
    def __init__(self) -> None:
        self.last_error = 0
        self.pending: dict[int, bytearray] = {}
        self.written: dict[int, bytearray] = {}
        self.closed: list[int] = []
        self.disconnected: list[int] = []
        self.flushed: list[int] = []
        self.create_file_error: int | None = None
        self.wait_error: int | None = None
        self.client_pid = 4242
        self.server_pid = 4242
        self.peek_limit: int | None = None
        self.client_pid_ok = True
        self.server_pid_ok = True
        self.next_handle = 100

    def _ptr_value(self, pointer, value: int) -> None:
        pointer._obj.value = value

    def CreateFileW(self, name, access, share, attributes, disposition, flags, template):
        if self.create_file_error is not None:
            self.last_error = self.create_file_error
            return ipc_windows._INVALID_HANDLE
        handle = self.next_handle
        self.next_handle += 1
        self.pending.setdefault(handle, bytearray())
        return handle

    def WaitNamedPipeW(self, name, milliseconds):
        if self.wait_error is not None:
            self.last_error = self.wait_error
            return 0
        return 1

    def PeekNamedPipe(self, handle, buffer, size, read_ptr, available_ptr, left_ptr):
        data = self.pending.get(handle, bytearray())
        if handle in self.closed:
            self.last_error = ipc_windows._ERROR_BROKEN_PIPE
            return 0
        amount = len(data)
        if self.peek_limit is not None:
            amount = min(amount, self.peek_limit)
        self._ptr_value(available_ptr, amount)
        return 1

    def ReadFile(self, handle, buffer, size, read_ptr, overlapped):
        data = self.pending.get(handle, bytearray())
        if handle in self.closed:
            self.last_error = ipc_windows._ERROR_BROKEN_PIPE
            return 0
        chunk = bytes(data[:size])
        del data[:size]
        if chunk:
            ctypes.memmove(buffer, chunk, len(chunk))
        self._ptr_value(read_ptr, len(chunk))
        return 1

    def WriteFile(self, handle, buffer, size, written_ptr, overlapped):
        data = ctypes.string_at(buffer, size)
        self.written.setdefault(handle, bytearray()).extend(data)
        self._ptr_value(written_ptr, size)
        return 1

    def FlushFileBuffers(self, handle):
        self.flushed.append(handle)
        return 1

    def DisconnectNamedPipe(self, handle):
        self.disconnected.append(handle)
        return 1

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1

    def GetNamedPipeClientProcessId(self, handle, pid_ptr):
        if not self.client_pid_ok:
            return 0
        self._ptr_value(pid_ptr, self.client_pid)
        return 1

    def GetNamedPipeServerProcessId(self, handle, pid_ptr):
        if not self.server_pid_ok:
            return 0
        self._ptr_value(pid_ptr, self.server_pid)
        return 1

    def OpenThread(self, access, inherit, thread_id):
        return ipc_windows._INVALID_HANDLE

    def CancelSynchronousIo(self, handle):
        return 1


class FakeAPI:
    def __init__(self) -> None:
        self.kernel32 = FakeKernel32()

    def get_last_error(self) -> int:
        return self.kernel32.last_error


@pytest.fixture
def fake_api(monkeypatch):
    api = FakeAPI()
    monkeypatch.setattr(ipc_windows, "_api_instance", api)
    return api


def _same_identity(monkeypatch, sid="S-1-5-21-1000", session=1):
    monkeypatch.setattr(file_security, "windows_current_user_sid", lambda: sid)
    monkeypatch.setattr(file_security, "windows_current_session_id", lambda: session)
    monkeypatch.setattr(file_security, "windows_process_user_sid", lambda pid: sid)
    monkeypatch.setattr(file_security, "windows_process_session_id", lambda pid: session)


# ---------------------------------------------------------------------------
# Codec and shared handler
# ---------------------------------------------------------------------------


def test_encode_frame_is_newline_delimited_utf8_json():
    frame = encode_frame({"ok": True, "text": "música"})
    assert frame.endswith(b"\n")
    assert json.loads(frame.decode("utf-8")) == {"ok": True, "text": "música"}


def test_decode_request_accepts_valid_commands_and_default_args():
    request, error = decode_request(b'{"command": "play"}\n')
    assert error is None
    assert request is not None
    assert request.command == "play"
    assert request.args == {}

    request, error = decode_request(b'{"command":"seek","args":{"pos":3}}')
    assert error is None and request is not None
    assert (request.command, request.args) == ("seek", {"pos": 3})


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"not json\n", "invalid JSON"),
        (b"\xff\xfe\n", "invalid JSON"),
        (b"[1, 2, 3]\n", "expected JSON object"),
        (b'{"args": {}}\n', "unknown command"),
        (b'{"command": 42}\n', "unknown command"),
        (b'{"command": "drop_tables"}\n', "unknown command"),
        (b'{"command": "play", "args": []}\n', "args must be a JSON object"),
    ],
)
def test_decode_request_rejects_the_same_cases_on_both_transports(raw, message):
    request, error = decode_request(raw)
    assert request is None
    assert error is not None
    assert error["ok"] is False
    assert message in error["error"]


async def test_dispatch_request_installs_reply_hook_and_preserves_early_reply():
    sent: list[dict] = []

    async def handler(command, args):
        reply_now({"ok": True, "early": True})
        return {"ok": True, "late": True}

    response = await dispatch_request(
        handler, b'{"command": "events"}\n', sent.append
    )

    assert sent == [{"ok": True, "early": True}]
    assert response == {"ok": True, "late": True}


async def test_dispatch_request_returns_validation_errors_without_calling_handler():
    called = False

    async def handler(_command, _args):
        nonlocal called
        called = True
        return {}

    response = await dispatch_request(handler, b'{"command":"shell"}\n', lambda _p: None)

    assert called is False
    assert response is not None
    assert "unknown command" in response["error"]


# ---------------------------------------------------------------------------
# Endpoint naming and identity checks
# ---------------------------------------------------------------------------


def test_pipe_name_is_bounded_and_hides_identity_material(monkeypatch, tmp_path):
    import os

    import paraelio_backend.config.paths as paths

    sid = "S-1-5-21-3623811015-3361044348-30300820-1013"
    profile = tmp_path / "private-user-name" / "muse-backend"
    monkeypatch.setattr(file_security, "windows_current_user_sid", lambda: sid)
    monkeypatch.setattr(file_security, "windows_current_session_id", lambda: 1)
    monkeypatch.setattr(paths, "CONFIG_DIR", profile)

    name = ipc_windows.pipe_name()

    sid_digest = hashlib.sha256(sid.encode("utf-8")).hexdigest()[:16]
    canonical = os.path.normcase(os.path.abspath(profile))
    profile_digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
    assert name == rf"\\.\pipe\paraelio-backend-1-{sid_digest}-{profile_digest}"
    assert sid not in name
    assert "private-user-name" not in name
    assert len(name) < 100

    monkeypatch.setattr(file_security, "windows_current_session_id", lambda: 2)
    assert ipc_windows.pipe_name() != name


def test_pipe_name_isolates_concurrent_profiles(monkeypatch, tmp_path):
    import paraelio_backend.config.paths as paths

    _same_identity(monkeypatch)
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path / "one" / "muse-backend")
    first = ipc_windows.pipe_name()
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path / "two" / "muse-backend")
    second = ipc_windows.pipe_name()

    assert first != second


def test_server_authorizes_only_same_user_and_session(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    handle = 7
    assert ipc_windows._authorized_client(handle) is True

    monkeypatch.setattr(
        file_security, "windows_process_user_sid", lambda pid: "S-1-5-21-2000"
    )
    assert ipc_windows._authorized_client(handle) is False

    monkeypatch.setattr(
        file_security, "windows_process_user_sid", lambda pid: "S-1-5-21-1000"
    )
    monkeypatch.setattr(file_security, "windows_process_session_id", lambda pid: 2)
    assert ipc_windows._authorized_client(handle) is False

    fake_api.kernel32.client_pid_ok = False
    assert ipc_windows._authorized_client(handle) is False


def test_client_verifies_server_identity_before_sending(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    handle = 7
    assert ipc_windows._verified_server(handle) is True

    monkeypatch.setattr(
        file_security, "windows_process_user_sid", lambda pid: "S-1-5-21-9999"
    )
    assert ipc_windows._verified_server(handle) is False

    fake_api.kernel32.server_pid_ok = False
    assert ipc_windows._verified_server(handle) is False


def test_create_instance_sets_exclusive_first_flag_and_private_dacl(monkeypatch):
    calls: list[tuple] = []

    class Kernel:
        def CreateNamedPipeW(self, name, flags, mode, instances, out_size, in_size, timeout, sa):
            calls.append((name, flags, mode, sa))
            return 55

        def CloseHandle(self, handle):
            return 1

    class Api:
        kernel32 = Kernel()

        def get_last_error(self):
            return 0

    from contextlib import contextmanager

    @contextmanager
    def fake_attributes():
        yield ctypes.create_string_buffer(1)

    monkeypatch.setattr(ipc_windows, "_api_instance", Api())
    monkeypatch.setattr(
        file_security, "windows_private_security_attributes", fake_attributes
    )

    assert ipc_windows._create_instance(r"\\.\pipe\x", first=True) == 55
    assert ipc_windows._create_instance(r"\\.\pipe\x", first=False) == 55

    first_flags = calls[0][1]
    second_flags = calls[1][1]
    assert first_flags & ipc_windows._FILE_FLAG_FIRST_PIPE_INSTANCE
    assert not second_flags & ipc_windows._FILE_FLAG_FIRST_PIPE_INSTANCE
    assert calls[0][2] & ipc_windows._PIPE_REJECT_REMOTE_CLIENTS
    assert calls[0][3] is not None


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def test_client_round_trip_uses_newline_framed_request(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    monkeypatch.setattr(ipc_windows, "pipe_name", lambda: r"\\.\pipe\test")
    fake_api.kernel32.next_handle = 7
    fake_api.kernel32.pending[7] = bytearray(b'{"ok": true, "result": 1}\n')

    response = ipc_windows.request("play", {"track": "abc"}, timeout=2)

    assert response == {"ok": True, "result": 1}
    assert json.loads(fake_api.kernel32.written[7].decode("utf-8")) == {
        "command": "play",
        "args": {"track": "abc"},
    }
    assert fake_api.kernel32.written[7].endswith(b"\n")
    assert 7 in fake_api.kernel32.closed


def test_client_can_address_an_isolated_profile_explicitly(fake_api, monkeypatch, tmp_path):
    _same_identity(monkeypatch)
    profile = tmp_path / "isolated" / "muse-backend"
    names: list[object] = []

    def fake_pipe_name(requested=None):
        names.append(requested)
        return r"\\.\pipe\test"

    monkeypatch.setattr(ipc_windows, "pipe_name", fake_pipe_name)
    fake_api.kernel32.next_handle = 7
    fake_api.kernel32.pending[7] = bytearray(b'{"ok": true}\n')

    assert ipc_windows.request("status", timeout=1, profile_dir=profile) == {"ok": True}
    assert names == [profile]


def test_client_refuses_unverified_server_without_writing(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    monkeypatch.setattr(ipc_windows, "pipe_name", lambda: r"\\.\pipe\test")
    monkeypatch.setattr(
        file_security, "windows_process_user_sid", lambda pid: "S-1-5-21-other"
    )
    fake_api.kernel32.next_handle = 7

    with pytest.raises(PermissionError):
        ipc_windows.request("play", {})

    assert 7 not in fake_api.kernel32.written
    assert 7 in fake_api.kernel32.closed


def test_client_maps_missing_endpoint_to_file_not_found(fake_api, monkeypatch):
    monkeypatch.setattr(ipc_windows, "pipe_name", lambda: r"\\.\pipe\test")
    fake_api.kernel32.create_file_error = ipc_windows._ERROR_FILE_NOT_FOUND

    with pytest.raises(FileNotFoundError):
        ipc_windows.request("play", {})


def test_client_maps_busy_endpoint_timeout(fake_api, monkeypatch):
    monkeypatch.setattr(ipc_windows, "pipe_name", lambda: r"\\.\pipe\test")
    fake_api.kernel32.create_file_error = ipc_windows._ERROR_PIPE_BUSY
    fake_api.kernel32.wait_error = ipc_windows._ERROR_SEM_TIMEOUT

    with pytest.raises(TimeoutError):
        ipc_windows.request("play", {}, timeout=1)


def test_client_rejects_empty_reply(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    monkeypatch.setattr(ipc_windows, "pipe_name", lambda: r"\\.\pipe\test")
    fake_api.kernel32.next_handle = 7
    fake_api.kernel32.closed.append(7)

    with pytest.raises(ConnectionResetError):
        ipc_windows.request("play", {}, timeout=1)


# ---------------------------------------------------------------------------
# Server worker
# ---------------------------------------------------------------------------


def _run_worker(server, handle):
    # Run _serve_client in a thread and wait for it to finish.
    result: list[BaseException] = []

    def target():
        try:
            server._serve_client(handle)
        except BaseException as exc:  # pragma: no cover - diagnostic path
            result.append(exc)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert result == []


async def test_server_worker_dispatches_fragmented_request_and_replies(
    fake_api, monkeypatch
):
    _same_identity(monkeypatch)
    handle = 9
    request = b'{"command": "play", "args": {"id": 1}}\n'
    fake_api.kernel32.pending[handle] = bytearray(request)
    fake_api.kernel32.peek_limit = 7  # force many fragmented reads

    received: list[tuple[str, dict]] = []

    async def handler(command, args):
        received.append((command, args))
        return {"ok": True, "command": command}

    server = ipc_windows.WindowsIPCServer(handler)
    server._loop = asyncio.get_running_loop()
    server._slots.acquire()
    server._client_handles.add(handle)

    await asyncio.to_thread(_run_worker, server, handle)

    assert received == [("play", {"id": 1})]
    assert json.loads(fake_api.kernel32.written[handle].decode("utf-8")) == {
        "ok": True,
        "command": "play",
    }
    assert fake_api.kernel32.written[handle].endswith(b"\n")
    assert handle in fake_api.kernel32.flushed
    assert handle in fake_api.kernel32.disconnected
    assert handle in fake_api.kernel32.closed
    assert handle not in server._client_handles


async def test_server_worker_rejects_unauthorized_client(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    monkeypatch.setattr(
        file_security, "windows_process_user_sid", lambda pid: "S-1-5-21-intruder"
    )
    handle = 9
    fake_api.kernel32.pending[handle] = bytearray(b'{"command":"play"}\n')
    called: list[str] = []

    async def handler(command, args):
        called.append(command)
        return {"ok": True}

    server = ipc_windows.WindowsIPCServer(handler)
    server._loop = asyncio.get_running_loop()
    server._slots.acquire()
    server._client_handles.add(handle)

    await asyncio.to_thread(_run_worker, server, handle)

    assert called == []
    assert handle not in fake_api.kernel32.written
    assert handle in fake_api.kernel32.closed


async def test_server_worker_rejects_oversized_request(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    handle = 9
    fake_api.kernel32.pending[handle] = bytearray(b"x" * (ipc._MAX_MSG + 10) + b"\n")
    called: list[str] = []

    async def handler(command, args):
        called.append(command)
        return {"ok": True}

    server = ipc_windows.WindowsIPCServer(handler)
    server._loop = asyncio.get_running_loop()
    server._slots.acquire()
    server._client_handles.add(handle)

    await asyncio.to_thread(_run_worker, server, handle)

    assert called == []
    reply = json.loads(fake_api.kernel32.written[handle].decode("utf-8"))
    assert reply == {"ok": False, "error": "payload too large"}


async def test_server_worker_early_reply_is_sent_once(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    handle = 9
    fake_api.kernel32.pending[handle] = bytearray(b'{"command":"events"}\n')

    async def handler(command, args):
        reply_now({"ok": True, "early": True})
        return {"ok": True, "late": True}

    server = ipc_windows.WindowsIPCServer(handler)
    server._loop = asyncio.get_running_loop()
    server._slots.acquire()
    server._client_handles.add(handle)

    await asyncio.to_thread(_run_worker, server, handle)

    lines = fake_api.kernel32.written[handle].splitlines()
    assert [json.loads(line) for line in lines] == [{"ok": True, "early": True}]


def test_server_stop_cancels_inflight_request_and_closes_handle(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    handle = 9
    fake_api.kernel32.pending[handle] = bytearray(b'{"command":"events"}\n')
    entered = threading.Event()
    finished = threading.Event()

    async def handler(command, args):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    async def scenario():
        server = ipc_windows.WindowsIPCServer(handler)
        server._loop = asyncio.get_running_loop()
        server._slots.acquire()
        server._client_handles.add(handle)

        worker = threading.Thread(
            target=server._serve_client, args=(handle,), daemon=True
        )
        server._client_threads.add(worker)
        worker.start()
        assert await asyncio.to_thread(entered.wait, 2)
        await asyncio.wait_for(server.stop(), 3)
        assert finished.is_set()
        assert not worker.is_alive()
        assert handle in fake_api.kernel32.closed

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# Transport selection
# ---------------------------------------------------------------------------


def test_ipc_request_delegates_to_windows_transport(monkeypatch):
    calls: list[tuple] = []

    def fake_request(command, args, timeout):
        calls.append((command, args, timeout))
        return {"ok": True}

    monkeypatch.setattr(ipc, "_is_windows", lambda: True)
    monkeypatch.setattr(ipc_windows, "request", fake_request)

    assert ipc.ipc_request("play", {"id": 1}, timeout=3) == {"ok": True}
    assert calls == [("play", {"id": 1}, 3)]


async def test_ipc_server_delegates_to_windows_transport(monkeypatch):
    events: list[str] = []

    class FakeWindowsServer:
        def __init__(self, handler, *, on_shutdown=None):
            self.handler = handler
            self.on_shutdown = on_shutdown

        async def start(self):
            events.append("start")

        async def stop(self):
            events.append("stop")

    async def handler(command, args):
        return {"ok": True}

    shutdown = lambda: None  # noqa: E731
    monkeypatch.setattr(ipc, "_is_windows", lambda: True)
    monkeypatch.setattr(ipc_windows, "WindowsIPCServer", FakeWindowsServer)

    server = IPCServer(handler, on_shutdown=shutdown)
    await server.start()
    await server.stop()

    assert events == ["start", "stop"]
    assert server._server is None


async def test_windows_shutdown_is_acknowledged_without_dispatch(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    handle = 9
    fake_api.kernel32.pending[handle] = bytearray(b'{"command":"shutdown"}\n')
    handled: list[str] = []
    requested: list[bool] = []

    async def handler(command, args):
        handled.append(command)
        return {"ok": True}

    def shutdown():
        pass

    server = ipc_windows.WindowsIPCServer(handler, on_shutdown=shutdown)
    loop = asyncio.get_running_loop()
    server._loop = loop
    real_schedule = loop.call_soon_threadsafe

    def schedule(callback, *args, **kwargs):
        if callback is shutdown:
            requested.append(handle in fake_api.kernel32.flushed)
        return real_schedule(callback, *args, **kwargs)

    monkeypatch.setattr(loop, "call_soon_threadsafe", schedule)
    server._slots.acquire()
    server._client_handles.add(handle)

    await asyncio.to_thread(_run_worker, server, handle)
    await asyncio.sleep(0)

    assert json.loads(fake_api.kernel32.written[handle].decode("utf-8")) == {"ok": True}
    assert requested == [True]
    assert handled == []


async def test_windows_shutdown_without_owner_is_rejected(fake_api, monkeypatch):
    _same_identity(monkeypatch)
    handle = 9
    fake_api.kernel32.pending[handle] = bytearray(b'{"command":"shutdown"}\n')

    async def handler(command, args):
        return {"ok": True}

    server = ipc_windows.WindowsIPCServer(handler)
    server._loop = asyncio.get_running_loop()
    server._slots.acquire()
    server._client_handles.add(handle)

    await asyncio.to_thread(_run_worker, server, handle)

    assert json.loads(fake_api.kernel32.written[handle].decode("utf-8")) == {
        "ok": False,
        "error": "shutdown unavailable",
    }


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Win32 named pipes")
async def test_native_named_pipe_dispatches_and_acknowledges_shutdown(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    shutdown = asyncio.Event()

    async def handler(command, args):
        return {"ok": True, "command": command, "data": args}

    server = IPCServer(handler, on_shutdown=shutdown.set)
    await server.start()
    try:
        args = {"text": "Música 日本語"}
        reply = await asyncio.to_thread(ipc_windows.request, "status", args, 5)
        assert reply == {"ok": True, "command": "status", "data": args}
        reply = await asyncio.to_thread(ipc_windows.request, "shutdown", timeout=5)
        assert reply == {"ok": True}
        await asyncio.wait_for(shutdown.wait(), timeout=5)
    finally:
        await server.stop()
