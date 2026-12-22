"""Non-blocking server for the game's UTF-16 tap channel.

One caller owns the pipe. connect() polls both connection and write completion;
send() returns True when a frame is accepted, False while busy or disconnected.
frames counts completed writes, not queued frames. No worker thread is needed.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging

import pywintypes
import win32api
import win32con
import win32event
import win32file
import win32pipe
import win32security

# Keep the transport usable without importing the Mono/injection engine.
PIPE_PATH = r"\\.\pipe\BongoCatxTheFarmerWasReplaced"

ERROR_IO_PENDING = 997
ERROR_IO_INCOMPLETE = 996
ERROR_OPERATION_ABORTED = 995
ERROR_PIPE_CONNECTED = 535
ERROR_NOT_FOUND = 1168

_log = logging.getLogger(__name__)


def _pipe_security():
    # An elevated token's default DACL can omit the user's unelevated token.
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        dacl = win32security.GetTokenInformation(token, win32security.TokenDefaultDacl)
    finally:
        token.Close()
    if dacl is None:
        dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(
        win32security.ACL_REVISION, win32con.GENERIC_READ | win32con.GENERIC_WRITE, user)
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl(True, dacl, False)
    return attributes


def _cancel_io(handle):
    # Some pywin32 releases only expose CancelIo (which is thread-local).
    cancel = ctypes.WinDLL("kernel32", use_last_error=True).CancelIoEx
    cancel.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    cancel.restype = wintypes.BOOL
    if not cancel(int(handle), None):
        error = ctypes.get_last_error()
        if error != ERROR_NOT_FOUND:  # completion may have won the race
            raise ctypes.WinError(error)


class TapPipe:
    def __init__(self):
        self.handle = None
        self.frames = 0
        self._pipe = None
        self._ov = None
        self._connecting = False
        self._buffer = None
        self._closing = False

    @property
    def ready(self) -> bool:
        """Whether a frame can be submitted after the owner's connect() poll."""
        return bool(self.handle is not None and not self._connecting and self._buffer is None)

    def _finish(self) -> bool:
        if not self._connecting and self._buffer is None:
            return True
        if win32event.WaitForSingleObject(self._ov.hEvent, 0) == win32event.WAIT_TIMEOUT:
            return False
        try:
            written = win32file.GetOverlappedResult(self._pipe, self._ov, False)
        except pywintypes.error as exc:
            if exc.winerror == ERROR_IO_INCOMPLETE:
                return False
            raise
        if self._connecting:
            self._connecting = False
            self.handle = self._pipe
        else:
            if written != len(self._buffer):
                self._buffer = None
                raise OSError("incomplete tap frame written")
            self._buffer = None
            self.frames += 1
        return True

    def connect(self) -> bool:
        """Start or poll a connection; never wait for the client or a write."""
        try:
            if self._closing:
                self.close()  # retry failed cleanup before creating another server
            if self._pipe is None:
                self._pipe = win32pipe.CreateNamedPipe(
                    PIPE_PATH, win32pipe.PIPE_ACCESS_DUPLEX | win32file.FILE_FLAG_OVERLAPPED,
                    win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT,
                    1, 65536, 65536, 0, _pipe_security())
                self._ov = pywintypes.OVERLAPPED()
                self._ov.hEvent = win32event.CreateEvent(None, True, False, None)
                try:
                    result = win32pipe.ConnectNamedPipe(self._pipe, self._ov)
                except pywintypes.error as exc:
                    if exc.winerror not in (ERROR_IO_PENDING, ERROR_PIPE_CONNECTED):
                        raise
                    result = exc.winerror
                if result == ERROR_IO_PENDING:
                    self._connecting = True
                elif result in (None, 0, ERROR_PIPE_CONNECTED):
                    self.handle = self._pipe
                else:
                    raise OSError(f"ConnectNamedPipe returned {result}")
            self._finish()
            return self.handle is not None
        except Exception as exc:
            _log.warning("点击通道连接失败：%s", exc)
            self.close()
            return False

    def send(self, taps: int = 1) -> bool:
        """Accept one frame, retaining its buffer until the write completes."""
        if isinstance(taps, bool) or not isinstance(taps, int) or not 0 <= taps <= 0x7fffffff:
            raise ValueError("taps must be a non-negative int32")
        if self.handle is None:
            return False
        try:
            if not self._finish():
                return False
            payload = str(taps).encode("utf-16-le")
            self._buffer = len(payload).to_bytes(2, "big") + payload
            win32event.ResetEvent(self._ov.hEvent)
            try:
                result, _ = win32file.WriteFile(self.handle, self._buffer, self._ov)
            except pywintypes.error as exc:
                if exc.winerror == ERROR_IO_PENDING:
                    return True
                self._buffer = None
                raise
            if result not in (0, ERROR_IO_PENDING):
                self._buffer = None
                raise OSError(f"WriteFile returned {result}")
            self._finish()
            return True
        except Exception as exc:
            _log.warning("点击通道写入失败：%s", exc)
            self.close()
            return False

    def close(self):
        """Cancel I/O before releasing resources; retain failed closes for retry."""
        self._closing = True
        self.handle = None
        if self._pipe is not None and (self._connecting or self._buffer is not None):
            # If cancellation or its completion cannot be confirmed, preserve
            # the OVERLAPPED, event and bytes until a later cleanup succeeds.
            _cancel_io(self._pipe)
            try:
                written = win32file.GetOverlappedResult(self._pipe, self._ov, True)
                if self._buffer is not None and written == len(self._buffer):
                    self.frames += 1
            except pywintypes.error as exc:
                if exc.winerror != ERROR_OPERATION_ABORTED:
                    _log.warning("点击通道取消写入失败：%s", exc)
                    raise
        self._connecting = False
        self._buffer = None
        failures = []
        if self._pipe is not None:
            try:
                win32file.CloseHandle(self._pipe)
            except Exception as exc:
                failures.append(f"pipe: {exc}")
            else:
                self._pipe = None
        if self._ov is not None:
            try:
                if self._ov.hEvent:
                    win32file.CloseHandle(self._ov.hEvent)
            except Exception as exc:
                failures.append(f"event: {exc}")
            else:
                self._ov = None
        if failures:
            message = "; ".join(failures)
            _log.warning("点击通道关闭失败：%s", message)
            raise OSError(f"点击通道关闭失败：{message}")
        self._closing = False
