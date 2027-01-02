from __future__ import annotations

import ctypes
import os
from ctypes import wintypes as w


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_user = ctypes.WinDLL("user32", use_last_error=True)


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("length", w.DWORD),
        ("descriptor", w.LPVOID),
        ("inheritable", w.BOOL),
    ]


_close = _bind(_kernel, "CloseHandle", w.BOOL, w.HANDLE)
_local_free = _bind(_kernel, "LocalFree", w.HLOCAL, w.HLOCAL)
_current_process = _bind(_kernel, "GetCurrentProcess", w.HANDLE)
_open_process = _bind(_kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_session_id = _bind(_kernel, "ProcessIdToSessionId", w.BOOL, w.DWORD, w.LPDWORD)
_open_token = _bind(_advapi, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
_token_information = _bind(_advapi, "GetTokenInformation", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, w.LPDWORD)
_sid_string = _bind(_advapi, "ConvertSidToStringSidW", w.BOOL, w.LPVOID, ctypes.POINTER(w.LPWSTR))
_security_descriptor = _bind(
    _advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
    w.BOOL, w.LPCWSTR, w.DWORD, ctypes.POINTER(w.LPVOID), w.LPDWORD,
)
_create_mutex = _bind(
    _kernel, "CreateMutexExW", w.HANDLE, ctypes.POINTER(_SecurityAttributes), w.LPCWSTR, w.DWORD, w.DWORD,
)
_wait = _bind(_kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
_release_mutex = _bind(_kernel, "ReleaseMutex", w.BOOL, w.HANDLE)
_open_pipe = _bind(
    _kernel, "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD,
    w.LPVOID, w.DWORD, w.DWORD, w.HANDLE,
)
_pipe_server_pid = _bind(_kernel, "GetNamedPipeServerProcessId", w.BOOL, w.HANDLE, w.LPDWORD)
_pipe_server_session = _bind(_kernel, "GetNamedPipeServerSessionId", w.BOOL, w.HANDLE, w.LPDWORD)
_pipe_client_session = _bind(_kernel, "GetNamedPipeClientSessionId", w.BOOL, w.HANDLE, w.LPDWORD)
_grant_foreground = _bind(_user, "AllowSetForegroundWindow", w.BOOL, w.DWORD)
_set_foreground = _bind(_user, "SetForegroundWindow", w.BOOL, w.HWND)

_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE_AND_MUTEX_MODIFY_STATE = 0x00100001
_WAIT_OBJECT_0 = 0
_WAIT_ABANDONED = 0x80
_WAIT_TIMEOUT = 0x102
_ERROR_INSUFFICIENT_BUFFER = 122
_GENERIC_READ_WRITE = 0xC0000000
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000
_SECURITY_SQOS_IDENTIFICATION = 0x00110000
_INVALID_HANDLE = w.HANDLE(-1).value


def _user_sid(process: int) -> str:
    token = w.HANDLE()
    if not _open_token(process, _TOKEN_QUERY, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = w.DWORD()
        _token_information(token, _TOKEN_USER, None, 0, ctypes.byref(size))
        if ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(size.value)
        if not _token_information(token, _TOKEN_USER, buffer, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(buffer, ctypes.POINTER(w.LPVOID)).contents
        result = w.LPWSTR()
        if not _sid_string(sid, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return result.value
        finally:
            _local_free(ctypes.cast(result, w.HLOCAL))
    finally:
        _close(token)


class WindowsInstance:
    def __init__(self, application_id: str) -> None:
        session = w.DWORD()
        if not _session_id(os.getpid(), ctypes.byref(session)):
            raise ctypes.WinError(ctypes.get_last_error())
        self._session = session.value
        self._sid = _user_sid(_current_process())
        self.endpoint = f"{application_id}-{self._sid}-{self._session}"
        self._mutex = self._create_mutex()
        self._owned = False

    def _create_mutex(self) -> int:
        descriptor = w.LPVOID()
        sddl = f"D:P(A;;0x{_SYNCHRONIZE_AND_MUTEX_MODIFY_STATE:x};;;{self._sid})S:(ML;;NW;;;ME)"
        if not _security_descriptor(sddl, 1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            mutex = _create_mutex(
                ctypes.byref(attributes), f"Local\\{self.endpoint}", 0, _SYNCHRONIZE_AND_MUTEX_MODIFY_STATE,
            )
            if not mutex:
                raise ctypes.WinError(ctypes.get_last_error())
            return mutex
        finally:
            _local_free(descriptor)

    def try_acquire(self) -> bool:
        if self._owned:
            return True
        result = _wait(self._mutex, 0)
        if result == _WAIT_TIMEOUT:
            return False
        if result not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            raise ctypes.WinError(ctypes.get_last_error())
        self._owned = True
        return True

    def connect(self, socket) -> bool:
        handle = _open_pipe(
            "\\\\.\\pipe\\" + self.endpoint, _GENERIC_READ_WRITE, 0, None, _OPEN_EXISTING,
            _FILE_FLAG_OVERLAPPED | _SECURITY_SQOS_IDENTIFICATION, None,
        )
        if handle == _INVALID_HANDLE:
            return False
        transferred = False
        try:
            server_pid = self._server_pid(handle)
            if not server_pid:
                return False
            transferred = socket.setSocketDescriptor(handle)
            if transferred:
                _grant_foreground(server_pid)
            return transferred
        finally:
            if not transferred:
                _close(handle)

    def _server_pid(self, handle: int) -> int | None:
        session = w.DWORD()
        pid = w.DWORD()
        if not _pipe_server_session(handle, ctypes.byref(session)) or session.value != self._session:
            return None
        if not _pipe_server_pid(handle, ctypes.byref(pid)):
            return None
        process = _open_process(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            return None
        try:
            return pid.value if _user_sid(process) == self._sid else None
        except OSError:
            return None
        finally:
            _close(process)

    def accepts(self, descriptor: int) -> bool:
        session = w.DWORD()
        return bool(_pipe_client_session(descriptor, ctypes.byref(session))) and session.value == self._session

    def close(self) -> None:
        try:
            if self._owned and not _release_mutex(self._mutex):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _close(self._mutex)


def set_foreground(window_handle: int) -> bool:
    return bool(_set_foreground(window_handle))
