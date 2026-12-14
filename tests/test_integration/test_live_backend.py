"""Opt-in read-only account and public-stream integration test."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from paraelio_backend.file_security import ensure_private_directory
from tests.test_integration import native_harness as native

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


def _link_auth(source: Path, destination: Path) -> None:
    """Link credentials into the disposable profile without copying bytes."""
    try:
        destination.symlink_to(source)
        return
    except (OSError, NotImplementedError):
        pass
    try:
        os.link(source, destination)
    except OSError as exc:
        pytest.skip(f"cannot link opt-in auth file into an isolated profile: {exc}")


@pytest.mark.skipif(
    not _AUTH_FILE or not native.has_usable_libmpv(),
    reason="requires opt-in credentials and a usable native libmpv",
)
def test_live_authenticated_lookup_and_public_playback(tmp_path):
    auth = Path(_AUTH_FILE)
    original_digest = hashlib.sha256(auth.read_bytes()).digest()
    with tempfile.TemporaryDirectory(prefix="paraelio-live-") as runtime:
        env = native.isolated_environment(tmp_path / "run", runtime=Path(runtime))
        profile = native.profile_directory(env)
        ensure_private_directory(profile)
        _link_auth(auth, profile / "auth.json")
        (profile / "config.toml").write_text(
            "[playback]\nsync_history_to_youtube_music = false\n[mpris]\nenabled = false\n",
            encoding="utf-8",
        )
        process = subprocess.Popen([sys.executable, "-c", _ENTRY, "serve"], env=env)
        try:
            native.wait_until_ready(process, env)
            assert native.request(env, "library_albums", {"limit": 1})["ok"]
            assert native.request(env, "play", {"video_id": "dQw4w9WgXcQ"})["ok"]
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                state = native.request(env, "status")["data"]
                if state["position"] > 0.1:
                    break
                if state["last_error"]:
                    pytest.fail("player reported an error during public playback")
                time.sleep(0.25)
            else:
                pytest.fail("public playback did not progress")
            assert native.request_shutdown(process, env, "lifecycle") == 0
            assert hashlib.sha256(auth.read_bytes()).digest() == original_digest
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
