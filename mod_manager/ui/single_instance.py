from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import stat
import sys
from time import monotonic, sleep
from typing import Callable

from PySide6 import QtCore, QtNetwork, QtWidgets


_APPLICATION_ID = "GetItSimple.ModManager.Gui"
_HANDOFF_SECONDS = 6.0
_RETRY_SECONDS = 0.05
_CONNECTION_TIMEOUT_MS = 1500
_MAX_CONNECTIONS = 32
_ACTIVATE = b"A"
_ACCEPTED = b"K"


class _UnixInstance:
    def __init__(self, application_id: str) -> None:
        uid = os.getuid()
        session = os.environ.get("XDG_SESSION_ID") or os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY", "")
        identity = sha256(f"{application_id}:{session}".encode()).hexdigest()[:16]
        directory = Path("/tmp", f"mod-manager-{uid}")
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
            raise PermissionError("The application socket directory is not private")
        self.endpoint = str(directory / f"{identity}.sock")
        self._descriptor = os.open(
            directory / f"{identity}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, mode=0o600,
        )

    def try_acquire(self) -> bool:
        import fcntl

        try:
            fcntl.flock(self._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def connect(self, socket: QtNetwork.QLocalSocket) -> bool:
        socket.connectToServer(self.endpoint)
        return socket.waitForConnected(int(_RETRY_SECONDS * 1000))

    def accepts(self, descriptor: int) -> bool:
        return True

    def close(self) -> None:
        os.close(self._descriptor)


class SingleInstance:
    def __init__(self, application_id: str = _APPLICATION_ID) -> None:
        if sys.platform == "win32":
            from ._instance_windows import WindowsInstance

            self._instance = WindowsInstance(application_id)
        else:
            self._instance = _UnixInstance(application_id)

    def __enter__(self) -> SingleInstance:
        return self

    def __exit__(self, *exc_info) -> None:
        self._instance.close()

    def acquire_or_activate(self) -> bool:
        deadline = monotonic() + _HANDOFF_SECONDS
        while True:
            if self._instance.try_acquire():
                return True
            if monotonic() >= deadline:
                raise TimeoutError("The running application did not respond to activation")
            if self._request_activation(deadline):
                return False
            sleep(min(_RETRY_SECONDS, max(0, deadline - monotonic())))

    def _request_activation(self, deadline: float) -> bool:
        socket = QtNetwork.QLocalSocket()
        try:
            if not self._instance.connect(socket) or socket.write(_ACTIVATE) != len(_ACTIVATE):
                return False
            while socket.bytesAvailable() == 0:
                remaining = max(0, int((deadline - monotonic()) * 1000))
                if not socket.waitForReadyRead(remaining):
                    return False
            return bytes(socket.readAll()) == _ACCEPTED
        finally:
            socket.abort()

    def listen(self, activate: Callable[[], None]) -> _ActivationServer:
        server = _ActivationServer(activate, self._instance.accepts)
        if sys.platform != "win32":
            QtNetwork.QLocalServer.removeServer(self._instance.endpoint)
        if not server.listen(self._instance.endpoint):
            raise OSError(server.errorString())
        return server


class _ActivationServer(QtNetwork.QLocalServer):
    def __init__(self, activate: Callable[[], None], accepts: Callable[[int], bool]) -> None:
        super().__init__()
        self._activate = activate
        self._accepts = accepts
        self._connections: set[QtNetwork.QLocalSocket] = set()
        self.setSocketOptions(QtNetwork.QLocalServer.SocketOption.UserAccessOption)
        self.newConnection.connect(self._accept_connections)

    def _accept_connections(self) -> None:
        while (connection := self.nextPendingConnection()) is not None:
            if len(self._connections) >= _MAX_CONNECTIONS or not self._accepts(connection.socketDescriptor()):
                connection.abort()
                connection.deleteLater()
                continue
            self._connections.add(connection)
            connection.setReadBufferSize(len(_ACTIVATE) + 1)
            timer = QtCore.QTimer(connection)
            timer.setSingleShot(True)
            timer.timeout.connect(connection.abort)
            connection.disconnected.connect(self._forget_connection)
            connection.readyRead.connect(self._receive_activation)
            timer.start(_CONNECTION_TIMEOUT_MS)
            self._read_request(connection)

    def _receive_activation(self) -> None:
        self._read_request(self.sender())

    def _read_request(self, connection: QtNetwork.QLocalSocket) -> None:
        if not connection.bytesAvailable():
            return
        if bytes(connection.readAll()) != _ACTIVATE:
            connection.abort()
            return
        connection.readyRead.disconnect(self._receive_activation)
        self._activate()
        connection.write(_ACCEPTED)
        connection.disconnectFromServer()

    def _forget_connection(self) -> None:
        connection = self.sender()
        self._connections.discard(connection)
        connection.deleteLater()

    def close(self) -> None:
        super().close()
        for connection in tuple(self._connections):
            connection.abort()


class WindowActivation(QtCore.QObject):
    def __init__(self, window: QtWidgets.QWidget) -> None:
        super().__init__(window)
        self._window = window
        self._maximized_before_minimize = False
        window.installEventFilter(self)

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.Type.WindowStateChange and self._window.isMinimized():
            minimized = QtCore.Qt.WindowState.WindowMinimized
            maximized = QtCore.Qt.WindowState.WindowMaximized
            if not event.oldState() & minimized:
                self._maximized_before_minimize = bool(event.oldState() & maximized)
        return False

    def _target(self) -> QtWidgets.QWidget:
        modal = QtWidgets.QApplication.activeModalWidget()
        parent = modal
        while parent is not None:
            if parent is self._window:
                return modal
            parent = parent.parentWidget()
        return self._window

    def __call__(self) -> None:
        window = self._window
        minimized = QtCore.Qt.WindowState.WindowMinimized
        maximized = QtCore.Qt.WindowState.WindowMaximized
        if window.isMinimized():
            state = window.windowState() & ~minimized
            if self._maximized_before_minimize:
                state |= maximized
            window.setWindowState(state)
        window.show()
        target = self._target()
        target.show()
        target.raise_()
        target.activateWindow()
        if sys.platform == "win32":
            from ._instance_windows import set_foreground

            if not set_foreground(int(target.winId())):
                QtWidgets.QApplication.alert(window)
