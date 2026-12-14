"""Authenticated local IPC over Windows byte-mode named pipes.

The Unix transport in :mod:`paraelio_backend.ipc` remains the Linux default.
This module implements the ADR-05 Windows choice without blocking the event
loop: a listener thread accepts pipe instances, per-client worker threads read
one bounded newline-delimited request, and dispatch runs on the service loop
through the shared :func:`paraelio_backend.ipc.dispatch_request` handler. Replies
are the exact NDJSON frames used on Linux.

Endpoint names are derived from the current user SID, session ID and canonical
profile directory, so two sessions, accounts or concurrent profiles never share
a pipe. The first instance is created
exclusively, remote clients are rejected, and the pipe gets a protected DACL
granting the current user only. The server rejects clients from another account
or session, and the client verifies the server process identity before sending
a request.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import errno
import hashlib
import json
import logging
import os
import threading
import time
from typing import Any, Callable

from paraelio_backend import file_security
from paraelio_backend.ipc import (
    _CLIENT_TIMEOUT,
    _MAX_MSG,
    _REQUEST_READ_TIMEOUT,
    LIFECYCLE_COMMANDS,
    IPCHandler,
    decode_request,
    dispatch_decoded,
    encode_frame,
)

logger = logging.getLogger(__name__)

_PIPE_PREFIX = r"\\.\pipe\paraelio-backend"
_POLL_INTERVAL = 0.02  # seconds between non-blocking pipe polls
_CHUNK = 8192
_SHUTDOWN_GRACE = 5.0
_MAX_CLIENTS = 32

# Win32 constants. Named pipes are byte-mode and message boundaries are our
# newline framing, matching the Unix line protocol.
_PIPE_ACCESS_DUPLEX = 0x00000003
_FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
_PIPE_TYPE_BYTE = 0x00000000
_PIPE_READMODE_BYTE = 0x00000000
_PIPE_WAIT = 0x00000000
_PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
_PIPE_UNLIMITED_INSTANCES = 255
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_THREAD_TERMINATE = 0x0001

_ERROR_FILE_NOT_FOUND = 2
_ERROR_ACCESS_DENIED = 5
_ERROR_BROKEN_PIPE = 109
_ERROR_PIPE_NOT_CONNECTED = 233
_ERROR_PIPE_BUSY = 231
_ERROR_PIPE_CONNECTED = 535
_ERROR_NO_DATA = 232
_ERROR_SEM_TIMEOUT = 121

_INVALID_HANDLE = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1

_api_instance: Any = None


class _WinAPI:
    """Lazily loaded Win32 entry points; constructed only on Windows."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        self.wintypes = wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        self.kernel32 = kernel32

        kernel32.CreateNamedPipeW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
        kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        kernel32.ConnectNamedPipe.restype = wintypes.BOOL
        kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
        kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.ReadFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        kernel32.ReadFile.restype = wintypes.BOOL
        kernel32.WriteFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        kernel32.WriteFile.restype = wintypes.BOOL
        kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        kernel32.FlushFileBuffers.restype = wintypes.BOOL
        kernel32.PeekNamedPipe.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.PeekNamedPipe.restype = wintypes.BOOL
        kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        kernel32.WaitNamedPipeW.restype = wintypes.BOOL
        kernel32.GetNamedPipeClientProcessId.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.GetNamedPipeClientProcessId.restype = wintypes.BOOL
        kernel32.GetNamedPipeServerProcessId.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.GetNamedPipeServerProcessId.restype = wintypes.BOOL
        kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenThread.restype = wintypes.HANDLE
        kernel32.CancelSynchronousIo.argtypes = [wintypes.HANDLE]
        kernel32.CancelSynchronousIo.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

    def get_last_error(self) -> int:
        return int(self.ctypes.get_last_error())  # type: ignore[attr-defined]


def _api() -> Any:
    global _api_instance
    if _api_instance is None:
        _api_instance = _WinAPI()
    return _api_instance


def _valid_handle(handle: Any) -> bool:
    return bool(handle) and int(handle) != _INVALID_HANDLE


def _profile_digest(profile_dir: str | os.PathLike[str] | None = None) -> str:
    """Return a short hash of the canonical profile directory.

    Hashing keeps personal paths out of the pipe namespace while isolating
    concurrent profiles for the same user and session. *profile_dir* is for
    clients that must address another isolated profile explicitly.
    """
    if profile_dir is None:
        from paraelio_backend.config.paths import CONFIG_DIR

        profile_dir = CONFIG_DIR

    canonical = os.path.normcase(os.path.abspath(profile_dir))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


def pipe_name(profile_dir: str | os.PathLike[str] | None = None) -> str:
    r"""Return the bounded, per-user, per-session, per-profile pipe name.

    Encoding: ``\\.\pipe\paraelio-backend-<session>-<first 16 hex chars of
    sha256(user SID)>-<first 8 hex chars of sha256(canonical profile path)>``.
    Account identifiers and personal paths are hashed, not exposed.
    """
    sid = file_security.windows_current_user_sid()
    session = file_security.windows_current_session_id()
    digest = hashlib.sha256(sid.encode("utf-8")).hexdigest()[:16]
    return f"{_PIPE_PREFIX}-{session}-{digest}-{_profile_digest(profile_dir)}"


# ---------------------------------------------------------------------------
# Pipe I/O primitives
# ---------------------------------------------------------------------------


def _close(handle: int) -> None:
    try:
        _api().kernel32.CloseHandle(handle)
    except Exception:
        logger.debug("Could not close named-pipe handle", exc_info=True)


def _write_all(handle: int, data: bytes) -> None:
    api = _api()
    offset = 0
    while offset < len(data):
        chunk = data[offset : offset + _CHUNK]
        buffer = ctypes.create_string_buffer(chunk, len(chunk))
        written = ctypes.c_uint32(0)
        if not api.kernel32.WriteFile(
            handle, buffer, len(chunk), ctypes.byref(written), None
        ):
            raise OSError(api.get_last_error(), "named-pipe write failed")
        if written.value == 0:
            raise OSError(errno.EPIPE, "named-pipe write made no progress")
        offset += int(written.value)


def _peek(handle: int) -> int | None:
    """Return available bytes, or None when the peer disconnected."""
    api = _api()
    available = ctypes.c_uint32(0)
    if not api.kernel32.PeekNamedPipe(
        handle, None, 0, None, ctypes.byref(available), None
    ):
        error = api.get_last_error()
        if error in (_ERROR_BROKEN_PIPE, _ERROR_PIPE_NOT_CONNECTED, _ERROR_NO_DATA):
            return None
        raise OSError(error, "named-pipe peek failed")
    return int(available.value)


def _read_frame(
    handle: int,
    stop: threading.Event | None,
    deadline: float | None,
) -> bytes | None:
    """Read one newline-delimited frame.

    Returns the frame, ``b""`` on EOF, or None when the deadline or stop event
    was reached first. Oversized frames are returned whole only up to the
    point the caller can reject them (the buffer stops growing at the limit).
    """
    api = _api()
    chunks: list[bytes] = []
    total = 0
    while True:
        if stop is not None and stop.is_set():
            return None
        available = _peek(handle)
        if available is None:
            return b"".join(chunks)
        if available:
            size = min(available, _CHUNK)
            buffer = ctypes.create_string_buffer(_CHUNK)
            read = ctypes.c_uint32(0)
            if not api.kernel32.ReadFile(
                handle, buffer, size, ctypes.byref(read), None
            ):
                error = api.get_last_error()
                if error in (
                    _ERROR_BROKEN_PIPE,
                    _ERROR_PIPE_NOT_CONNECTED,
                    _ERROR_NO_DATA,
                ):
                    return b"".join(chunks)
                raise OSError(error, "named-pipe read failed")
            if read.value == 0:
                return b"".join(chunks)
            chunks.append(buffer.raw[: int(read.value)])
            total += int(read.value)
            data = b"".join(chunks)
            newline = data.find(b"\n")
            if newline >= 0:
                return data[: newline + 1]
            if total > _MAX_MSG:
                return data
            continue
        if deadline is not None and time.monotonic() >= deadline:
            return None
        if stop is not None:
            if stop.wait(_POLL_INTERVAL):
                return None
        else:
            time.sleep(_POLL_INTERVAL)


def _create_instance(name: str, *, first: bool) -> int:
    api = _api()
    flags = _PIPE_ACCESS_DUPLEX
    if first:
        flags |= _FILE_FLAG_FIRST_PIPE_INSTANCE
    with file_security.windows_private_security_attributes() as attributes:
        handle = api.kernel32.CreateNamedPipeW(
            name,
            flags,
            _PIPE_TYPE_BYTE
            | _PIPE_READMODE_BYTE
            | _PIPE_WAIT
            | _PIPE_REJECT_REMOTE_CLIENTS,
            _PIPE_UNLIMITED_INSTANCES,
            _MAX_MSG,
            _MAX_MSG,
            0,
            ctypes.byref(attributes),
        )
    if not _valid_handle(handle):
        raise OSError(api.get_last_error(), "cannot create IPC pipe instance", name)
    return int(handle)


def _connect_instance(handle: int) -> bool:
    return bool(_api().kernel32.ConnectNamedPipe(handle, None))


def _identity(pid: int) -> tuple[str | None, int | None]:
    try:
        return (
            file_security.windows_process_user_sid(pid),
            file_security.windows_process_session_id(pid),
        )
    except (OSError, RuntimeError, AttributeError):
        return None, None


def _current_identity() -> tuple[str | None, int | None]:
    try:
        return (
            file_security.windows_current_user_sid(),
            file_security.windows_current_session_id(),
        )
    except (OSError, RuntimeError, AttributeError):
        return None, None


def _pipe_process_id(handle: int, *, server: bool) -> int | None:
    api = _api()
    pid = ctypes.c_uint32(0)
    function = (
        api.kernel32.GetNamedPipeServerProcessId
        if server
        else api.kernel32.GetNamedPipeClientProcessId
    )
    if not function(handle, ctypes.byref(pid)):
        return None
    return int(pid.value) or None


def _authorized_client(handle: int) -> bool:
    """Whether the connected client runs as the same user in the same session."""
    pid = _pipe_process_id(handle, server=False)
    if pid is None:
        return False
    current_sid, current_session = _current_identity()
    client_sid, client_session = _identity(pid)
    return (
        current_sid is not None
        and client_sid == current_sid
        and client_session == current_session
    )


def _verified_server(handle: int) -> bool:
    """Check the pipe server identity before sending a request."""
    pid = _pipe_process_id(handle, server=True)
    if pid is None:
        return False
    current_sid, current_session = _current_identity()
    server_sid, server_session = _identity(pid)
    return (
        current_sid is not None
        and server_sid == current_sid
        and server_session == current_session
    )


def _send_payload(handle: int, payload: dict[str, Any]) -> None:
    _write_all(handle, encode_frame(payload))


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


class WindowsIPCServer:
    """Thread-backed named-pipe listener around the shared IPC handler."""

    def __init__(
        self,
        handler: IPCHandler,
        *,
        on_shutdown: Callable[[], None] | None = None,
    ) -> None:
        self._handler = handler
        self._on_shutdown = on_shutdown
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pipe_name = ""
        self._listener_handle: int | None = None
        self._listener_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._slots = threading.BoundedSemaphore(_MAX_CLIENTS)
        self._lock = threading.Lock()
        self._client_handles: set[int] = set()
        self._client_threads: set[threading.Thread] = set()
        self._pending: set[concurrent.futures.Future[Any]] = set()

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._pipe_name = pipe_name()
        # Create the first instance synchronously so an occupied endpoint or an
        # invalid DACL fails startup before the server reports readiness.
        self._listener_handle = _create_instance(self._pipe_name, first=True)
        self._listener_thread = threading.Thread(
            target=self._listen,
            args=(self._pipe_name, self._listener_handle),
            name="ipc-windows-listener",
            daemon=True,
        )
        self._listener_thread.start()
        logger.info("IPC server listening on %s", self._pipe_name)

    async def stop(self) -> None:
        self._stop.set()
        listener, self._listener_thread = self._listener_thread, None
        if listener is not None:
            _cancel_synchronous_io(listener)
        with self._lock:
            pending = tuple(self._pending)
            handles = tuple(self._client_handles)
            threads = tuple(
                thread for thread in self._client_threads if thread.is_alive()
            )
        for future in pending:
            future.cancel()
        for handle in handles:
            try:
                _api().kernel32.DisconnectNamedPipe(handle)
            except Exception:
                logger.debug("Could not disconnect named-pipe client", exc_info=True)
        # Joining off-loop keeps handler cancellation and worker cleanup able
        # to run while shutdown waits.
        await asyncio.to_thread(self._join, listener, threads)
        self._listener_handle = None
        logger.info("IPC server stopped")

    @staticmethod
    def _join(
        listener: threading.Thread | None,
        clients: tuple[threading.Thread, ...],
    ) -> None:
        deadline = time.monotonic() + _SHUTDOWN_GRACE
        for thread in ((listener,) if listener is not None else ()) + clients:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(remaining)
        alive = [
            thread.name
            for thread in ((listener,) if listener is not None else ()) + clients
            if thread.is_alive()
        ]
        if alive:
            logger.warning("IPC threads still running after shutdown: %s", ", ".join(alive))

    def _listen(self, name: str, handle: int) -> None:
        try:
            while not self._stop.is_set():
                if not self._slots.acquire(timeout=_POLL_INTERVAL):
                    continue
                handed_off = False
                try:
                    if self._stop.is_set():
                        return
                    if not _connect_instance(handle):
                        error = _api().get_last_error()
                        if error == _ERROR_NO_DATA:
                            _api().kernel32.DisconnectNamedPipe(handle)
                            continue
                        if error != _ERROR_PIPE_CONNECTED:
                            if not self._stop.is_set():
                                logger.error(
                                    "Named-pipe accept failed with error %s", error
                                )
                            return
                    if self._stop.is_set():
                        return
                    next_handle = _create_instance(name, first=False)
                    worker = threading.Thread(
                        target=self._serve_client,
                        args=(handle,),
                        name="ipc-windows-client",
                        daemon=True,
                    )
                    with self._lock:
                        self._client_handles.add(handle)
                        self._client_threads.add(worker)
                    worker.start()
                    handed_off = True
                    handle = next_handle
                finally:
                    if not handed_off:
                        self._slots.release()
        except Exception:
            if not self._stop.is_set():
                logger.exception("Named-pipe listener failed")
        finally:
            if self._listener_handle == handle:
                self._listener_handle = None
            _close(handle)

    def _serve_client(self, handle: int) -> None:
        replied = [False]
        reply_lock = threading.Lock()
        shutdown = None

        def reply(payload: dict[str, Any]) -> None:
            with reply_lock:
                if replied[0]:
                    return
                replied[0] = True
            try:
                _send_payload(handle, payload)
            except OSError:
                logger.debug("Named-pipe client disconnected before its reply")

        try:
            if not _authorized_client(handle):
                logger.warning("Rejected named-pipe client from another user or session")
                return
            raw = _read_frame(
                handle, self._stop, time.monotonic() + _REQUEST_READ_TIMEOUT
            )
            if raw is None:
                logger.debug("Named-pipe client timed out")
                return
            if not raw:
                return
            if len(raw) > _MAX_MSG:
                reply({"ok": False, "error": "payload too large"})
                return
            request, error = decode_request(raw)
            if error is not None:
                reply(error)
                return
            assert request is not None
            if request.command in LIFECYCLE_COMMANDS:
                if self._on_shutdown is None:
                    reply({"ok": False, "error": "shutdown unavailable"})
                else:
                    reply({"ok": True})
                    shutdown = self._on_shutdown
                return
            if self._loop is None:
                return
            future = asyncio.run_coroutine_threadsafe(
                dispatch_decoded(self._handler, request, reply), self._loop
            )
            with self._lock:
                self._pending.add(future)
            try:
                response = future.result(timeout=_CLIENT_TIMEOUT + _SHUTDOWN_GRACE)
            except concurrent.futures.CancelledError:
                return
            except concurrent.futures.TimeoutError:
                future.cancel()
                logger.debug("Named-pipe request timed out")
                return
            finally:
                with self._lock:
                    self._pending.discard(future)
            if response is not None and not replied[0]:
                reply(response)
        except OSError:
            logger.debug("Named-pipe client error", exc_info=True)
        except Exception:
            logger.debug("Named-pipe handler error", exc_info=True)
            with reply_lock:
                already_replied = replied[0]
            if not already_replied:
                try:
                    reply({"ok": False, "error": "internal error"})
                except OSError:
                    pass
        finally:
            try:
                _api().kernel32.FlushFileBuffers(handle)
                _api().kernel32.DisconnectNamedPipe(handle)
            except Exception:
                logger.debug("Could not disconnect named-pipe client", exc_info=True)
            with self._lock:
                self._client_handles.discard(handle)
                self._client_threads.discard(threading.current_thread())
            _close(handle)
            self._slots.release()
            # Teardown disconnects clients, which would discard an unread reply.
            if shutdown is not None and self._loop is not None:
                self._loop.call_soon_threadsafe(shutdown)


def _cancel_synchronous_io(thread: threading.Thread) -> None:
    """Cancel a blocking Win32 call owned by *thread* (accept or read)."""
    if thread.ident is None:
        return
    try:
        api = _api()
        handle = api.kernel32.OpenThread(_THREAD_TERMINATE, False, thread.ident)
        if not _valid_handle(handle):
            return
        try:
            api.kernel32.CancelSynchronousIo(handle)
        finally:
            api.kernel32.CloseHandle(handle)
    except Exception:
        logger.debug("Could not cancel blocking pipe I/O", exc_info=True)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def _open_client(name: str, deadline: float) -> int:
    api = _api()
    while True:
        handle = api.kernel32.CreateFileW(
            name,
            _GENERIC_READ | _GENERIC_WRITE,
            0,
            None,
            _OPEN_EXISTING,
            0,
            None,
        )
        if _valid_handle(handle):
            return int(handle)
        error = api.get_last_error()
        if error == _ERROR_PIPE_BUSY:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out waiting for the IPC endpoint")
            milliseconds = max(1, min(int(remaining * 1000), 0x7FFFFFFF))
            if not api.kernel32.WaitNamedPipeW(name, milliseconds):
                error = api.get_last_error()
                if error == _ERROR_SEM_TIMEOUT:
                    raise TimeoutError("timed out waiting for the IPC endpoint")
                raise OSError(error, "cannot wait for the IPC endpoint", name)
            continue
        if error == _ERROR_FILE_NOT_FOUND:
            raise FileNotFoundError(errno.ENOENT, "IPC endpoint not found", name)
        if error == _ERROR_ACCESS_DENIED:
            raise PermissionError(errno.EACCES, "IPC endpoint access denied", name)
        raise OSError(error, "cannot connect to the IPC endpoint", name)


def request(
    command: str,
    args: dict[str, Any] | None = None,
    timeout: float = _CLIENT_TIMEOUT,
    *,
    profile_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Send one command over the named pipe and return the parsed reply."""
    deadline = time.monotonic() + max(0.0, timeout)
    name = pipe_name() if profile_dir is None else pipe_name(profile_dir)
    handle = _open_client(name, deadline)
    try:
        if not _verified_server(handle):
            raise PermissionError(
                errno.EACCES, "refusing to talk to an unverified IPC server", name
            )
        _write_all(handle, encode_frame({"command": command, "args": args or {}}))
        raw = _read_frame(handle, None, deadline)
        if raw is None:
            raise TimeoutError("timed out waiting for the IPC reply")
        if not raw:
            raise ConnectionResetError("IPC server closed without a reply")
        return json.loads(raw.decode("utf-8"))
    finally:
        _close(handle)
