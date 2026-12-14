"""Exercise the real process, platform IPC transport, libmpv and optional MPRIS.

Common behavioral gates run through the native endpoint on every platform.
MPRIS is a separate Linux-only test so a missing D-Bus session never masks or
weakens the shared process coverage.
"""

from __future__ import annotations

import importlib.resources
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from paraelio_backend.file_security import ensure_private_directory
from paraelio_backend.services.auth import SUPPORTED_BROWSERS
from tests.test_integration import native_harness as native

_SHUTDOWN_METHODS = ["lifecycle"] if native.IS_WINDOWS else ["lifecycle", "sigterm"]
_MPRIS_PREREQUISITES = (
    not native.IS_WINDOWS
    and native.has_usable_libmpv()
    and shutil.which("dbus-run-session") is not None
    and shutil.which("playerctl") is not None
)


def test_binary_contains_translations_without_backend_sources():
    executable = os.environ.get("PARAELIO_TEST_BINARY")
    if not executable:
        pytest.skip("requires a built executable")
    executable_path = Path(executable)
    if native.IS_WINDOWS and executable_path.suffix.lower() == ".exe":
        # Native onedir executables keep catalogs as adjacent data files.
        bundle = executable_path.parent
        candidates = [bundle, bundle / "_internal"]
        files = {
            path.relative_to(bundle).as_posix()
            for candidate in candidates
            if candidate.is_dir()
            for path in candidate.rglob("*")
            if path.is_file()
        }
        assert any(name.endswith("base.mo") for name in files)
        assert not {
            name
            for name in files
            if name.endswith(".py") and "paraelio_backend" in name
        }
        return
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


def _playerctl(*argv: str) -> str:
    result = subprocess.run(
        ["playerctl", "--player=muse_backend", *argv],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    return result.stdout.strip()


def _run_child(detached: bool, mode: str, shutdown_method: str) -> None:
    env = dict(os.environ)
    profile = native.profile_directory(env)
    process = subprocess.Popen(native.backend_command("serve"))
    try:
        native.wait_until_ready(process, env)
        auth = native.request(env, "auth_status")
        assert auth == {
            "ok": True,
            "data": {
                "configured": not detached,
                "valid": None,
                "browsers": list(SUPPORTED_BROWSERS),
            },
        }
        if detached:
            search = native.request(env, "search", {"query": "song"})
            assert not search["ok"]
            assert "Not authenticated" in search["error"]
        assert native.request(env, "history") == {"ok": True, "data": []}
        assert native.request(env, "stats")["data"]["total_plays"] == 0
        assert native.request(env, "cache_status")["data"]["file_count"] == 0
        assert not native.request(env, "cache_clear")["ok"]
        assert native.request(env, "cache_clear", {"confirm": True})["data"]["removed_files"] == 0
        assert native.request(
            env, "config_update", {"settings": {"playback": {"autoplay": False}}}
        ) == {
            "ok": True,
            "data": {"restart_required": True},
        }
        settings = native.request(env, "config_get")["data"]["settings"]
        assert settings["playback"]["autoplay"] is False
        assert "api_secret" not in settings["lastfm"]
        status = native.request(env, "status")
        assert status["data"]["track"]["video_id"] == "video-id"
        assert status["data"]["is_paused"] is True
        assert status["data"]["position"] == 12
        if detached:
            queue = native.request(env, "queue")["data"]
            assert [track["video_id"] for track in queue["tracks"]] == ["next"]
            assert queue["current_index"] == -1
        assert native.request(env, "seek", {"offset": "+5"}) == {"ok": True}
        assert native.request(env, "status")["data"]["position"] == 17
        second = subprocess.run(
            native.backend_command("serve"),
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert second.returncode != 0
        assert "already running" in second.stderr
        if mode == "mpris":
            assert _playerctl("status") == "Paused"
            assert float(_playerctl("position")) == 17
        stopped = subprocess.run(
            native.backend_command("stop"), capture_output=True, text=True, timeout=5
        )
        assert stopped.returncode == 0, stopped.stderr
        assert native.request(env, "status")["data"]["track"] is None
        assert native.request(env, "queue")["data"]["length"] == 1
        if mode == "mpris":
            assert _playerctl("status") == "Stopped"
        assert native.request(env, "volume", {"volume": 37}) == {"ok": True}
        assert native.request(
            env,
            "queue_set",
            {
                "tracks": [{"video_id": "second", "title": "Second"}],
            },
        ) == {"ok": True}
        assert native.request(
            env,
            "queue_extend",
            {
                "tracks": [{"video_id": "third", "title": "Third"}],
            },
        ) == {"ok": True}
        assert [
            track["video_id"]
            for track in native.request(env, "queue")["data"]["tracks"]
        ] == ["second", "third"]
        if mode == "mpris":
            assert _playerctl("metadata", "title") == "Second"
            assert _playerctl("status") == "Paused"
        assert native.request(env, "queue_remove", {"index": 0}) == {"ok": True}
        assert native.request(env, "status")["data"]["track"] is None
        if mode == "mpris":
            assert _playerctl("status") == "Stopped"
        assert native.request_shutdown(process, env, shutdown_method) == 0
        state = json.loads((profile / "session.json").read_text())
        assert state["volume"] == 37
        assert state["resume"] is None
        assert state["queue_tracks"][0]["video_id"] == "third"
        assert native.endpoint_is_gone(env)
        assert not (profile / "muse-backend.pid").exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def _launch_child(
    tmp_path: Path,
    *,
    detached: bool,
    mode: str,
    shutdown_method: str,
) -> None:
    root = tmp_path / "run"
    with tempfile.TemporaryDirectory(prefix="paraelio-ipc-") as runtime:
        env = native.isolated_environment(root, runtime=Path(runtime))
        profile = native.profile_directory(env)
        ensure_private_directory(profile)
        if mode == "common":
            (profile / "config.toml").write_text(
                "[mpris]\nenabled = false\n", encoding="utf-8"
            )
        if not detached:
            (profile / "auth.json").write_text('{"cookie":"test"}', encoding="utf-8")
        track = {"video_id": "video-id", "title": "Song", "duration": 90}
        resume = {"video_id": "video-id", "position": 12}
        if detached:
            resume.update({"track": track, "next_index": 0})
        (profile / "session.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "queue_tracks": [{"video_id": "next"}] if detached else [track],
                    "queue_index": -1 if detached else 0,
                    "resume": resume,
                }
            ),
            encoding="utf-8",
        )
        command = [
            sys.executable,
            __file__,
            "--child",
            str(detached),
            mode,
            shutdown_method,
        ]
        if mode == "mpris":
            command = ["dbus-run-session", "--", *command]
        subprocess.run(command, env=env, timeout=40, check=True)


@pytest.mark.skipif(
    not native.has_usable_libmpv(),
    reason="requires a usable native libmpv",
)
@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize("shutdown_method", _SHUTDOWN_METHODS)
def test_foreground_server_over_real_ipc(tmp_path, detached, shutdown_method):
    _launch_child(
        tmp_path,
        detached=detached,
        mode="common",
        shutdown_method=shutdown_method,
    )


@pytest.mark.skipif(
    not _MPRIS_PREREQUISITES,
    reason="requires Linux, libmpv, dbus-run-session and playerctl",
)
@pytest.mark.parametrize("detached", [False, True])
def test_foreground_server_exposes_mpris(tmp_path, detached):
    _launch_child(
        tmp_path,
        detached=detached,
        mode="mpris",
        shutdown_method="sigterm",
    )


if __name__ == "__main__" and sys.argv[1] == "--child":
    _run_child(sys.argv[2] == "True", sys.argv[3], sys.argv[4])
