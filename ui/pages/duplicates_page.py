from __future__ import annotations

import logging

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from common.format import format_size, format_time
from core.duplicates import (
    KEEP_POLICIES,
    DuplicateEntry,
    DuplicateReport,
)
from data.db import Database
from data.repositories import settings as settings_repo
from ui.file_open import OpenFileError, open_workspace_file
from ui.widgets.duplicate_controller import DuplicateController
from ui.widgets.empty_state import EmptyTreeWidget
from ui.widgets.inputs import QuietComboBox
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

log = logging.getLogger(__name__)

_COLUMNS = ("路径", "大小", "修改时间", "建议")


class DuplicatesPage(QWidget):
    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.workspace_id: int | None = None
        self.report: DuplicateReport | None = None

        self.controller = DuplicateController(database, self)
        self.controller.progress.connect(self._on_progress)
        self.controller.detected.connect(self._on_detected)
        self.controller.cleaned.connect(self._on_cleaned)
        self.controller.failed.connect(self._on_failed)

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        layout.addWidget(
            PageHeader(
                "重复检测",
                "按内容找出完全相同的文件；清理只移入回收站，且每组至少保留一份。",
                self,
            )
        )
        self.hint_label = QLabel("先在“扫描”页建立索引，再开始检测。", self)
        self.hint_label.setWordWrap(True)
        self.hint_label.setProperty("role", "hint")
        layout.addWidget(self.hint_label)

        actions = QHBoxLayout()
        actions.addWidget(QLabel("保留策略", self))
        self.policy_combo = QuietComboBox(self)
        for policy, label in KEEP_POLICIES.items():
            self.policy_combo.addItem(label, policy)
        actions.addWidget(self.policy_combo)
        self.detect_button = QPushButton("开始检测", self)
        self.detect_button.setProperty("variant", "primary")
        self.detect_button.clicked.connect(self.start_detect)
        actions.addWidget(self.detect_button)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.controller.cancel)
        actions.addWidget(self.cancel_button)
        self.progress = QProgressBar(self)
        self.progress.setVisible(False)
        actions.addWidget(self.progress, 1)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.summary_label = QLabel("尚未检测", self)
        layout.addWidget(self.summary_label)
        group_hint = QLabel("重复组（勾选后要清理的文件；双击文件可打开）", self)
        group_hint.setProperty("role", "hint")
        layout.addWidget(group_hint)

        self.tree = EmptyTreeWidget(self)
        self.tree.set_empty_text(
            "还没有检测结果\n点击「开始检测」按内容查找重复文件"
        )
        self.tree.setColumnCount(len(_COLUMNS))
        self.tree.setHeaderLabels(_COLUMNS)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionBehavior(QTreeWidget.SelectionBehavior.SelectRows)
        header_view = self.tree.header()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header_view.setStretchLastSection(False)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.itemDoubleClicked.connect(self._open_item)
        layout.addWidget(self.tree, 1)

        cleanup_row = QHBoxLayout()
        self.check_button = QPushButton("勾选各组的多余副本", self)
        self.check_button.clicked.connect(self.check_suggested)
        cleanup_row.addWidget(self.check_button)
        self.uncheck_button = QPushButton("清空勾选", self)
        self.uncheck_button.clicked.connect(self.clear_checks)
        cleanup_row.addWidget(self.uncheck_button)
        self.cleanup_button = QPushButton("移入回收站", self)
        self.cleanup_button.setProperty("variant", "danger")
        self.cleanup_button.clicked.connect(self.cleanup_checked)
        cleanup_row.addWidget(self.cleanup_button)
        cleanup_row.addStretch(1)
        layout.addLayout(cleanup_row)

        self._set_busy(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.workspace_id is None:
            self.restore()

    def set_workspace(self, workspace_id: int | None) -> None:
        if workspace_id == self.workspace_id:
            return
        self.workspace_id = workspace_id
        self.report = None
        self.tree.clear()
        if workspace_id is None:
            self.tree.set_empty_text("尚未选择工作区")
            set_message(self.hint_label, "请先在“扫描”页选择工作区根目录。", "warning")
        else:
            self.tree.set_empty_text(
                "还没有检测结果\n点击「开始检测」按内容查找重复文件"
            )
            set_message(
                self.hint_label, "工作区已切换，重新检测后才能清理重复文件。"
            )
        set_message(self.summary_label, "尚未检测")

    def restore(self) -> None:
        with self.database.session() as conn:
            last = settings_repo.get(conn, "workspace.last_id")
        self.set_workspace(int(last) if last else None)

    def start_detect(self) -> bool:
        if self.workspace_id is None:
            set_message(
                self.hint_label, "请先在“扫描”页选择工作区根目录。", "warning"
            )
            return False
        policy = self.policy_combo.currentData()
        if not self.controller.start_detect(self.workspace_id, policy):
            return False
        self.tree.clear()
        self.report = None
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self._set_busy(True)
        set_message(self.summary_label, "检测中：先按大小分组，再比对快速指纹…")
        return True

    def _on_progress(self, progress) -> None:
        phase = "校验 SHA-256" if progress.phase == "sha256" else "计算快速指纹"
        if self.progress.maximum() == 0:
            self.progress.setRange(0, max(1, progress.total))
        self.progress.setValue(progress.done)
        set_message(
            self.summary_label,
            f"{phase}：{progress.done}/{progress.total}　{progress.current_path}",
        )

    def _on_detected(self, report: DuplicateReport) -> None:
        self._set_busy(False)
        self.progress.setVisible(False)
        self.report = report
        self._populate(report)
        if report.cancelled:
            set_message(
                self.hint_label,
                "检测已取消，以下是已完成的部分，可重新检测。",
                "warning",
            )
        elif report.groups:
            set_message(
                self.hint_label,
                "内容完全相同的文件才算重复；指纹已缓存，下次检测会更快。",
            )
        else:
            self.tree.set_empty_text("没有发现内容完全相同的文件")
            set_message(self.hint_label, "没有发现内容完全相同的文件。", "success")

    def _populate(self, report: DuplicateReport) -> None:
        self.tree.clear()
        for index, group in enumerate(report.groups, start=1):
            keep_label = KEEP_POLICIES.get(report.keep_policy, "")
            group_item = QTreeWidgetItem(
                [
                    f"组 {index}：{len(group.entries)} 份相同文件",
                    format_size(group.size),
                    "",
                    keep_label,
                ]
            )
            font = group_item.font(0)
            font.setBold(True)
            group_item.setFont(0, font)
            group_item.setData(0, Qt.ItemDataRole.UserRole, "group")
            self.tree.addTopLevelItem(group_item)

            for entry in group.entries:
                child = QTreeWidgetItem(
                    [
                        entry.rel_path,
                        format_size(entry.size),
                        format_time(entry.mtime_ns // 1_000_000_000),
                        "建议保留" if entry.keep else "多余副本",
                    ]
                )
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(
                    0,
                    Qt.CheckState.Unchecked
                    if entry.keep
                    else Qt.CheckState.Checked,
                )
                child.setData(0, Qt.ItemDataRole.UserRole, entry)
                group_item.addChild(child)
            group_item.setExpanded(len(group.entries) <= 6)

        summary = (
            f"共 {len(report.groups)} 组重复，{report.duplicate_files} 个文件，"
            f"可回收 {format_size(report.reclaimable_bytes)}"
            f"（用时 {report.duration_seconds:.1f}s，本次新算 {report.hashed} 个指纹）"
        )
        if report.warnings:
            summary += f"；有 {len(report.warnings)} 个文件读不了"
        set_message(
            self.summary_label,
            summary,
            "warning" if report.warnings else "success",
        )

    def _open_item(self, item: QTreeWidgetItem, _column: int) -> None:
        entry = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(entry, DuplicateEntry):
            self.open_rel_path(entry.rel_path)

    def open_rel_path(self, rel_path: str) -> bool:
        try:
            path = open_workspace_file(self.database, self.workspace_id, rel_path)
        except OpenFileError as exc:
            set_message(self.hint_label, str(exc), "danger")
            return False
        set_message(self.hint_label, f"已打开：{path}", "success")
        return True

    def _iter_children(self):
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            for position in range(group.childCount()):
                yield group, group.child(position)

    def check_suggested(self) -> None:
        for _group, child in self._iter_children():
            entry = child.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(entry, DuplicateEntry):
                child.setCheckState(
                    0,
                    Qt.CheckState.Unchecked if entry.keep else Qt.CheckState.Checked,
                )

    def clear_checks(self) -> None:
        for _group, child in self._iter_children():
            child.setCheckState(0, Qt.CheckState.Unchecked)

    def _checked_groups(self) -> tuple[list[DuplicateEntry], int]:
        """Entries marked for cleanup plus how many groups would be emptied entirely."""
        selected: list[DuplicateEntry] = []
        doomed_groups = 0
        for group_index in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(group_index)
            marked: list[DuplicateEntry] = []
            total = 0
            for position in range(top.childCount()):
                child = top.child(position)
                entry = child.data(0, Qt.ItemDataRole.UserRole)
                if not isinstance(entry, DuplicateEntry):
                    continue
                total += 1
                if child.checkState(0) == Qt.CheckState.Checked:
                    marked.append(entry)
            selected.extend(marked)
            if total and len(marked) == total:
                doomed_groups += 1
        return selected, doomed_groups

    def cleanup_checked(self) -> None:
        if self.workspace_id is None or self.report is None:
            set_message(self.hint_label, "请先检测出重复文件。", "warning")
            return
        selected, doomed_groups = self._checked_groups()
        if not selected:
            set_message(self.hint_label, "没有勾选任何文件。", "warning")
            return
        if doomed_groups:
            QMessageBox.warning(
                self,
                "每组都要保留一份",
                f"有 {doomed_groups} 组重复文件被整组勾选，"
                "请至少保留一份后再清理。",
            )
            return

        bytes_to_free = sum(entry.size for entry in selected)
        answer = QMessageBox.question(
            self,
            "确认清理",
            f"将把 {len(selected)} 个文件（{format_size(bytes_to_free)}）移入回收站。\n"
            "需要还原时可从回收站取回。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self.controller.start_cleanup(self.workspace_id, selected):
            return
        self._set_busy(True)
        set_message(self.summary_label, "正在移入回收站…")

    def _on_cleaned(self, result) -> None:
        self._set_busy(False)
        self.report = None
        self.tree.clear()
        self.tree.set_empty_text("清理完成\n可重新检测查看剩余重复项")
        parts = [f"已移入回收站 {result.trashed} 个，释放 {format_size(result.reclaimed_bytes)}"]
        if result.skipped:
            parts.append(f"跳过 {result.skipped} 个")
        if result.failed:
            parts.append(f"失败 {result.failed} 个")
        if result.cancelled:
            parts.append("（已取消）")
        set_message(
            self.summary_label,
            "　·　".join(parts),
            "warning" if result.failed or result.skipped or result.cancelled else "success",
        )
        set_message(
            self.hint_label,
            "清理完成，可重新检测查看剩余重复项。"
            + (f" 问题示例：{result.problems[0]}" if result.problems else ""),
            "warning" if result.problems else "success",
        )

    def _on_failed(self, message: str) -> None:
        self._set_busy(False)
        self.progress.setVisible(False)
        set_message(self.summary_label, "检测或清理中断", "danger")
        set_message(self.hint_label, f"操作失败：{message}", "danger")
        log.warning("重复文件处理失败: %s", message)

    def _set_busy(self, busy: bool) -> None:
        self.detect_button.setEnabled(not busy)
        self.cleanup_button.setEnabled(not busy)
        self.check_button.setEnabled(not busy)
        self.uncheck_button.setEnabled(not busy)
        self.policy_combo.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
