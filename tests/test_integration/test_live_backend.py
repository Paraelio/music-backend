"""Opt-in read-only account and public-stream integration test."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

_AUTH_FILE = os.environ.get("PARAELIO_LIVE_AUTH_FILE")
_ENTRY = """
from paraelio_backend.services import player as player_module
original = player_module.mpv.MPV
def null_audio(*args, **kwargs):
    return original(*args, ao="null", **kwargs)
player_module.mpv.MPV = null_audio
from paraelio_backend.cli import main
main()
"""


def _request(path: Path, command: str, args: dict | None = None) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(90)
        client.connect(str(path))
        client.sendall((json.dumps({"command": command, "args": args or {}}) + "\n").encode())
        response = b""
        while not response.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                raise RuntimeError("backend closed without a response")
            response += chunk
        return json.loads(response)


@pytest.mark.skipif(sys.platform != "linux" or not _AUTH_FILE, reason="requires opt-in credentials")
def test_live_authenticated_lookup_and_public_playback(tmp_path):
    auth = Path(_AUTH_FILE)
    original_digest = hashlib.sha256(auth.read_bytes()).digest()
    config = tmp_path / "config" / "muse-backend"
    config.mkdir(parents=True)
    (config / "auth.json").symlink_to(auth)
    (config / "config.toml").write_text(
        "[playback]\nsync_history_to_youtube_music = false\n[mpris]\nenabled = false\n"
    )
    runtime = Path.cwd() / ".test-tmp" / f"live-runtime-{os.getpid()}"
    runtime.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "XDG_CONFIG_HOME": str(config.parent),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "XDG_RUNTIME_DIR": str(runtime),
    }
    path = runtime / "muse-backend.sock"
    process = subprocess.Popen([sys.executable, "-c", _ENTRY, "serve"], env=env)
    try:
        deadline = time.monotonic() + 15
        while not path.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"backend exited with {process.returncode}")
            time.sleep(0.05)
        assert _request(path, "library_albums", {"limit": 1})["ok"]
        assert _request(path, "play", {"video_id": "dQw4w9WgXcQ"})["ok"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            state = _request(path, "status")["data"]
            if state["position"] > 0.1:
                break
            if state["last_error"]:
                pytest.fail("player reported an error during public playback")
            time.sleep(0.25)
        else:
            pytest.fail("public playback did not progress")
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 0
        assert hashlib.sha256(auth.read_bytes()).digest() == original_digest
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
