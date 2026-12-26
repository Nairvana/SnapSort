from __future__ import annotations

import logging
from datetime import datetime

from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.services.plans import PlanService
from common.format import format_size
from core.planner import PlanPreview, PlannedMove
from data.db import Database
from data.repositories import plans as plan_repo
from data.repositories import settings as settings_repo
from ui.file_open import OpenFileError, open_workspace_file
from ui.widgets.empty_state import EmptyTableView
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader
from ui.widgets.plan_controller import PlanController
from ui.widgets.plan_table_model import DST_COLUMN, SRC_COLUMN, PlanItemModel

log = logging.getLogger(__name__)

_STATUS_LABELS = {
    "pending": "待执行",
    "done": "已完成",
    "failed": "失败",
    "skipped": "跳过",
}

_PLAN_STATUS_LABELS = {
    "draft": "草稿",
    "approved": "已确认",
    "executing": "执行中",
    "completed": "已完成",
    "failed": "有失败项",
    "undone": "已撤销",
    "partially_undone": "部分撤销",
}


class PlanPage(QWidget):
    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.workspace_id: int | None = None
        self.plan_id: int | None = None
        self.preview: PlanPreview | None = None
        self._undoing = False

        self.service = PlanService(database)
        self.controller = PlanController(database, self)
        self.controller.progress.connect(self._on_progress)
        self.controller.completed.connect(self._on_completed)
        self.controller.failed.connect(self._on_failed)

        self.model = PlanItemModel(self)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        layout.addWidget(
            PageHeader(
                "整理计划",
                "先预览将移动的文件与目标路径，确认后执行；每一步都可撤销。",
                self,
            )
        )
        self.hint_label = QLabel("先在“扫描”页建立索引，再到“整理规则”页配置规则。", self)
        self.hint_label.setWordWrap(True)
        self.hint_label.setProperty("role", "hint")
        layout.addWidget(self.hint_label)

        actions = QHBoxLayout()
        self.preview_button = QPushButton("生成预览", self)
        self.preview_button.setProperty("variant", "primary")
        self.preview_button.clicked.connect(self.generate_preview)
        self.execute_button = QPushButton("执行计划", self)
        self.execute_button.setEnabled(False)
        self.execute_button.clicked.connect(self.execute_plan)
        self.undo_button = QPushButton("撤销本次计划", self)
        self.undo_button.setEnabled(False)
        self.undo_button.clicked.connect(self.undo_plan)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.controller.cancel)
        for button in (
            self.preview_button,
            self.execute_button,
            self.undo_button,
            self.cancel_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.progress = QProgressBar(self)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.summary_label = QLabel("尚未生成预览", self)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        open_hint = QLabel("双击可打开文件（执行后优先打开目标位置）", self)
        open_hint.setProperty("role", "hint")
        layout.addWidget(open_hint)

        self.table = EmptyTableView(self)
        self.table.set_empty_text(
            "还没有整理计划\n配置规则后点击「生成预览」查看将移动的文件"
        )
        self.table.setModel(self.model)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header_row = self.table.horizontalHeader()
        header_row.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in (0, 1, 4):
            header_row.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header_row.setStretchLastSection(False)
        self.table.doubleClicked.connect(self._open_row)
        layout.addWidget(self.table, 1)

    def _open_row(self, index) -> None:
        if not index.isValid():
            return
        candidates = (
            self.model.index(index.row(), DST_COLUMN).data(),
            self.model.index(index.row(), SRC_COLUMN).data(),
        )
        last_error = "这一行没有可打开的文件。"
        for rel_path in candidates:
            if not rel_path:
                continue
            try:
                path = open_workspace_file(
                    self.database, self.workspace_id, str(rel_path)
                )
            except OpenFileError as exc:
                last_error = str(exc)
                continue
            set_message(self.summary_label, f"已打开：{path}", "success")
            return
        set_message(self.summary_label, last_error, "danger")

    # ------------------------------------------------------------------ workspace

    def set_workspace(self, workspace_id: int | None) -> None:
        self.workspace_id = workspace_id
        self.plan_id = None
        self.preview = None
        self.model.load([])
        self.execute_button.setEnabled(False)
        self.undo_button.setEnabled(False)
        if workspace_id is None:
            self.hint_label.setText("请先在“扫描”页选择工作区。")
            self.table.set_empty_text("尚未选择工作区")
            set_message(self.summary_label, "尚未生成预览", "warning")
            return
        self.table.set_empty_text(
            "还没有整理计划\n配置规则后点击「生成预览」查看将移动的文件"
        )
        self.hint_label.setText("预览只做计算、不改文件；执行前会再校验一次每个文件的状态。")
        self._load_latest_plan()

    def restore(self) -> None:
        with self.database.session() as conn:
            last = settings_repo.get(conn, "workspace.last_id")
        self.set_workspace(int(last) if last else None)

    def _load_latest_plan(self) -> None:
        with self.database.session() as conn:
            latest = plan_repo.latest(conn, self.workspace_id)
        if latest is None:
            return
        self._present_plan(int(latest["id"]), keep_preview=False)

    def _present_plan(self, plan_id: int, *, keep_preview: bool) -> None:
        with self.database.session() as conn:
            plan = plan_repo.get_for_workspace(conn, self.workspace_id, plan_id)
            rows = plan_repo.items(conn, plan_id) if plan is not None else []
        if plan is None:
            return
        self.plan_id = plan_id
        if plan["status"] == "draft" and not keep_preview:
            self.preview = PlanPreview(
                items=[
                    PlannedMove(
                        file_id=int(row["file_id"] or 0),
                        src_rel=str(row["src_rel"]),
                        dst_rel=str(row["dst_rel"]),
                        rule_name="已保存草稿",
                        size=0,
                    )
                    for row in rows
                    if row["status"] == "pending"
                ],
                total_files=len(rows),
                warnings=["已保存的草稿，执行时会重新校验每个文件"],
            )
        elif not keep_preview:
            self.preview = None
        self.model.load(
            [
                (
                    row["src_rel"],
                    row["dst_rel"],
                    "",
                    _STATUS_LABELS.get(row["status"], row["status"]),
                    row["error"] or "",
                )
                for row in rows
            ]
        )
        self._show_plan(plan)

    # ------------------------------------------------------------------ preview

    def generate_preview(self) -> bool:
        if self.workspace_id is None:
            set_message(self.summary_label, "请先选择工作区", "warning")
            return False
        try:
            self.preview = self.service.preview(self.workspace_id)
        except (LookupError, ValueError) as exc:
            set_message(self.summary_label, f"生成预览失败：{exc}", "danger")
            return False

        self._render_preview(self.preview)
        set_message(
            self.summary_label,
            self._preview_summary(self.preview),
            "success" if self.preview.items else "warning",
        )
        self.plan_id = None
        self.execute_button.setEnabled(bool(self.preview.items))
        self.undo_button.setEnabled(False)
        return True

    def open_preview(
        self,
        workspace_id: int,
        preview: PlanPreview,
        *,
        plan_id: int | None = None,
        note: str = "",
    ) -> None:
        """Show a prepared preview, optionally backed by an already saved draft plan."""
        if self.workspace_id != workspace_id:
            self.set_workspace(workspace_id)
        self.preview = preview
        self.plan_id = plan_id
        self._undoing = False
        self._render_preview(preview)
        label = f"计划 #{plan_id}（草稿）" if plan_id is not None else "预览"
        if note:
            label += f"　{note}"
        set_message(
            self.summary_label,
            f"{label}　{self._preview_summary(preview)}",
            "success" if preview.items else "warning",
        )
        self.execute_button.setEnabled(bool(preview.items))
        self.undo_button.setEnabled(False)

    def _render_preview(self, preview: PlanPreview) -> None:
        rows = []
        for item in preview.items:
            rows.append((item.src_rel, item.dst_rel, item.rule_name, "待移动",
                         "目标名已自动避让" if item.renamed else ""))
        for skipped in preview.skipped:
            rows.append((skipped.src_rel, "", "", "跳过", skipped.reason))
        self.model.load(rows)

    def _preview_summary(self, preview: PlanPreview) -> str:
        base_time = (
            f"　基准时间 {datetime.fromtimestamp(preview.now):%Y-%m-%d %H:%M}"
            if preview.now
            else ""
        )
        return (
            f"待移动 {preview.move_count} 项（{format_size(preview.affected_bytes)}），"
            f"跳过 {len(preview.skipped)} 项，未匹配 {preview.unmatched} 项，"
            f"索引共 {preview.total_files} 个文件。{base_time}"
            + (f"　提示：{preview.warnings[0]}" if preview.warnings else "")
        )

    # ------------------------------------------------------------------ execute

    def execute_plan(self) -> bool:
        if self.workspace_id is None or self.preview is None or not self.preview.items:
            set_message(self.summary_label, "没有可执行的项目", "warning")
            return False
        if self.controller.running:
            return False

        if not self._confirm():
            return False

        plan_id = self.plan_id
        if plan_id is None:
            plan_id = self.service.save_plan(self.workspace_id, self.preview, note="界面生成")
        self.plan_id = plan_id
        self._undoing = False
        if not self.controller.start(self.workspace_id, plan_id):
            return False

        self._set_busy(True, "执行中…")
        set_message(
            self.summary_label,
            f"正在执行计划 #{plan_id}，共 {len(self.preview.items)} 项…",
            "neutral",
        )
        return True

    def undo_plan(self) -> bool:
        if self.workspace_id is None or self.plan_id is None:
            set_message(self.summary_label, "没有可撤销的计划", "warning")
            return False
        if self.controller.running:
            return False
        answer = QMessageBox.question(
            self,
            "撤销整理计划",
            f"把计划 #{self.plan_id} 已移动的文件放回原位？",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        if not self.controller.start(self.workspace_id, self.plan_id, undo=True):
            return False
        self._undoing = True
        self._set_busy(True, "撤销中…")
        return True

    def _confirm(self) -> bool:
        with self.database.session() as conn:
            required = settings_repo.get(conn, "plan.confirm_required", True)
        if not required:
            return True
        answer = QMessageBox.question(
            self,
            "确认执行整理计划",
            f"将移动 {self.preview.move_count} 个文件，其余文件保持不变。\n"
            "执行前会自动创建快照，可随时撤销。确定继续吗？",
        )
        return answer == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------ callbacks

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        set_message(self.summary_label, f"处理中：{done}/{total}")

    def _on_completed(self, result) -> None:
        self._set_busy(False)
        verb = "撤销完成" if self._undoing else "执行完成"
        self._undoing = False
        detail = f"成功 {result.moved}，失败 {result.failed}，跳过 {result.skipped}"
        if result.problems:
            detail += f"　首个问题：{result.problems[0]}"
        if self.workspace_id is not None:
            self.show_plan(result.plan_id)
        set_message(
            self.summary_label,
            f"{verb}（计划 #{result.plan_id}）：{detail}",
            "warning" if result.failed or result.skipped else "success",
        )

    def _on_failed(self, message: str) -> None:
        self._set_busy(False)
        set_message(self.summary_label, f"操作失败：{message}", "danger")
        log.error("整理计划操作失败: %s", message)

    def _set_busy(self, busy: bool, label: str = "") -> None:
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)
        self.preview_button.setEnabled(not busy)
        self.execute_button.setEnabled(not busy and bool(self.preview and self.preview.items))
        self.undo_button.setEnabled(not busy and self.plan_id is not None)
        self.cancel_button.setEnabled(busy)
        if label:
            set_message(self.summary_label, label)

    # ------------------------------------------------------------------ plan view

    def show_plan(self, plan_id: int) -> None:
        self._present_plan(plan_id, keep_preview=False)

    def _show_plan(self, plan) -> None:
        status = _PLAN_STATUS_LABELS.get(plan["status"], plan["status"])
        if plan["status"] == "draft":
            set_message(
                self.summary_label,
                f"计划 #{plan['id']}：草稿，共 {plan['item_count']} 项。"
                "执行时会重新校验每个文件，可随时撤销。",
                "warning",
            )
            self.execute_button.setEnabled(bool(self.preview and self.preview.items))
            self.undo_button.setEnabled(False)
            return
        set_message(
            self.summary_label,
            f"计划 #{plan['id']}：{status}，共 {plan['item_count']} 项。"
            "执行记录可在文件表格里查看，撤销可逐项还原。",
        )
        self.undo_button.setEnabled(plan["status"] in ("completed", "failed", "executing"))
        self.execute_button.setEnabled(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.workspace_id is None:
            self.restore()
