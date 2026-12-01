"""Build a standalone executable for the current operating system."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    (root / "build").mkdir(exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--specpath",
            str(root / "build"),
            "--name",
            "muse-backend",
            "--exclude-module",
            "PIL",
            "--collect-all",
            "muse_backend",
            "--collect-data",
            "ytmusicapi",
            str(root / "scripts" / "binary_entry.py"),
        ],
        cwd=root,
        check=True,
    )


if __name__ == "__main__":
    main()
