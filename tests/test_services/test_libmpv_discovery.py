"""Tests for Homebrew and Windows libmpv discovery (#90, #101, #104)."""

import os
import sys
from pathlib import Path

import pytest

from paraelio_backend.services import player
from paraelio_backend.utils.doctor import _libmpv_status


def _write_pe(path: Path, machine: int = 0x8664) -> None:
    data = bytearray(128)
    data[0:2] = b"MZ"
    data[60:64] = (64).to_bytes(4, "little")
    data[64:68] = b"PE\0\0"
    data[68:70] = machine.to_bytes(2, "little")
    path.write_bytes(data)


class TestFindBrewLibmpv:
    def test_returns_none_when_no_brew_dirs(self, monkeypatch, tmp_path):
        monkeypatch.setattr(player, "_BREW_LIB_DIRS", (tmp_path / "missing",))
        assert player._find_brew_libmpv() is None

    def test_finds_linux_so(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "linux")
        lib = tmp_path / "libmpv.so.2"
        lib.touch()
        monkeypatch.setattr(player, "_BREW_LIB_DIRS", (tmp_path,))
        assert player._find_brew_libmpv() == str(lib)

    def test_prefers_unversioned_name(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "linux")
        (tmp_path / "libmpv.so.2").touch()
        plain = tmp_path / "libmpv.so"
        plain.touch()
        monkeypatch.setattr(player, "_BREW_LIB_DIRS", (tmp_path,))
        assert player._find_brew_libmpv() == str(plain)

    def test_ignores_unrelated_files(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "linux")
        (tmp_path / "libfoo.so").touch()
        monkeypatch.setattr(player, "_BREW_LIB_DIRS", (tmp_path,))
        assert player._find_brew_libmpv() is None


class TestWindowsLibmpvDiscovery:
    def test_finds_x64_dll_in_trusted_directory(self, tmp_path):
        _write_pe(tmp_path / "libmpv-2.dll")

        assert player._find_windows_libmpv((tmp_path,)) == str(
            (tmp_path / "libmpv-2.dll").resolve()
        )

    def test_prefers_pinned_name_over_alternative(self, tmp_path):
        _write_pe(tmp_path / "libmpv-2.dll")
        _write_pe(tmp_path / "mpv-2.dll")

        assert player._find_windows_libmpv((tmp_path,)).endswith("libmpv-2.dll")

    def test_rejects_wrong_architecture_and_non_pe_files(self, tmp_path, caplog):
        _write_pe(tmp_path / "libmpv-2.dll", machine=0x014C)  # x86
        assert player._find_windows_libmpv((tmp_path,)) is None
        assert "non-x64" in caplog.text

        (tmp_path / "libmpv-2.dll").write_text("not a library", encoding="utf-8")
        assert player._find_windows_libmpv((tmp_path,)) is None

    def test_rejects_relative_search_directories(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        directory = tmp_path / "libmpv"
        directory.mkdir()
        _write_pe(directory / "libmpv-2.dll")

        assert player._find_windows_libmpv((Path("libmpv"),)) is None

    @pytest.mark.skipif(os.name == "nt", reason="POSIX symlink fixture")
    def test_rejects_symlinked_dll(self, tmp_path):
        target = tmp_path / "outside.dll"
        _write_pe(target)
        directory = tmp_path / "libmpv"
        directory.mkdir()
        (directory / "libmpv-2.dll").symlink_to(target)

        assert player._find_windows_libmpv((directory,)) is None

    def test_search_directories_are_absolute_and_never_cwd(self, monkeypatch, tmp_path):
        monkeypatch.setattr(player, "_WINDOWS_LIB_DIRS", None)
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        monkeypatch.chdir(tmp_path)

        source_dirs = player._windows_libmpv_dirs()
        assert source_dirs
        assert all(directory.is_absolute() for directory in source_dirs)
        assert all(directory != Path.cwd() for directory in source_dirs)

        app = tmp_path / "app"
        monkeypatch.setattr(sys, "frozen", True)
        monkeypatch.setattr(sys, "executable", str(app / "paraelio-backend.exe"))
        assert player._windows_libmpv_dirs() == (app.resolve(),)

    def test_frozen_build_and_source_checkout_use_explicit_dirs(self, monkeypatch, tmp_path):
        monkeypatch.setattr(player, "_WINDOWS_LIB_DIRS", None)
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        release = tmp_path / "release"
        release.mkdir()
        _write_pe(release / "libmpv-2.dll")

        app = tmp_path / "app"
        app.mkdir()
        _write_pe(app / "libmpv-2.dll")
        monkeypatch.setattr(sys, "frozen", True)
        monkeypatch.setattr(sys, "executable", str(app / "paraelio-backend.exe"))
        assert player._find_windows_libmpv() == str((app / "libmpv-2.dll").resolve())


class TestDoctorLibmpvStatus:
    def test_reports_status_line(self):
        line = _libmpv_status()
        assert line.startswith("libmpv: ")
        # In the test environment mpv is either genuinely loadable (OK) or
        # stubbed (NOT LOADABLE) — both are valid doctor outputs.
        assert ("OK" in line) or ("NOT LOADABLE" in line)
