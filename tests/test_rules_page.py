from __future__ import annotations

import pytest

from PyQt6.QtWidgets import QMessageBox

from core.rules import Rule, RuleMatch, default_rules
from data.db import Database
from data.repositories import rules as rule_repo
from data.repositories import workspaces
from ui.pages.rules_page import RuleDialog, RulesPage


@pytest.fixture
def workspace_id(database: Database, tmp_path) -> int:
    root = tmp_path / "files"
    root.mkdir()
    with database.session() as conn:
        return workspaces.get_or_create(conn, root)


def test_page_without_workspace(database, qtbot) -> None:
    page = RulesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(None)
    assert page.table.rowCount() == 0
    assert "扫描" in page.hint_label.text()


def test_lists_rules_and_toggles(database, workspace_id, qtbot) -> None:
    page = RulesPage(database)
    qtbot.addWidget(page)
    with database.session() as conn:
        rule_repo.save(
            conn, workspace_id, Rule(None, "图片", 10, True, RuleMatch(exts=(".jpg",)), "图片/{name}")
        )
        rule_repo.save(
            conn, workspace_id, Rule(None, "文档", 20, False, RuleMatch(exts=(".txt",)), "文档/{name}")
        )
    page.set_workspace(workspace_id)

    assert page.table.rowCount() == 2
    assert page.table.item(0, 1).text() == "图片"
    assert page.table.item(1, 4).text() == "否"
    assert "启用 1 条" in page.summary_label.text()

    page.table.selectRow(1)
    page.toggle_selected()
    assert page.table.item(1, 4).text() == "是"

    page.table.selectRow(1)
    page.move_selected(-1)
    assert page.table.item(0, 1).text() == "文档"


def test_delete_is_confirmed(database, workspace_id, qtbot, monkeypatch) -> None:
    page = RulesPage(database)
    qtbot.addWidget(page)
    with database.session() as conn:
        rule_repo.save(conn, workspace_id, Rule(None, "图片", 10, True, RuleMatch(), "图片/{name}"))
    page.set_workspace(workspace_id)

    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No
    )
    page.table.selectRow(0)
    page.delete_selected()
    assert page.table.rowCount() == 1

    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    page.delete_selected()
    assert page.table.rowCount() == 0
    with database.session() as conn:
        assert rule_repo.count(conn, workspace_id) == 0


def test_load_defaults_appends_rules(database, workspace_id, qtbot, monkeypatch) -> None:
    page = RulesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    page.load_defaults()
    assert page.table.rowCount() == len(default_rules())

    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No
    )
    page.load_defaults()
    assert page.table.rowCount() == len(default_rules())


def test_dialog_builds_rule_from_fields(database, qtbot) -> None:
    dialog = RuleDialog(None)
    qtbot.addWidget(dialog)
    dialog.name_edit.setText("大文件图片")
    dialog.priority_spin.setValue(5)
    dialog.ext_edit.setText("jpg, PNG")
    dialog.in_dirs_edit.setText("Inbox、Download")
    dialog.min_mb_spin.setValue(2)
    dialog.older_days_spin.setValue(30)
    dialog.template_edit.setText("{category}/{yyyy}/{name}")

    rule = dialog.build_rule()
    assert rule.id is None
    assert rule.name == "大文件图片"
    assert rule.priority == 5
    assert rule.match.exts == (".jpg", ".png")
    assert rule.match.in_dirs == ("Inbox", "Download")
    assert rule.match.min_size == 2 * 1048576
    assert rule.match.max_size is None
    assert rule.match.older_than_days == 30


def test_dialog_edits_existing_rule(database, qtbot) -> None:
    dialog = RuleDialog(Rule(3, "旧规则", 12, True, RuleMatch(exts=(".md",)), "文档/{name}"))
    qtbot.addWidget(dialog)
    assert dialog.template_edit.text() == "文档/{name}"
    assert dialog.priority_spin.value() == 12
    assert dialog.ext_edit.text() == ".md"

    dialog.template_edit.setText("")
    with pytest.raises(ValueError):
        dialog.build_rule()


def test_dialog_rejects_inverted_size_range(database, qtbot) -> None:
    dialog = RuleDialog(None)
    qtbot.addWidget(dialog)
    dialog.min_mb_spin.setValue(10)
    dialog.max_mb_spin.setValue(1)
    with pytest.raises(ValueError):
        dialog.build_rule()


def test_new_rule_from_dialog_is_persisted(database, workspace_id, qtbot, monkeypatch) -> None:
    page = RulesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)

    dialog = RuleDialog(None)
    dialog.name_edit.setText("视频")
    dialog.template_edit.setText("视频/{name}")

    class FakeDialog:
        def __init__(self, *args, **kwargs) -> None:
            self.result_rule = dialog.build_rule()

        def exec(self) -> int:
            return 1  # QDialog.Accepted

    monkeypatch.setattr("ui.pages.rules_page.RuleDialog", FakeDialog)
    page.create_rule()

    with database.session() as conn:
        stored = rule_repo.list_rules(conn, workspace_id)
    assert [rule.name for rule in stored] == ["视频"]
