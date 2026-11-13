from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QColor,
    QDesktopServices,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from common.format import format_size
from ui.theme import current_tokens
from ui.widgets.inputs import QuietComboBox
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

_TAIL_BYTES = 4_000_000
_LEVEL_WEIGHT = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}
_LEVEL_PATTERN = (
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\s+"
    r"(DEBUG|INFO|WARNING|ERROR|CRITICAL)\b"
)
_LEVEL_RE = re.compile(_LEVEL_PATTERN)
_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
_LEVELS = (
    ("全部级别", 0),
    ("DEBUG 及以上", 10),
    ("INFO 及以上", 20),
    ("WARNING 及以上", 30),
    ("ERROR 及以上", 40),
)


def _split_records(text: str) -> list[tuple[str | None, str]]:
    """Group continuation lines (tracebacks) with the log record they belong to."""
    records: list[tuple[str | None, str]] = []
    level: str | None = None
    lines: list[str] = []
    for line in text.splitlines():
        match = _LEVEL_RE.match(line)
        if match:
            if lines:
                records.append((level, "\n".join(lines)))
            level = match.group(1)
            lines = [line]
        else:
            lines.append(line)
    if lines:
        records.append((level, "\n".join(lines)))
    return records


def _read_tail(path: Path) -> str:
    size = path.stat().st_size
    with open(path, "rb") as handle:
        if size > _TAIL_BYTES:
            handle.seek(size - _TAIL_BYTES)
            handle.readline()  # drop the partial first line
        data = handle.read()
    return data.decode("utf-8", errors="replace")


class _LogHighlighter(QSyntaxHighlighter):
    def highlightBlock(self, text: str) -> None:  # noqa: N802
        tokens = current_tokens()
        timestamp = _TIMESTAMP_RE.match(text)
        if timestamp:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(tokens.text_muted))
            self.setFormat(0, timestamp.end(), fmt)

        level = _LEVEL_RE.match(text)
        if level is not None:
            name = level.group(1)
            colors = {
                "DEBUG": tokens.text_muted,
                "INFO": tokens.text_secondary,
                "WARNING": tokens.warning,
                "ERROR": tokens.danger,
                "CRITICAL": tokens.danger,
            }
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(colors.get(name, tokens.text_secondary)))
            fmt.setFontWeight(700 if name in ("WARNING", "ERROR", "CRITICAL") else 400)
            self.setFormat(level.start(1), level.end(1) - level.start(1), fmt)
        elif text.startswith("Traceback (most recent call last)") or text.lstrip().startswith(
            'File "'
        ):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(tokens.danger))
            self.setFormat(0, len(text), fmt)


class LogsPage(QWidget):
    def __init__(self, log_file: str | Path, parent=None) -> None:
        super().__init__(parent)
        self.log_file = Path(log_file)
        self._last_signature: tuple[int, int] | None = None
        self._first_load = True
        self._build_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self.refresh)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._reload_now)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        layout.addWidget(
            PageHeader(
                "运行日志",
                "记录启动、扫描、快照与手机传输等运行信息；每份日志最大 2 MB，最多保留 5 份。",
                self,
            )
        )

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.level_filter = QuietComboBox(self)
        for label, value in _LEVELS:
            self.level_filter.addItem(label, value)
        self.level_filter.setToolTip("按最低级别筛选日志")
        self.level_filter.currentIndexChanged.connect(self._reload_now)
        toolbar.addWidget(self.level_filter)

        self.search_box = QLineEdit(self)
        self.search_box.setPlaceholderText("搜索关键字（不区分大小写）")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(lambda _text: self._search_timer.start())
        toolbar.addWidget(self.search_box, 1)

        self.auto_refresh = QCheckBox("自动刷新", self)
        self.auto_refresh.setChecked(True)
        self.auto_refresh.toggled.connect(self._sync_timer)
        toolbar.addWidget(self.auto_refresh)

        self.refresh_button = QPushButton("刷新", self)
        self.refresh_button.clicked.connect(lambda: self.refresh(force=True))
        toolbar.addWidget(self.refresh_button)

        self.open_dir_button = QPushButton("打开日志目录", self)
        self.open_dir_button.clicked.connect(self.open_log_dir)
        toolbar.addWidget(self.open_dir_button)
        layout.addLayout(toolbar)

        self.viewer = QPlainTextEdit(self)
        self.viewer.setObjectName("logView")
        self.viewer.setReadOnly(True)
        self.viewer.setPlaceholderText("日志为空。")
        self.viewer.setMaximumBlockCount(40_000)
        self.viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._highlighter = _LogHighlighter(self.viewer.document())
        layout.addWidget(self.viewer, 1)

        self.hint_label = QLabel("", self)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh(force=True)
        self._sync_timer(self.auto_refresh.isChecked())

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _sync_timer(self, enabled: bool) -> None:
        if enabled and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()

    def _reload_now(self, *_args) -> None:
        self.refresh(force=True)

    def refresh(self, *_args, force: bool = False) -> bool:
        path = self.log_file
        if not path.is_file():
            self.viewer.clear()
            self._last_signature = None
            self._first_load = True
            set_message(
                self.hint_label,
                f"尚未生成日志文件：{path}",
                "warning",
            )
            self.hint_label.setToolTip(str(path))
            return False

        try:
            stat = path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            if not force and signature == self._last_signature:
                return True
            text = _read_tail(path)
        except OSError as exc:
            self.viewer.clear()
            set_message(self.hint_label, f"无法读取日志：{exc}", "danger")
            return False

        records = _split_records(text)
        threshold = int(self.level_filter.currentData() or 0)
        needle = self.search_box.text().strip().casefold()
        shown = [
            body
            for level, body in records
            if (not threshold or _LEVEL_WEIGHT.get(level or "", 0) >= threshold)
            and (not needle or needle in body.casefold())
        ]

        follow = self._first_load or self._at_bottom()
        self.viewer.setPlainText("\n".join(shown))
        if follow:
            bar = self.viewer.verticalScrollBar()
            bar.setValue(bar.maximum())
        self._last_signature = signature
        self._first_load = False
        self._highlighter.rehighlight()

        stamp = datetime.fromtimestamp(stat.st_mtime).strftime("%H:%M:%S")
        set_message(
            self.hint_label,
            f"显示 {len(shown)} / {len(records)} 条 · "
            f"文件 {format_size(stat.st_size)} · 更新于 {stamp}",
        )
        self.hint_label.setToolTip(str(path))
        return True

    def _at_bottom(self) -> bool:
        bar = self.viewer.verticalScrollBar()
        return bar.value() >= bar.maximum() - 2

    def open_log_dir(self) -> None:
        directory = self.log_file.parent
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            set_message(self.hint_label, f"无法创建日志目录：{exc}", "danger")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
        set_message(self.hint_label, f"已打开日志目录：{directory}", "success")

    def refresh_theme(self) -> None:
        self._highlighter.rehighlight()
