from __future__ import annotations

import logging

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.bootstrap import StartupReport
from app.services.snapshots import SnapshotService
from common.errors import GitCommandError, GitUnavailable
from common.format import format_time
from data.db import Database
from data.repositories import settings as settings_repo
from data.repositories import snapshots as snapshot_repo
from ui.file_open import OpenFileError, open_workspace_file
from ui.widgets.empty_state import EmptyTableWidget
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

log = logging.getLogger(__name__)

CHANGE_LABELS = {
    "A": "新增",
    "M": "修改",
    "D": "删除",
    "R": "重命名",
    "C": "复制",
    "T": "类型变更",
}
STATUS_LABELS = {
    "restored": "已恢复",
    "unchanged": "内容本就一致，未做改动",
    "not_in_snapshot": "该快照中没有这个文件",
    "failed": "恢复失败",
}


class HistoryPage(QWidget):
    def __init__(self, database: Database, report: StartupReport, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.report = report
        self._service: SnapshotService | None = None
        self._service_workspace: int | None = None
        self._snapshot_ids: list[int] = []
        self._build_ui()
        if not report.git.available:
            set_message(
                self.hint_label,
                f"Git 不可用（{report.git.error}），快照与回滚功能已降级。",
                "danger",
            )
            for button in (self.refresh_button, self.create_button, self.rollback_button):
                button.setEnabled(False)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        layout.addWidget(
            PageHeader(
                "快照历史",
                "快照保存在工作区之外的独立 Git 仓库，可按文件回滚到任意一次提交。",
                self,
            )
        )

        button_row = QHBoxLayout()
        self.refresh_button = QPushButton("刷新历史", self)
        self.refresh_button.clicked.connect(self.refresh)
        button_row.addWidget(self.refresh_button)
        self.create_button = QPushButton("创建快照", self)
        self.create_button.setProperty("variant", "primary")
        self.create_button.clicked.connect(self.create_snapshot)
        button_row.addWidget(self.create_button)
        button_row.addStretch(1)
        layout.addLayout(button_row)

        snapshot_label = QLabel("快照列表", self)
        snapshot_label.setProperty("role", "section")
        layout.addWidget(snapshot_label)
        self.snapshot_table = EmptyTableWidget(0, 4, self)
        self.snapshot_table.set_empty_text(
            "还没有快照\n点击「创建快照」记录当前状态"
        )
        self.snapshot_table.setHorizontalHeaderLabels(["提交时间", "触发方式", "文件数", "说明"])
        self.snapshot_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.snapshot_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.snapshot_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.snapshot_table.verticalHeader().setVisible(False)
        self.snapshot_table.horizontalHeader().setStretchLastSection(True)
        self.snapshot_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.snapshot_table.itemSelectionChanged.connect(self._load_files)
        layout.addWidget(self.snapshot_table, 2)

        file_label = QLabel("该快照包含的文件（双击可打开当前文件）", self)
        file_label.setProperty("role", "section")
        layout.addWidget(file_label)
        self.file_table = EmptyTableWidget(0, 3, self)
        self.file_table.set_empty_text("选择一个快照查看包含的文件")
        self.file_table.setHorizontalHeaderLabels(["变更", "路径", "原路径"])
        self.file_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.file_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.file_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.file_table.verticalHeader().setVisible(False)
        file_header = self.file_table.horizontalHeader()
        file_header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in (1, 2):
            file_header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        file_header.setStretchLastSection(False)
        self.file_table.itemDoubleClicked.connect(self._open_item)
        layout.addWidget(self.file_table, 3)

        action_row = QHBoxLayout()
        self.rollback_button = QPushButton("回滚所选文件", self)
        self.rollback_button.setProperty("variant", "danger")
        self.rollback_button.clicked.connect(self.rollback_selected)
        action_row.addWidget(self.rollback_button)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.hint_label = QLabel("等待操作", self)
        self.hint_label.setWordWrap(True)
        self.hint_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        layout.addWidget(self.hint_label, 1)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def _current_workspace(self) -> int | None:
        conn = self.database.connect()
        try:
            value = settings_repo.get(conn, "workspace.last_id")
        finally:
            conn.close()
        return None if value is None else int(value)

    def _service_for(self, workspace_id: int) -> SnapshotService:
        if self._service is None or self._service_workspace != workspace_id:
            self._service = SnapshotService(self.database, workspace_id)
            self._service_workspace = workspace_id
        return self._service

    def refresh(self) -> None:
        workspace_id = self._current_workspace()
        if workspace_id is None:
            self._clear_tables()
            self.snapshot_table.set_empty_text("尚未选择工作区")
            set_message(
                self.hint_label, "请先在「扫描」页选择工作区根目录。", "warning"
            )
            return
        self.snapshot_table.set_empty_text(
            "还没有快照\n点击「创建快照」记录当前状态"
        )

        try:
            service = self._service_for(workspace_id)
            service.refresh_history()
        except (LookupError, ValueError, GitUnavailable, GitCommandError) as exc:
            self._clear_tables()
            self.snapshot_table.set_empty_text("无法读取快照历史")
            set_message(self.hint_label, f"无法读取快照历史：{exc}", "danger")
            log.warning("刷新快照历史失败: %s", exc)
            return

        conn = self.database.connect()
        try:
            rows = snapshot_repo.list_snapshots(conn, workspace_id, limit=200)
            records = [
                (
                    int(row["id"]),
                    row["commit_hash"],
                    row["trigger_type"],
                    int(row["file_count"]),
                    row["subject"],
                    int(row["committed_at"]),
                )
                for row in rows
            ]
        finally:
            conn.close()

        self._snapshot_ids = [item[0] for item in records]
        self.snapshot_table.setRowCount(len(records))
        for position, (snapshot_id, commit_hash, trigger, count, subject, committed_at) in enumerate(
            records
        ):
            self.snapshot_table.setItem(position, 0, QTableWidgetItem(format_time(committed_at)))
            self.snapshot_table.setItem(position, 1, QTableWidgetItem(trigger))
            self.snapshot_table.setItem(position, 2, QTableWidgetItem(str(count)))
            item = QTableWidgetItem(subject)
            item.setData(Qt.ItemDataRole.UserRole, (snapshot_id, commit_hash))
            self.snapshot_table.setItem(position, 3, item)

        if records:
            self.snapshot_table.selectRow(0)
            set_message(self.hint_label, f"共 {len(records)} 个快照。")
        else:
            self.file_table.setRowCount(0)
            set_message(
                self.hint_label, "还没有快照记录，可点击「创建快照」。"
            )

    def _clear_tables(self) -> None:
        self._snapshot_ids = []
        self.snapshot_table.setRowCount(0)
        self.file_table.setRowCount(0)

    def _selected_snapshot(self) -> tuple[int, str] | None:
        row = self.snapshot_table.currentRow()
        if row < 0:
            return None
        item = self.snapshot_table.item(row, 3)
        if item is None:
            return None
        snapshot_id, commit_hash = item.data(Qt.ItemDataRole.UserRole)
        return int(snapshot_id), str(commit_hash)

    def _load_files(self) -> None:
        selected = self._selected_snapshot()
        self.file_table.setRowCount(0)
        if selected is None:
            return
        snapshot_id, _ = selected

        conn = self.database.connect()
        try:
            rows = snapshot_repo.list_snapshot_files(conn, snapshot_id)
            records = [
                (row["change_type"], row["rel_path"], row["old_rel_path"] or "")
                for row in rows
            ]
        finally:
            conn.close()

        self.file_table.setRowCount(len(records))
        for position, (change_type, rel_path, old_path) in enumerate(records):
            change_item = QTableWidgetItem(CHANGE_LABELS.get(change_type, change_type))
            change_item.setData(Qt.ItemDataRole.UserRole, rel_path)
            self.file_table.setItem(position, 0, change_item)
            self.file_table.setItem(position, 1, QTableWidgetItem(rel_path))
            self.file_table.setItem(position, 2, QTableWidgetItem(old_path))

    def _open_item(self, item: QTableWidgetItem, _column: int) -> None:
        rel_path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if rel_path:
            self.open_rel_path(rel_path)

    def open_rel_path(self, rel_path: str) -> bool:
        workspace_id = self._current_workspace()
        try:
            path = open_workspace_file(self.database, workspace_id, rel_path)
        except OpenFileError as exc:
            set_message(self.hint_label, str(exc), "danger")
            return False
        set_message(self.hint_label, f"已打开：{path}", "success")
        return True

    def create_snapshot(self) -> None:
        workspace_id = self._current_workspace()
        if workspace_id is None:
            set_message(
                self.hint_label, "请先在「扫描」页选择工作区根目录。", "warning"
            )
            return
        try:
            service = self._service_for(workspace_id)
            result = service.take("manual", "手动快照")
        except (LookupError, ValueError, GitUnavailable, GitCommandError) as exc:
            set_message(self.hint_label, f"创建快照失败：{exc}", "danger")
            log.warning("创建快照失败: %s", exc)
            return

        if result.committed and result.commit_hash:
            message = f"已创建快照 {result.commit_hash[:8]}（{result.file_count} 个文件）。"
            level = "success"
        else:
            message = "没有白名单文本文件发生变化，未创建快照。"
            level = "warning"
        self.refresh()
        set_message(self.hint_label, message, level)

    def rollback_selected(self) -> None:
        selected = self._selected_snapshot()
        row = self.file_table.currentRow()
        if selected is None or row < 0:
            set_message(
                self.hint_label, "请先选择一个快照和一个文件。", "warning"
            )
            return
        item = self.file_table.item(row, 0)
        if item is None:
            return
        rel_path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        snapshot_id, _ = selected

        workspace_id = self._current_workspace()
        if workspace_id is None:
            return
        try:
            service = self._service_for(workspace_id)
            result = service.rollback(snapshot_id, rel_path)
        except (LookupError, ValueError, GitUnavailable, GitCommandError) as exc:
            set_message(self.hint_label, f"回滚失败：{exc}", "danger")
            log.warning("回滚失败: %s", exc)
            return

        label = STATUS_LABELS.get(result.status.value, result.status.value)
        level = {
            "restored": "success",
            "unchanged": "neutral",
            "not_in_snapshot": "warning",
            "failed": "danger",
        }.get(result.status.value, "neutral")
        set_message(
            self.hint_label,
            f"{label}：{result.rel_path}（{result.message}）",
            level,
        )
