from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QWidget  # noqa: E402

from app.bootstrap import StartupReport  # noqa: E402
from core.vcs.git_cli import GitProbe  # noqa: E402
from data.repositories import settings as settings_repo  # noqa: E402
from data.repositories import workspaces  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.pages.history_page import HistoryPage  # noqa: E402
from ui.pages.scan_page import ScanPage  # noqa: E402
from ui.pages.settings_page import SettingsPage  # noqa: E402
from ui.widgets.file_tree_model import (  # noqa: E402
    PLACEHOLDER_COLUMN,
    SIZE_COLUMN,
    FileTreeModel,
    PathFilterProxy,
)

ROWS = [
    ("z.txt", ".txt", 100, 1_700_000_000_000_000_000, False),
    ("docs/b.md", ".md", 5, 1_600_000_000_000_000_000, True),
]


def make_report(tmp_path) -> StartupReport:
    return StartupReport(
        data_dir=tmp_path,
        database_path=tmp_path / "db.sqlite",
        log_file=tmp_path / "snapsort.log",
        schema_version=1,
        git=GitProbe(True, "git", "git version 2.50.1.windows.1", (2, 50)),
    )


def test_model_and_proxy(qtbot) -> None:
    model = FileTreeModel()
    model.load(ROWS)
    assert model.file_count == 2
    assert model.rowCount() == 2

    docs = model.index(0, 0)
    assert model.is_dir_index(docs)
    assert model.display_name(docs) == "docs"
    child = model.index(0, 0, docs)
    assert model.path_for_index(child) == "docs/b.md"
    assert model.data(model.index(0, PLACEHOLDER_COLUMN, docs), Qt.ItemDataRole.DisplayRole) == "是"

    root_file = model.index(1, 0)
    assert not model.is_dir_index(root_file)
    assert model.data(model.index(1, SIZE_COLUMN), Qt.ItemDataRole.DisplayRole) == "100 B"

    proxy = PathFilterProxy()
    proxy.setSourceModel(model)
    assert proxy.rowCount() == 2

    proxy.set_needle("b.md")
    assert proxy.rowCount() == 1
    proxy.set_needle("DOCS/")
    assert proxy.rowCount() == 1
    proxy.set_needle("")
    assert proxy.rowCount() == 2


def test_main_window_navigation(database, tmp_path, qtbot) -> None:
    window = MainWindow(database, make_report(tmp_path))
    qtbot.addWidget(window)

    assert window.pages.count() == 9
    assert "SnapSort" in window.windowTitle()
    assert window.findChild(QWidget, "sidebar") is not None
    assert window.nav.count() == 9
    assert not window.nav.item(0).icon().isNull()
    assert window.nav.item(7).text() == "手机传输"
    assert window.nav.item(8).text() == "运行日志"

    window.nav.setCurrentRow(2)
    assert window.pages.currentIndex() == 2
    assert window.pages.widget(1) is window.rules_page
    assert window.pages.widget(2) is window.plan_page
    assert window.pages.widget(3) is window.duplicates_page
    assert window.pages.widget(5) is window.report_page
    assert window.pages.widget(7) is window.transfer_page
    assert window.pages.widget(8) is window.logs_page
    window.nav.setCurrentRow(0)
    assert window.pages.currentWidget() is window.scan_page


def test_main_window_shares_workspace_with_pages(database, tmp_path, qtbot) -> None:
    from data.repositories import rules as rule_repo
    from core.rules import Rule, RuleMatch

    window = MainWindow(database, make_report(tmp_path))
    qtbot.addWidget(window)
    root = tmp_path / "files"
    root.mkdir()

    window.scan_page.open_path(str(root))
    assert window.rules_page.workspace_id == window.scan_page.workspace_id
    assert window.plan_page.workspace_id == window.scan_page.workspace_id
    assert window.duplicates_page.workspace_id == window.scan_page.workspace_id
    assert window.report_page.workspace_id == window.scan_page.workspace_id
    assert window.transfer_page.workspace_id == window.scan_page.workspace_id

    window.rules_page.load_defaults()
    assert window.rules_page.table.rowCount() > 0
    with database.session() as conn:
        assert rule_repo.count(conn, window.scan_page.workspace_id) > 0


def test_scan_page_indexes_and_refreshes_table(database, tmp_path, qtbot) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("hello", encoding="utf-8")

    page = ScanPage(database)
    qtbot.addWidget(page)
    page.open_path(str(root))
    assert page.workspace_id is not None
    assert page.model.rowCount() == 0

    with qtbot.waitSignal(page.controller.completed, timeout=60_000) as blocker:
        assert page.start_scan()

    outcome = blocker.args[0]
    assert outcome.inserted == 1
    assert page.model.rowCount() == 1
    assert "扫描完成" in page.result_label.text()
    assert page.scan_button.isEnabled()
    assert not page.cancel_button.isEnabled()
    assert not page.progress.isVisible()

    page.filter_edit.setText("nomatch")
    assert page.proxy.rowCount() == 0
    page.filter_edit.setText("")
    assert page.proxy.rowCount() == 1


def test_main_window_frameless_shell(database, tmp_path, qtbot) -> None:
    window = MainWindow(database, make_report(tmp_path))
    qtbot.addWidget(window)
    window.show()
    qtbot.wait(50)

    assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert window.title_bar.title_label.text() == "SnapSort"
    assert window.title_bar.min_button.toolTip() == "最小化"
    assert window.title_bar.max_button._symbol == "maximize"
    assert len(window._resize_handles) == 8
    assert all(handle.isVisible() for handle in window._resize_handles)

    window._toggle_maximize()
    qtbot.wait(50)
    assert window.isMaximized()
    assert window.title_bar.max_button._symbol == "restore"
    assert not any(handle.isVisible() for handle in window._resize_handles)

    window._toggle_maximize()
    qtbot.wait(50)
    assert not window.isMaximized()
    assert window.title_bar.max_button._symbol == "maximize"


def test_main_window_allows_resizing(database, tmp_path, qtbot) -> None:
    window = MainWindow(database, make_report(tmp_path))
    qtbot.addWidget(window)

    assert window.minimumSizeHint().width() <= 820
    assert window.minimumSizeHint().height() <= 560

    window.resize(900, 600)
    assert window.size().width() == 900
    assert window.size().height() == 600


def test_scan_page_opens_file(database, tmp_path, monkeypatch, qtbot) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("hello", encoding="utf-8")

    page = ScanPage(database)
    qtbot.addWidget(page)
    page.open_path(str(root))
    page.model.load([("a.txt", ".txt", 5, 0, False)])

    opened: list[str] = []

    def fake_open(_database, _workspace_id, rel_path):
        opened.append(rel_path)
        return root / rel_path

    monkeypatch.setattr("ui.pages.scan_page.open_workspace_file", fake_open)

    assert page.open_rel_path("a.txt") is True
    page._open_index(page.proxy.index(0, 0))

    assert opened == ["a.txt", "a.txt"]
    assert "已打开" in page.result_label.text()


def test_scan_page_requires_workspace(database, qtbot) -> None:
    page = ScanPage(database)
    qtbot.addWidget(page)
    assert page.start_scan() is False
    assert "请先选择" in page.result_label.text()


def test_history_page_snapshot_and_rollback(
    database, tmp_path, monkeypatch, git_probe_result, qtbot
) -> None:
    if not git_probe_result.available:
        pytest.skip("git is not installed")
    monkeypatch.setenv("SNAPSORT_DATA_DIR", str(tmp_path / "data"))

    root = tmp_path / "root"
    root.mkdir()
    target = root / "a.txt"
    target.write_text("v1", encoding="utf-8")

    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        settings_repo.set(conn, "workspace.last_id", workspace_id)

    page = HistoryPage(database, make_report(tmp_path))
    qtbot.addWidget(page)

    page.refresh()
    assert page.snapshot_table.rowCount() == 0

    page.create_snapshot()
    assert page.snapshot_table.rowCount() == 1

    target.write_text("a longer v2", encoding="utf-8")
    page.create_snapshot()
    assert page.snapshot_table.rowCount() == 2

    oldest_row = page.snapshot_table.rowCount() - 1
    page.snapshot_table.selectRow(oldest_row)
    assert page.file_table.rowCount() == 1

    page.file_table.selectRow(0)
    page.rollback_selected()

    assert "已恢复" in page.hint_label.text()
    assert target.read_text(encoding="utf-8") == "v1"


def test_settings_page_persists_values(database, tmp_path, qtbot) -> None:
    page = SettingsPage(database, make_report(tmp_path))
    qtbot.addWidget(page)

    page.exclude_dirs.setPlainText("node_modules\nsecret\n\n")
    page.exclude_patterns.setPlainText("~$*.docx")
    page.whitelist_edit.setText("txt, .MD,,")
    page.log_level.setCurrentText("WARNING")
    page.server_port.setValue(9300)
    page.bind_host.setCurrentText("192.168.1.50")
    page.receive_dir.setText(r"D:\手机上传")
    page.max_upload_mb.setValue(64)

    page.save()

    conn = database.connect()
    try:
        assert settings_repo.get(conn, "scan.exclude_names") == ["node_modules", "secret"]
        assert settings_repo.get(conn, "scan.exclude_patterns") == ["~$*.docx"]
        assert set(settings_repo.get(conn, "git.whitelist_extensions")) == {".txt", ".md"}
        assert settings_repo.get(conn, "log.level") == "WARNING"
        assert settings_repo.get(conn, "server.port") == 9300
        assert settings_repo.get(conn, "server.bind_host") == "192.168.1.50"
        assert settings_repo.get(conn, "transfer.receive_dir") == r"D:\手机上传"
        assert settings_repo.get(conn, "transfer.max_upload_mb") == 64
    finally:
        conn.close()

    page.reload()
    assert page.exclude_dirs.toPlainText() == "node_modules\nsecret"
    assert page.git_status.text().startswith("可用")
    assert page.server_port.value() == 9300
    assert page.bind_host.currentText() == "192.168.1.50"
    assert page.receive_dir.text() == r"D:\手机上传"


def test_settings_inputs_ignore_wheel(database, tmp_path, qtbot) -> None:
    from PyQt6.QtCore import QPoint, QPointF
    from PyQt6.QtGui import QWheelEvent

    page = SettingsPage(database, make_report(tmp_path))
    qtbot.addWidget(page)
    page.show()

    def wheel() -> QWheelEvent:
        return QWheelEvent(
            QPointF(10, 10),
            QPointF(10, 10),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )

    spin = page.server_port
    before = spin.value()
    spin.clearFocus()
    spin.wheelEvent(wheel())
    assert spin.value() == before
    spin.setFocus()
    spin.wheelEvent(wheel())
    assert spin.value() == before

    combo = page.log_level
    index = combo.currentIndex()
    combo.clearFocus()
    combo.wheelEvent(wheel())
    assert combo.currentIndex() == index
    combo.setFocus()
    combo.wheelEvent(wheel())
    assert combo.currentIndex() == index


def test_saved_theme_is_read_for_startup(database) -> None:
    from ui.application import _saved_theme

    assert _saved_theme(database) == "auto"

    with database.session() as conn:
        settings_repo.set(conn, "ui.theme", "dark")
    assert _saved_theme(database) == "dark"


def test_theme_switch_restyles_scope_without_app_stylesheet(
    database, tmp_path, qtbot
) -> None:
    from PyQt6.QtWidgets import QApplication

    from ui import theme

    app = QApplication.instance()
    window = MainWindow(database, make_report(tmp_path))
    qtbot.addWidget(window)
    window.show()
    window.nav.setCurrentRow(6)
    app_style_before = app.styleSheet()
    try:
        window.settings_page._apply_theme("dark")
        assert theme.current_tokens() is theme.DARK
        assert theme.DARK.window in window.settings_page.styleSheet()
        assert theme.DARK.window in window.title_bar.styleSheet()
        assert app.styleSheet() == app_style_before
        assert theme.LIGHT.window in window.scan_page.styleSheet()

        window.nav.setCurrentRow(0)
        assert theme.DARK.window in window.scan_page.styleSheet()
        assert theme.LIGHT.window not in window.scan_page.styleSheet()
    finally:
        window.hide()
        window.settings_page._apply_theme("light")


def test_glass_theme_restyles_scope_and_backdrop(database, tmp_path, qtbot) -> None:
    from PyQt6.QtWidgets import QApplication

    from ui import theme

    window = MainWindow(database, make_report(tmp_path))
    qtbot.addWidget(window)
    window.show()
    window.nav.setCurrentRow(6)
    try:
        window.settings_page._apply_theme("glass")
        assert theme.current_tokens() is theme.GLASS
        assert window.backdrop._mode == "glass"
        assert "qlineargradient" in window.settings_page.styleSheet()
        assert "#6EFFFFFF" in window.title_bar.styleSheet()

        window.nav.setCurrentRow(1)
        assert "qlineargradient" in window.rules_page.styleSheet()

        window.settings_page._apply_theme("light")
        assert window.backdrop._mode == "light"
        window.nav.setCurrentRow(6)
        assert "qlineargradient" not in window.settings_page.styleSheet()
    finally:
        window.hide()
        window.settings_page._apply_theme("light")
        theme.apply_theme(QApplication.instance(), "light")


def test_settings_theme_switch_applies_and_persists(database, tmp_path, qtbot) -> None:
    from ui import theme

    page = SettingsPage(database, make_report(tmp_path))
    qtbot.addWidget(page)
    page.show()

    events: list[str] = []
    page.theme_changing.connect(lambda: events.append("changing"))
    page.theme_changed.connect(lambda: events.append("changed"))

    mode_index = page.theme_mode.findData("dark")
    page.theme_mode.setCurrentIndex(mode_index)

    assert events == ["changing", "changed"]
    assert theme.current_tokens() is theme.DARK
    assert page.theme_mode.currentData() == "dark"
    assert page.result_label.text().startswith("界面样式已切换")

    page.save()
    conn = database.connect()
    try:
        assert settings_repo.get(conn, "ui.theme") == "dark"
    finally:
        conn.close()

    page.reload()
    assert page.theme_mode.currentData() == "dark"

    from PyQt6.QtWidgets import QApplication

    theme.apply_theme(QApplication.instance(), "light")


def test_settings_migrates_data_directory(
    database, tmp_path, monkeypatch, qtbot
) -> None:
    from pathlib import Path

    from PyQt6.QtWidgets import QMessageBox

    from app import data_location
    from common import paths as path_module

    monkeypatch.delenv("SNAPSORT_DATA_DIR", raising=False)
    source = tmp_path / "current"
    source.mkdir()
    monkeypatch.setattr(path_module, "app_data_dir", lambda: source)
    monkeypatch.setattr(path_module, "default_app_data_dir", lambda: tmp_path / "default")

    calls: list[tuple[Path, Path]] = []

    def fake_migrate(current, target, **_kwargs):
        calls.append((Path(current), Path(target)))
        return Path(target)

    monkeypatch.setattr(data_location, "migrate", fake_migrate)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes
    )

    page = SettingsPage(database, make_report(tmp_path))
    qtbot.addWidget(page)
    target = tmp_path / "custom-location"

    assert page.change_data_dir(target) is True
    assert calls == [(source, target)]
    assert page._pending_data_dir == target
    assert page.data_dir_edit.text() == str(target)
    assert "重启" in page.data_dir_hint.text()
    assert not page.save_button.isEnabled()
    assert not page.reload_button.isEnabled()
    assert not page.change_dir_button.isEnabled()
