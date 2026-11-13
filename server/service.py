from __future__ import annotations

import io
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import uvicorn

from app.services.snapshots import SnapshotService
from common.errors import SnapSortError
from common.winpath import extended_path
from core.vcs.snapshot import SnapshotTrigger
from data.db import Database
from data.repositories import files as files_repo
from data.repositories import settings as settings_repo
from data.repositories import transfers as transfer_repo
from data.repositories import workspaces
from server.app import TransferContext, create_app
from server.network import (
    ALL_INTERFACES,
    AUTO,
    LOOPBACK,
    LanAddress,
    local_addresses,
)
from server.pairing import PairingCode, PairingTokens, Sessions
from server.uploads import SavedFile

log = logging.getLogger(__name__)

_START_TIMEOUT = 20.0


@dataclass(frozen=True)
class TransferConfig:
    port: int
    bind_host: str
    receive_dir: Path
    max_bytes: int
    token_ttl: int


class TransferService:
    """Runs uvicorn on its own thread so the Qt event loop keeps rendering."""

    def __init__(self, database: Database, workspace_id: int) -> None:
        self.database = database
        self.workspace_id = workspace_id

        with database.session() as conn:
            row = workspaces.get(conn, workspace_id)
            if row is None:
                raise LookupError(f"workspace not found: {workspace_id}")
            self.workspace_name = row["name"]
            self.root = Path(row["root_path"])
            self.config = self._read_config(conn)

        if not self.root.is_dir():
            raise ValueError(f"workspace root is not available: {self.root}")

        self.tokens = PairingTokens(self.config.token_ttl)
        self.sessions = Sessions()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._bound_port = self.config.port
        self._public_host = self._default_public_host()
        self._code: PairingCode | None = None

    # ------------------------------------------------------------------ config

    def _read_config(self, conn) -> TransferConfig:
        raw_port = settings_repo.get(conn, "server.port", 8765)
        port = int(8765 if raw_port is None else raw_port)
        preference = str(settings_repo.get(conn, "server.bind_host", "auto") or "auto")
        receive = str(
            settings_repo.get(conn, "transfer.receive_dir", "")
            or (Path.home() / "Downloads" / "SnapSort")
        )
        receive_dir = Path(receive).expanduser()
        if not receive_dir.is_absolute():
            receive_dir = self.root / receive_dir
        limit_mb = int(settings_repo.get(conn, "transfer.max_upload_mb", 512) or 512)
        ttl = int(settings_repo.get(conn, "transfer.pair_token_ttl_seconds", 300) or 300)
        bind_host = (
            ALL_INTERFACES if preference in ("", AUTO, ALL_INTERFACES) else preference
        )
        return TransferConfig(
            port=port,
            bind_host=bind_host,
            receive_dir=receive_dir,
            max_bytes=max(1, limit_mb) * 1024 * 1024,
            token_ttl=ttl,
        )

    @property
    def running(self) -> bool:
        return self._server is not None and bool(self._server.started)

    @property
    def bound_port(self) -> int:
        return self._bound_port

    @property
    def public_host(self) -> str:
        return self._public_host

    @property
    def url(self) -> str:
        return f"http://{self._public_host}:{self._bound_port}"

    def addresses(self) -> list[LanAddress]:
        """Addresses the phone can dial; a specific bind host only exposes itself."""
        if self.config.bind_host not in ("", ALL_INTERFACES, "::"):
            return [LanAddress(self.config.bind_host)]
        return local_addresses() or [LanAddress(LOOPBACK, "本机")]

    def set_public_host(self, host: str) -> None:
        value = (host or "").strip()
        allowed = {item.ip for item in self.addresses()} | {LOOPBACK}
        if value not in allowed:
            raise ValueError(f"不在本机可用地址中：{value}")
        self._public_host = value

    def _default_public_host(self) -> str:
        if self.config.bind_host in ("", ALL_INTERFACES, "::"):
            candidates = local_addresses()
            return candidates[0].ip if candidates else LOOPBACK
        return self.config.bind_host

    # ------------------------------------------------------------------- start

    def start(self) -> str:
        if self.running:
            return self.url

        try:
            self.config.receive_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SnapSortError(
                f"接收目录不可用：{exc.strerror or exc}（{self.config.receive_dir}）"
            ) from exc

        ctx = TransferContext(
            workspace_id=self.workspace_id,
            workspace_name=self.workspace_name,
            receive_dir=self.config.receive_dir,
            max_bytes=self.config.max_bytes,
            tokens=self.tokens,
            sessions=self.sessions,
            on_saved=self._handle_saved,
            recent=self.recent,
        )
        app = create_app(ctx)
        config = uvicorn.Config(
            app,
            host=self.config.bind_host,
            port=self.config.port,
            log_level="warning",
            log_config=None,
            access_log=False,
            lifespan="off",
        )
        server = uvicorn.Server(config)
        failure: list[BaseException] = []

        def run() -> None:
            try:
                server.run()
            except BaseException as exc:  # bind errors surface here, not in the UI thread
                failure.append(exc)

        thread = threading.Thread(target=run, name="snapsort-transfer", daemon=True)
        thread.start()

        deadline = time.monotonic() + _START_TIMEOUT
        while not server.started:
            if failure:
                raise SnapSortError(f"传输服务启动失败：{failure[0]}")
            if not thread.is_alive():
                raise SnapSortError("传输服务已退出，请检查端口是否被占用")
            if time.monotonic() > deadline:
                server.should_exit = True
                raise SnapSortError("传输服务启动超时")
            time.sleep(0.02)

        self._server = server
        self._thread = thread
        self._bound_port = self._actual_port(server) or self.config.port
        log.info(
            "手机传输服务已启动: %s → %s", self.url, self.config.receive_dir
        )
        return self.url

    @staticmethod
    def _actual_port(server: uvicorn.Server) -> int | None:
        for bound in getattr(server, "servers", []):
            for sock in bound.sockets:
                try:
                    return int(sock.getsockname()[1])
                except (OSError, IndexError):
                    continue
        return None

    def stop(self) -> None:
        server, thread = self._server, self._thread
        self._server = self._thread = None
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=10)
        self.tokens = PairingTokens(self.config.token_ttl)
        self.sessions.clear()
        self._code = None
        self._public_host = self._default_public_host()
        if server is not None:
            log.info("手机传输服务已停止")

    def shutdown(self) -> None:
        self.stop()

    # -------------------------------------------------------------------- pair

    def pairing_link(self, *, refresh: bool = False) -> tuple[str, int]:
        if not self.running:
            raise SnapSortError("传输服务尚未启动")
        if refresh or self._code is None or self.tokens.seconds_left(self._code) <= 0:
            self._code = self.tokens.issue()
        return f"{self.url}/pair?t={self._code.token}", self.tokens.seconds_left(self._code)

    def seconds_left(self) -> int:
        return self.tokens.seconds_left(self._code) if self._code else 0

    def qr_png(self, url: str) -> bytes:
        import qrcode

        image = qrcode.make(url, border=2, box_size=8)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    # ------------------------------------------------------------------ uploads

    def recent(self, limit: int = 20) -> list:
        with self.database.session() as conn:
            return transfer_repo.list_recent(conn, self.workspace_id, limit)

    def _rel_inside_root(self, path: Path) -> str | None:
        try:
            relative = path.resolve().relative_to(self.root.resolve())
        except (OSError, ValueError):
            return None
        return relative.as_posix()

    def _handle_saved(self, saved: list[SavedFile], client_ip: str) -> None:
        now = int(time.time())
        indexed = 0
        with self.database.session() as conn:
            snapshot_enabled = bool(
                settings_repo.get(conn, "git.snapshot_after_upload", True)
            )
            for item in saved:
                rel_path = self._rel_inside_root(item.path)
                transfer_repo.record(
                    conn,
                    self.workspace_id,
                    direction=transfer_repo.DIRECTION_UPLOAD,
                    client_ip=client_ip,
                    file_name=item.name,
                    rel_path=rel_path,
                    size=item.size,
                    sha256=item.sha256,
                    status=transfer_repo.STATUS_DONE,
                    created_at=now,
                )
                if rel_path is None:
                    continue
                mtime_ns = os.stat(extended_path(item.path)).st_mtime_ns
                files_repo.record_upload(
                    conn,
                    self.workspace_id,
                    rel_path=rel_path,
                    size=item.size,
                    mtime_ns=mtime_ns,
                )
                indexed += 1

        if indexed and snapshot_enabled:
            try:
                SnapshotService(self.database, self.workspace_id).take(
                    SnapshotTrigger.AFTER_UPLOAD,
                    f"手机上传 {indexed} 个文件",
                )
            except Exception as exc:  # a broken snapshot must not fail the upload
                log.warning("上传后快照失败: %s", exc)
