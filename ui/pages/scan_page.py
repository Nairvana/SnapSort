from __future__ import annotations

import logging
import threading
from pathlib import Path

from PyQt6.QtCore import QModelIndex, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.services.scanning import ScanOutcome, ScanProgress
from common.format import format_size
from data.db import Database
from data.repositories import files as files_repo
from data.repositories import settings as settings_repo
from data.repositories import workspaces as workspace_repo
from ui.file_open import OpenFileError, open_workspace_file
from ui.widgets.empty_state import EmptyTreeView
from ui.widgets.file_tree_model import FileTreeModel, PathFilterProxy, build_tree
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader
from ui.widgets.scan_controller import ScanController

log = logging.getLogger(__name__)

_AUTO_EXPAND_LIMIT = 2000
_LOAD_POLL_MS = 40


class ScanPage(QWidget):
    workspace_changed = pyqtSignal(int)
    workspace_loaded = pyqtSignal(int)

    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.workspace_id: int | None = None
        self._load_generation = 0
        self._load_result: dict[int, object] = {}
        self._load_timer = QTimer(self)
        self._load_timer.setInterval(_LOAD_POLL_MS)
        self._load_timer.timeout.connect(self._poll_load)

        self.model = FileTreeModel(self)
        self.proxy = PathFilterProxy(self)
        self.proxy.setSourceModel(self.model)

        self.controller = ScanController(database, self)
        self.controller.progress.connect(self._on_progress)
        self.controller.completed.connect(self._on_completed)
        self.controller.failed.connect(self._on_failed)

        self._build_ui()
        self.restore_last_workspace()

    @property
    def loading(self) -> bool:
        return self._load_timer.isActive()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        layout.addWidget(
            PageHeader(
                "扫描",
                "选择工作区根目录并建立索引；双击任意文件可直接打开。",
                self,
            )
        )

        root_row = QHBoxLayout()
        root_row.addWidget(QLabel("工作区根目录", self))
        self.root_edit = QLineEdit(self)
        self.root_edit.setPlaceholderText("尚未选择目录")
        self.root_edit.setReadOnly(True)
        root_row.addWidget(self.root_edit, 1)
        self.choose_button = QPushButton("选择目录…", self)
        self.choose_button.clicked.connect(self.choose_directory)
        root_row.addWidget(self.choose_button)
        layout.addLayout(root_row)

        action_row = QHBoxLayout()
        self.scan_button = QPushButton("开始扫描", self)
        self.scan_button.setProperty("variant", "primary")
        self.scan_button.clicked.connect(self.start_scan)
        action_row.addWidget(self.scan_button)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.controller.cancel)
        action_row.addWidget(self.cancel_button)
        for button in (self.scan_button, self.cancel_button):
            button.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
        self.progress = QProgressBar(self)
        self.progress.setVisible(False)
        action_row.addWidget(self.progress, 3)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.result_label = QLabel("等待操作", self)
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("过滤", self))
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("按路径包含的文字过滤")
        self.filter_edit.textChanged.connect(self._on_filter_changed)
        filter_row.addWidget(self.filter_edit, 1)
        self.count_label = QLabel("0 条记录", self)
        filter_row.addWidget(self.count_label)
        layout.addLayout(filter_row)

        self.stats_label = QLabel("索引为空", self)
        layout.addWidget(self.stats_label)

        self.tree = EmptyTreeView(self)
        self.tree.set_empty_text("还没有索引记录\n选择工作区后点击「开始扫描」")
        self.tree.setModel(self.proxy)
        self.tree.setUniformRowHeights(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(14)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setExpandsOnDoubleClick(True)
        header = self.tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(False)
        self.tree.doubleClicked.connect(self._open_index)
        layout.addWidget(self.tree, 1)

    def _open_index(self, index: QModelIndex) -> None:
        source = self.proxy.mapToSource(index)
        if self.model.is_dir_index(source):
            return
        rel_path = self.model.path_for_index(source)
        if rel_path:
            self.open_rel_path(rel_path)

    def _on_filter_changed(self, text: str) -> None:
        self.proxy.set_needle(text)
        if text.strip() and self.proxy.matched_files <= _AUTO_EXPAND_LIMIT:
            self.tree.expandAll()
        else:
            self.tree.collapseAll()
        self._update_count()

    def _update_count(self) -> None:
        if self.filter_edit.text().strip():
            matched = self.proxy.matched_files
            suffix = "（结果较多，已折叠）" if matched > _AUTO_EXPAND_LIMIT else ""
            self.count_label.setText(f"筛选后 {matched} 条记录{suffix}")
        else:
            self.count_label.setText(f"{self.model.file_count} 条记录")

    def _set_result(self, text: str, level: str = "neutral") -> None:
        set_message(self.result_label, text, level)

    def open_rel_path(self, rel_path: str) -> bool:
        try:
            path = open_workspace_file(self.database, self.workspace_id, rel_path)
        except OpenFileError as exc:
            self._set_result(str(exc), "danger")
            return False
        self._set_result(f"已打开：{path}", "success")
        return True

    def choose_directory(self) -> str | None:
        start = self.root_edit.text() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "选择工作区根目录", start)
        if not selected:
            return None
        self.open_path(selected)
        return selected

    def open_path(self, path: str) -> int:
        with self.database.session() as conn:
            workspace_id = workspace_repo.get_or_create(conn, path)
            settings_repo.set(conn, "workspace.last_id", workspace_id)
        self.load_workspace(workspace_id)
        self._set_result(f"已打开工作区：{path}", "success")
        return workspace_id

    def load_workspace(self, workspace_id: int) -> None:
        conn = self.database.connect()
        try:
            workspace = workspace_repo.get(conn, workspace_id)
        finally:
            conn.close()
        if workspace is None:
            return

        root_path = str(workspace["root_path"])
        self.workspace_id = int(workspace["id"])
        self.root_edit.setText(root_path)
        self.root_edit.setCursorPosition(0)
        self.root_edit.setToolTip(root_path)
        self.workspace_changed.emit(self.workspace_id)

        self._load_generation += 1
        generation = self._load_generation
        self._load_result.clear()
        self.model.clear()
        self.tree.collapseAll()
        self.count_label.setText("正在加载索引…")
        set_message(self.stats_label, "正在加载索引…", "neutral")
        self._load_timer.start()

        database = self.database

        def worker() -> None:
            conn = database.connect()
            try:
                entries = files_repo.list_entries(conn, workspace_id)
                stats = files_repo.stats(conn, workspace_id)
                root = build_tree(
                    [
                        (
                            row["rel_path"],
                            row["ext"],
                            row["size"],
                            row["mtime_ns"],
                            row["is_placeholder"],
                        )
                        for row in entries
                    ]
                )
                self._load_result[generation] = (root_path, stats, root, len(entries))
            except BaseException as exc:  # surfaced to the UI thread
                self._load_result[generation] = exc
            finally:
                conn.close()

        threading.Thread(
            target=worker,
            name=f"snapsort-workspace-{workspace_id}",
            daemon=True,
        ).start()

    def _poll_load(self) -> None:
        if not self._load_result:
            return
        generation = self._load_generation
        result = self._load_result.pop(generation, None)
        if result is None:
            return
        self._load_timer.stop()

        if isinstance(result, BaseException):
            log.warning("加载工作区索引失败: %s", result)
            self.count_label.setText("0 条记录")
            set_message(self.stats_label, f"索引加载失败：{result}", "danger")
            return

        root_path, stats, root, shown = result
        self.model.set_root(root)
        self.tree.collapseAll()
        if self.filter_edit.text().strip():
            self._on_filter_changed(self.filter_edit.text())
        else:
            self._update_count()
        missing = not Path(root_path).is_dir()
        summary = f"索引 {stats['total']} 个文件，共 {format_size(stats['total_size'])}"
        if stats["placeholders"]:
            summary += f"，云端占位 {stats['placeholders']} 个"
        if shown < stats["total"]:
            summary += f"（仅显示前 {shown} 条）"
        if missing:
            summary += "（根目录当前不可访问，扫描前请重新选择）"
        set_message(self.stats_label, summary, "warning" if missing else "neutral")
        self.workspace_loaded.emit(int(self.workspace_id))

    def restore_last_workspace(self) -> None:
        conn = self.database.connect()
        try:
            workspace_id = settings_repo.get(conn, "workspace.last_id")
        finally:
            conn.close()
        if not workspace_id:
            return
        try:
            self.load_workspace(int(workspace_id))
        except (OSError, ValueError) as exc:
            log.warning("恢复上次工作区失败: %s", exc)

    def start_scan(self) -> bool:
        if self.workspace_id is None:
            self._set_result("请先选择工作区根目录", "warning")
            return False
        if not self.controller.start(self.workspace_id):
            return False
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.scan_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self._set_result("扫描中…")
        return True

    def _on_progress(self, progress: ScanProgress) -> None:
        self._set_result(
            f"扫描中：已发现 {progress.files_seen} 个文件，写入 {progress.written} 条"
        )
        self.count_label.setText(f"已索引 {progress.files_seen} 个文件")

    def _on_completed(self, outcome: ScanOutcome) -> None:
        self._reset_action_widgets()
        if self.workspace_id is not None:
            self.load_workspace(self.workspace_id)
        summary = (
            f"扫描完成：{outcome.scanned_files} 个文件 / {outcome.directories} 个目录，"
            f"新增 {outcome.inserted}，更新 {outcome.updated}，移除 {outcome.removed}，"
            f"错误 {outcome.errors}，用时 {outcome.duration_seconds:.1f}s"
        )
        if outcome.excluded_dirs or outcome.excluded_files:
            summary += f"（按规则跳过目录 {outcome.excluded_dirs}、文件 {outcome.excluded_files}）"
        if outcome.skipped_links:
            summary += f"（跳过链接 {outcome.skipped_links}）"
        if outcome.warnings:
            summary += f"；告警 {len(outcome.warnings)} 条，详见日志"
        self._set_result(
            summary,
            "warning" if outcome.errors or outcome.warnings else "success",
        )

    def _on_failed(self, message: str) -> None:
        self._reset_action_widgets()
        self._set_result(f"扫描失败：{message}", "danger")
        log.error("扫描失败: %s", message)

    def _reset_action_widgets(self) -> None:
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.scan_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
