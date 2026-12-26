from __future__ import annotations

import logging
import time
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.reporting import ReportService
from common.errors import SnapSortError
from common.format import format_size, format_time
from core.reporter import WorkspaceReport, suggested_filename
from data.db import Database
from data.repositories import settings as settings_repo
from ui.theme import style_views
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

log = logging.getLogger(__name__)

_FILTERS = {"csv": "CSV 报表 (*.csv)", "html": "HTML 报表 (*.html)"}
_SUFFIXES = {"csv": ".csv", "html": ".html"}
_TABLE_ROW_HEIGHT = 30
_MAX_VISIBLE_ROWS = 12


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class KpiCard(QFrame):
    """One headline number on the report dashboard."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("kpiCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(2)

        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("kpiTitle")
        layout.addWidget(self.title_label)
        self.value_label = QLabel("—", self)
        self.value_label.setObjectName("kpiValue")
        layout.addWidget(self.value_label)
        self.caption_label = QLabel("", self)
        self.caption_label.setObjectName("kpiCaption")
        self.caption_label.setWordWrap(True)
        layout.addWidget(self.caption_label)

    def set_value(self, value: str, caption: str, *, level: str | None = None) -> None:
        self.value_label.setText(value)
        self.caption_label.setText(caption)
        self.caption_label.setToolTip(caption)
        self._sync_min_height()
        if self.value_label.property("level") != level:
            self.value_label.setProperty("level", level)
            _repolish(self.value_label)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_min_height()

    def _sync_min_height(self) -> None:
        # Captions wrap when the window is narrow; reserve the wrapped height so
        # the bottom line is never clipped by the fixed card background.
        width = self.width() - 28
        if width <= 0:
            self.setMinimumHeight(0)
            return
        caption_height = self.caption_label.heightForWidth(width)
        if caption_height <= 0:
            caption_height = self.caption_label.sizeHint().height()
        needed = (
            12
            + self.title_label.sizeHint().height()
            + 2
            + self.value_label.sizeHint().height()
            + 2
            + caption_height
            + 12
        )
        self.setMinimumHeight(needed)


class ReportPage(QWidget):
    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.workspace_id: int | None = None
        self.service = ReportService(database)
        self._report: WorkspaceReport | None = None
        self._needs_reload = False
        self.cards: dict[str, KpiCard] = {}
        self.overview_values: dict[str, QLabel] = {}
        self.section_titles: list[str] = []
        self.report_tables: list[QTableWidget] = []
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        layout.addWidget(
            PageHeader(
                "统计报表",
                "统计来自本地索引；可导出 CSV 或 HTML，不会改动工作区文件。",
                self,
            )
        )

        actions = QHBoxLayout()
        self.refresh_button = QPushButton("刷新统计", self)
        self.refresh_button.clicked.connect(self.reload)
        actions.addWidget(self.refresh_button)
        self.csv_button = QPushButton("导出 CSV…", self)
        self.csv_button.clicked.connect(lambda: self.export("csv"))
        actions.addWidget(self.csv_button)
        self.html_button = QPushButton("导出 HTML…", self)
        self.html_button.clicked.connect(lambda: self.export("html"))
        actions.addWidget(self.html_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.hint_label = QLabel("统计来自本地索引，不会重新扫描磁盘。", self)
        self.hint_label.setWordWrap(True)
        self.hint_label.setProperty("role", "hint")
        layout.addWidget(self.hint_label)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget(self.scroll)
        content.setObjectName("scrollBody")
        self.scroll.setWidget(content)
        layout.addWidget(self.scroll, 1)

        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(0, 2, 4, 0)
        self.content_layout.setSpacing(10)

        self.cards_row = QWidget(content)
        cards_layout = QHBoxLayout(self.cards_row)
        cards_layout.setContentsMargins(0, 0, 0, 0)
        cards_layout.setSpacing(10)
        for key, title in (
            ("files", "文件总数"),
            ("size", "占用空间"),
            ("duplicates", "重复可回收"),
            ("snapshots", "快照数量"),
        ):
            card = KpiCard(title, self.cards_row)
            cards_layout.addWidget(card, 1)
            self.cards[key] = card
        self.content_layout.addWidget(self.cards_row)

        self.overview_group = QGroupBox("工作区概览", content)
        self.overview_group.setProperty("variant", "compact")
        grid = QGridLayout(self.overview_group)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)

        root_title = QLabel("工作区根目录", self.overview_group)
        root_title.setProperty("role", "hint")
        grid.addWidget(root_title, 0, 0)
        self.root_value = QLabel("—", self.overview_group)
        self.root_value.setProperty("role", "status")
        self.root_value.setWordWrap(True)
        self.root_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        grid.addWidget(self.root_value, 0, 1, 1, 3)

        for position, title in enumerate(
            (
                "文件总数",
                "占用空间",
                "最近扫描",
                "重复文件",
                "重复可回收",
                "内容指纹",
                "快照数量",
                "最近快照",
                "生成时间",
            )
        ):
            row = 1 + position // 2
            column = (position % 2) * 2
            label = QLabel(title, self.overview_group)
            label.setProperty("role", "hint")
            value = QLabel("—", self.overview_group)
            value.setProperty("role", "status")
            value.setWordWrap(True)
            value.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            grid.addWidget(label, row, column)
            grid.addWidget(value, row, column + 1)
            self.overview_values[title] = value
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.content_layout.addWidget(self.overview_group)

        self.sections_host = QWidget(content)
        self.sections_layout = QVBoxLayout(self.sections_host)
        self.sections_layout.setContentsMargins(0, 0, 0, 0)
        self.sections_layout.setSpacing(10)
        self.content_layout.addWidget(self.sections_host)
        self.content_layout.addStretch(1)

        self.empty_label = QLabel("选择工作区后，这里会显示统计概览。", self)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setProperty("role", "hint")
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label, 1)

        self._show_empty("选择工作区后，这里会显示统计概览。", "neutral")

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._needs_reload:
            self.reload()
        elif self.workspace_id is None:
            self.restore()

    def set_workspace(self, workspace_id: int | None) -> None:
        self.workspace_id = workspace_id
        if self.isVisible():
            self.reload()
        else:
            self._needs_reload = True

    def reload_if_visible(self) -> None:
        if self.isVisible():
            self.reload()
        else:
            self._needs_reload = True

    def restore(self) -> None:
        with self.database.session() as conn:
            last = settings_repo.get(conn, "workspace.last_id")
        self.workspace_id = int(last) if last else None
        self.reload()

    def has_report(self) -> bool:
        return self._report is not None

    def reload(self) -> bool:
        self._needs_reload = False
        if self.workspace_id is None:
            self._show_empty("请先在“扫描”页选择工作区根目录。", "warning")
            return False
        try:
            report = self.service.build(self.workspace_id)
        except (LookupError, ValueError, SnapSortError) as exc:
            self._show_empty(f"无法生成统计：{exc}", "danger")
            log.warning("生成统计失败: %s", exc)
            return False

        self._report = report
        self._render(report)
        self.scroll.setVisible(True)
        self.empty_label.setVisible(False)
        set_message(
            self.hint_label,
            f"{report.headline}　·　导出不会改动工作区中的任何文件。",
        )
        return True

    def _show_empty(self, message: str, level: str) -> None:
        self._report = None
        self._clear_sections()
        self.scroll.setVisible(False)
        self.empty_label.setText(message)
        self.empty_label.setVisible(True)
        set_message(self.hint_label, message, level)

    def _render(self, report: WorkspaceReport) -> None:
        scan = format_time(report.last_scan_at) if report.last_scan_at else "尚未扫描"
        self.cards["files"].set_value(f"{report.files}", f"最近扫描 {scan}")
        placeholders = (
            f"云端占位 {report.placeholders} 个"
            if report.placeholders
            else "来自本地索引"
        )
        self.cards["size"].set_value(format_size(report.total_bytes), placeholders)
        duplicate_caption = (
            "未发现重复文件"
            if not report.duplicates.groups
            else f"{report.duplicates.groups} 组 / {report.duplicates.files} 个文件"
        )
        self.cards["duplicates"].set_value(
            format_size(report.duplicates.reclaimable_bytes),
            duplicate_caption,
            level="accent" if report.duplicates.groups else None,
        )
        snapshot_caption = (
            f"最近 {format_time(report.snapshots.last_at)}"
            if report.snapshots.last_at
            else "尚未创建快照"
        )
        self.cards["snapshots"].set_value(
            str(report.snapshots.count),
            snapshot_caption,
            level="success" if report.snapshots.count else None,
        )

        self.root_value.setText(report.root_path)
        self.root_value.setToolTip(report.root_path)
        overview = dict(report.overview())
        for title, label in self.overview_values.items():
            label.setText(overview.get(title, "—"))

        self._clear_sections()
        for title, headers, rows in report.sections():
            group = QGroupBox(title, self.sections_host)
            group.setProperty("variant", "compact")
            body = QVBoxLayout(group)
            body.setContentsMargins(0, 2, 0, 0)
            body.setSpacing(4)
            table = self._make_table(headers, rows, group)
            body.addWidget(table)
            self.sections_layout.addWidget(group)
            self.section_titles.append(title)
            self.report_tables.append(table)

    def _make_table(
        self,
        headers: tuple[str, ...],
        rows: tuple[tuple[str, ...], ...],
        parent: QWidget,
    ) -> QTableWidget:
        table = QTableWidget(len(rows), len(headers), parent)
        table.setHorizontalHeaderLabels(list(headers))
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(_TABLE_ROW_HEIGHT)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setCornerButtonEnabled(False)

        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(headers)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

        for row_index, row in enumerate(rows):
            for column, cell in enumerate(row):
                item = QTableWidgetItem(str(cell))
                if column:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                table.setItem(row_index, column, item)

        visible_rows = min(len(rows), _MAX_VISIBLE_ROWS)
        table.setFixedHeight(_TABLE_ROW_HEIGHT * (visible_rows + 1) + 6)
        table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if len(rows) > _MAX_VISIBLE_ROWS
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        style_views(table)
        return table

    def _clear_sections(self) -> None:
        self.section_titles.clear()
        self.report_tables.clear()
        while self.sections_layout.count():
            item = self.sections_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def export(self, kind: str) -> Path | None:
        if self.workspace_id is None:
            set_message(
                self.hint_label, "请先在“扫描”页选择工作区根目录。", "warning"
            )
            return None

        default = str(
            Path(self.database.path).parent
            / suggested_filename(int(time.time()), _SUFFIXES[kind])
        )
        selected, _ = QFileDialog.getSaveFileName(
            self, "导出报表", default, _FILTERS[kind]
        )
        if not selected:
            return None
        try:
            written = self.service.export(self.workspace_id, selected, kind=kind)
        except (ValueError, LookupError, SnapSortError, OSError) as exc:
            set_message(self.hint_label, f"导出失败：{exc}", "danger")
            log.warning("导出报表失败: %s", exc)
            return None

        set_message(self.hint_label, f"已导出 {written}", "success")
        return written
