from __future__ import annotations

import logging
import threading

from PyQt6.QtCore import QStringListModel, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QCompleter,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.grouping import GroupingService
from common.format import format_size
from core.grouping import (
    GroupSuggestion,
    build_group_preview,
    manual_group,
    normalize_directory,
    suggest_groups,
)
from core.planner import PlanPreview
from data.db import Database
from data.models import IndexedFile
from data.repositories import settings as settings_repo
from ui.widgets.empty_state import EmptyTableWidget
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

log = logging.getLogger(__name__)

_LOAD_POLL_MS = 50


def _parent(rel_path: str) -> str:
    return rel_path.replace("\\", "/").rpartition("/")[0]


class GroupingPage(QWidget):
    plan_created = pyqtSignal(int, object)

    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.workspace_id: int | None = None
        self.entries: list[IndexedFile] = []
        self._loaded = False
        self._dirty = False
        self._loading = False
        self._detecting = False
        self._manual_group: GroupSuggestion | None = None
        self._manual_preview: PlanPreview | None = None
        self._suggestions: list[GroupSuggestion] = []

        self.service = GroupingService(database)

        self._load_generation = 0
        self._load_result: (
            tuple[int, tuple[list[IndexedFile], list[str]] | BaseException] | None
        ) = None
        self._load_timer = QTimer(self)
        self._load_timer.setInterval(_LOAD_POLL_MS)
        self._load_timer.timeout.connect(self._poll_load)

        self._detect_generation = 0
        self._detect_result: tuple[int, list[GroupSuggestion] | BaseException] | None = None
        self._detect_timer = QTimer(self)
        self._detect_timer.setInterval(_LOAD_POLL_MS)
        self._detect_timer.timeout.connect(self._poll_detect)

        self._dir_model: QStringListModel | None = None
        self._dir_completer: QCompleter | None = None

        self._build_ui()
        self._refresh_controls()

    @property
    def loading(self) -> bool:
        return self._loading

    @property
    def detecting(self) -> bool:
        return self._detecting

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        header = PageHeader(
            "查找分组",
            "在同一目录内按文件名前缀聚合文件，一键生成可审阅、可撤销的整理计划。",
            self,
        )
        self.refresh_button = QPushButton("刷新索引", self)
        self.refresh_button.clicked.connect(self.reload_index)
        header.add_action(self.refresh_button)
        layout.addWidget(header)

        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("范围目录", self))
        self.directory_edit = QLineEdit(self)
        self.directory_edit.setPlaceholderText("留空表示工作区根目录，也可输入子目录")
        self.directory_edit.setClearButtonEnabled(True)
        self.directory_edit.returnPressed.connect(self.find_manual)
        self.directory_edit.textChanged.connect(self._on_directory_changed)
        scope_row.addWidget(self.directory_edit, 1)
        layout.addLayout(scope_row)

        self.status_label = QLabel("尚未选择工作区", self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_manual_tab(), "手动前缀")
        self.tabs.addTab(self._build_auto_tab(), "自动建议")
        layout.addWidget(self.tabs, 1)

    def _build_manual_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.addWidget(QLabel("文件名前缀", tab))
        self.prefix_edit = QLineEdit(tab)
        self.prefix_edit.setPlaceholderText("例如 IMG_ 或 Alpha_v1")
        self.prefix_edit.returnPressed.connect(self.find_manual)
        self.prefix_edit.textChanged.connect(lambda _text: self._clear_manual())
        row.addWidget(self.prefix_edit, 1)
        self.find_button = QPushButton("查找同目录文件", tab)
        self.find_button.clicked.connect(self.find_manual)
        row.addWidget(self.find_button)
        layout.addLayout(row)

        hint = QLabel(
            "只匹配范围目录的第一层文件，大小写不敏感；云端占位文件不参与移动。",
            tab,
        )
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.manual_table = EmptyTableWidget(tab)
        self.manual_table.set_empty_text("输入前缀后查找，结果会显示目标路径")
        self._prepare_table(
            self.manual_table,
            ("源文件", "目标路径", "说明"),
            (0, 1),
        )
        self.manual_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        layout.addWidget(self.manual_table, 1)

        self.manual_summary = QLabel("尚未查找", tab)
        self.manual_summary.setWordWrap(True)
        layout.addWidget(self.manual_summary)

        actions = QHBoxLayout()
        self.manual_plan_button = QPushButton("生成整理计划", tab)
        self.manual_plan_button.setProperty("variant", "primary")
        self.manual_plan_button.clicked.connect(self.create_manual_plan)
        actions.addWidget(self.manual_plan_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        return tab

    def _build_auto_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.addWidget(QLabel("每个分组至少", tab))
        self.min_files_spin = QSpinBox(tab)
        self.min_files_spin.setRange(2, 50)
        self.min_files_spin.setValue(3)
        self.min_files_spin.valueChanged.connect(lambda _value: self._clear_auto())
        row.addWidget(self.min_files_spin)
        row.addWidget(QLabel("个文件", tab))
        self.recursive_check = QCheckBox("递归子目录", tab)
        self.recursive_check.toggled.connect(lambda _checked: self._clear_auto())
        row.addWidget(self.recursive_check)
        self.detect_button = QPushButton("分析可分组前缀", tab)
        self.detect_button.clicked.connect(self.detect_suggestions)
        row.addWidget(self.detect_button)
        row.addStretch(1)
        layout.addLayout(row)

        hint = QLabel(
            "按 _ - . 和空格切分文件名前缀；通用前缀、纯数字前缀不会作为建议。"
            "生成计划前请先核对勾选结果。",
            tab,
        )
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.auto_table = EmptyTableWidget(tab)
        self.auto_table.set_empty_text("点击「分析可分组前缀」查看自动建议")
        self._prepare_table(
            self.auto_table,
            ("选择", "文件数", "目录", "前缀", "目标文件夹", "示例"),
            (4, 5),
        )
        self.auto_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Fixed
        )
        self.auto_table.setColumnWidth(0, 46)
        self.auto_table.itemChanged.connect(self._on_auto_item_changed)
        layout.addWidget(self.auto_table, 1)

        self.auto_summary = QLabel("尚未分析", tab)
        self.auto_summary.setWordWrap(True)
        layout.addWidget(self.auto_summary)

        actions = QHBoxLayout()
        self.select_all_button = QPushButton("全选", tab)
        self.select_all_button.clicked.connect(lambda: self._set_all_auto(True))
        self.select_none_button = QPushButton("清空选择", tab)
        self.select_none_button.clicked.connect(lambda: self._set_all_auto(False))
        self.auto_plan_button = QPushButton("生成整理计划", tab)
        self.auto_plan_button.setProperty("variant", "primary")
        self.auto_plan_button.clicked.connect(self.create_auto_plan)
        actions.addWidget(self.select_all_button)
        actions.addWidget(self.select_none_button)
        actions.addStretch(1)
        actions.addWidget(self.auto_plan_button)
        layout.addLayout(actions)
        return tab

    def _prepare_table(self, table: EmptyTableWidget, headers: tuple[str, ...], stretch: tuple[int, ...]) -> None:
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(list(headers))
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in stretch:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(False)

    # ------------------------------------------------------------------ workspace

    def set_workspace(self, workspace_id: int | None) -> None:
        changed = workspace_id != self.workspace_id
        self.workspace_id = workspace_id
        self._stop_jobs()
        self.entries = []
        self._loaded = False
        self._dirty = workspace_id is not None
        if changed:
            self.directory_edit.clear()
        self._clear_results()
        self._clear_completer()
        if workspace_id is None:
            set_message(self.status_label, "尚未选择工作区，请先在“扫描”页建立索引。", "warning")
            set_message(self.manual_summary, "尚未选择工作区", "neutral")
            set_message(self.auto_summary, "尚未选择工作区", "neutral")
        else:
            set_message(self.status_label, "等待加载索引…", "neutral")
        self._refresh_controls()
        if workspace_id is not None and self.isVisible():
            self._start_load()

    def restore(self) -> None:
        with self.database.session() as conn:
            last = settings_repo.get(conn, "workspace.last_id")
        self.set_workspace(int(last) if last else None)

    def on_workspace_loaded(self, workspace_id: int) -> None:
        if workspace_id != self.workspace_id:
            return
        if self.isVisible():
            self._start_load()
        else:
            self._dirty = True

    def invalidate(self) -> None:
        if self.workspace_id is None:
            return
        if self.isVisible():
            self._start_load()
        else:
            self._dirty = True

    def reload_index(self) -> None:
        if self.workspace_id is None:
            set_message(self.status_label, "请先选择工作区", "warning")
            return
        self._dirty = True
        self._start_load()

    def _start_load(self) -> None:
        if self.workspace_id is None or self._loading:
            return
        self._cancel_detection()
        self._load_generation += 1
        generation = self._load_generation
        self._load_result = None
        self._loading = True
        self._clear_results()
        set_message(self.status_label, "正在加载索引…", "neutral")
        self._refresh_controls()
        self._load_timer.start()

        workspace_id = self.workspace_id
        database = self.database

        def worker() -> None:
            try:
                entries = GroupingService(database).entries(workspace_id)
                directories = sorted(
                    {parent for entry in entries if (parent := _parent(entry.rel_path))},
                    key=str.casefold,
                )
            except BaseException as exc:
                self._load_result = (generation, exc)
            else:
                self._load_result = (generation, (entries, directories))

        threading.Thread(
            target=worker,
            name=f"snapsort-grouping-{workspace_id}",
            daemon=True,
        ).start()

    def _poll_load(self) -> None:
        if self._load_result is None:
            return
        generation, payload = self._load_result
        if generation != self._load_generation:
            return
        self._load_timer.stop()
        self._loading = False
        self._load_result = None

        if isinstance(payload, BaseException):
            log.warning("加载分组索引失败: %s", payload)
            set_message(self.status_label, f"索引加载失败：{payload}", "danger")
            self._refresh_controls()
            return

        entries, directories = payload
        self.entries = entries
        self._loaded = True
        self._dirty = False
        self._install_completer(directories)
        count = len(entries)
        if count:
            set_message(
                self.status_label,
                f"索引中 {count} 个文件，可在下方查找或分析前缀分组。",
                "neutral",
            )
        else:
            set_message(
                self.status_label,
                "索引为空，请先在“扫描”页扫描工作区。",
                "warning",
            )
        self._refresh_controls()

    def _stop_jobs(self) -> None:
        self._load_generation += 1
        self._detect_generation += 1
        self._load_timer.stop()
        self._detect_timer.stop()
        self._load_result = None
        self._detect_result = None
        self._loading = False
        self._detecting = False

    def _cancel_detection(self) -> None:
        self._detect_generation += 1
        self._detect_timer.stop()
        self._detect_result = None
        self._detecting = False

    # ------------------------------------------------------------------ completer

    def _install_completer(self, directories: list[str]) -> None:
        model = QStringListModel(directories, self)
        completer = QCompleter(model, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        old_completer = self.directory_edit.completer()
        old_model = self._dir_model
        self.directory_edit.setCompleter(completer)
        self._dir_model = model
        self._dir_completer = completer
        if old_completer is not None:
            old_completer.deleteLater()
        if old_model is not None:
            old_model.deleteLater()

    def _clear_completer(self) -> None:
        old_completer = self.directory_edit.completer()
        old_model = self._dir_model
        self.directory_edit.setCompleter(None)
        self._dir_model = None
        self._dir_completer = None
        if old_completer is not None:
            old_completer.deleteLater()
        if old_model is not None:
            old_model.deleteLater()

    # ------------------------------------------------------------------ manual

    def find_manual(self) -> bool:
        if not self._loaded or self.workspace_id is None:
            set_message(self.status_label, "索引尚未加载完成", "warning")
            return False
        try:
            group = manual_group(
                self.entries,
                self.directory_edit.text(),
                self.prefix_edit.text(),
            )
        except ValueError as exc:
            self._clear_manual()
            set_message(self.manual_summary, str(exc), "danger")
            return False

        if group is None:
            self._clear_manual()
            set_message(self.manual_summary, "当前目录下没有匹配该前缀的文件", "warning")
            return False

        preview = build_group_preview([group], self.entries)
        self._manual_group = group
        self._manual_preview = preview
        self._fill_manual(group, preview)
        note = "；目标文件夹已存在，将合并" if group.existing_folder else ""
        set_message(
            self.manual_summary,
            f"匹配 {group.count} 个文件，待移动 {preview.move_count} 项"
            f"（{format_size(preview.affected_bytes)}），跳过 {len(preview.skipped)} 项{note}。",
            "success" if preview.items else "warning",
        )
        self._refresh_controls()
        return True

    def _fill_manual(self, group: GroupSuggestion, preview: PlanPreview) -> None:
        rows = len(preview.items) + len(preview.skipped)
        self.manual_table.setUpdatesEnabled(False)
        self.manual_table.setRowCount(rows)
        row = 0
        for item in preview.items:
            detail = "目标名已自动避让" if item.renamed else ""
            if group.existing_folder and not detail:
                detail = "合并到已有文件夹"
            self._set_row(self.manual_table, row, (item.src_rel, item.dst_rel, detail))
            row += 1
        for skipped in preview.skipped:
            self._set_row(self.manual_table, row, (skipped.src_rel, "—", skipped.reason))
            row += 1
        self.manual_table.setUpdatesEnabled(True)

    def create_manual_plan(self) -> int | None:
        if (
            self.workspace_id is None
            or self._manual_group is None
            or self._manual_preview is None
        ):
            set_message(self.manual_summary, "请先查找匹配文件", "warning")
            return None
        if not self._manual_preview.items:
            set_message(self.manual_summary, "没有可移动的文件", "warning")
            return None
        try:
            plan_id = self.service.save_plan(
                self.workspace_id,
                self._manual_preview,
                note=f"查找分组：手动前缀「{self._manual_group.prefix}」",
            )
        except (LookupError, ValueError, OSError) as exc:
            set_message(self.status_label, f"生成计划失败：{exc}", "danger")
            return None
        set_message(
            self.status_label,
            f"已生成计划 #{plan_id}（{self._manual_preview.move_count} 项），"
            "请在“整理计划”确认并执行。",
            "success",
        )
        self.plan_created.emit(plan_id, self._manual_preview)
        return plan_id

    def _clear_manual(self) -> None:
        self._manual_group = None
        self._manual_preview = None
        if hasattr(self, "manual_table"):
            self.manual_table.setRowCount(0)
            set_message(self.manual_summary, "尚未查找", "neutral")
            self._refresh_controls()

    # ------------------------------------------------------------------ auto

    def detect_suggestions(self) -> bool:
        if not self._loaded or self.workspace_id is None:
            set_message(self.status_label, "索引尚未加载完成", "warning")
            return False
        try:
            scope = normalize_directory(self.directory_edit.text())
        except ValueError as exc:
            set_message(self.auto_summary, str(exc), "danger")
            return False

        self._detect_generation += 1
        generation = self._detect_generation
        self._detect_result = None
        self._detecting = True
        self._suggestions = []
        self.auto_table.setRowCount(0)
        set_message(self.auto_summary, "正在分析前缀分组…", "neutral")
        self._refresh_controls()
        self._detect_timer.start()

        entries = list(self.entries)
        recursive = self.recursive_check.isChecked()
        minimum = self.min_files_spin.value()

        def worker() -> None:
            try:
                groups = suggest_groups(
                    entries,
                    directory=scope,
                    recursive=recursive,
                    min_files=minimum,
                )
            except BaseException as exc:
                self._detect_result = (generation, exc)
            else:
                self._detect_result = (generation, groups)

        threading.Thread(
            target=worker,
            name=f"snapsort-grouping-detect-{self.workspace_id}",
            daemon=True,
        ).start()
        return True

    def _poll_detect(self) -> None:
        if self._detect_result is None:
            return
        generation, payload = self._detect_result
        if generation != self._detect_generation:
            return
        self._detect_timer.stop()
        self._detecting = False
        self._detect_result = None

        if isinstance(payload, BaseException):
            log.warning("前缀分组分析失败: %s", payload)
            set_message(self.auto_summary, f"分析失败：{payload}", "danger")
            self._refresh_controls()
            return

        self._suggestions = payload
        self._fill_auto(payload)
        if payload:
            total = sum(group.count for group in payload)
            set_message(
                self.auto_summary,
                f"发现 {len(payload)} 个分组，共 {total} 个文件；已默认勾选，可调整后生成计划。",
                "success",
            )
        else:
            set_message(
                self.auto_summary,
                "没有发现满足条件的前缀分组，可降低最少文件数或调整范围目录。",
                "warning",
            )
        self._refresh_controls()

    def _fill_auto(self, groups: list[GroupSuggestion]) -> None:
        self.auto_table.blockSignals(True)
        self.auto_table.setUpdatesEnabled(False)
        self.auto_table.setRowCount(len(groups))
        for row, group in enumerate(groups):
            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
            )
            check.setCheckState(Qt.CheckState.Checked)
            self.auto_table.setItem(row, 0, check)
            self.auto_table.setItem(row, 1, self._cell(str(group.count), center=True))
            self.auto_table.setItem(
                row, 2, self._cell(group.directory or "根目录")
            )
            self.auto_table.setItem(row, 3, self._cell(group.prefix))
            target = group.target_dir
            if group.existing_folder:
                target += "（已存在，将合并）"
            self.auto_table.setItem(row, 4, self._cell(target))
            self.auto_table.setItem(row, 5, self._cell(group.sample_names))
        self.auto_table.setUpdatesEnabled(True)
        self.auto_table.blockSignals(False)

    def _on_auto_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            self._refresh_controls()

    def _selected_suggestions(self) -> list[GroupSuggestion]:
        selected: list[GroupSuggestion] = []
        for row, group in enumerate(self._suggestions):
            item = self.auto_table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                selected.append(group)
        return selected

    def _set_all_auto(self, checked: bool) -> None:
        self.auto_table.blockSignals(True)
        for row in range(self.auto_table.rowCount()):
            item = self.auto_table.item(row, 0)
            if item is not None:
                item.setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )
        self.auto_table.blockSignals(False)
        self._refresh_controls()

    def create_auto_plan(self) -> int | None:
        selected = self._selected_suggestions()
        if not selected:
            set_message(self.auto_summary, "请先勾选至少一个分组", "warning")
            return None
        preview = build_group_preview(selected, self.entries, rule_name="自动前缀分组")
        if not preview.items:
            set_message(
                self.auto_summary,
                "选中分组没有可移动的文件，请检查目标冲突。",
                "warning",
            )
            return None
        try:
            plan_id = self.service.save_plan(
                self.workspace_id,
                preview,
                note=f"查找分组：自动建议 {len(selected)} 组",
            )
        except (LookupError, ValueError, OSError) as exc:
            set_message(self.status_label, f"生成计划失败：{exc}", "danger")
            return None
        skipped = f"，跳过 {len(preview.skipped)} 项" if preview.skipped else ""
        set_message(
            self.status_label,
            f"已生成计划 #{plan_id}（{preview.move_count} 项{skipped}），"
            "请在“整理计划”确认并执行。",
            "warning" if preview.skipped else "success",
        )
        self.plan_created.emit(plan_id, preview)
        return plan_id

    # ------------------------------------------------------------------ helpers

    def _set_row(self, table: EmptyTableWidget, row: int, values: tuple[str, ...]) -> None:
        for column, value in enumerate(values):
            table.setItem(row, column, self._cell(value))

    def _cell(self, text: str, *, center: bool = False) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setToolTip(text)
        if center:
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        return item

    def _on_directory_changed(self, _text: str) -> None:
        self._clear_manual()
        self._clear_auto()

    def _clear_auto(self) -> None:
        self._suggestions = []
        if hasattr(self, "auto_table"):
            self.auto_table.setRowCount(0)
            set_message(self.auto_summary, "尚未分析", "neutral")
            self._refresh_controls()

    def _clear_results(self) -> None:
        self._clear_manual()
        self._clear_auto()

    def _refresh_controls(self) -> None:
        if not hasattr(self, "manual_plan_button"):
            return
        ready = self.workspace_id is not None and self._loaded and not self._loading
        self.directory_edit.setEnabled(ready and not self._detecting)
        self.refresh_button.setEnabled(self.workspace_id is not None and not self._loading)
        self.find_button.setEnabled(ready)
        self.prefix_edit.setEnabled(ready)
        self.detect_button.setEnabled(ready and not self._detecting)
        self.min_files_spin.setEnabled(ready and not self._detecting)
        self.recursive_check.setEnabled(ready and not self._detecting)
        self.manual_table.setEnabled(ready)
        self.auto_table.setEnabled(ready)
        self.manual_plan_button.setEnabled(
            ready
            and self._manual_preview is not None
            and bool(self._manual_preview.items)
        )
        self.auto_plan_button.setEnabled(
            ready and not self._detecting and bool(self._selected_suggestions())
        )
        self.select_all_button.setEnabled(ready and bool(self._suggestions))
        self.select_none_button.setEnabled(ready and bool(self._suggestions))

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.workspace_id is None:
            self.restore()
        if self._dirty and not self._loading:
            self._start_load()