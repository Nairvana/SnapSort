from __future__ import annotations

import pytest

from PyQt6.QtWidgets import QMessageBox

from core.rules import Dimension, Rule, RuleMatch, default_rules
from data.db import Database
from data.models import IndexedFile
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


def test_new_rule_dialog_defaults_to_time_and_type() -> None:
    dialog = RuleDialog(None)
    assert dialog.time_mode.currentData() == "calendar"
    assert dialog.time_grain.currentData() == "year"
    assert dialog.type_mode.currentData() == "category"
    assert dialog.parent_mode.currentData() == ""
    assert dialog.template_edit.text() == "{时间}/{类型}/{name}"
    assert not dialog.time_grain.isHidden()
    assert dialog.type_mapping_edit.isHidden()


def test_dialog_builds_mapping_and_parent_dimensions(qtbot) -> None:
    dialog = RuleDialog(None)
    qtbot.addWidget(dialog)
    dialog.name_edit.setText("分类")
    dialog.time_mode.setCurrentIndex(dialog.time_mode.findData("relative"))
    dialog.type_mode.setCurrentIndex(dialog.type_mode.findData("mapping"))
    dialog.type_mapping_edit.setPlainText("设计: psd, AI\n文档: doc, pdf")
    dialog.type_fallback_edit.setText("未分类")
    dialog.parent_mode.setCurrentIndex(dialog.parent_mode.findData("parent"))
    dialog.parent_fallback_edit.setText("根目录")
    dialog.template_edit.setText("{时间}/{类型}/{父目录}/{name}")

    rule = dialog.build_rule()
    assert [dimension.fn for dimension in rule.dimensions] == [
        "time.relative",
        "type.mapping",
        "path.parent",
    ]
    assert rule.dimensions[0].params == {}
    assert rule.dimensions[1].params["fallback"] == "未分类"
    assert rule.dimensions[1].params["mapping"][0][0] == "设计"
    assert rule.dimensions[2].params["fallback"] == "根目录"

    now = 1_800_000_000
    entry = IndexedFile(
        1,
        "Projects/Alpha/a.psd",
        "a.psd",
        ".psd",
        100,
        (now - 86400) * 1_000_000_000,
    )
    assert rule.target_for(entry, now=now) == "最近7天/设计/Alpha/a.psd"


def test_dialog_loads_existing_dimensions(qtbot) -> None:
    source = Rule(
        3,
        "分类",
        10,
        True,
        RuleMatch(),
        "{时间}/{类型}/{父目录}/{name}",
        (
            Dimension("时间", "time.calendar", {"grain": "quarter"}),
            Dimension(
                "类型",
                "type.mapping",
                {
                    "mapping": [{"label": "设计", "exts": [".psd", ".ai"]}],
                    "fallback": "未分类",
                },
            ),
            Dimension("父目录", "path.parent", {"fallback": "未分组"}),
        ),
    )
    dialog = RuleDialog(source)
    qtbot.addWidget(dialog)
    assert dialog.time_mode.currentData() == "calendar"
    assert dialog.time_grain.currentData() == "quarter"
    assert dialog.type_mode.currentData() == "mapping"
    assert dialog.type_mapping_edit.toPlainText() == "设计: .psd, .ai"
    assert dialog.type_fallback_edit.text() == "未分类"
    assert dialog.parent_mode.currentData() == "parent"
    assert dialog.parent_fallback_edit.text() == "未分组"
    assert dialog.build_rule().dimensions == source.dimensions


def test_dialog_rejects_mapping_without_extensions(qtbot) -> None:
    dialog = RuleDialog(None)
    qtbot.addWidget(dialog)
    dialog.type_mode.setCurrentIndex(dialog.type_mode.findData("mapping"))
    dialog.type_mapping_edit.setPlainText("设计:")
    with pytest.raises(ValueError):
        dialog.build_rule()


def test_dialog_rejects_unenabled_dimension_token(qtbot) -> None:
    dialog = RuleDialog(None)
    qtbot.addWidget(dialog)
    dialog.time_mode.setCurrentIndex(0)
    dialog.type_mode.setCurrentIndex(0)
    dialog.template_edit.setText("{时间}/{name}")
    with pytest.raises(ValueError):
        dialog.build_rule()


def test_new_rule_with_dimensions_round_trips_repository(
    database, workspace_id, qtbot
) -> None:
    page = RulesPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)
    dialog = RuleDialog(None)
    qtbot.addWidget(dialog)
    dialog.name_edit.setText("按月分类")
    dialog.template_edit.setText("{时间}/{类型}/{name}")
    source = dialog.build_rule()

    with database.session() as conn:
        rule_repo.save(conn, workspace_id, source)
        stored = rule_repo.list_rules(conn, workspace_id)

    assert stored[0].name == "按月分类"
    assert [dimension.fn for dimension in stored[0].dimensions] == [
        "time.calendar",
        "type.category",
    ]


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
