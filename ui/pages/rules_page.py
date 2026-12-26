from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.rules import (
    PARENT_DIMENSION_KEY,
    TIME_DIMENSION_KEY,
    TYPE_DIMENSION_KEY,
    Dimension,
    Rule,
    RuleMatch,
    default_rules,
    normalize_extension,
    validate_dimensions,
    validate_template,
)
from common.errors import RuleValidationError
from data.db import Database
from data.repositories import rules as rule_repo
from data.repositories import settings as settings_repo
from ui.widgets.empty_state import EmptyTableWidget
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

_PLACEHOLDER_HELP = (
    "内置占位符：{category} {ext} {extdot} {name} {stem} {yyyy} {yy} {mm} {dd} {date}\n"
    "分类维度占位符：{时间} {类型} {父目录}（仅启用后可用）\n"
    "相对分组的基准时间是生成计划时的时间。\n"
    "示例：{时间}/{类型}/{name}"
)

_COLUMNS = ("优先级", "规则名称", "适用范围与分类", "目标模板", "启用")


class RuleDialog(QDialog):
    """Modal editor for one rule; the saved definition lands in :attr:`result_rule`."""

    def __init__(self, rule: Rule | None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑规则" if rule else "新建规则")
        self.resize(660, 720)
        self._rule_id = rule.id if rule else None
        self.result_rule: Rule | None = None

        default_dimensions = (
            Dimension(TIME_DIMENSION_KEY, "time.calendar", {"grain": "year"}),
            Dimension(TYPE_DIMENSION_KEY, "type.category", {}),
        )
        source = rule or Rule(
            None,
            "",
            100,
            True,
            RuleMatch(),
            "{时间}/{类型}/{name}",
            default_dimensions,
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        common = QFormLayout()
        common.setSpacing(8)
        self.name_edit = QLineEdit(source.name, self)
        common.addRow("名称", self.name_edit)
        self.priority_spin = QSpinBox(self)
        self.priority_spin.setRange(1, 9999)
        self.priority_spin.setValue(source.priority)
        common.addRow("优先级", self.priority_spin)
        self.enabled_check = QCheckBox("启用这条规则", self)
        self.enabled_check.setChecked(source.enabled)
        common.addRow("", self.enabled_check)
        root.addLayout(common)

        self.tabs = QTabWidget(self)
        classify = QWidget(self.tabs)
        cform = QFormLayout(classify)
        cform.setContentsMargins(12, 12, 12, 12)
        cform.setSpacing(8)
        self._classify_form = cform

        self.time_mode = QComboBox(self)
        self.time_mode.addItem("不启用时间分组", "")
        self.time_mode.addItem("日历分组", "calendar")
        self.time_mode.addItem("相对分组", "relative")
        cform.addRow("时间分组", self.time_mode)

        self.time_grain = QComboBox(self)
        self.time_grain.addItem("年", "year")
        self.time_grain.addItem("季度", "quarter")
        self.time_grain.addItem("月", "month")
        cform.addRow("日期粒度", self.time_grain)

        self.type_mode = QComboBox(self)
        self.type_mode.addItem("不启用类型分类", "")
        self.type_mode.addItem("内置类型（图片/文档/视频…）", "category")
        self.type_mode.addItem("自定义扩展名映射", "mapping")
        cform.addRow("类型分类", self.type_mode)

        self.type_mapping_edit = QPlainTextEdit(self)
        self.type_mapping_edit.setPlaceholderText(
            "每行一个标签，例如：\n设计: psd, ai, sketch\n文档: doc, docx, pdf"
        )
        self.type_mapping_edit.setFixedHeight(86)
        cform.addRow("类型映射", self.type_mapping_edit)

        self.type_fallback_edit = QLineEdit("其他", self)
        cform.addRow("未匹配类型", self.type_fallback_edit)

        self.parent_mode = QComboBox(self)
        self.parent_mode.addItem("不启用父目录", "")
        self.parent_mode.addItem("使用父目录名", "parent")
        cform.addRow("父目录分组", self.parent_mode)

        self.parent_fallback_edit = QLineEdit("根目录", self)
        cform.addRow("根目录标签", self.parent_fallback_edit)

        self.template_edit = QLineEdit(source.target_template, self)
        cform.addRow("目标模板", self.template_edit)
        self.template_button = QPushButton("按维度生成模板", self)
        self.template_button.setToolTip("按已启用的分类维度生成 {时间}/{类型}/{父目录}/{name}")
        cform.addRow("", self.template_button)

        help_label = QLabel(_PLACEHOLDER_HELP, self)
        help_label.setWordWrap(True)
        help_label.setProperty("role", "hint")
        cform.addRow(help_label)

        scope = QWidget(self.tabs)
        sform = QFormLayout(scope)
        sform.setContentsMargins(12, 12, 12, 12)
        sform.setSpacing(8)
        scope_hint = QLabel("以下条件只用于限定规则范围，可全部留空。", scope)
        scope_hint.setWordWrap(True)
        scope_hint.setProperty("role", "hint")
        sform.addRow(scope_hint)

        self.ext_edit = QLineEdit("、".join(source.match.exts), scope)
        self.ext_edit.setPlaceholderText("留空表示不限，例如 jpg, png")
        sform.addRow("扩展名", self.ext_edit)

        self.name_glob_edit = QLineEdit(source.match.name_glob, scope)
        self.name_glob_edit.setPlaceholderText("支持 * 和 ?，例如 IMG_*")
        sform.addRow("文件名匹配", self.name_glob_edit)

        self.path_glob_edit = QLineEdit(source.match.path_glob, scope)
        self.path_glob_edit.setPlaceholderText("相对根目录，例如 downloads/*")
        sform.addRow("路径匹配", self.path_glob_edit)

        self.in_dirs_edit = QLineEdit("、".join(source.match.in_dirs), scope)
        self.in_dirs_edit.setPlaceholderText("只处理这些目录下的文件，用、分隔")
        sform.addRow("限定目录", self.in_dirs_edit)

        self.not_in_dirs_edit = QLineEdit("、".join(source.match.not_in_dirs), scope)
        self.not_in_dirs_edit.setPlaceholderText("排除这些目录，用、分隔")
        sform.addRow("排除目录", self.not_in_dirs_edit)

        self.top_level_check = QCheckBox("只处理根目录第一层的文件", scope)
        self.top_level_check.setChecked(source.match.top_level_only)
        sform.addRow("", self.top_level_check)

        self.min_mb_spin = _megabyte_spin(source.match.min_size, scope)
        sform.addRow("最小 MB", self.min_mb_spin)

        self.max_mb_spin = _megabyte_spin(source.match.max_size, scope)
        sform.addRow("最大 MB", self.max_mb_spin)

        self.older_days_spin = QSpinBox(scope)
        self.older_days_spin.setRange(0, 36500)
        self.older_days_spin.setValue(source.match.older_than_days or 0)
        sform.addRow("早于天前", self.older_days_spin)

        self.tabs.addTab(classify, "分类维度")
        self.tabs.addTab(scope, "适用范围")
        root.addWidget(self.tabs, 1)

        self.time_mode.currentIndexChanged.connect(self._sync_dimension_rows)
        self.type_mode.currentIndexChanged.connect(self._sync_dimension_rows)
        self.parent_mode.currentIndexChanged.connect(self._sync_dimension_rows)
        self.template_button.clicked.connect(self._fill_template)
        self._load_dimensions(source)
        self._sync_dimension_rows()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("保存")
        ok_button.setProperty("variant", "primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @staticmethod
    def _select_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _load_dimensions(self, source: Rule) -> None:
        by_key = {dimension.key: dimension for dimension in source.dimensions}
        time_dim = by_key.get(TIME_DIMENSION_KEY)
        if time_dim is not None and time_dim.fn == "time.calendar":
            self._select_data(self.time_mode, "calendar")
            self._select_data(self.time_grain, time_dim.params["grain"])
        elif time_dim is not None and time_dim.fn == "time.relative":
            self._select_data(self.time_mode, "relative")
        else:
            self._select_data(self.time_mode, "")

        type_dim = by_key.get(TYPE_DIMENSION_KEY)
        if type_dim is not None and type_dim.fn == "type.category":
            self._select_data(self.type_mode, "category")
        elif type_dim is not None and type_dim.fn == "type.mapping":
            self._select_data(self.type_mode, "mapping")
            self.type_mapping_edit.setPlainText(
                "\n".join(
                    f"{label}: {', '.join(exts)}"
                    for label, exts in type_dim.params["mapping"]
                )
            )
            self.type_fallback_edit.setText(type_dim.params["fallback"])
        else:
            self._select_data(self.type_mode, "")

        parent_dim = by_key.get(PARENT_DIMENSION_KEY)
        if parent_dim is not None and parent_dim.fn == "path.parent":
            self._select_data(self.parent_mode, "parent")
            self.parent_fallback_edit.setText(parent_dim.params["fallback"])
        else:
            self._select_data(self.parent_mode, "")

    def _set_row_visible(self, widget: QWidget, visible: bool) -> None:
        widget.setVisible(visible)
        label = self._classify_form.labelForField(widget)
        if label is not None:
            label.setVisible(visible)

    def _sync_dimension_rows(self) -> None:
        self._set_row_visible(
            self.time_grain, self.time_mode.currentData() == "calendar"
        )
        mapping = self.type_mode.currentData() == "mapping"
        self._set_row_visible(self.type_mapping_edit, mapping)
        self._set_row_visible(self.type_fallback_edit, mapping)
        self._set_row_visible(
            self.parent_fallback_edit, self.parent_mode.currentData() == "parent"
        )

    def _fill_template(self) -> None:
        tokens: list[str] = []
        if self.time_mode.currentData():
            tokens.append("{时间}")
        if self.type_mode.currentData():
            tokens.append("{类型}")
        if self.parent_mode.currentData():
            tokens.append("{父目录}")
        tokens.append("{name}")
        self.template_edit.setText("/".join(tokens))

    def _on_accept(self) -> None:
        try:
            self.build_rule()
        except ValueError as exc:
            QMessageBox.warning(self, "规则不完整", str(exc))
            return
        self.accept()

    def _build_dimensions(self) -> list[Dimension]:
        dimensions: list[Dimension] = []
        time_mode = self.time_mode.currentData()
        if time_mode == "calendar":
            dimensions.append(
                Dimension(
                    TIME_DIMENSION_KEY,
                    "time.calendar",
                    {"grain": self.time_grain.currentData()},
                )
            )
        elif time_mode == "relative":
            dimensions.append(Dimension(TIME_DIMENSION_KEY, "time.relative", {}))

        type_mode = self.type_mode.currentData()
        if type_mode == "category":
            dimensions.append(Dimension(TYPE_DIMENSION_KEY, "type.category", {}))
        elif type_mode == "mapping":
            dimensions.append(
                Dimension(
                    TYPE_DIMENSION_KEY,
                    "type.mapping",
                    {
                        "mapping": _parse_type_mapping(
                            self.type_mapping_edit.toPlainText()
                        ),
                        "fallback": self.type_fallback_edit.text().strip() or "其他",
                    },
                )
            )

        if self.parent_mode.currentData() == "parent":
            dimensions.append(
                Dimension(
                    PARENT_DIMENSION_KEY,
                    "path.parent",
                    {"fallback": self.parent_fallback_edit.text().strip() or "根目录"},
                )
            )
        return dimensions

    def build_rule(self) -> Rule:
        match = RuleMatch(
            exts=tuple(
                item
                for item in (
                    normalize_extension(part)
                    for part in _split_list(self.ext_edit.text())
                )
                if item
            ),
            name_glob=self.name_glob_edit.text().strip(),
            path_glob=self.path_glob_edit.text().strip(),
            in_dirs=tuple(_split_list(self.in_dirs_edit.text())),
            not_in_dirs=tuple(_split_list(self.not_in_dirs_edit.text())),
            top_level_only=self.top_level_check.isChecked(),
            min_size=_bytes_or_none(self.min_mb_spin),
            max_size=_bytes_or_none(self.max_mb_spin),
            older_than_days=self.older_days_spin.value() or None,
        )
        template = self.template_edit.text().strip()
        if not template:
            raise ValueError("目标模板不能为空")
        if match.min_size and match.max_size and match.min_size > match.max_size:
            raise ValueError("最小值不能大于最大值")

        try:
            dimensions = tuple(self._build_dimensions())
            validate_dimensions(dimensions)
            validate_template(template, {dimension.key for dimension in dimensions})
        except RuleValidationError as exc:
            raise ValueError(str(exc)) from exc

        rule = Rule(
            id=self._rule_id,
            name=self.name_edit.text().strip() or "未命名规则",
            priority=self.priority_spin.value(),
            enabled=self.enabled_check.isChecked(),
            match=match,
            target_template=template,
            dimensions=dimensions,
        )
        self.result_rule = rule
        return rule


def _split_list(text: str) -> list[str]:
    for separator in ("、", ",", "，", ";", "；", "\n"):
        text = text.replace(separator, "|")
    return [part.strip() for part in text.split("|") if part.strip()]


def _parse_type_mapping(text: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    labels: set[str] = set()
    for line_number, raw in enumerate(text.replace("；", "\n").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        line = line.replace("：", ":")
        if ":" not in line:
            raise ValueError(f"类型映射第 {line_number} 行需要「标签: 扩展名」")
        label, raw_exts = line.split(":", 1)
        label = label.strip()
        if not label:
            raise ValueError(f"类型映射第 {line_number} 行缺少标签")
        if label in labels:
            raise ValueError(f"类型映射标签重复: {label}")
        labels.add(label)
        exts = tuple(
            extension
            for extension in (normalize_extension(part) for part in _split_list(raw_exts))
            if extension
        )
        if not exts:
            raise ValueError(f"类型映射「{label}」没有有效扩展名")
        rows.append({"label": label, "exts": list(exts)})
    if not rows:
        raise ValueError("自定义类型映射不能为空")
    return rows


def _megabyte_spin(value: int | None, parent=None) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setRange(0, 1_000_000)
    spin.setDecimals(1)
    spin.setSingleStep(1)
    if value:
        spin.setValue(value / 1048576)
    return spin


def _bytes_or_none(spin: QDoubleSpinBox) -> int | None:
    return int(round(spin.value() * 1048576)) if spin.value() > 0 else None


class RulesPage(QWidget):
    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.workspace_id: int | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(
            PageHeader(
                "整理规则",
                "用分类维度生成目标路径，适用范围只用于限定文件；规则只影响后续计划。",
                self,
            )
        )
        self.hint_label = QLabel("请先在“扫描”页选择工作区并扫描。", self)
        self.hint_label.setProperty("role", "hint")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.table = EmptyTableWidget(0, len(_COLUMNS), self)
        self.table.set_empty_text(
            "还没有整理规则\n点击「默认规则」快速开始，或新建一条规则"
        )
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.itemDoubleClicked.connect(lambda _item: self.edit_selected())
        header_row = self.table.horizontalHeader()
        header_row.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header_row.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header_row.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.new_button = QPushButton("新建规则", self)
        self.new_button.setProperty("variant", "primary")
        self.new_button.clicked.connect(self.create_rule)
        self.edit_button = QPushButton("编辑", self)
        self.edit_button.clicked.connect(self.edit_selected)
        self.delete_button = QPushButton("删除", self)
        self.delete_button.setProperty("variant", "danger")
        self.delete_button.clicked.connect(self.delete_selected)
        self.toggle_button = QPushButton("启停", self)
        self.toggle_button.setToolTip("启用或停用所选规则")
        self.toggle_button.clicked.connect(self.toggle_selected)
        self.up_button = QPushButton("上移", self)
        self.up_button.clicked.connect(lambda: self.move_selected(-1))
        self.down_button = QPushButton("下移", self)
        self.down_button.clicked.connect(lambda: self.move_selected(1))
        self.default_button = QPushButton("默认规则", self)
        self.default_button.setToolTip("追加一套常用的默认规则")
        self.default_button.clicked.connect(self.load_defaults)
        for button in (
            self.new_button,
            self.edit_button,
            self.delete_button,
            self.toggle_button,
            self.up_button,
            self.down_button,
            self.default_button,
        ):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)

        self.summary_label = QLabel("", self)
        layout.addWidget(self.summary_label)

    def set_workspace(self, workspace_id: int | None) -> None:
        self.workspace_id = workspace_id
        self.reload()

    def restore(self) -> None:
        with self.database.session() as conn:
            last = settings_repo.get(conn, "workspace.last_id")
        self.set_workspace(int(last) if last else None)

    def reload(self) -> None:
        self.table.setRowCount(0)
        if self.workspace_id is None:
            set_message(
                self.hint_label, "请先在“扫描”页选择工作区并扫描。", "warning"
            )
            self.table.set_empty_text("尚未选择工作区")
            self.summary_label.setText("")
            return
        rules = self._rules()
        self.table.set_empty_text(
            "还没有整理规则\n点击「默认规则」快速开始，或新建一条规则"
        )
        for rule in rules:
            self._append_row(rule)
        set_message(
            self.hint_label,
            f"共 {len(rules)} 条规则，命中顺序自上而下（优先级数字越小越先）。",
        )
        enabled = sum(1 for rule in rules if rule.enabled)
        self.summary_label.setText(f"启用 {enabled} 条，停用 {len(rules) - enabled} 条")

    def _rules(self) -> list[Rule]:
        with self.database.session() as conn:
            return rule_repo.list_rules(conn, self.workspace_id)

    def _append_row(self, rule: Rule) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        values = (
            str(rule.priority),
            rule.name,
            rule.describe(),
            rule.target_template,
            "是" if rule.enabled else "否",
        )
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, rule.id)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, column, item)

    def selected_rule(self) -> Rule | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        rule_id = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if rule_id is None:
            return None
        for rule in self._rules():
            if rule.id == rule_id:
                return rule
        return None

    def create_rule(self) -> None:
        if not self._require_workspace():
            return
        dialog = RuleDialog(None, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_rule is None:
            return
        with self.database.session() as conn:
            rule_repo.save(conn, self.workspace_id, dialog.result_rule)
        self.reload()

    def edit_selected(self) -> None:
        rule = self.selected_rule()
        if rule is None:
            return
        dialog = RuleDialog(rule, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_rule is None:
            return
        with self.database.session() as conn:
            rule_repo.save(conn, self.workspace_id, dialog.result_rule)
        self.reload()

    def delete_selected(self) -> None:
        rule = self.selected_rule()
        if rule is None:
            return
        answer = QMessageBox.question(
            self,
            "删除规则",
            f"确定删除规则「{rule.name}」吗？已生成的计划不受影响。",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        with self.database.session() as conn:
            rule_repo.delete(conn, self.workspace_id, rule.id)
        self.reload()

    def toggle_selected(self) -> None:
        rule = self.selected_rule()
        if rule is None:
            return
        with self.database.session() as conn:
            rule_repo.set_enabled(conn, self.workspace_id, rule.id, not rule.enabled)
        self.reload()

    def move_selected(self, offset: int) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        rules = self._rules()
        target = row + offset
        if target < 0 or target >= len(rules):
            return
        order = [rule.id for rule in rules]
        order[row], order[target] = order[target], order[row]
        with self.database.session() as conn:
            rule_repo.resequence(conn, self.workspace_id, order)
        self.reload()
        self.table.selectRow(target)

    def load_defaults(self) -> None:
        if not self._require_workspace():
            return
        existing = self._rules()
        if existing:
            answer = QMessageBox.question(
                self,
                "载入默认规则",
                f"当前已有 {len(existing)} 条规则，仍要追加默认规则吗？",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        with self.database.session() as conn:
            for rule in default_rules():
                rule_repo.save(conn, self.workspace_id, rule)
        self.reload()

    def _require_workspace(self) -> bool:
        if self.workspace_id is None:
            QMessageBox.information(self, "尚未选择工作区", "请先在“扫描”页选择工作区根目录。")
            return False
        return True
