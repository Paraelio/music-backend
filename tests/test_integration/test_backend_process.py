"""Exercise the actual process, Unix socket, libmpv and session D-Bus."""

from __future__ import annotations

import ctypes.util
import importlib.resources
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from paraelio_backend.services.auth import SUPPORTED_BROWSERS


def test_binary_contains_translations_without_backend_sources():
    executable = os.environ.get("PARAELIO_TEST_BINARY")
    if not executable:
        pytest.skip("requires a built executable")
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(executable)
    locales = importlib.resources.files("ytmusicapi").joinpath("locales")
    expected = {
        f"ytmusicapi/locales/{language.name}/LC_MESSAGES/base.mo"
        for language in locales.iterdir()
        if language.joinpath("LC_MESSAGES", "base.mo").is_file()
    }
    assert expected
    files = {name.replace("\\", "/") for name in archive.toc}
    assert expected <= files
    assert not {
        name for name in files if name.startswith("paraelio_backend/") and name.endswith(".py")
    }


def _request(path: Path, command: str, args: dict | None = None) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(path))
        sock.sendall((json.dumps({"command": command, "args": args or {}}) + "\n").encode())
        response = b""
        while not response.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                raise RuntimeError("backend closed without a response")
            response += chunk
        return json.loads(response)


def _run_child(config: Path, runtime: Path, detached: bool) -> None:
    socket_path = runtime / "muse-backend.sock"
    executable = os.environ.get("PARAELIO_TEST_BINARY")
    command = [executable] if executable else [sys.executable, "-m", "paraelio_backend"]
    process = subprocess.Popen([*command, "serve"])
    try:
        deadline = time.monotonic() + 15
        while not socket_path.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"server exited with {process.returncode}")
            time.sleep(0.05)
        auth = _request(socket_path, "auth_status")
        assert auth == {
            "ok": True,
            "data": {
                "configured": not detached,
                "valid": None,
                "browsers": list(SUPPORTED_BROWSERS),
            },
        }
        if detached:
            search = _request(socket_path, "search", {"query": "song"})
            assert not search["ok"]
            assert "Not authenticated" in search["error"]
        assert _request(socket_path, "history") == {"ok": True, "data": []}
        assert _request(socket_path, "stats")["data"]["total_plays"] == 0
        assert _request(socket_path, "cache_status")["data"]["file_count"] == 0
        assert not _request(socket_path, "cache_clear")["ok"]
        assert _request(socket_path, "cache_clear", {"confirm": True})["data"]["removed_files"] == 0
        assert _request(
            socket_path, "config_update", {"settings": {"playback": {"autoplay": False}}}
        ) == {
            "ok": True,
            "data": {"restart_required": True},
        }
        settings = _request(socket_path, "config_get")["data"]["settings"]
        assert settings["playback"]["autoplay"] is False
        assert "api_secret" not in settings["lastfm"]
        status = _request(socket_path, "status")
        assert status["data"]["track"]["video_id"] == "video-id"
        assert status["data"]["is_paused"] is True
        assert status["data"]["position"] == 12
        if detached:
            queue = _request(socket_path, "queue")["data"]
            assert [track["video_id"] for track in queue["tracks"]] == ["next"]
            assert queue["current_index"] == -1
        assert _request(socket_path, "seek", {"offset": "+5"}) == {"ok": True}
        assert _request(socket_path, "status")["data"]["position"] == 17
        second = subprocess.run(
            [*command, "serve"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert second.returncode != 0
        assert "already running" in second.stderr
        result = subprocess.run(
            ["playerctl", "--player=muse_backend", "status"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        assert result.stdout.strip() == "Paused"
        position = subprocess.run(
            ["playerctl", "--player=muse_backend", "position"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        assert float(position.stdout.strip()) == 17
        stopped = subprocess.run([*command, "stop"], capture_output=True, text=True, timeout=5)
        assert stopped.returncode == 0, stopped.stderr
        assert _request(socket_path, "status")["data"]["track"] is None
        assert _request(socket_path, "queue")["data"]["length"] == 1
        assert (
            subprocess.run(
                ["playerctl", "--player=muse_backend", "status"],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            ).stdout.strip()
            == "Stopped"
        )
        assert _request(socket_path, "volume", {"volume": 37}) == {"ok": True}
        assert _request(
            socket_path,
            "queue_set",
            {
                "tracks": [{"video_id": "second", "title": "Second"}],
            },
        ) == {"ok": True}
        assert _request(
            socket_path,
            "queue_extend",
            {
                "tracks": [{"video_id": "third", "title": "Third"}],
            },
        ) == {"ok": True}
        assert [
            track["video_id"] for track in _request(socket_path, "queue")["data"]["tracks"]
        ] == ["second", "third"]
        metadata = subprocess.run(
            ["playerctl", "--player=muse_backend", "metadata", "title"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        assert metadata.stdout.strip() == "Second"
        assert (
            subprocess.run(
                ["playerctl", "--player=muse_backend", "status"],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            ).stdout.strip()
            == "Paused"
        )
        assert _request(socket_path, "queue_remove", {"index": 0}) == {"ok": True}
        assert _request(socket_path, "status")["data"]["track"] is None
        assert (
            subprocess.run(
                ["playerctl", "--player=muse_backend", "status"],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            ).stdout.strip()
            == "Stopped"
        )
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 0
        state = json.loads((config / "muse-backend" / "session.json").read_text())
        assert state["volume"] == 37
        assert state["resume"] is None
        assert state["queue_tracks"][0]["video_id"] == "third"
        assert not socket_path.exists()
        assert not (config / "muse-backend" / "muse-backend.pid").exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


@pytest.mark.skipif(
    sys.platform != "linux"
    or not ctypes.util.find_library("mpv")
    or not shutil.which("dbus-run-session")
    or not shutil.which("playerctl"),
    reason="requires Linux, libmpv, dbus-run-session and playerctl",
)
@pytest.mark.parametrize("detached", [False, True])
def test_foreground_server_over_real_ipc_and_mpris(tmp_path, detached):
    config = tmp_path / "config"
    cache = tmp_path / "cache"
    app_config = config / "muse-backend"
    app_config.mkdir(parents=True)
    if not detached:
        (app_config / "auth.json").write_text('{"cookie":"test"}')
    track = {"video_id": "video-id", "title": "Song", "duration": 90}
    resume = {"video_id": "video-id", "position": 12}
    if detached:
        resume.update({"track": track, "next_index": 0})
    (app_config / "session.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "queue_tracks": [{"video_id": "next"}] if detached else [track],
                "queue_index": -1 if detached else 0,
                "resume": resume,
            }
        )
    )
    # A deep checkout path can exceed the Unix socket length limit.
    with tempfile.TemporaryDirectory(prefix="paraelio-ipc-") as runtime:
        subprocess.run(
            [
                "dbus-run-session",
                "--",
                sys.executable,
                __file__,
                "--child",
                str(config),
                runtime,
                str(detached),
            ],
            env={
                **os.environ,
                "XDG_CONFIG_HOME": str(config),
                "XDG_CACHE_HOME": str(cache),
                "XDG_RUNTIME_DIR": runtime,
            },
            timeout=30,
            check=True,
        )


if __name__ == "__main__" and sys.argv[1] == "--child":
    _run_child(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] == "True")
