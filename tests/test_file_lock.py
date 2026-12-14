"""Cross-platform exclusive lock primitives."""

from __future__ import annotations

import errno
import os
import stat
import sys
from types import SimpleNamespace

import pytest

from paraelio_backend import file_lock


def test_lock_file_excludes_second_holder_and_releases(tmp_path):
    path = tmp_path / "auth.json.lock"
    first = file_lock.open_lock_file(path)
    second = file_lock.open_lock_file(path)
    released = False
    try:
        assert file_lock.try_lock(first) is True
        assert file_lock.try_lock(second) is False
        file_lock.release_lock(first)
        released = True
        assert file_lock.try_lock(second) is True
    finally:
        if not released:
            os.close(first)
        file_lock.release_lock(second)


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode assertion")
def test_lock_file_is_owner_only(tmp_path):
    path = tmp_path / "auth.json.lock"
    os.close(file_lock.open_lock_file(path))

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_windows_branch_locks_fixed_range_at_offset_zero(tmp_path, monkeypatch):
    calls: list[tuple[int, int]] = []
    fake_msvcrt = SimpleNamespace(
        LK_NBLCK=2,
        LK_UNLCK=0,
        locking=lambda fd, mode, size: calls.append((mode, size)),
    )
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(file_lock.sys, "platform", "win32")
    fd = os.open(tmp_path / "auth.lock", os.O_RDWR | os.O_CREAT)
    released = False
    try:
        assert file_lock.try_lock(fd) is True
        file_lock.release_lock(fd)
        released = True
        assert calls == [(fake_msvcrt.LK_NBLCK, 1), (fake_msvcrt.LK_UNLCK, 1)]
    finally:
        if not released:
            os.close(fd)


def test_windows_contention_returns_false_but_real_errors_propagate(tmp_path, monkeypatch):
    class FakeMsvcrt:
        LK_NBLCK = 2
        LK_UNLCK = 0
        error = errno.EACCES

        @staticmethod
        def locking(fd, mode, size):
            raise OSError(FakeMsvcrt.error, "locking failed")

    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    monkeypatch.setattr(file_lock.sys, "platform", "win32")
    fd = os.open(tmp_path / "auth.lock", os.O_RDWR | os.O_CREAT)
    try:
        assert file_lock.try_lock(fd) is False

        FakeMsvcrt.error = errno.EIO
        with pytest.raises(OSError):
            file_lock.try_lock(fd)
    finally:
        os.close(fd)
