from __future__ import annotations

import json
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from data.db import Database
from data.repositories import settings as settings_repo
from data.repositories import workspaces
from server.service import TransferService

pytestmark = pytest.mark.usefixtures("require_git")

BOUNDARY = "----snapsort-test-boundary"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def call(
    service: TransferService,
    path: str,
    *,
    cookie: str | None = None,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Message, bytes]:
    request = urllib.request.Request(
        service.url + path, data=data, headers=dict(headers or {})
    )
    if cookie:
        request.add_header("Cookie", cookie)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def multipart(files: list[tuple[str, bytes]]) -> tuple[bytes, str]:
    chunks: list[bytes] = []
    for name, payload in files:
        chunks.append(
            (
                f"--{BOUNDARY}\r\n"
                f'Content-Disposition: form-data; name="files"; filename="{name}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(payload)
        chunks.append(b"\r\n")
    chunks.append(f"--{BOUNDARY}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={BOUNDARY}"


def pair(service: TransferService) -> str:
    link, _ = service.pairing_link()
    parts = urlsplit(link)
    status, headers, _ = call(service, f"{parts.path}?{parts.query}")
    assert status == 303, headers
    return headers["Set-Cookie"].split(";", 1)[0]


def upload(
    service: TransferService,
    cookie: str,
    files: list[tuple[str, bytes]],
    *,
    origin: str | None = None,
) -> tuple[int, dict]:
    body, ctype = multipart(files)
    status, _, payload = call(
        service,
        "/api/upload",
        cookie=cookie,
        data=body,
        headers={"Content-Type": ctype, "Origin": origin or service.url},
    )
    return status, json.loads(payload or b"{}")


@pytest.fixture
def make_service(database: Database, tmp_path: Path):
    started: list[TransferService] = []

    def create(receive: str | None = None, *, max_mb: int = 1):
        root = tmp_path / f"ws{len(started)}"
        root.mkdir()
        (root / "readme.txt").write_text("v1", encoding="utf-8")
        with database.session() as conn:
            workspace_id = workspaces.get_or_create(conn, root)
            settings_repo.set(conn, "server.bind_host", "127.0.0.1")
            settings_repo.set(conn, "server.port", 0)
            settings_repo.set(
                conn, "transfer.receive_dir", receive or str(root / "手机上传")
            )
            settings_repo.set(conn, "transfer.max_upload_mb", max_mb)
        service = TransferService(database, workspace_id)
        started.append(service)
        assert service.start().startswith("http://127.0.0.1:")
        return service, workspace_id, root

    yield create

    for service in started:
        service.stop()


def test_health_needs_no_pairing(make_service) -> None:
    service, _, _ = make_service()
    status, headers, payload = call(service, "/health")
    assert status == 200
    assert json.loads(payload) == {"ok": True}
    assert headers["Cache-Control"] == "no-store"
    assert "default-src 'none'" in headers["Content-Security-Policy"]


def test_phone_page_requires_pairing(make_service) -> None:
    service, _, _ = make_service()
    status, _, _ = call(service, "/")
    assert status == 401

    cookie = pair(service)
    status, headers, page = call(service, "/", cookie=cookie)
    assert status == 200
    assert "api/upload" in page.decode("utf-8")
    assert headers["X-Frame-Options"] == "DENY"


def test_pair_sets_http_only_cookie(make_service) -> None:
    service, _, _ = make_service()
    link, seconds = service.pairing_link()
    assert "/pair?t=" in link
    assert 0 < seconds <= 300

    parts = urlsplit(link)
    status, headers, _ = call(service, f"{parts.path}?{parts.query}")
    set_cookie = headers["Set-Cookie"]
    assert status == 303
    assert "httponly" in set_cookie.lower()
    assert "samesite=strict" in set_cookie.lower()
    assert headers["Location"] == "/"


def test_pairing_token_cannot_be_reused(make_service) -> None:
    service, _, _ = make_service()
    link, _ = service.pairing_link()
    parts = urlsplit(link)
    assert call(service, f"{parts.path}?{parts.query}")[0] == 303
    assert call(service, f"{parts.path}?{parts.query}")[0] == 403
    assert call(service, parts.path)[0] == 403


def test_upload_rejects_requests_without_cookie(make_service) -> None:
    service, _, _ = make_service()
    status, _ = upload(service, "", [("note.txt", b"hi")])
    assert status == 401


def test_upload_rejects_cross_origin_requests(make_service) -> None:
    service, _, _ = make_service()
    cookie = pair(service)
    status, payload = upload(service, cookie, [("note.txt", b"hi")], origin="http://evil.example")
    assert status == 403
    assert "跨站" in payload["error"]


def test_upload_stores_indexes_and_snapshots(make_service) -> None:
    service, workspace_id, root = make_service()
    cookie = pair(service)
    payload = b"uploaded from phone" * 10
    status, result = upload(
        service, cookie, [("手机照片.jpg", payload), ("备注.txt", b"hello")]
    )
    assert status == 200, result
    assert [item["name"] for item in result["saved"]] == ["手机照片.jpg", "备注.txt"]
    assert result["failed"] == []

    incoming = root / "手机上传"
    assert (incoming / "手机照片.jpg").read_bytes() == payload
    assert (incoming / "备注.txt").read_bytes() == b"hello"

    with service.database.session() as conn:
        transfers = conn.execute(
            "SELECT file_name, rel_path, size, status FROM transfer_record "
            "WHERE workspace_id = ? ORDER BY id",
            (workspace_id,),
        ).fetchall()
        assert [row["rel_path"] for row in transfers] == [
            "手机上传/手机照片.jpg",
            "手机上传/备注.txt",
        ]
        assert all(row["status"] == "done" for row in transfers)
        assert transfers[0]["size"] == len(payload)

        indexed = conn.execute(
            "SELECT rel_path, size FROM file_entry WHERE workspace_id = ? "
            "AND rel_path LIKE '手机上传/%' ORDER BY rel_path",
            (workspace_id,),
        ).fetchall()
        assert len(indexed) == 2

        triggers = [
            row["trigger_type"]
            for row in conn.execute(
                "SELECT trigger_type FROM snapshot WHERE workspace_id = ?",
                (workspace_id,),
            )
        ]
        assert "after_upload" in triggers


def test_upload_outside_workspace_is_not_indexed(database, tmp_path, make_service) -> None:
    outside = tmp_path / "desktop-downloads"
    service, workspace_id, _root = make_service(receive=str(outside))
    cookie = pair(service)
    status, result = upload(service, cookie, [("note.txt", b"hi")])
    assert status == 200
    assert result["saved"][0]["name"] == "note.txt"
    assert (outside / "note.txt").read_bytes() == b"hi"

    with database.session() as conn:
        row = conn.execute(
            "SELECT rel_path FROM transfer_record WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
        assert row["rel_path"] is None
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM file_entry WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()["c"]
        assert count == 0


def test_duplicate_names_are_numbered(make_service) -> None:
    service, _, root = make_service()
    cookie = pair(service)
    upload(service, cookie, [("a.txt", b"one")])
    upload(service, cookie, [("a.txt", b"two")])
    incoming = root / "手机上传"
    assert (incoming / "a.txt").read_bytes() == b"one"
    assert (incoming / "a (1).txt").read_bytes() == b"two"


def test_oversized_upload_is_reported_per_file(make_service) -> None:
    service, _, root = make_service(max_mb=1)
    cookie = pair(service)
    status, result = upload(
        service, cookie, [("big.bin", b"x" * (1024 * 1024 + 1)), ("ok.txt", b"ok")]
    )
    assert status == 200
    assert [item["name"] for item in result["saved"]] == ["ok.txt"]
    assert result["failed"][0]["name"] == "big.bin"
    assert "上限" in result["failed"][0]["error"]
    assert not (root / "手机上传" / "big.bin").exists()


def test_recent_endpoint_lists_uploads(make_service) -> None:
    service, _, _ = make_service()
    cookie = pair(service)
    upload(service, cookie, [("note.txt", b"hi")])
    status, _, payload = call(service, "/api/recent", cookie=cookie)
    assert status == 200
    items = json.loads(payload)["items"]
    assert items[0]["file_name"] == "note.txt"
    assert items[0]["size_label"] == "2 B"
    assert items[0]["status"] == "done"


def test_stop_invalidates_sessions_and_restart_works(make_service) -> None:
    service, _, _ = make_service()
    cookie = pair(service)
    service.stop()
    assert not service.running

    service.start()
    assert service.running
    assert call(service, "/", cookie=cookie)[0] == 401
    assert call(service, "/")[0] == 401


def _auto_service(database, tmp_path):
    from server.service import TransferService

    root = tmp_path / "auto-root"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        settings_repo.set(conn, "server.bind_host", "auto")
        settings_repo.set(conn, "server.port", 0)
        settings_repo.set(conn, "transfer.receive_dir", str(root / "手机上传"))
    return TransferService(database, workspace_id)


def test_auto_binding_lists_all_interfaces(database, tmp_path, monkeypatch) -> None:
    from server.network import LanAddress

    monkeypatch.setattr(
        "server.service.local_addresses",
        lambda: [
            LanAddress("192.168.43.7", "WLAN", "wifi"),
            LanAddress("10.0.0.5", "以太网", "ethernet"),
        ],
    )
    service = _auto_service(database, tmp_path)
    try:
        assert service.config.bind_host == "0.0.0.0"
        assert service.public_host == "192.168.43.7"
        assert [item.ip for item in service.addresses()] == [
            "192.168.43.7",
            "10.0.0.5",
        ]

        service.set_public_host("10.0.0.5")
        assert service.url == "http://10.0.0.5:0"
        with pytest.raises(ValueError):
            service.set_public_host("203.0.113.9")
    finally:
        service.stop()


def test_auto_binding_serves_requests_on_loopback(database, tmp_path) -> None:
    service = _auto_service(database, tmp_path)
    service.set_public_host("127.0.0.1")
    try:
        started = service.start()
        assert started.startswith("http://127.0.0.1:")
        assert call(service, "/health")[0] == 200
    finally:
        service.stop()
