from __future__ import annotations

import logging
import os
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app import data_location
from app.bootstrap import StartupReport
from app.settings import LOG_LEVELS
from common import paths
from common.logging_setup import setup_logging
from data.db import Database
from data.repositories import settings as settings_repo
from server.network import lan_addresses
from ui.theme import apply_theme, current_tokens, detect_mode
from ui.widgets.inputs import QuietComboBox, QuietSpinBox
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader

log = logging.getLogger(__name__)

EDITABLE_KEYS = (
    "scan.exclude_names",
    "scan.exclude_patterns",
    "git.whitelist_extensions",
    "git.executable",
    "log.level",
    "ui.theme",
    "server.port",
    "server.bind_host",
    "transfer.receive_dir",
    "transfer.max_upload_mb",
)


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _extensions(text: str) -> list[str]:
    tokens = text.replace(";", ",").replace(" ", ",").split(",")
    result: list[str] = []
    for token in tokens:
        value = token.strip().lower()
        if not value:
            continue
        if not value.startswith("."):
            value = "." + value
        if value not in result:
            result.append(value)
    return result


class SettingsPage(QWidget):
    theme_changing = pyqtSignal()
    theme_changed = pyqtSignal()

    def __init__(self, database: Database, report: StartupReport, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.report = report

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 12)
        outer.setSpacing(8)

        outer.addWidget(
            PageHeader(
                "设置",
                "调整扫描、快照与手机传输参数；修改后点击保存生效。",
                self,
            )
        )

        self._section_groups: list[QGroupBox] = []
        chip_bar = QWidget(self)
        chip_layout = QHBoxLayout(chip_bar)
        chip_layout.setContentsMargins(2, 0, 0, 0)
        chip_layout.setSpacing(6)
        for index, title in enumerate(("扫描与索引", "Git 快照", "手机传输", "应用")):
            chip = QPushButton(title, chip_bar)
            chip.setProperty("variant", "chip")
            chip.clicked.connect(lambda _=False, i=index: self._jump_to(i))
            chip_layout.addWidget(chip)
        chip_layout.addStretch(1)
        outer.addWidget(chip_bar)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget(self._scroll)
        content.setObjectName("scrollBody")
        self._scroll.setWidget(content)
        outer.addWidget(self._scroll, 1)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 2, 4, 0)
        layout.setSpacing(8)

        rules_group = self._group("扫描与索引")
        rules_body = QVBoxLayout(rules_group)
        rules_body.setContentsMargins(0, 2, 0, 0)
        rules_body.setSpacing(6)
        rules_row = QHBoxLayout()
        rules_row.setSpacing(12)
        self.exclude_dirs = QPlainTextEdit(rules_group)
        self.exclude_dirs.setPlaceholderText("每行一个目录名，例如 node_modules")
        self.exclude_dirs.setFixedHeight(86)
        rules_row.addLayout(
            self._field(rules_group, "排除目录名", self.exclude_dirs), 1
        )
        self.exclude_patterns = QPlainTextEdit(rules_group)
        self.exclude_patterns.setPlaceholderText("每行一个文件通配符，例如 ~$*.docx")
        self.exclude_patterns.setFixedHeight(86)
        rules_row.addLayout(
            self._field(rules_group, "排除文件模式", self.exclude_patterns), 1
        )
        rules_body.addLayout(rules_row)
        layout.addWidget(rules_group)
        self._section_groups.append(rules_group)

        git_group = self._group("Git 快照")
        git_body = QVBoxLayout(git_group)
        git_body.setContentsMargins(0, 2, 0, 0)
        git_body.setSpacing(6)
        git_row = QHBoxLayout()
        git_row.setSpacing(12)
        self.whitelist_edit = QLineEdit(git_group)
        self.whitelist_edit.setPlaceholderText(".txt, .md, .py ...")
        git_row.addLayout(
            self._field(git_group, "文本扩展名白名单", self.whitelist_edit), 1
        )
        self.git_executable = QLineEdit(git_group)
        self.git_executable.setPlaceholderText("git")
        git_row.addLayout(
            self._field(git_group, "Git 可执行文件", self.git_executable, 220), 0
        )
        git_body.addLayout(git_row)
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        status_title = QLabel("当前状态", git_group)
        status_title.setProperty("role", "hint")
        self.git_status = QLabel("未探测", git_group)
        self.git_status.setWordWrap(True)
        self.git_status.setProperty("role", "status")
        status_row.addWidget(status_title, 0)
        status_row.addWidget(self.git_status, 1)
        git_body.addLayout(status_row)
        layout.addWidget(git_group)
        self._section_groups.append(git_group)

        transfer_group = self._group("手机传输")
        transfer_body = QVBoxLayout(transfer_group)
        transfer_body.setContentsMargins(0, 2, 0, 0)
        transfer_body.setSpacing(6)
        transfer_row = QHBoxLayout()
        transfer_row.setSpacing(12)
        self.server_port = QuietSpinBox(transfer_group)
        self.server_port.setRange(1024, 65535)
        self.server_port.setValue(8765)
        transfer_row.addLayout(
            self._field(transfer_group, "服务端口", self.server_port, 160), 0
        )
        self.max_upload_mb = QuietSpinBox(transfer_group)
        self.max_upload_mb.setRange(1, 8192)
        self.max_upload_mb.setSuffix(" MB")
        self.max_upload_mb.setValue(512)
        transfer_row.addLayout(
            self._field(transfer_group, "单文件上限", self.max_upload_mb, 160), 0
        )
        transfer_row.addStretch(1)
        transfer_body.addLayout(transfer_row)

        self.bind_host = QuietComboBox(transfer_group)
        self.bind_host.setEditable(True)
        self.bind_host.addItem("自动（全部网卡）", "auto")
        for address in lan_addresses():
            self.bind_host.addItem(address, address)
        transfer_body.addLayout(
            self._field(transfer_group, "绑定地址", self.bind_host, 380)
        )

        receive_row = QHBoxLayout()
        receive_row.setSpacing(6)
        self.receive_dir = QLineEdit(transfer_group)
        self.receive_dir.setPlaceholderText(r"例如 D:\手机上传，或相对工作区的子目录")
        receive_row.addWidget(self.receive_dir, 1)
        browse = QPushButton("浏览…", transfer_group)
        browse.clicked.connect(self._browse_receive_dir)
        receive_row.addWidget(browse)
        receive_col = QVBoxLayout()
        receive_col.setSpacing(3)
        receive_title = QLabel("接收目录", transfer_group)
        receive_title.setProperty("role", "hint")
        receive_col.addWidget(receive_title)
        receive_col.addLayout(receive_row)
        transfer_body.addLayout(receive_col)

        hint = QLabel(
            "提示：修改后在「手机传输」页重启服务生效。自动模式监听全部网卡，"
            "但只接受本机与局域网地址访问；可在手机传输页切换二维码使用的地址。",
            transfer_group,
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "hint")
        transfer_body.addWidget(hint)
        layout.addWidget(transfer_group)
        self._section_groups.append(transfer_group)

        app_group = self._group("应用")
        app_body = QVBoxLayout(app_group)
        app_body.setContentsMargins(0, 2, 0, 0)
        app_body.setSpacing(6)
        app_row = QHBoxLayout()
        app_row.setSpacing(12)
        self.log_level = QuietComboBox(app_group)
        self.log_level.addItems(LOG_LEVELS)
        app_row.addLayout(
            self._field(app_group, "日志级别", self.log_level, 160), 0
        )
        self.theme_mode = QuietComboBox(app_group)
        for label, value in (
            ("跟随系统", "auto"),
            ("浅色", "light"),
            ("深色", "dark"),
            ("液态玻璃", "glass"),
        ):
            self.theme_mode.addItem(label, value)
        self.theme_mode.currentIndexChanged.connect(self._on_theme_selected)
        app_row.addLayout(
            self._field(app_group, "界面样式", self.theme_mode, 160), 0
        )
        app_row.addStretch(1)
        app_body.addLayout(app_row)

        data_row = QHBoxLayout()
        data_row.setSpacing(6)
        self.data_dir_edit = QLineEdit(str(paths.app_data_dir()), app_group)
        self.data_dir_edit.setReadOnly(True)
        data_row.addWidget(self.data_dir_edit, 1)
        self.change_dir_button = QPushButton("更改…", app_group)
        self.change_dir_button.clicked.connect(self._browse_data_dir)
        data_row.addWidget(self.change_dir_button)
        self.reset_dir_button = QPushButton("恢复默认", app_group)
        self.reset_dir_button.setProperty("variant", "ghost")
        self.reset_dir_button.clicked.connect(self._restore_default_data_dir)
        data_row.addWidget(self.reset_dir_button)
        data_col = QVBoxLayout()
        data_col.setSpacing(3)
        data_title = QLabel("数据目录", app_group)
        data_title.setProperty("role", "hint")
        data_col.addWidget(data_title)
        data_col.addLayout(data_row)
        app_body.addLayout(data_col)

        self.data_dir_hint = QLabel("", app_group)
        self.data_dir_hint.setWordWrap(True)
        self.data_dir_hint.setProperty("role", "hint")
        app_body.addWidget(self.data_dir_hint)

        self.database_edit = QLineEdit(str(self.database.path), app_group)
        self.database_edit.setReadOnly(True)
        app_body.addLayout(self._field(app_group, "数据库", self.database_edit))
        layout.addWidget(app_group)
        self._section_groups.append(app_group)
        layout.addStretch(1)

        footer = QWidget(self)
        footer.setObjectName("footerBar")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(0, 8, 0, 0)
        footer_layout.setSpacing(4)

        button_row = QHBoxLayout()
        self.save_button = QPushButton("保存设置", self)
        self.save_button.setProperty("variant", "primary")
        self.save_button.clicked.connect(self.save)
        button_row.addWidget(self.save_button)
        self.reload_button = QPushButton("放弃修改", self)
        self.reload_button.setProperty("variant", "ghost")
        self.reload_button.clicked.connect(self._discard_changes)
        button_row.addWidget(self.reload_button)
        button_row.addStretch(1)
        footer_layout.addLayout(button_row)

        self.result_label = QLabel("", self)
        self.result_label.setWordWrap(True)
        footer_layout.addWidget(self.result_label)
        outer.addWidget(footer)

        self._loaded_level: str | None = None
        self._loaded_git: str | None = None
        self._loaded_theme: str | None = None
        self._loaded_transfer: tuple[int, str, str, int] | None = None
        self._pending_data_dir: Path | None = None
        self.reload()

    def _group(self, title: str) -> QGroupBox:
        group = QGroupBox(title, self)
        group.setProperty("variant", "compact")
        return group

    def _field(
        self,
        parent: QWidget,
        title: str,
        widget: QWidget,
        max_width: int | None = None,
    ) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(3)
        label = QLabel(title, parent)
        label.setProperty("role", "hint")
        if max_width is not None:
            widget.setMaximumWidth(max_width)
        column.addWidget(label)
        column.addWidget(widget)
        return column

    def _jump_to(self, index: int) -> None:
        if 0 <= index < len(self._section_groups):
            self._scroll.ensureWidgetVisible(self._section_groups[index], 0, 8)

    def _theme_value(self) -> str:
        return str(self.theme_mode.currentData() or "auto")

    def _apply_theme(self, mode: str) -> None:
        app = QApplication.instance()
        if app is not None:
            resolved = (
                mode if mode in ("light", "dark", "glass") else detect_mode(app)
            )
            if resolved != current_tokens().mode:
                self.theme_changing.emit()
            # The window restyles its visible widgets itself; a global stylesheet
            # swap would repolish every page and delay the transition.
            apply_theme(app, mode, stylesheet=False)
        self.theme_changed.emit()

    def _on_theme_selected(self, _index: int) -> None:
        self._apply_theme(self._theme_value())
        if self._theme_value() == self._loaded_theme:
            set_message(self.result_label, "", "neutral")
            return
        set_message(
            self.result_label,
            "界面样式已切换，保存后下次启动继续生效。",
            "neutral",
        )

    def _discard_changes(self) -> None:
        preview = self._theme_value()
        self.reload()
        if preview != self._loaded_theme:
            self._apply_theme(self._loaded_theme or "auto")

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        previewed = self._theme_value() if self._loaded_theme else None
        self.reload()
        if previewed is not None and previewed != self._loaded_theme:
            self._apply_theme(self._loaded_theme)

    def reload(self) -> None:
        conn = self.database.connect()
        try:
            values = {key: settings_repo.get(conn, key) for key in EDITABLE_KEYS}
        finally:
            conn.close()

        self.exclude_dirs.setPlainText("\n".join(values["scan.exclude_names"] or []))
        self.exclude_patterns.setPlainText("\n".join(values["scan.exclude_patterns"] or []))
        self.whitelist_edit.setText(", ".join(values["git.whitelist_extensions"] or []))
        self.git_executable.setText(str(values["git.executable"] or "git"))
        self._loaded_git = self.git_executable.text().strip() or "git"
        level = str(values["log.level"] or "INFO")
        self.log_level.setCurrentText(level)
        self._loaded_level = level

        theme = str(values["ui.theme"] or "auto")
        index = self.theme_mode.findData(theme)
        self.theme_mode.blockSignals(True)
        self.theme_mode.setCurrentIndex(index if index >= 0 else 0)
        self.theme_mode.blockSignals(False)
        self._loaded_theme = self._theme_value()

        port = int(values["server.port"] or 8765)
        self.server_port.setValue(max(self.server_port.minimum(), port))
        host = str(values["server.bind_host"] or "auto")
        index = self.bind_host.findData(host)
        if index >= 0:
            self.bind_host.setCurrentIndex(index)
        else:
            self.bind_host.setCurrentText(host)
        self.receive_dir.setText(str(values["transfer.receive_dir"] or ""))
        self.max_upload_mb.setValue(int(values["transfer.max_upload_mb"] or 512))
        self._loaded_transfer = self._transfer_values()
        self._refresh_data_dir_controls()

        if self.report.git.available:
            restore = "支持单文件回滚" if self.report.git.supports_restore else "版本过低，不支持单文件回滚"
            set_message(
                self.git_status,
                f"可用：{self.report.git.raw_version}（{self.report.git.executable}）- {restore}",
                "success",
            )
        else:
            set_message(
                self.git_status,
                f"不可用，快照功能已降级：{self.report.git.error}",
                "danger",
            )
        set_message(self.result_label, "", "neutral")

    def save(self) -> None:
        if self._pending_data_dir is not None:
            set_message(
                self.result_label,
                "数据目录已迁移到新位置，请先重启 SnapSort 再保存设置。",
                "warning",
            )
            return
        extensions = _extensions(self.whitelist_edit.text())
        payload = {
            "scan.exclude_names": _lines(self.exclude_dirs.toPlainText()),
            "scan.exclude_patterns": _lines(self.exclude_patterns.toPlainText()),
            "git.whitelist_extensions": extensions,
            "git.executable": self.git_executable.text().strip() or "git",
            "log.level": self.log_level.currentText(),
            "ui.theme": self._theme_value(),
            "server.port": self.server_port.value(),
            "server.bind_host": self._bind_host_value(),
            "transfer.receive_dir": self.receive_dir.text().strip(),
            "transfer.max_upload_mb": self.max_upload_mb.value(),
        }

        with self.database.session() as conn:
            for key, value in payload.items():
                settings_repo.set(conn, key, value)

        if payload["log.level"] != self._loaded_level:
            setup_logging(payload["log.level"], paths.log_file())
        self._loaded_level = payload["log.level"]
        log.info("设置已保存")

        notes = ["设置已保存。"]
        warning = False
        if not extensions:
            notes.append("注意：白名单为空，快照将不会跟踪任何文件。")
            warning = True
        if payload["git.executable"] != self._loaded_git:
            notes.append("Git 路径已修改，重启自检后生效。")
            warning = True
        self._loaded_git = payload["git.executable"]
        transfer_values = self._transfer_values()
        if self._loaded_transfer is not None and transfer_values != self._loaded_transfer:
            notes.append("手机传输设置已修改，请在「手机传输」页重启服务后生效。")
            warning = True
        self._loaded_transfer = transfer_values
        if payload["ui.theme"] != self._loaded_theme:
            notes.append("界面样式已切换。")
            self._loaded_theme = payload["ui.theme"]
        set_message(
            self.result_label,
            " ".join(notes),
            "warning" if warning else "success",
        )

    def _transfer_values(self) -> tuple[int, str, str, int]:
        return (
            self.server_port.value(),
            self._bind_host_value(),
            self.receive_dir.text().strip(),
            self.max_upload_mb.value(),
        )

    def _bind_host_value(self) -> str:
        text = self.bind_host.currentText().strip()
        index = self.bind_host.currentIndex()
        if index >= 0 and text == self.bind_host.itemText(index):
            data = self.bind_host.itemData(index)
            if data:
                return str(data)
        return text or "auto"

    def _browse_receive_dir(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "选择接收目录", self.receive_dir.text())
        if directory:
            self.receive_dir.setText(directory)

    def _refresh_data_dir_controls(self) -> None:
        env_locked = bool(os.environ.get("SNAPSORT_DATA_DIR"))
        custom = paths.custom_data_dir()
        if self._pending_data_dir is not None:
            self.data_dir_edit.setText(str(self._pending_data_dir))
            self.data_dir_edit.setToolTip(str(self._pending_data_dir))
            self.change_dir_button.setEnabled(False)
            self.reset_dir_button.setVisible(False)
            set_message(
                self.data_dir_hint,
                "新位置已准备完成，重启 SnapSort 后生效。",
                "success",
            )
            return
        current = paths.app_data_dir()
        self.data_dir_edit.setText(str(current))
        self.data_dir_edit.setToolTip(str(current))
        self.change_dir_button.setEnabled(not env_locked)
        self.reset_dir_button.setVisible(custom is not None)
        self.reset_dir_button.setEnabled(not env_locked)
        if env_locked:
            set_message(
                self.data_dir_hint,
                "数据目录由环境变量 SNAPSORT_DATA_DIR 指定，界面内无法更改。",
                "warning",
            )
        elif custom is not None:
            set_message(
                self.data_dir_hint,
                f"当前使用自定义位置；默认位置为 {paths.default_app_data_dir()}",
                "neutral",
            )
        else:
            set_message(
                self.data_dir_hint,
                "默认位置。更改后会把数据库、快照与日志复制到新位置，原数据保留。",
                "neutral",
            )

    def _browse_data_dir(self) -> None:
        if self._pending_data_dir is not None or os.environ.get("SNAPSORT_DATA_DIR"):
            return
        directory = QFileDialog.getExistingDirectory(
            self, "选择数据目录", str(paths.app_data_dir())
        )
        if directory:
            self.change_data_dir(directory)

    def change_data_dir(self, target: str | Path, *, confirm: bool = True) -> bool:
        if self._pending_data_dir is not None:
            return False
        if os.environ.get("SNAPSORT_DATA_DIR"):
            set_message(
                self.data_dir_hint,
                "数据目录由环境变量 SNAPSORT_DATA_DIR 指定，界面内无法更改。",
                "warning",
            )
            return False
        destination = Path(target).expanduser()
        current = paths.app_data_dir()
        problem = data_location.target_problem(destination, current)
        if problem:
            set_message(self.data_dir_hint, problem, "danger")
            return False
        if confirm:
            answer = QMessageBox.question(
                self,
                "迁移数据目录",
                f"将把数据库、快照与日志复制到：\n{destination}\n\n"
                "原数据不会删除，迁移完成后需要重启 SnapSort。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        return self._apply_data_location(destination, current)

    def _restore_default_data_dir(self) -> None:
        if self._pending_data_dir is not None or os.environ.get("SNAPSORT_DATA_DIR"):
            return
        current = paths.app_data_dir()
        target = paths.default_app_data_dir()
        if data_location.same_path(current, target):
            try:
                paths.set_custom_data_dir(None)
            except OSError as exc:
                set_message(self.data_dir_hint, f"恢复默认位置失败：{exc}", "danger")
                return
            self._migration_pending_ready(target)
            return
        problem = data_location.target_problem(target, current, allow_existing=True)
        if problem:
            set_message(self.data_dir_hint, problem, "danger")
            return
        answer = QMessageBox.question(
            self,
            "恢复默认数据目录",
            f"将把当前数据复制回默认位置：\n{target}\n\n"
            "默认位置中的旧 SnapSort 数据会先备份为 backup-时间戳 文件夹，"
            "迁移完成后需要重启 SnapSort。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_data_location(target, current, backup_existing=True)

    def _apply_data_location(
        self,
        destination: Path,
        current: Path,
        *,
        backup_existing: bool = False,
    ) -> bool:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            data_location.migrate(
                current, destination, backup_existing=backup_existing
            )
        except (OSError, data_location.DataLocationError) as exc:
            set_message(self.data_dir_hint, f"迁移失败：{exc}", "danger")
            log.warning("迁移数据目录失败: %s", exc)
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self._migration_pending_ready(destination, source=current)
        return True

    def _migration_pending_ready(
        self, destination: Path, *, source: Path | None = None
    ) -> None:
        self._pending_data_dir = destination
        self.data_dir_edit.setText(str(destination))
        self.data_dir_edit.setToolTip(str(destination))
        self.change_dir_button.setEnabled(False)
        self.reset_dir_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.reload_button.setEnabled(False)
        tail = f"；原数据仍保留在 {source}" if source is not None else ""
        set_message(
            self.data_dir_hint,
            f"已准备 {destination}，请重启 SnapSort 后生效{tail}。",
            "success",
        )
