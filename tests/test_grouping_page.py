from __future__ import annotations

import pytest

from PyQt6.QtCore import Qt

from app.services.plans import PlanService
from app.services.scanning import ScanService
from data.db import Database
from data.repositories import workspaces
from ui.pages.grouping_page import GroupingPage


@pytest.fixture
def workspace(database: Database, tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    (root / "Alpha").mkdir()
    (root / "sub").mkdir()
    for rel, content in (
        ("Alpha/old.txt", "existing"),
        ("Alpha_one.txt", "one"),
        ("Alpha_two.txt", "two"),
        ("Alpha_notes.txt", "notes"),
        ("Beta_report.docx", "report"),
        ("Beta_report_draft.docx", "draft"),
        ("IMG_1.jpg", "image"),
        ("IMG_2.jpg", "image"),
        ("random.txt", "random"),
        ("sub/Gamma_a.txt", "a"),
        ("sub/Gamma_b.txt", "b"),
    ):
        (root / rel).write_text(content, encoding="utf-8")
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    outcome = ScanService(database).scan(workspace_id)
    assert outcome.inserted == 11
    return database, workspace_id, root


def make_page(database, workspace_id, qtbot) -> GroupingPage:
    page = GroupingPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    page.show()
    qtbot.waitUntil(
        lambda: not page.loading and len(page.entries) == 11,
        timeout=10_000,
    )
    return page


def test_manual_prefix_preview_and_plan(database, workspace, qtbot) -> None:
    database, workspace_id, root = workspace
    page = make_page(database, workspace_id, qtbot)

    page.prefix_edit.setText("Alpha")
    assert page.find_manual() is True
    assert page.manual_table.rowCount() == 3
    assert page.manual_plan_button.isEnabled() is True
    assert "匹配 3 个文件" in page.manual_summary.text()
    assert "目标文件夹已存在" in page.manual_summary.text()
    assert page.manual_table.item(0, 1).text().startswith("Alpha/")

    with qtbot.waitSignal(page.plan_created, timeout=5_000) as blocker:
        plan_id = page.create_manual_plan()
    assert blocker.args[0] == plan_id
    assert blocker.args[1].move_count == 3

    items = PlanService(database).plan_items(plan_id)
    assert {row["dst_rel"] for row in items} == {
        "Alpha/Alpha_notes.txt",
        "Alpha/Alpha_one.txt",
        "Alpha/Alpha_two.txt",
    }
    assert (root / "Alpha_one.txt").exists()


def test_manual_prefix_is_scoped_to_selected_directory(database, workspace, qtbot) -> None:
    database, workspace_id, root = workspace
    page = make_page(database, workspace_id, qtbot)

    page.directory_edit.setText("sub")
    page.prefix_edit.setText("Gamma")
    assert page.find_manual() is True
    assert page.manual_table.rowCount() == 2
    assert page.manual_table.item(0, 1).text().startswith("sub/Gamma/")

    page.directory_edit.clear()
    assert page.manual_table.rowCount() == 0
    assert page.manual_plan_button.isEnabled() is False


def test_auto_suggestions_and_plan_with_selected_groups(database, workspace, qtbot) -> None:
    database, workspace_id, root = workspace
    page = make_page(database, workspace_id, qtbot)

    page.min_files_spin.setValue(2)
    assert page.detect_suggestions() is True
    qtbot.waitUntil(
        lambda: not page.detecting and page.auto_table.rowCount() >= 2,
        timeout=10_000,
    )

    prefixes = {
        page.auto_table.item(row, 3).text()
        for row in range(page.auto_table.rowCount())
    }
    assert {"Alpha", "Beta_report"} <= prefixes
    assert page.auto_table.item(0, 0).checkState() == Qt.CheckState.Checked
    assert page.auto_plan_button.isEnabled() is True

    with qtbot.waitSignal(page.plan_created, timeout=5_000) as blocker:
        plan_id = page.create_auto_plan()
    assert blocker.args[0] == plan_id
    assert blocker.args[1].move_count == 5

    items = PlanService(database).plan_items(plan_id)
    assert {row["dst_rel"] for row in items} == {
        "Alpha/Alpha_notes.txt",
        "Alpha/Alpha_one.txt",
        "Alpha/Alpha_two.txt",
        "Beta_report/Beta_report.docx",
        "Beta_report/Beta_report_draft.docx",
    }
    assert (root / "Beta_report.docx").exists()


def test_auto_suggestions_can_recurse_and_respect_selection(database, workspace, qtbot) -> None:
    database, workspace_id, root = workspace
    page = make_page(database, workspace_id, qtbot)

    page.min_files_spin.setValue(2)
    page.recursive_check.setChecked(True)
    assert page.detect_suggestions() is True
    qtbot.waitUntil(
        lambda: not page.detecting and page.auto_table.rowCount() >= 3,
        timeout=10_000,
    )
    directories = {
        page.auto_table.item(row, 2).text()
        for row in range(page.auto_table.rowCount())
    }
    assert "sub" in directories

    page.select_none_button.click()
    assert page.auto_plan_button.isEnabled() is False
    assert page.create_auto_plan() is None


def test_page_without_workspace(database, qtbot) -> None:
    page = GroupingPage(database)
    qtbot.addWidget(page)
    page.set_workspace(None)

    assert "尚未选择工作区" in page.status_label.text()
    assert page.find_manual() is False
    assert "索引尚未加载" in page.status_label.text()
    assert page.manual_plan_button.isEnabled() is False