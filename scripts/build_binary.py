"""Build a standalone executable for the current operating system.

Linux keeps the historical ``onefile`` artifact. Windows uses ``onedir`` so
native DLLs and data files are inspectable and do not need runtime extraction,
and so libmpv can be shipped next to the executable as documented. No artifact
is published by this script.
"""

from __future__ import annotations

import hashlib
import json
import platform as platform_module
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent


def build_command(
    *,
    platform: str = sys.platform,
    root: Path = REPO_ROOT,
    python: str = sys.executable,
) -> list[str]:
    """Return the native PyInstaller command for *platform*."""
    onedir = platform == "win32"
    return [
        python,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir" if onedir else "--onefile",
        "--specpath",
        str(root / "build"),
        "--name",
        "paraelio-backend",
        "--exclude-module",
        "PIL",
        # Collect backend modules as bytecode, without shipping raw source files.
        "--collect-submodules",
        "paraelio_backend",
        "--collect-data",
        "ytmusicapi",
        str(root / "scripts" / "binary_entry.py"),
    ]


def expected_artifact(*, platform: str = sys.platform, dist_dir: Path | None = None) -> Path:
    """Return the executable path produced by the native build."""
    dist = REPO_ROOT / "dist" if dist_dir is None else dist_dir
    if platform == "win32":
        return dist / "paraelio-backend" / "paraelio-backend.exe"
    return dist / "paraelio-backend"


def packaged_artifact(*, platform: str = sys.platform, dist_dir: Path | None = None) -> Path:
    """Return the file or directory whose contents belong in the manifest.

    Windows ``onedir`` output is the whole ``paraelio-backend`` directory, not
    just the launcher executable. Linux keeps the single-file artifact.
    """
    artifact = expected_artifact(platform=platform, dist_dir=dist_dir)
    return artifact.parent if platform == "win32" else artifact


def manifest_path(*, dist_dir: Path | None = None) -> Path:
    dist = REPO_ROOT / "dist" if dist_dir is None else dist_dir
    return dist / "paraelio-backend-manifest.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _artifact_files(artifact: Path) -> list[Path]:
    if artifact.is_dir():
        return sorted(path for path in artifact.rglob("*") if path.is_file())
    return [artifact]


def write_manifest(
    artifact: Path,
    *,
    platform: str = sys.platform,
    output: Path | None = None,
) -> Path:
    """Write an inventory of every file in *artifact* with sizes and hashes.

    The manifest records what was built; it is not a provenance or license
    approval. Windows libmpv and JS helpers still require the separate review
    described in ``docs/windows-port/CI_CD_PLAN.md``.
    """
    if not artifact.exists():
        raise FileNotFoundError(artifact)
    base = artifact.parent if artifact.is_file() else artifact
    files: list[dict[str, Any]] = []
    for path in _artifact_files(artifact):
        files.append(
            {
                "path": path.relative_to(base).as_posix(),
                "size": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )
    payload = {
        "schema": 1,
        "platform": platform,
        "artifact": artifact.name,
        "python": platform_module.python_version(),
        "machine": platform_module.machine(),
        "files": files,
    }
    destination = (
        manifest_path(dist_dir=artifact.parent) if output is None else output
    )
    destination.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return destination


def main() -> None:
    command = build_command()
    (REPO_ROOT / "build").mkdir(exist_ok=True)
    subprocess.run(command, cwd=REPO_ROOT, check=True)
    artifact = expected_artifact()
    manifest = write_manifest(packaged_artifact())
    print(f"Built {artifact}")
    print(f"Manifest {manifest}")


if __name__ == "__main__":
    main()
