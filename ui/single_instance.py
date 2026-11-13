from __future__ import annotations

import getpass
import hashlib
import os

from PyQt6.QtCore import QEventLoop, QObject, QTimer, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

_ACTIVATE = b"activate"
_READ_TIMEOUT_MS = 2000


def default_name() -> str:
    """Per-user pipe name so separate Windows sessions never collide."""
    user = os.environ.get("USERNAME") or getpass.getuser() or "user"
    digest = hashlib.sha1(user.encode("utf-8")).hexdigest()[:12]
    return f"SnapSort-{digest}"


class SingleInstance(QObject):
    activated = pyqtSignal()

    def __init__(self, name: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._name = name or default_name()
        self._server: QLocalServer | None = None
        self._clients: list[QLocalSocket] = []

    @property
    def name(self) -> str:
        return self._name

    def acquire(self) -> bool:
        """True when this process owns the pipe; False when another instance answered."""
        if self.notify_running_instance():
            return False
        return self.listen()

    def notify_running_instance(self) -> bool:
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if not socket.waitForConnected(300):
            socket.abort()
            return False
        socket.write(_ACTIVATE)
        socket.flush()
        loop = QEventLoop()
        socket.disconnected.connect(loop.quit)
        QTimer.singleShot(500, loop.quit)
        socket.disconnectFromServer()
        if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
            # Pending bytes are flushed by the event loop before the close completes.
            loop.exec()
        return True

    def listen(self) -> bool:
        # A crash leaves a stale socket file on some platforms.
        QLocalServer.removeServer(self._name)
        server = QLocalServer(self)
        server.newConnection.connect(self._accept)
        if not server.listen(self._name):
            server.deleteLater()
            return False
        self._server = server
        return True

    def close(self) -> None:
        for socket in list(self._clients):
            self._drop(socket)
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        QLocalServer.removeServer(self._name)

    def _accept(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                continue
            self._clients.append(socket)
            socket.readyRead.connect(lambda item=socket: self._read(item))
            # The peer's last bytes may not be readable yet when disconnected fires;
            # reap shortly after so readyRead gets a chance to deliver them.
            socket.disconnected.connect(
                lambda item=socket: QTimer.singleShot(50, lambda: self._drop(item))
            )
            QTimer.singleShot(_READ_TIMEOUT_MS, lambda item=socket: self._drop(item))

    def _read(self, socket: QLocalSocket) -> None:
        data = socket.readAll().data()
        if _ACTIVATE in data:
            self._drop(socket)
            self.activated.emit()

    def _drop(self, socket: QLocalSocket) -> None:
        if socket not in self._clients:
            return
        # The peer may disconnect before readyRead is dispatched; keep its payload.
        data = socket.readAll().data()
        self._clients.remove(socket)
        socket.disconnectFromServer()
        socket.deleteLater()
        if _ACTIVATE in data:
            self.activated.emit()
