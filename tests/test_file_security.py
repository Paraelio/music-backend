"""Private storage guarantees for files and directories."""

from __future__ import annotations

import os
import stat

import pytest

from paraelio_backend import file_security


def _symlink_or_skip(link, target, **kwargs):
    try:
        link.symlink_to(target, **kwargs)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks are unavailable: {exc}")


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode assertions")
def test_ensure_private_directory_creates_owner_only_tree(tmp_path):
    target = tmp_path / "config" / "logs"

    file_security.ensure_private_directory(target)

    assert target.is_dir()
    assert stat.S_IMODE(target.stat().st_mode) == 0o700


def test_ensure_private_directory_rejects_symlink(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    _symlink_or_skip(link, real, target_is_directory=True)

    with pytest.raises(file_security.InsecurePathError):
        file_security.ensure_private_directory(link)


def test_ensure_private_directory_rejects_regular_file(tmp_path):
    target = tmp_path / "config"
    target.write_text("not a directory", encoding="utf-8")

    with pytest.raises(OSError):
        file_security.ensure_private_directory(target)


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode assertions")
def test_secure_open_creates_owner_only_file(tmp_path):
    target = tmp_path / "auth.json"

    fd = file_security.secure_open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        os.write(fd, b"secret")
    finally:
        os.close(fd)

    assert target.read_text(encoding="utf-8") == "secret"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="symlink semantics differ on Windows")
def test_secure_open_refuses_a_symlink(tmp_path):
    target = tmp_path / "outside"
    target.write_text("do not touch", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(target)

    with pytest.raises(OSError):
        file_security.secure_open(link, os.O_WRONLY | os.O_CREAT)

    assert target.read_text(encoding="utf-8") == "do not touch"


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode assertions")
def test_validate_private_path_accepts_private_file_and_rejects_broad_mode(tmp_path):
    target = tmp_path / "auth.json"
    target.write_text("secret", encoding="utf-8")
    target.chmod(0o600)
    file_security.validate_private_path(target)

    target.chmod(0o640)
    with pytest.raises(file_security.InsecurePathError):
        file_security.validate_private_path(target)


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership assertion")
def test_validate_private_path_rejects_foreign_owner(tmp_path, monkeypatch):
    target = tmp_path / "auth.json"
    target.write_text("secret", encoding="utf-8")
    target.chmod(0o600)
    monkeypatch.setattr(file_security.os, "geteuid", lambda: os.stat(target).st_uid + 1)

    with pytest.raises(file_security.InsecurePathError):
        file_security.validate_private_path(target)


def test_validate_private_path_rejects_symlink(tmp_path):
    target = tmp_path / "auth.json"
    target.write_text("secret", encoding="utf-8")
    link = tmp_path / "link"
    _symlink_or_skip(link, target)

    with pytest.raises(file_security.InsecurePathError):
        file_security.validate_private_path(link)


@pytest.mark.skipif(os.name == "nt", reason="off-Windows guard assertion")
def test_windows_helpers_refuse_to_run_off_windows():
    with pytest.raises(RuntimeError):
        with file_security._windows_api():
            pass
    with pytest.raises(RuntimeError):
        file_security.windows_current_user_sid()
    with pytest.raises(RuntimeError):
        file_security.windows_process_user_sid(1234)
    with pytest.raises(RuntimeError):
        file_security.windows_current_session_id()
    with pytest.raises(RuntimeError):
        file_security.windows_process_session_id(1234)
    with pytest.raises(RuntimeError):
        with file_security.windows_private_security_attributes():
            pass


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows DACLs")
def test_windows_secure_open_creates_private_file_and_reopens_without_truncating(tmp_path):
    target = tmp_path / "private"
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
    fd = file_security.secure_open(target, flags)
    try:
        assert not os.get_inheritable(fd)
        os.write(fd, b"original")
    finally:
        os.close(fd)

    with pytest.raises(FileExistsError):
        file_security.secure_open(target, flags)
    file_security.validate_private_path(target)

    fd = file_security.secure_open(target, os.O_RDWR | os.O_CREAT)
    try:
        assert os.read(fd, 8) == b"original"
    finally:
        os.close(fd)

    fd = file_security.secure_open(target, os.O_WRONLY | os.O_TRUNC)
    os.close(fd)
    assert target.read_bytes() == b""


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows DACLs")
def test_windows_secure_open_does_not_truncate_existing_file_with_unprotected_dacl(tmp_path):
    target = tmp_path / "existing"
    target.write_bytes(b"preserve me")

    with pytest.raises(file_security.InsecurePathError):
        file_security.secure_open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)

    assert target.read_bytes() == b"preserve me"
    file_security.apply_private_mode(target)
    file_security.validate_private_path(target)


def test_windows_secure_open_refuses_missing_private_parent(tmp_path, monkeypatch):
    monkeypatch.setattr(file_security, "_is_windows", lambda: True)

    with pytest.raises(file_security.InsecurePathError):
        file_security.secure_open(tmp_path / "missing" / "auth.json", os.O_WRONLY | os.O_CREAT)


def test_replace_file_retries_transient_windows_sharing_error(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.write_text("new", encoding="utf-8")
    destination = tmp_path / "destination"
    destination.write_text("old", encoding="utf-8")
    real_replace = os.replace
    attempts: list[int] = []

    def flaky_replace(current, target):
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError(13, "sharing violation")
        real_replace(current, target)

    monkeypatch.setattr(file_security, "_is_windows", lambda: True)
    monkeypatch.setattr(file_security.os, "replace", flaky_replace)
    monkeypatch.setattr(file_security.time, "sleep", lambda _seconds: None)

    file_security.replace_file(source, destination)

    assert len(attempts) == 3
    assert destination.read_text(encoding="utf-8") == "new"


def test_replace_file_gives_up_after_the_windows_retry_budget(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.write_text("new", encoding="utf-8")
    destination = tmp_path / "destination"
    destination.write_text("old", encoding="utf-8")

    def always_busy(_current, _target):
        raise PermissionError(13, "sharing violation")

    monkeypatch.setattr(file_security, "_is_windows", lambda: True)
    monkeypatch.setattr(file_security.os, "replace", always_busy)

    with pytest.raises(PermissionError):
        file_security.replace_file(source, destination, timeout=0)

    assert destination.read_text(encoding="utf-8") == "old"


def test_replace_file_does_not_retry_other_errors(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.touch()
    destination = tmp_path / "destination"
    attempts: list[int] = []

    def full_disk(_current, _target):
        attempts.append(1)
        raise OSError(28, "no space left")

    monkeypatch.setattr(file_security, "_is_windows", lambda: True)
    monkeypatch.setattr(file_security.os, "replace", full_disk)

    with pytest.raises(OSError):
        file_security.replace_file(source, destination)

    assert len(attempts) == 1


def test_replace_file_keeps_single_call_on_posix(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.write_text("new", encoding="utf-8")
    destination = tmp_path / "destination"
    destination.write_text("old", encoding="utf-8")
    real_replace = os.replace
    attempts: list[int] = []

    def flaky_replace(current, target):
        attempts.append(1)
        if len(attempts) < 2:
            raise PermissionError(13, "sharing violation")
        real_replace(current, target)

    monkeypatch.setattr(file_security, "_is_windows", lambda: False)
    monkeypatch.setattr(file_security.os, "replace", flaky_replace)

    with pytest.raises(PermissionError):
        file_security.replace_file(source, destination)

    assert len(attempts) == 1
