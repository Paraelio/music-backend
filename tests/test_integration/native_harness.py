"""Platform-neutral helpers for real-process integration checks.

The harness only knows the public CLI and IPC contract. On POSIX it talks to
the profile Unix socket; on Windows it delegates to the authenticated named
pipe client. Tests using it must not import Unix-only socket or signal APIs at
module import time.
"""

from __future__ import annotations

import ctypes.util
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

IS_WINDOWS = sys.platform == "win32"


def backend_command(*extra: str) -> list[str]:
    executable = os.environ.get("PARAELIO_TEST_BINARY")
    if executable:
        return [executable, *extra]
    return [sys.executable, "-m", "paraelio_backend", *extra]


def isolated_environment(root: Path, *, runtime: Path | None = None) -> dict[str, str]:
    """Return an environment that redirects every profile and temp path."""
    env = dict(os.environ)
    env.pop("PARAELIO_LIVE_AUTH_FILE", None)
    tmp = root / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    if IS_WINDOWS:
        local = root / "local"
        roaming = root / "roaming"
        home = root / "home"
        for directory in (local, roaming, home):
            directory.mkdir(parents=True, exist_ok=True)
        env.update(
            {
                "LOCALAPPDATA": str(local),
                "APPDATA": str(roaming),
                "USERPROFILE": str(home),
                "TMP": str(tmp),
                "TEMP": str(tmp),
            }
        )
        return env

    config = root / "config"
    cache = root / "cache"
    data = root / "data"
    runtime_dir = runtime or (root / "runtime")
    for directory in (config, cache, data, runtime_dir):
        directory.mkdir(parents=True, exist_ok=True)
    env.update(
        {
            "XDG_CONFIG_HOME": str(config),
            "XDG_CACHE_HOME": str(cache),
            "XDG_DATA_HOME": str(data),
            "XDG_RUNTIME_DIR": str(runtime_dir),
            "TMPDIR": str(tmp),
        }
    )
    return env


def profile_directory(env: dict[str, str]) -> Path:
    if IS_WINDOWS:
        return Path(env["LOCALAPPDATA"]) / "muse-backend"
    return Path(env["XDG_CONFIG_HOME"]) / "muse-backend"


def endpoint_path(env: dict[str, str]) -> Path | None:
    if IS_WINDOWS:
        return None
    return Path(env["XDG_RUNTIME_DIR"]) / "muse-backend.sock"


def request(
    env: dict[str, str],
    command: str,
    args: dict[str, Any] | None = None,
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Send one NDJSON request through the platform's real local transport."""
    if IS_WINDOWS:
        from paraelio_backend import ipc_windows

        return ipc_windows.request(
            command,
            args or {},
            timeout,
            profile_dir=profile_directory(env),
        )
    path = endpoint_path(env)
    assert path is not None
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(path))
        sock.sendall((json.dumps({"command": command, "args": args or {}}) + "\n").encode())
        response = b""
        while not response.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                raise RuntimeError("backend closed without a response")
            response += chunk
        return json.loads(response)


def wait_until_ready(
    process: subprocess.Popen[str],
    env: dict[str, str],
    *,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Block until an authenticated request succeeds, not until a file appears."""
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"server exited with {process.returncode}")
        try:
            return request(env, "status", timeout=1.0)
        except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError, OSError, TimeoutError) as exc:
            last_error = exc
        time.sleep(0.05)
    raise RuntimeError("server did not become ready") from last_error


def endpoint_is_gone(env: dict[str, str]) -> bool:
    if not IS_WINDOWS:
        path = endpoint_path(env)
        return path is not None and not path.exists()
    try:
        request(env, "status", timeout=1.0)
    except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError, OSError, TimeoutError):
        return True
    return False


def request_shutdown(process: subprocess.Popen[str], env: dict[str, str], method: str) -> int:
    """Stop the backend using the requested cooperative shutdown path."""
    if method == "lifecycle":
        reply = request(env, "shutdown")
        assert reply == {"ok": True}
    elif method == "sigterm" and not IS_WINDOWS:
        process.send_signal(signal.SIGTERM)
    else:
        raise ValueError(f"unsupported shutdown method {method!r} on this platform")
    return process.wait(timeout=10)


def has_usable_libmpv() -> bool:
    if IS_WINDOWS:
        try:
            from paraelio_backend.services import player

            return player._find_windows_libmpv() is not None
        except Exception:
            return False
    return ctypes.util.find_library("mpv") is not None
