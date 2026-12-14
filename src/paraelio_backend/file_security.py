"""Private storage primitives for Linux and Windows.

POSIX modes are not an access-control mechanism on Windows: ``chmod`` there
only toggles the read-only attribute. Windows storage is therefore created and
verified with a protected DACL that grants the current user only, using the
Win32 security APIs through :mod:`ctypes` (already part of the standard
library). Importing this module never loads the Win32 API on other platforms.

The module is deliberately small and fail-closed: when private storage cannot
be established or verified, :class:`InsecurePathError` is raised before any
secret is written.
"""

from __future__ import annotations

import ctypes
import errno
import os
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SECURE_FILE_MODE = 0o600
SECURE_DIR_MODE = 0o700

# Win32 constants used by the private-DACL helpers.
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_READ_CONTROL = 0x00020000
_WRITE_DAC = 0x00040000
_WRITE_OWNER = 0x00080000
_FILE_READ_ATTRIBUTES = 0x00000080
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ_WRITE = 0x00000003
_FILE_SHARE_ALL = 0x00000007
_CREATE_NEW = 1
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_ATTRIBUTE_TAG_INFO = 9
_INVALID_HANDLE_VALUE = -1
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_TOKEN_OWNER = 4
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SDDL_REVISION_1 = 1
_SE_DACL_PROTECTED = 0x1000
_ACL_SIZE_INFORMATION_CLASS = 2
_ACCESS_ALLOWED_ACE_TYPE = 0
_ACCESS_DENIED_ACE_TYPE = 1
_ERROR_ALREADY_EXISTS = 183
_SHARING_VIOLATION_WINERRORS = frozenset({5, 32, 33})
_REPLACE_RETRY_SECONDS = 2.0
_REPLACE_RETRY_INTERVAL = 0.05


class InsecurePathError(OSError):
    """Private storage could not be established or verified."""


class _WindowsUnavailableError(RuntimeError):
    """Raised when a Windows-only helper runs on another platform."""


def _is_windows() -> bool:
    return sys.platform == "win32" or os.name == "nt"


# ---------------------------------------------------------------------------
# POSIX
# ---------------------------------------------------------------------------


def _validate_posix(path: Path, *, directory: bool) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise
    if stat.S_ISLNK(st.st_mode):
        raise InsecurePathError(errno.ELOOP, "private storage is a symlink", str(path))
    expected = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
    if not expected:
        kind = "directory" if directory else "regular file"
        raise InsecurePathError(errno.EINVAL, f"private storage is not a {kind}", str(path))
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        raise InsecurePathError(errno.EPERM, "private storage is owned by another user", str(path))
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise InsecurePathError(
            errno.EACCES, "private storage grants group or other access", str(path)
        )


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


@contextmanager
def _windows_api() -> Iterator[Any]:
    """Load and configure the Win32 entry points used by this module."""
    if not _is_windows():
        raise _WindowsUnavailableError("Win32 security helpers require Windows")
    import ctypes
    from ctypes import wintypes

    class _Api:
        pass

    api: Any = _Api()
    api.ctypes = ctypes
    api.wintypes = wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class AclSizeInformation(ctypes.Structure):
        _fields_ = [
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        ]

    class AceHeader(ctypes.Structure):
        _fields_ = [
            ("AceType", ctypes.c_ubyte),
            ("AceFlags", ctypes.c_ubyte),
            ("AceSize", wintypes.WORD),
        ]

    api.SECURITY_ATTRIBUTES = SecurityAttributes
    api.ACL_SIZE_INFORMATION = AclSizeInformation
    api.ACE_HEADER = AceHeader

    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcessId.restype = wintypes.DWORD
    kernel32.GetCurrentProcessId.argtypes = []
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.ProcessIdToSessionId.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
    ]
    kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel32.CreateDirectoryW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(SecurityAttributes),
    ]
    kernel32.CreateDirectoryW.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SecurityAttributes),
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE

    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi32.ConvertStringSidToSidW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.WORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
    advapi32.GetSecurityInfo.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetSecurityInfo.restype = wintypes.DWORD
    advapi32.SetSecurityInfo.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.SetSecurityInfo.restype = wintypes.DWORD
    advapi32.GetAclInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    advapi32.GetAclInformation.restype = wintypes.BOOL
    advapi32.GetAce.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    advapi32.EqualSid.restype = wintypes.BOOL

    api.advapi32 = advapi32
    api.kernel32 = kernel32
    yield api


def _win_error(api: object, message: str) -> OSError:
    ctypes = api.ctypes  # type: ignore[attr-defined]
    return OSError(ctypes.get_last_error(), message)  # type: ignore[attr-defined]


def _win_current_sid_string(api: object, information_class: int = _TOKEN_USER) -> str:
    ctypes = api.ctypes  # type: ignore[attr-defined]
    wintypes = api.wintypes  # type: ignore[attr-defined]
    advapi32 = api.advapi32  # type: ignore[attr-defined]
    kernel32 = api.kernel32  # type: ignore[attr-defined]

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)
    ):
        raise _win_error(api, "OpenProcessToken failed")
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, information_class, None, 0, ctypes.byref(size))
        if size.value == 0:
            raise _win_error(api, "GetTokenInformation failed")
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
            token, information_class, buffer, size.value, ctypes.byref(size)
        ):
            raise _win_error(api, "GetTokenInformation failed")
        # Both TOKEN_USER and TOKEN_OWNER start with a SID pointer.
        sid_pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents
        sid_string = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid_pointer, ctypes.byref(sid_string)):
            raise _win_error(api, "ConvertSidToStringSidW failed")
        try:
            return str(sid_string.value)
        finally:
            kernel32.LocalFree(sid_string)
    finally:
        kernel32.CloseHandle(token)


@contextmanager
def _win_sid(api: object, sid_string: str) -> Iterator[ctypes.c_void_p]:  # type: ignore[name-defined]
    ctypes = api.ctypes  # type: ignore[attr-defined]
    advapi32 = api.advapi32  # type: ignore[attr-defined]
    kernel32 = api.kernel32  # type: ignore[attr-defined]
    sid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(sid_string, ctypes.byref(sid)):
        raise _win_error(api, "ConvertStringSidToSidW failed")
    try:
        yield sid
    finally:
        kernel32.LocalFree(sid)


@contextmanager
def _win_private_descriptor(
    api: Any, sid_string: str, *, inherit: bool = False
) -> Iterator[ctypes.c_void_p]:
    ctypes = api.ctypes  # type: ignore[attr-defined]
    advapi32 = api.advapi32  # type: ignore[attr-defined]
    kernel32 = api.kernel32  # type: ignore[attr-defined]
    inheritance = "OICI" if inherit else ""
    sddl = f"O:{sid_string}D:P(A;{inheritance};FA;;;{sid_string})"
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), None
    ):
        raise _win_error(api, "cannot build private security descriptor")
    try:
        yield descriptor
    finally:
        kernel32.LocalFree(descriptor)


def _win_assert_not_reparse(api: Any, handle: int, path: Path) -> None:
    # FILE_ATTRIBUTE_TAG_INFO contains FileAttributes followed by ReparseTag.
    info = (api.wintypes.DWORD * 2)()
    if not api.kernel32.GetFileInformationByHandleEx(
        handle, _FILE_ATTRIBUTE_TAG_INFO, api.ctypes.byref(info), api.ctypes.sizeof(info)
    ):
        raise _win_error(api, "cannot inspect private storage attributes")
    if info[0] & _FILE_ATTRIBUTE_REPARSE_POINT:
        raise InsecurePathError(errno.ELOOP, "private storage is a reparse point", str(path))


def _win_open_handle(
    api: Any,
    path: Path,
    access: int,
    *,
    disposition: int = _OPEN_EXISTING,
    attributes: Any = None,
    directory: bool = False,
    share_mode: int = _FILE_SHARE_ALL,
) -> int:
    flags = _FILE_FLAG_OPEN_REPARSE_POINT
    if directory:
        flags |= _FILE_FLAG_BACKUP_SEMANTICS
    handle = api.kernel32.CreateFileW(
        str(path),
        access | _FILE_READ_ATTRIBUTES,
        share_mode,
        attributes,
        disposition,
        flags,
        None,
    )
    if handle in (None, 0, _INVALID_HANDLE_VALUE, api.wintypes.HANDLE(-1).value):
        raise api.ctypes.WinError(api.ctypes.get_last_error())
    try:
        _win_assert_not_reparse(api, handle, path)
    except BaseException:
        api.kernel32.CloseHandle(handle)
        raise
    return int(handle)


@contextmanager
def _win_file_security(api: Any, handle: int, path: Path) -> Iterator[tuple]:
    ctypes = api.ctypes
    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    error = api.advapi32.GetSecurityInfo(
        handle,
        _SE_FILE_OBJECT,
        _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
        ctypes.byref(owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if error:
        raise InsecurePathError(error, "cannot read private storage security", str(path))
    try:
        yield owner, dacl, descriptor
    finally:
        api.kernel32.LocalFree(descriptor)


def _win_validate_handle(api: Any, handle: int, path: Path) -> None:
    ctypes = api.ctypes
    wintypes = api.wintypes
    advapi32 = api.advapi32
    with _win_file_security(api, handle, path) as (owner, dacl, descriptor):
        if not owner.value or not dacl.value:
            raise InsecurePathError(errno.EACCES, "private storage has no owner/DACL", str(path))
        sid_string = _win_current_sid_string(api)
        with _win_sid(api, sid_string) as current_sid:
            if not advapi32.EqualSid(owner, current_sid):
                raise InsecurePathError(
                    errno.EPERM, "private storage is owned by another user", str(path)
                )
            control = wintypes.WORD()
            revision = wintypes.DWORD()
            if not advapi32.GetSecurityDescriptorControl(
                descriptor, ctypes.byref(control), ctypes.byref(revision)
            ):
                raise _win_error(api, "cannot read security descriptor control")
            if not control.value & _SE_DACL_PROTECTED:
                raise InsecurePathError(
                    errno.EACCES, "private storage inherits a broad DACL", str(path)
                )
            info = api.ACL_SIZE_INFORMATION()
            if not advapi32.GetAclInformation(
                dacl,
                ctypes.byref(info),
                ctypes.sizeof(info),
                _ACL_SIZE_INFORMATION_CLASS,
            ):
                raise _win_error(api, "cannot inspect private DACL")
            allowed = 0
            for index in range(info.AceCount):
                ace = ctypes.c_void_p()
                if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                    raise _win_error(api, "cannot inspect private DACL entry")
                header = ctypes.cast(ace, ctypes.POINTER(api.ACE_HEADER)).contents
                if header.AceType != _ACCESS_ALLOWED_ACE_TYPE:
                    raise InsecurePathError(
                        errno.EACCES, "private storage has an unexpected DACL entry", str(path)
                    )
                # ACCESS_ALLOWED_ACE: 4-byte header then 4-byte access mask then the SID.
                ace_sid = ctypes.c_void_p(ace.value + 8)
                if not advapi32.EqualSid(ace_sid, current_sid):
                    raise InsecurePathError(
                        errno.EACCES, "private storage grants access to another user", str(path)
                    )
                allowed += 1
            if allowed != 1:
                raise InsecurePathError(
                    errno.EACCES, "private storage does not grant exactly one owner", str(path)
                )


def _win_apply_private_dacl(api: Any, handle: int, path: Path) -> None:
    ctypes = api.ctypes
    wintypes = api.wintypes
    advapi32 = api.advapi32
    sid_string = _win_current_sid_string(api)
    with (
        _win_file_security(api, handle, path) as (owner, _, _),
        _win_sid(api, sid_string) as current_sid,
        _win_private_descriptor(api, sid_string) as descriptor,
    ):
        information = _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION
        owner_sid = None
        if not owner.value or not advapi32.EqualSid(owner, current_sid):
            # Files created by SQLite or a subprocess use the token's default
            # owner, which can be the Administrators group in an elevated process.
            with _win_sid(api, _win_current_sid_string(api, _TOKEN_OWNER)) as default_owner:
                if not owner.value or not advapi32.EqualSid(owner, default_owner):
                    raise InsecurePathError(
                        errno.EPERM, "private storage is owned by another user", str(path)
                    )
            information |= _OWNER_SECURITY_INFORMATION
            owner_sid = current_sid
        present = wintypes.BOOL()
        dacl = ctypes.c_void_p()
        defaulted = wintypes.BOOL()
        if not advapi32.GetSecurityDescriptorDacl(
            descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
        ):
            raise _win_error(api, "cannot read private security descriptor")
        error = advapi32.SetSecurityInfo(
            wintypes.HANDLE(handle),
            _SE_FILE_OBJECT,
            information,
            owner_sid,
            None,
            dacl,
            None,
        )
        if error:
            raise InsecurePathError(error, "cannot apply private DACL", str(path))


def _win_validate_path(path: Path, *, directory: bool = False) -> None:
    with _windows_api() as api:
        handle = _win_open_handle(api, path, _READ_CONTROL, directory=directory)
        try:
            _win_validate_handle(api, handle, path)
        finally:
            api.kernel32.CloseHandle(api.wintypes.HANDLE(handle))  # type: ignore[attr-defined]


def _win_ensure_private_directory(path: Path) -> None:
    if path.exists():
        if not path.is_dir():
            raise InsecurePathError(errno.ENOTDIR, "private root is not a directory", str(path))
        _win_validate_path(path, directory=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with _windows_api() as api, _win_security_attributes(api, inherit=True) as attributes:
        created = api.kernel32.CreateDirectoryW(str(path), api.ctypes.byref(attributes))
        if not created:
            error = api.ctypes.get_last_error()
            if error != _ERROR_ALREADY_EXISTS:
                raise InsecurePathError(error, "cannot create private directory", str(path))
            if not path.is_dir():
                raise InsecurePathError(
                    errno.ENOTDIR, "private root is not a directory", str(path)
                )
    _win_validate_path(path, directory=True)


def _win_secure_open(path: Path, flags: int) -> int:
    import msvcrt

    access = _GENERIC_WRITE if flags & os.O_WRONLY else _GENERIC_READ
    if flags & os.O_RDWR:
        access |= _GENERIC_WRITE
    disposition = _OPEN_EXISTING
    if flags & os.O_CREAT:
        disposition = _CREATE_NEW if flags & os.O_EXCL else _OPEN_ALWAYS
    with _windows_api() as api, _win_security_attributes(api) as attributes:
        handle = _win_open_handle(
            api,
            path,
            access | _READ_CONTROL,
            disposition=disposition,
            attributes=api.ctypes.byref(attributes),
            share_mode=_FILE_SHARE_READ_WRITE,
        )
        try:
            _win_validate_handle(api, handle, path)
            fd_flags = flags & (os.O_RDONLY | os.O_WRONLY | os.O_RDWR | os.O_APPEND)
            fd = msvcrt.open_osfhandle(handle, fd_flags | os.O_BINARY | os.O_NOINHERIT)
        except BaseException:
            api.kernel32.CloseHandle(handle)
            raise
    try:
        # OPEN_ALWAYS leaves an existing file intact until its DACL is verified.
        if flags & os.O_TRUNC:
            os.ftruncate(fd, 0)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _win_apply_mode(path: Path, mode: int) -> None:
    if path.is_dir():
        _win_ensure_private_directory(path)
        return
    with _windows_api() as api:
        handle = _win_open_handle(api, path, _READ_CONTROL | _WRITE_DAC | _WRITE_OWNER)
        try:
            _win_apply_private_dacl(api, handle, path)
            _win_validate_handle(api, handle, path)
        finally:
            api.kernel32.CloseHandle(api.wintypes.HANDLE(handle))  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def ensure_private_directory(path: Path | str, mode: int = SECURE_DIR_MODE) -> None:
    """Create *path* (and parents) and make it owner-only.

    On POSIX this applies *mode* (default 0700). On Windows the directory is
    created atomically with a protected DACL granting the current user only;
    an existing directory is validated and rejected when it is a reparse
    point, owned by someone else or inherits a broader DACL.
    """
    target = Path(path)
    if _is_windows():
        _win_ensure_private_directory(target)
        return
    target.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise InsecurePathError(errno.ELOOP, "private root is a symlink", str(target))
    os.chmod(target, mode)


def apply_private_mode(path: Path | str, mode: int = SECURE_FILE_MODE) -> None:
    """Apply owner-only storage to an existing app-owned path."""
    target = Path(path)
    if _is_windows():
        _win_apply_mode(target, mode)
        return
    os.chmod(target, mode)


def secure_open(path: Path | str, flags: int, mode: int = SECURE_FILE_MODE) -> int:
    """Open *path* for the application, never through a symlink/reparse point.

    On POSIX ``O_NOFOLLOW`` is added when the platform provides it. On Windows
    the parent directory must already be private. New files are created with a
    protected owner-only DACL; existing files must already have one.
    """
    target = Path(path)
    if _is_windows():
        parent = target.parent
        if not parent.exists():
            raise InsecurePathError(errno.ENOENT, "private parent is missing", str(parent))
        _win_validate_path(parent, directory=True)
        return _win_secure_open(target, flags)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    return os.open(str(target), flags | nofollow, mode)


def validate_private_path(path: Path | str, *, directory: bool = False) -> None:
    """Verify that *path* is app-owned and grants no access to other users."""
    target = Path(path)
    if _is_windows():
        if directory and not target.is_dir():
            raise InsecurePathError(errno.ENOTDIR, "private root is not a directory", str(target))
        _win_validate_path(target, directory=directory)
        return
    _validate_posix(target, directory=directory)


def secure_chmod(path: Path | str, mode: int) -> None:
    """Compatibility wrapper used by existing path and storage modules."""
    apply_private_mode(path, mode)


def _is_transient_windows_error(error: OSError) -> bool:
    winerror = getattr(error, "winerror", None)
    if winerror is not None:
        return winerror in _SHARING_VIOLATION_WINERRORS
    return error.errno in {errno.EACCES, errno.EBUSY}


def replace_file(
    source: Path | str,
    destination: Path | str,
    *,
    timeout: float = _REPLACE_RETRY_SECONDS,
    interval: float = _REPLACE_RETRY_INTERVAL,
) -> None:
    """Atomically replace *destination* with *source*.

    Windows refuses to replace a file another process still holds open. Retry
    transient sharing/access errors for a bounded time so readers closing soon
    after a save do not fail the write; other errors propagate immediately.
    POSIX keeps the single ``os.replace`` call.
    """
    if not _is_windows():
        os.replace(source, destination)
        return
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(source, destination)
            return
        except OSError as error:
            if not _is_transient_windows_error(error) or time.monotonic() >= deadline:
                raise
            time.sleep(interval)


def unlink_file(
    path: Path | str,
    *,
    missing_ok: bool = True,
    timeout: float = _REPLACE_RETRY_SECONDS,
    interval: float = _REPLACE_RETRY_INTERVAL,
) -> None:
    """Remove *path*, retrying transient Windows sharing violations."""
    target = Path(path)
    if not _is_windows():
        target.unlink(missing_ok=missing_ok)
        return
    deadline = time.monotonic() + timeout
    while True:
        try:
            target.unlink(missing_ok=missing_ok)
            return
        except OSError as error:
            if not _is_transient_windows_error(error) or time.monotonic() >= deadline:
                raise
            time.sleep(interval)


# ---------------------------------------------------------------------------
# Windows identity helpers shared with the named-pipe transport
# ---------------------------------------------------------------------------


def windows_current_user_sid() -> str:
    """Return the current process user SID as a string."""
    with _windows_api() as api:
        return _win_current_sid_string(api)


def windows_process_user_sid(pid: int) -> str | None:
    """Return the user SID owning *pid*, or None when it cannot be read."""
    if pid <= 0:
        return None
    with _windows_api() as api:
        ctypes = api.ctypes  # type: ignore[attr-defined]
        wintypes = api.wintypes  # type: ignore[attr-defined]
        advapi32 = api.advapi32  # type: ignore[attr-defined]
        kernel32 = api.kernel32  # type: ignore[attr-defined]
        process = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not process:
            return None
        try:
            token = wintypes.HANDLE()
            if not advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
                return None
            try:
                size = wintypes.DWORD(0)
                advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
                if size.value == 0:
                    return None
                buffer = ctypes.create_string_buffer(size.value)
                if not advapi32.GetTokenInformation(
                    token, _TOKEN_USER, buffer, size.value, ctypes.byref(size)
                ):
                    return None
                sid_pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents
                sid_string = wintypes.LPWSTR()
                if not advapi32.ConvertSidToStringSidW(
                    sid_pointer, ctypes.byref(sid_string)
                ):
                    return None
                try:
                    return str(sid_string.value)
                finally:
                    kernel32.LocalFree(sid_string)
            finally:
                kernel32.CloseHandle(token)
        finally:
            kernel32.CloseHandle(process)


def windows_current_session_id() -> int:
    """Return the current process session ID."""
    with _windows_api() as api:
        ctypes = api.ctypes  # type: ignore[attr-defined]
        wintypes = api.wintypes  # type: ignore[attr-defined]
        kernel32 = api.kernel32  # type: ignore[attr-defined]
        session = wintypes.DWORD()
        if not kernel32.ProcessIdToSessionId(
            kernel32.GetCurrentProcessId(), ctypes.byref(session)
        ):
            raise _win_error(api, "ProcessIdToSessionId failed")
        return int(session.value)


def windows_process_session_id(pid: int) -> int | None:
    """Return the session ID of *pid*, or None when it cannot be read."""
    if pid <= 0:
        return None
    with _windows_api() as api:
        ctypes = api.ctypes  # type: ignore[attr-defined]
        wintypes = api.wintypes  # type: ignore[attr-defined]
        kernel32 = api.kernel32  # type: ignore[attr-defined]
        session = wintypes.DWORD()
        if not kernel32.ProcessIdToSessionId(wintypes.DWORD(pid), ctypes.byref(session)):
            return None
        return int(session.value)


@contextmanager
def _win_security_attributes(api: Any, *, inherit: bool = False) -> Iterator[Any]:
    with _win_private_descriptor(
        api, _win_current_sid_string(api), inherit=inherit
    ) as descriptor:
        attributes = api.SECURITY_ATTRIBUTES()
        attributes.nLength = api.ctypes.sizeof(attributes)
        attributes.lpSecurityDescriptor = descriptor
        attributes.bInheritHandle = False
        yield attributes


@contextmanager
def windows_private_security_attributes() -> Iterator[Any]:
    """Yield SECURITY_ATTRIBUTES backed by a protected owner-only DACL."""
    with _windows_api() as api, _win_security_attributes(api) as attributes:
        yield attributes
