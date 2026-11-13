from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.rules import Rule, RuleMatch, default_rules, normalize_extension
from data.db import Database
from data.repositories import rules as rule_repo
from data.repositories import settings as settings_repo
from ui.widgets.empty_state import EmptyTableWidget
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

_PLACEHOLDER_HELP = (
    "可用占位符：{category} {ext} {extdot} {name} {stem} {yyyy} {yy} {mm} {dd} {date}\n"
    "示例：{category}/{yyyy}-{mm}/{name}"
)

_COLUMNS = ("优先级", "规则名称", "匹配条件", "目标模板", "启用")


class RuleDialog(QDialog):
    """Modal editor for one rule; the saved definition lands in :attr:`result_rule`."""

    def __init__(self, rule: Rule | None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑规则" if rule else "新建规则")
        self.resize(520, 420)
        self._rule_id = rule.id if rule else None
        self.result_rule: Rule | None = None

        source = rule or Rule(None, "", 100, True, RuleMatch(), "{category}/{yyyy}/{name}")
        form = QFormLayout(self)
        form.setContentsMargins(18, 18, 18, 16)
        form.setSpacing(8)

        self.name_edit = QLineEdit(source.name, self)
        form.addRow("名称", self.name_edit)

        self.priority_spin = QSpinBox(self)
        self.priority_spin.setRange(1, 9999)
        self.priority_spin.setValue(source.priority)
        form.addRow("优先级", self.priority_spin)

        self.enabled_check = QCheckBox("启用这条规则", self)
        self.enabled_check.setChecked(source.enabled)
        form.addRow("", self.enabled_check)

        self.ext_edit = QLineEdit("、".join(source.match.exts), self)
        self.ext_edit.setPlaceholderText("留空表示不限，例如 jpg, png")
        form.addRow("扩展名", self.ext_edit)

        self.name_glob_edit = QLineEdit(source.match.name_glob, self)
        self.name_glob_edit.setPlaceholderText("支持 * 和 ?，例如 IMG_*")
        form.addRow("文件名匹配", self.name_glob_edit)

        self.path_glob_edit = QLineEdit(source.match.path_glob, self)
        self.path_glob_edit.setPlaceholderText("相对根目录，例如 downloads/*")
        form.addRow("路径匹配", self.path_glob_edit)

        self.in_dirs_edit = QLineEdit("、".join(source.match.in_dirs), self)
        self.in_dirs_edit.setPlaceholderText("只处理这些目录下的文件，用、分隔")
        form.addRow("限定目录", self.in_dirs_edit)

        self.not_in_dirs_edit = QLineEdit("、".join(source.match.not_in_dirs), self)
        self.not_in_dirs_edit.setPlaceholderText("排除这些目录，用、分隔")
        form.addRow("排除目录", self.not_in_dirs_edit)

        self.top_level_check = QCheckBox("只处理根目录第一层的文件", self)
        self.top_level_check.setChecked(source.match.top_level_only)
        form.addRow("", self.top_level_check)

        self.min_mb_spin = _megabyte_spin(source.match.min_size, self)
        form.addRow("最小 MB", self.min_mb_spin)

        self.max_mb_spin = _megabyte_spin(source.match.max_size, self)
        form.addRow("最大 MB", self.max_mb_spin)

        self.older_days_spin = QSpinBox(self)
        self.older_days_spin.setRange(0, 36500)
        self.older_days_spin.setValue(source.match.older_than_days or 0)
        form.addRow("早于天前", self.older_days_spin)

        self.template_edit = QLineEdit(source.target_template, self)
        form.addRow("目标模板", self.template_edit)

        help_label = QLabel(_PLACEHOLDER_HELP, self)
        help_label.setWordWrap(True)
        help_label.setProperty("role", "hint")
        form.addRow(help_label)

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
        form.addRow(buttons)

    def _on_accept(self) -> None:
        try:
            self.build_rule()
        except ValueError as exc:
            QMessageBox.warning(self, "规则不完整", str(exc))
            return
        self.accept()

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

        rule = Rule(
            id=self._rule_id,
            name=self.name_edit.text().strip() or "未命名规则",
            priority=self.priority_spin.value(),
            enabled=self.enabled_check.isChecked(),
            match=match,
            target_template=template,
        )
        self.result_rule = rule
        return rule


def _split_list(text: str) -> list[str]:
    for separator in ("、", ",", "，", ";", "\n"):
        text = text.replace(separator, "|")
    return [part.strip() for part in text.split("|") if part.strip()]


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
                "按优先级匹配文件并渲染目标路径；规则只影响后续生成的整理计划。",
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
            rule.match.describe(),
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
