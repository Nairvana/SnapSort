from __future__ import annotations

import pytest

from PyQt6.QtWidgets import QFileDialog

from app.services.scanning import ScanService
from data.repositories import workspaces
from ui.pages.report_page import ReportPage

PAYLOAD = b"report payload " * 20


@pytest.fixture
def workspace(database, tmp_path):
    root = tmp_path / "files"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.txt").write_bytes(PAYLOAD)
    (root / "docs" / "b.txt").write_bytes(PAYLOAD)
    (root / "solo.jpg").write_bytes(b"jpeg-ish")
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    ScanService(database).scan(workspace_id)
    return database, workspace_id, root


def answer_with(path):
    return lambda *args, **kwargs: (str(path), "CSV 报表 (*.csv)")


def test_reload_without_workspace(database, qtbot) -> None:
    page = ReportPage(database)
    qtbot.addWidget(page)
    page.set_workspace(None)
    assert page.reload() is False
    assert page.has_report() is False
    assert "请先" in page.hint_label.text()
    assert "请先" in page.empty_label.text()
    assert page.report_tables == []
    assert page.section_titles == []


def test_reload_renders_the_report(database, workspace, qtbot) -> None:
    database, workspace_id, _root = workspace
    page = ReportPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)

    assert page.reload() is True
    assert page.has_report() is True
    joined = "\n".join(page.section_titles)
    joined += "\n" + "\n".join(
        table.item(row, column).text()
        for table in page.report_tables
        for row in range(table.rowCount())
        for column in range(table.columnCount())
        if table.item(row, column) is not None
    )
    assert "扩展名分布" in joined
    assert ".txt" in joined
    assert page.cards["files"].value_label.text() == "3"
    assert page.overview_values["文件总数"].text() == "3"
    assert "3 个文件" in page.hint_label.text()


def test_export_writes_csv(database, workspace, tmp_path, monkeypatch, qtbot) -> None:
    database, workspace_id, _root = workspace
    target = tmp_path / "out" / "report.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer_with(target))

    page = ReportPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)

    written = page.export("csv")
    assert written is not None
    content = target.read_text(encoding="utf-8-sig")
    assert "SnapSort 工作区报表" in content
    assert "扩展名分布" in content
    assert "已导出" in page.hint_label.text()


def test_export_can_be_cancelled(database, workspace, tmp_path, monkeypatch, qtbot) -> None:
    database, workspace_id, _root = workspace
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer_with(""))

    page = ReportPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)

    assert page.export("html") is None
    assert not list(tmp_path.glob("*.html"))


def test_export_html_writes_nested_path(
    database, workspace, tmp_path, monkeypatch, qtbot
) -> None:
    database, workspace_id, _root = workspace
    target = tmp_path / "deep" / "report.html"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer_with(target))

    page = ReportPage(database)
    qtbot.addWidget(page)
    page.set_workspace(workspace_id)

    assert page.export("html") == target
    assert "<!DOCTYPE html>" in target.read_text(encoding="utf-8")


def test_export_without_workspace(database, tmp_path, monkeypatch, qtbot) -> None:
    page = ReportPage(database)
    qtbot.addWidget(page)
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", answer_with(tmp_path / "never.csv")
    )
    assert page.export("csv") is None
    assert "请先" in page.hint_label.text()
