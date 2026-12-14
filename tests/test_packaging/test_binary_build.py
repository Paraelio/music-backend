"""Inspectable native build commands, layouts and artifact manifests."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_build_module():
    path = REPO_ROOT / "scripts" / "build_binary.py"
    spec = importlib.util.spec_from_file_location("paraelio_build_binary", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_binary = _load_build_module()


def test_linux_build_preserves_onefile_and_binary_path(tmp_path):
    command = build_binary.build_command(
        platform="linux", root=tmp_path, python="/usr/bin/python3"
    )

    assert command[:4] == ["/usr/bin/python3", "-m", "PyInstaller", "--noconfirm"]
    assert "--onefile" in command
    assert "--onedir" not in command
    assert "--exclude-module" in command
    assert "PIL" in command
    assert command[-1] == str(tmp_path / "scripts" / "binary_entry.py")
    assert build_binary.expected_artifact(platform="linux", dist_dir=tmp_path / "dist") == (
        tmp_path / "dist" / "paraelio-backend"
    )


def test_windows_build_uses_native_onedir_layout(tmp_path):
    command = build_binary.build_command(
        platform="win32", root=tmp_path, python="C:/Python/python.exe"
    )

    assert command[0] == "C:/Python/python.exe"
    assert "--onedir" in command
    assert "--onefile" not in command
    assert "--collect-data" in command and "ytmusicapi" in command
    assert build_binary.expected_artifact(platform="win32", dist_dir=tmp_path / "dist") == (
        tmp_path / "dist" / "paraelio-backend" / "paraelio-backend.exe"
    )


def test_windows_manifest_hashes_the_whole_onedir_bundle(tmp_path):
    dist = tmp_path / "dist"
    bundle = build_binary.packaged_artifact(platform="win32", dist_dir=dist)

    assert bundle == dist / "paraelio-backend"
    assert bundle == build_binary.expected_artifact(
        platform="win32", dist_dir=dist
    ).parent
    bundle.mkdir(parents=True)
    (bundle / "paraelio-backend.exe").write_bytes(b"exe")
    (bundle / "_internal").mkdir()
    (bundle / "_internal" / "python313.dll").write_bytes(b"dll")

    manifest = build_binary.write_manifest(bundle, platform="win32")

    assert manifest == dist / "paraelio-backend-manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert {entry["path"] for entry in payload["files"]} == {
        "paraelio-backend.exe",
        "_internal/python313.dll",
    }


def test_linux_manifest_hashes_the_single_file_artifact(tmp_path):
    dist = tmp_path / "dist"
    artifact = build_binary.packaged_artifact(platform="linux", dist_dir=dist)

    assert artifact == build_binary.expected_artifact(platform="linux", dist_dir=dist)
    assert artifact == dist / "paraelio-backend"


def test_manifest_hashes_every_external_bundle_file(tmp_path):
    bundle = tmp_path / "dist" / "paraelio-backend"
    internal = bundle / "_internal"
    internal.mkdir(parents=True)
    executable = bundle / "paraelio-backend.exe"
    executable.write_bytes(b"exe")
    library = internal / "libmpv-2.dll"
    library.write_bytes(b"dll")
    catalog = internal / "ytmusicapi" / "locales" / "pt_BR" / "LC_MESSAGES" / "base.mo"
    catalog.parent.mkdir(parents=True)
    catalog.write_bytes(b"catalog")

    manifest = build_binary.write_manifest(bundle, platform="win32")

    assert manifest == tmp_path / "dist" / "paraelio-backend-manifest.json"
    assert not (bundle / manifest.name).exists()
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["schema"] == 1
    assert payload["platform"] == "win32"
    assert payload["artifact"] == "paraelio-backend"
    entries = {entry["path"]: entry for entry in payload["files"]}
    assert set(entries) == {
        "paraelio-backend.exe",
        "_internal/libmpv-2.dll",
        "_internal/ytmusicapi/locales/pt_BR/LC_MESSAGES/base.mo",
    }
    assert entries["_internal/libmpv-2.dll"]["size"] == 3
    assert entries["_internal/libmpv-2.dll"]["sha256"] == hashlib.sha256(b"dll").hexdigest()


def test_manifest_hashes_the_linux_onefile_artifact(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    executable = dist / "paraelio-backend"
    executable.write_bytes(b"single-file")

    manifest = build_binary.write_manifest(executable, platform="linux")

    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["artifact"] == "paraelio-backend"
    assert payload["files"] == [
        {
            "path": "paraelio-backend",
            "size": len(b"single-file"),
            "sha256": hashlib.sha256(b"single-file").hexdigest(),
        }
    ]
