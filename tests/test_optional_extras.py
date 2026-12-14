"""Base installs must import and run without any optional integration extra."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_IMPORT_WITHOUT_EXTRAS = r"""
import sys

BLOCKED = {
    "anyascii",
    "pypresence",
    "pylast",
    "rich",
    "spotipy",
    "spotify_scraper",
    "thefuzz",
}


class Blocker:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".", 1)[0] in BLOCKED:
            raise ModuleNotFoundError(fullname)
        return None


sys.meta_path.insert(0, Blocker())
import paraelio_backend.cli  # noqa: F401
from paraelio_backend.services import discord_rpc, lastfm, spotify_import
from paraelio_backend.utils.transliteration import transliterate_line

assert spotify_import._HAS_SPOTIFY_DEPS is False
assert transliterate_line.__wrapped__("東京") == "東京"
print("ok")
"""


def test_core_imports_without_optional_integration_packages():
    result = subprocess.run(
        [sys.executable, "-c", _IMPORT_WITHOUT_EXTRAS],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
