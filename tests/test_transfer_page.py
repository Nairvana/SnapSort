from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from data.repositories import settings as settings_repo  # noqa: E402
from data.repositories import workspaces  # noqa: E402
from ui.pages.transfer_page import TransferPage  # noqa: E402


def make_workspace(database, tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        settings_repo.set(conn, "server.bind_host", "127.0.0.1")
        settings_repo.set(conn, "server.port", 0)
        settings_repo.set(conn, "transfer.receive_dir", str(root / "手机上传"))
    return workspace_id, root


def test_page_waits_for_a_workspace(database, qtbot) -> None:
    page = TransferPage(database)
    qtbot.addWidget(page)
    page.set_workspace(None)

    assert not page.start_button.isEnabled()
    assert "请先在" in page.status_label.text()
    assert page.start_service() is False


def test_start_stop_cycle(database, tmp_path, qtbot) -> None:
    workspace_id, _ = make_workspace(database, tmp_path)
    page = TransferPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    assert page.start_button.isEnabled()

    try:
        assert page.start_service()
        assert page.service is not None and page.service.running
        assert page.address_label.text() == page.service.url
        assert page.address_label.text().startswith("http://127.0.0.1:")
        assert "/pair?t=" in page.link_edit.text()
        assert "有效" in page.countdown_label.text()
        assert page.qr_label.pixmap() is not None
        assert not page.qr_label.pixmap().isNull()
        assert page.copy_button.isEnabled()
        assert not page.start_button.isEnabled()
        assert page.stop_button.isEnabled()
        assert page.status_label.property("level") == "success"
    finally:
        page.stop_service()

    assert page.service is not None and not page.service.running
    assert page.start_button.isEnabled()
    assert page.status_label.property("level") == "neutral"
    assert not page.stop_button.isEnabled()
    assert page.link_edit.text() == ""
    assert page.qr_label.pixmap() is None or page.qr_label.pixmap().isNull()


def test_copy_link_uses_clipboard(database, tmp_path, qtbot) -> None:
    workspace_id, _ = make_workspace(database, tmp_path)
    page = TransferPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    try:
        assert page.start_service()
        page.copy_link()
        assert QApplication.clipboard().text() == page.link_edit.text()
        assert "已复制" in page.pair_hint.text()
    finally:
        page.stop_service()


def test_recent_table_shows_transfer_rows(database, tmp_path, qtbot) -> None:
    from data.repositories import transfers as transfer_repo

    workspace_id, _ = make_workspace(database, tmp_path)
    with database.session() as conn:
        transfer_repo.record(
            conn,
            workspace_id,
            direction="upload",
            client_ip="127.0.0.1",
            file_name="照片.jpg",
            rel_path="手机上传/照片.jpg",
            size=2048,
            status="done",
        )

    page = TransferPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    assert page.recent_table.rowCount() == 1
    assert page.recent_table.item(0, 1).text() == "照片.jpg"
    assert page.recent_table.item(0, 2).text() == "2.0 KB"
    assert page.recent_table.item(0, 4).text() == "完成"


def test_switching_workspace_stops_running_service(database, tmp_path, qtbot) -> None:
    workspace_id, _ = make_workspace(database, tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    with database.session() as conn:
        other_id = workspaces.get_or_create(conn, other)

    page = TransferPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    try:
        assert page.start_service()
        old_service = page.service
        page.set_workspace(other_id)
        assert old_service is not None and not old_service.running
        assert page.service is not old_service
        assert not page.stop_button.isEnabled()
    finally:
        page.shutdown()


def make_auto_workspace(database, tmp_path):
    root = tmp_path / "auto-files"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        settings_repo.set(conn, "server.bind_host", "auto")
        settings_repo.set(conn, "server.port", 0)
        settings_repo.set(conn, "transfer.receive_dir", str(root / "手机上传"))
    return workspace_id


def test_fixed_bind_shows_single_disabled_address(database, tmp_path, qtbot) -> None:
    workspace_id, _ = make_workspace(database, tmp_path)
    page = TransferPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    try:
        assert page.start_service()
        assert page.address_combo.count() == 1
        assert page.address_combo.currentData() == "127.0.0.1"
        assert not page.address_combo.isEnabled()
        assert "固定监听一个地址" in page.address_combo.toolTip()
    finally:
        page.stop_service()
    assert page.address_combo.count() == 0
    assert not page.address_combo.isEnabled()


def test_auto_bind_switches_public_address(
    database, tmp_path, qtbot, monkeypatch
) -> None:
    from server.network import LanAddress

    monkeypatch.setattr(
        "server.service.local_addresses",
        lambda: [
            LanAddress("192.168.43.7", "WLAN", "wifi"),
            LanAddress("10.0.0.5", "以太网", "ethernet"),
        ],
    )
    monkeypatch.setattr("ui.pages.transfer_page.can_connect", lambda host, port: True)

    workspace_id = make_auto_workspace(database, tmp_path)
    page = TransferPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    try:
        assert page.start_service()
        assert page.address_combo.isEnabled()
        assert page.address_combo.count() == 2
        assert page.address_combo.currentData() == "192.168.43.7"
        assert "192.168.43.7（WLAN，疑似手机热点）" == page.address_combo.itemText(0)
        assert page.link_edit.text().startswith("http://192.168.43.7:")

        page.address_combo.setCurrentIndex(1)
        assert page.service is not None
        assert page.service.public_host == "10.0.0.5"
        assert page.address_label.text() == page.service.url
        assert page.address_label.text().startswith("http://10.0.0.5:")
        assert page.link_edit.text().startswith("http://10.0.0.5:")
        assert "已切换到" in page.pair_hint.text()

        diagnosis = page.build_diagnosis()
        assert "本机地址" in diagnosis
        assert "192.168.43.7" in diagnosis
        assert "10.0.0.5" in diagnosis
        assert "本机可连接" in diagnosis
        assert "防火墙" in diagnosis
    finally:
        page.stop_service()
