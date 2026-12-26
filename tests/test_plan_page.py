from __future__ import annotations

import pytest

from PyQt6.QtWidgets import QMessageBox

from app.services.scanning import ScanService
from core.rules import Rule, RuleMatch
from data.db import Database
from data.repositories import rules as rule_repo
from data.repositories import settings as settings_repo
from data.repositories import workspaces
from ui.pages.plan_page import PlanPage


@pytest.fixture
def workspace(database: Database, tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    for rel, content in (
        ("IMG_1.jpg", "picture"),
        ("IMG_2.jpg", "other picture"),
        ("notes.txt", "text"),
        ("keepme", "no extension"),
    ):
        (root / rel).write_text(content, encoding="utf-8")
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    outcome = ScanService(database).scan(workspace_id)
    assert outcome.inserted == 4
    return database, workspace_id, root


def make_page(database, workspace_id, rules) -> PlanPage:
    with database.session() as conn:
        for rule in rules:
            rule_repo.save(conn, workspace_id, rule)
    page = PlanPage(database)
    page.set_workspace(workspace_id)
    return page


def category_rules() -> list[Rule]:
    return [
        Rule(None, "图片", 10, True, RuleMatch(exts=(".jpg",)), "图片/{name}"),
        Rule(None, "文档", 20, True, RuleMatch(exts=(".txt",)), "文档/{name}"),
    ]


def test_page_without_workspace(database, qtbot) -> None:
    page = PlanPage(database)
    qtbot.addWidget(page)
    page.set_workspace(None)
    assert page.model.rowCount() == 0
    assert page.generate_preview() is False
    assert "请先" in page.summary_label.text()


def test_preview_shows_moves_without_touching_files(database, workspace, qtbot) -> None:
    database, workspace_id, root = workspace
    page = make_page(database, workspace_id, category_rules())
    qtbot.addWidget(page)

    assert page.generate_preview() is True
    assert page.model.rowCount() == 3
    assert page.execute_button.isEnabled() is True
    assert "待移动 3 项" in page.summary_label.text()

    rows = {
        page.model.index(row, 0).data(): page.model.index(row, 1).data()
        for row in range(page.model.rowCount())
    }
    assert rows == {
        "IMG_1.jpg": "图片/IMG_1.jpg",
        "IMG_2.jpg": "图片/IMG_2.jpg",
        "notes.txt": "文档/notes.txt",
    }
    assert (root / "IMG_1.jpg").exists()
    assert not (root / "图片").exists()


def test_execute_then_undo(database, workspace, monkeypatch, qtbot) -> None:
    database, workspace_id, root = workspace
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    page = make_page(database, workspace_id, category_rules())
    qtbot.addWidget(page)
    page.generate_preview()

    with qtbot.waitSignal(page.controller.completed, timeout=60_000):
        assert page.execute_plan() is True

    assert (root / "图片" / "IMG_1.jpg").exists()
    assert (root / "文档" / "notes.txt").exists()
    assert (root / "keepme").exists()
    assert page.plan_id is not None
    assert "执行完成" in page.summary_label.text()
    assert page.undo_button.isEnabled() is True
    statuses = {
        page.model.index(row, 3).data() for row in range(page.model.rowCount())
    }
    assert statuses == {"已完成"}

    with qtbot.waitSignal(page.controller.completed, timeout=60_000):
        assert page.undo_plan() is True

    assert (root / "IMG_1.jpg").exists()
    assert (root / "notes.txt").exists()
    assert not (root / "图片").exists()
    assert "撤销完成" in page.summary_label.text()
    assert page.undo_button.isEnabled() is False


def test_execute_cancelled_at_confirm(database, workspace, monkeypatch, qtbot) -> None:
    database, workspace_id, root = workspace
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No
    )
    page = make_page(database, workspace_id, category_rules())
    qtbot.addWidget(page)
    page.generate_preview()

    assert page.execute_plan() is False
    assert (root / "IMG_1.jpg").exists()


def test_execute_without_confirm_dialog(database, workspace, monkeypatch, qtbot) -> None:
    database, workspace_id, root = workspace

    def forbid(*args, **kwargs):
        raise AssertionError("确认框不应出现")

    monkeypatch.setattr(QMessageBox, "question", forbid)
    with database.session() as conn:
        settings_repo.set(conn, "plan.confirm_required", False)

    page = make_page(database, workspace_id, category_rules())
    qtbot.addWidget(page)
    page.generate_preview()

    with qtbot.waitSignal(page.controller.completed, timeout=60_000):
        assert page.execute_plan() is True
    assert (root / "图片" / "IMG_2.jpg").exists()


def test_reopens_latest_plan(database, workspace, monkeypatch, qtbot) -> None:
    database, workspace_id, root = workspace
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    page = make_page(database, workspace_id, category_rules())
    qtbot.addWidget(page)
    page.generate_preview()
    with qtbot.waitSignal(page.controller.completed, timeout=60_000):
        page.execute_plan()
    finished_plan = page.plan_id

    reopened = PlanPage(database)
    qtbot.addWidget(reopened)
    reopened.set_workspace(workspace_id)

    assert reopened.plan_id == finished_plan
    assert "已完成" in reopened.summary_label.text()
    assert reopened.model.rowCount() == 3


def test_reopens_saved_draft_as_executable(database, workspace, monkeypatch, qtbot) -> None:
    database, workspace_id, root = workspace
    page = make_page(database, workspace_id, category_rules())
    qtbot.addWidget(page)
    page.generate_preview()
    plan_id = page.service.save_plan(workspace_id, page.preview, note="分组草稿")

    reopened = PlanPage(database)
    qtbot.addWidget(reopened)
    reopened.set_workspace(workspace_id)

    assert reopened.plan_id == plan_id
    assert "草稿" in reopened.summary_label.text()
    assert reopened.preview is not None
    assert reopened.preview.move_count == 3
    assert reopened.execute_button.isEnabled() is True
    assert reopened.model.rowCount() == 3

    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    with qtbot.waitSignal(reopened.controller.completed, timeout=60_000):
        assert reopened.execute_plan() is True
    assert (root / "图片" / "IMG_1.jpg").exists()
    assert (root / "文档" / "notes.txt").exists()
