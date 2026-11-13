from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from ui.pages.logs_page import LogsPage  # noqa: E402

SAMPLE = (
    "2026-11-01 10:00:00 INFO     app.bootstrap: 启动自检完成\n"
    "2026-11-01 10:00:01 DEBUG    core.scanner: 扫描 docs\n"
    "2026-11-01 10:00:02 WARNING  core.vcs: git 响应较慢\n"
    "Traceback (most recent call last):\n"
    "  File \"worker.py\", line 3, in run\n"
    "2026-11-01 10:00:03 ERROR    server.transfer: 上传失败\n"
)


@pytest.fixture
def log_file(tmp_path):
    path = tmp_path / "logs" / "snapsort.log"
    path.parent.mkdir()
    path.write_text(SAMPLE, encoding="utf-8")
    return path


def test_refresh_loads_log(log_file, qtbot) -> None:
    page = LogsPage(log_file)
    qtbot.addWidget(page)

    assert page.refresh(force=True) is True
    text = page.viewer.toPlainText()
    assert "启动自检完成" in text
    assert "上传失败" in text
    assert "显示 4 / 4 条" in page.hint_label.text()
    assert "Traceback" in text


def test_level_filter_keeps_higher_levels(log_file, qtbot) -> None:
    page = LogsPage(log_file)
    qtbot.addWidget(page)
    page.refresh(force=True)

    index = page.level_filter.findData(30)
    page.level_filter.setCurrentIndex(index)

    text = page.viewer.toPlainText()
    assert "启动自检完成" not in text
    assert "扫描 docs" not in text
    assert "git 响应较慢" in text
    assert "上传失败" in text
    assert "Traceback" in text
    assert "显示 2 / 4 条" in page.hint_label.text()


def test_search_filters_records_including_continuations(log_file, qtbot) -> None:
    page = LogsPage(log_file)
    qtbot.addWidget(page)
    page.refresh(force=True)

    page.search_box.setText("traceback")
    page.refresh(force=True)

    text = page.viewer.toPlainText()
    assert "git 响应较慢" in text
    assert "worker.py" in text
    assert "启动自检完成" not in text
    assert "上传失败" not in text


def test_missing_log_shows_hint(tmp_path, qtbot) -> None:
    page = LogsPage(tmp_path / "logs" / "missing.log")
    qtbot.addWidget(page)

    assert page.refresh(force=True) is False
    assert page.viewer.toPlainText() == ""
    assert "尚未生成日志文件" in page.hint_label.text()


def test_refresh_skips_unchanged_file(log_file, qtbot) -> None:
    page = LogsPage(log_file)
    qtbot.addWidget(page)
    assert page.refresh(force=True) is True

    signature = page._last_signature
    assert page.refresh() is True
    assert page._last_signature == signature
