from __future__ import annotations

import os

import pytest

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from app.services import duplicates as duplicates_module
from app.services.scanning import ScanService
from data.repositories import files as files_repo
from data.repositories import workspaces
from ui.pages.duplicates_page import DuplicatesPage

PAYLOAD = b"same bytes " * 40
COPIES = {
    "archive/deep/old.txt": 1_000_000_000,
    "backup/mid.txt": 2_000_000_000,
    "top.txt": 4_000_000_000,
}


@pytest.fixture
def workspace(database, tmp_path):
    root = tmp_path / "files"
    for rel_path, mtime_ns in COPIES.items():
        path = root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PAYLOAD)
        os.utime(path, ns=(mtime_ns, mtime_ns))
    (root / "unique.txt").write_bytes(b"a completely different note")
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    ScanService(database).scan(workspace_id)
    return database, workspace_id, root


@pytest.fixture
def trashed(monkeypatch):
    calls: list[str] = []

    def fake_send2trash(path: str) -> None:
        calls.append(path)
        os.unlink(path)

    monkeypatch.setattr(duplicates_module, "send2trash", fake_send2trash)
    return calls


def checked_paths(page: DuplicatesPage) -> list[str]:
    paths: list[str] = []
    for group_index in range(page.tree.topLevelItemCount()):
        top = page.tree.topLevelItem(group_index)
        for position in range(top.childCount()):
            child = top.child(position)
            if child.checkState(0) == Qt.CheckState.Checked:
                paths.append(child.text(0))
    return paths


def test_detect_needs_a_workspace(database, qtbot) -> None:
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    assert page.start_detect() is False
    assert "请先" in page.hint_label.text()


def test_detect_lists_groups_and_marks_extras(database, workspace, qtbot) -> None:
    database, workspace_id, _root = workspace
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)

    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        assert page.start_detect() is True

    assert page.tree.topLevelItemCount() == 1
    top = page.tree.topLevelItem(0)
    assert top.childCount() == 3
    assert "3 份相同文件" in top.text(0)
    assert "可回收" in page.summary_label.text()
    assert checked_paths(page) == ["backup/mid.txt", "top.txt"]
    assert page.detect_button.isEnabled()
    assert page.cancel_button.isEnabled() is False


def test_shallowest_policy_keeps_a_different_copy(
    database, workspace, qtbot
) -> None:
    database, workspace_id, _root = workspace
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    page.policy_combo.setCurrentIndex(1)
    assert page.policy_combo.currentData() == "shallowest"

    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        page.start_detect()

    assert sorted(checked_paths(page)) == ["archive/deep/old.txt", "backup/mid.txt"]


def test_checks_can_be_cleared_and_restored(database, workspace, qtbot) -> None:
    database, workspace_id, _root = workspace
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        page.start_detect()

    page.clear_checks()
    assert checked_paths(page) == []
    page.check_suggested()
    assert checked_paths(page) == ["backup/mid.txt", "top.txt"]


def test_cleanup_refuses_to_delete_every_copy(
    database, workspace, trashed, monkeypatch, qtbot
) -> None:
    database, workspace_id, root = workspace
    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, title, text, *a, **k: warnings.append(text),
    )
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        page.start_detect()

    page.check_suggested()
    top = page.tree.topLevelItem(0)
    keeper = next(
        top.child(position)
        for position in range(top.childCount())
        if top.child(position).text(0) == "archive/deep/old.txt"
    )
    keeper.setCheckState(0, Qt.CheckState.Checked)

    page.cleanup_checked()
    assert warnings and "至少保留一份" in warnings[0]
    assert not trashed
    assert (root / "archive" / "deep" / "old.txt").exists()


def test_cleanup_without_selection(database, workspace, trashed, qtbot) -> None:
    database, workspace_id, _root = workspace
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        page.start_detect()

    page.clear_checks()
    page.cleanup_checked()
    assert "没有勾选" in page.hint_label.text()
    assert not trashed


def test_cleanup_trashes_checked_duplicates(
    database, workspace, trashed, monkeypatch, qtbot
) -> None:
    database, workspace_id, root = workspace
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        page.start_detect()

    with qtbot.waitSignal(page.controller.cleaned, timeout=60_000):
        page.cleanup_checked()

    assert len(trashed) == 2
    assert (root / "archive" / "deep" / "old.txt").exists()
    assert not (root / "backup" / "mid.txt").exists()
    assert not (root / "top.txt").exists()
    assert "已移入回收站 2 个" in page.summary_label.text()
    assert page.tree.topLevelItemCount() == 0
    assert page.report is None

    with database.session() as conn:
        remaining = {
            row["rel_path"]
            for row in files_repo.list_entries(conn, workspace_id)
        }
    assert remaining == {"archive/deep/old.txt", "unique.txt"}


def test_cleanup_cancelled_at_confirm(
    database, workspace, trashed, monkeypatch, qtbot
) -> None:
    database, workspace_id, root = workspace
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No
    )
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        page.start_detect()

    page.cleanup_checked()
    assert not trashed
    assert (root / "backup" / "mid.txt").exists()


def test_switching_workspace_clears_results(database, workspace, qtbot) -> None:
    database, workspace_id, root = workspace
    other = root.parent / "other"
    other.mkdir()
    page = DuplicatesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    with qtbot.waitSignal(page.controller.detected, timeout=60_000):
        page.start_detect()
    assert page.tree.topLevelItemCount() == 1

    with database.session() as conn:
        other_id = workspaces.get_or_create(conn, other)
    page.set_workspace(other_id)
    assert page.tree.topLevelItemCount() == 0
    assert page.report is None
    assert "工作区已切换" in page.hint_label.text()
