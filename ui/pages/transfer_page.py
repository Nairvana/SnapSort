from __future__ import annotations

import logging

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from common.errors import SnapSortError
from common.format import format_size, format_time
from data.db import Database
from server.network import ALL_INTERFACES, can_connect
from server.service import TransferService
from ui.file_open import OpenFileError, open_workspace_file
from ui.widgets.empty_state import EmptyTableWidget
from ui.widgets.inputs import QuietComboBox
from ui.widgets.messages import set_message
from ui.widgets.page_header import PageHeader
from ui.widgets.status_badge import StatusBadge

log = logging.getLogger(__name__)

_COLUMNS = ("时间", "文件名", "大小", "来源", "状态")
_QR_SIZE = 180


class TransferPage(QWidget):
    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.workspace_id: int | None = None
        self.service: TransferService | None = None
        self._link = ""
        self._ticks = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget(scroll)
        content.setObjectName("scrollBody")
        scroll.setWidget(content)
        outer.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(
            PageHeader(
                "手机传输",
                "在手机与电脑处于同一局域网时扫码上传；服务只接受本机与局域网地址。",
                content,
            )
        )

        service_group = QGroupBox("局域网服务", self)
        service_layout = QFormLayout(service_group)
        self.status_label = StatusBadge("未启动", "neutral", service_group)
        service_layout.addRow("状态", self.status_label)
        self.address_label = QLabel("—", service_group)
        self.address_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        service_layout.addRow("访问地址", self.address_label)
        self.address_combo = QuietComboBox(service_group)
        self.address_combo.setPlaceholderText("启动服务后选择手机可访问的地址")
        self.address_combo.setEnabled(False)
        self.address_combo.currentIndexChanged.connect(self._on_address_changed)
        service_layout.addRow("链接地址", self.address_combo)
        self.config_label = QLabel("—", service_group)
        self.config_label.setWordWrap(True)
        service_layout.addRow("接收设置", self.config_label)

        buttons = QHBoxLayout()
        self.start_button = QPushButton("启动服务", service_group)
        self.start_button.setProperty("variant", "primary")
        self.start_button.clicked.connect(self.start_service)
        self.stop_button = QPushButton("停止服务", service_group)
        self.stop_button.clicked.connect(self.stop_service)
        self.stop_button.setEnabled(False)
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)
        self.diagnose_button = QPushButton("网络自检", service_group)
        self.diagnose_button.setProperty("variant", "ghost")
        self.diagnose_button.clicked.connect(self.show_diagnostics)
        buttons.addWidget(self.diagnose_button)
        buttons.addStretch(1)
        service_layout.addRow(buttons)
        layout.addWidget(service_group)

        pair_group = QGroupBox("配对与二维码", self)
        pair_layout = QHBoxLayout(pair_group)
        left = QVBoxLayout()
        self.link_edit = QLineEdit(pair_group)
        self.link_edit.setReadOnly(True)
        self.link_edit.setPlaceholderText("启动服务后生成一次性配对链接")
        left.addWidget(self.link_edit)
        self.countdown_label = QLabel("", pair_group)
        self.countdown_label.setWordWrap(True)
        left.addWidget(self.countdown_label)
        link_buttons = QHBoxLayout()
        self.copy_button = QPushButton("复制链接", pair_group)
        self.copy_button.setProperty("variant", "primary")
        self.copy_button.clicked.connect(self.copy_link)
        self.refresh_button = QPushButton("刷新配对链接", pair_group)
        self.refresh_button.clicked.connect(lambda: self._refresh_pair(refresh=True))
        link_buttons.addWidget(self.copy_button)
        link_buttons.addWidget(self.refresh_button)
        link_buttons.addStretch(1)
        left.addLayout(link_buttons)
        self.pair_hint = QLabel("提示：手机与电脑需在同一局域网；链接扫码即失效。", pair_group)
        self.pair_hint.setWordWrap(True)
        self.pair_hint.setProperty("role", "hint")
        left.addWidget(self.pair_hint)
        left.addStretch(1)
        pair_layout.addLayout(left, 1)

        self.qr_label = QLabel(pair_group)
        self.qr_label.setObjectName("qrPlaceholder")
        self.qr_label.setFixedSize(_QR_SIZE, _QR_SIZE)
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setText("未启动")
        pair_layout.addWidget(self.qr_label)
        layout.addWidget(pair_group)

        recent_group = QGroupBox("最近上传", self)
        recent_layout = QVBoxLayout(recent_group)
        self.recent_table = EmptyTableWidget(recent_group)
        self.recent_table.set_empty_text(
            "还没有上传记录\n启动服务后用手机扫码上传"
        )
        self.recent_table.setColumnCount(len(_COLUMNS))
        self.recent_table.setHorizontalHeaderLabels(list(_COLUMNS))
        self.recent_table.verticalHeader().setVisible(False)
        self.recent_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.recent_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        header = self.recent_table.horizontalHeader()
        for column in (0, 2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.recent_table.setWordWrap(False)
        self.recent_table.doubleClicked.connect(self._open_recent)
        recent_layout.addWidget(self.recent_table)
        refresh_row = QHBoxLayout()
        self.recent_button = QPushButton("刷新列表", recent_group)
        self.recent_button.clicked.connect(self.refresh_recent)
        refresh_row.addWidget(self.recent_button)
        self.recent_hint = QLabel("双击可打开工作区内的文件", recent_group)
        self.recent_hint.setProperty("role", "hint")
        refresh_row.addWidget(self.recent_hint, 1)
        recent_layout.addLayout(refresh_row)
        layout.addWidget(recent_group, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

        self._set_pair_enabled(False)

    # ------------------------------------------------------------------ wiring

    def _set_status(self, text: str, level: str = "neutral") -> None:
        self.status_label.set_status(text, level)

    def set_workspace(self, workspace_id: int | None) -> None:
        if workspace_id == self.workspace_id and self.service is not None:
            return
        self._stop(silent=True)
        self.workspace_id = workspace_id
        self.service = None
        if workspace_id is not None:
            try:
                self.service = TransferService(self.database, workspace_id)
            except (LookupError, ValueError) as exc:
                self._set_status(f"无法准备工作区：{exc}", "danger")
        self._reset_views()
        self.refresh_recent()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._refresh_config()
        self.refresh_recent()

    def shutdown(self) -> None:
        self._stop()

    # ------------------------------------------------------------------ control

    def start_service(self) -> bool:
        if self.service is None:
            self._set_status("请先在「扫描」页打开一个工作区。", "warning")
            return False
        try:
            url = self.service.start()
        except SnapSortError as exc:
            log.warning("启动手机传输服务失败: %s", exc)
            self._set_status(str(exc), "danger")
            return False
        self._set_status(f"运行中：{url}", "success")
        self.address_label.setText(url)
        self._refresh_config()
        self._refresh_pair()
        self._populate_addresses()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self._set_pair_enabled(True)
        self._ticks = 0
        self._timer.start()
        self.refresh_recent()
        return True

    def stop_service(self) -> None:
        self._stop()
        self._set_status("已停止")
        self.address_label.setText("—")
        self._set_pair_enabled(False)
        self.qr_label.setPixmap(QPixmap())
        self.qr_label.setText("未启动")
        self.link_edit.clear()
        self.countdown_label.clear()
        self._clear_addresses()
        self._link = ""

    def _stop(self, *, silent: bool = False) -> None:
        self._timer.stop()
        if self.service is not None:
            self.service.stop()
        self.start_button.setEnabled(self.service is not None)
        self.stop_button.setEnabled(False)
        if not silent:
            log.info("手机传输页已停止服务")

    def copy_link(self) -> None:
        if not self._link:
            return
        QApplication.clipboard().setText(self._link)
        self.pair_hint.setText("配对链接已复制到剪贴板，扫码或粘贴到手机浏览器即可。")

    # -------------------------------------------------------------------- views

    def _refresh_pair(self, *, refresh: bool = False) -> None:
        if self.service is None or not self.service.running:
            return
        link, seconds = self.service.pairing_link(refresh=refresh)
        self._link = link
        self.link_edit.setText(link)
        self.countdown_label.setText(
            f"链接 {seconds} 秒内有效；扫码后立即作废，过期会自动续期。"
        )
        pixmap = QPixmap()
        pixmap.loadFromData(self.service.qr_png(link), "PNG")
        self.qr_label.setPixmap(
            pixmap.scaled(
                _QR_SIZE - 8,
                _QR_SIZE - 8,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _populate_addresses(self) -> None:
        self.address_combo.blockSignals(True)
        self.address_combo.clear()
        if self.service is None or not self.service.running:
            self.address_combo.setEnabled(False)
            self.address_combo.blockSignals(False)
            return
        for item in self.service.addresses():
            self.address_combo.addItem(item.label, item.ip)
        index = self.address_combo.findData(self.service.public_host)
        if index < 0:
            self.address_combo.addItem(
                f"{self.service.public_host}（当前）", self.service.public_host
            )
            index = self.address_combo.count() - 1
        self.address_combo.setCurrentIndex(max(0, index))
        self.address_combo.setEnabled(self.address_combo.count() > 1)
        if self.address_combo.count() > 1:
            tip = "选择手机能访问的地址，二维码会随之更新。"
        elif self.service.config.bind_host == ALL_INTERFACES:
            tip = "当前只有一个可用的局域网地址；连上手机热点后重启服务即可看到热点地址。"
        else:
            tip = "当前固定监听一个地址；在「设置」里把绑定地址改为“自动（全部网卡）”即可随网络切换。"
        self.address_combo.setToolTip(tip)
        self.address_combo.blockSignals(False)

    def _clear_addresses(self) -> None:
        self.address_combo.blockSignals(True)
        self.address_combo.clear()
        self.address_combo.setEnabled(False)
        self.address_combo.blockSignals(False)

    def _on_address_changed(self, index: int) -> None:
        if self.service is None or not self.service.running:
            return
        ip = self.address_combo.itemData(index)
        if not ip:
            return
        try:
            self.service.set_public_host(str(ip))
        except ValueError as exc:
            self._set_status(str(exc), "danger")
            return
        self.address_label.setText(self.service.url)
        self._refresh_pair()
        self.pair_hint.setText(f"已切换到 {self.service.url}，二维码和链接已更新。")

    def build_diagnosis(self) -> str:
        if self.service is None or not self.service.running:
            return "请先启动服务，再运行网络自检。"
        port = self.service.bound_port
        lines = [
            f"监听端口：{port}",
            f"当前链接：{self.service.url}",
            "本机地址：",
        ]
        addresses = self.service.addresses()
        if not addresses:
            lines.append("· 未发现可用的局域网地址，请检查电脑是否已连上网络。")
        for item in addresses:
            state = "本机可连接" if can_connect(item.ip, port) else "本机连接失败"
            lines.append(f"· {item.label} — {state}")
        lines.extend(
            [
                "",
                "手机打不开时依次检查：",
                "1. 手机与电脑连在同一个热点或局域网；",
                "2. Windows 防火墙允许本程序入站（公用网络也要允许）；",
                "3. 手机热点没有开启客户端隔离；",
                "4. 当前链接地址能在手机浏览器里直接打开。",
            ]
        )
        return "\n".join(lines)

    def show_diagnostics(self) -> str:
        text = self.build_diagnosis()
        dialog = QDialog(self)
        dialog.setWindowTitle("网络自检")
        dialog.resize(560, 340)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)
        box = QPlainTextEdit(text, dialog)
        box.setReadOnly(True)
        layout.addWidget(box)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close, parent=dialog
        )
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()
        return text

    def _refresh_config(self) -> None:
        if self.service is None:
            self.config_label.setText("—")
            return
        config = self.service.config
        if config.bind_host == ALL_INTERFACES:
            listen = "全部网卡（仅局域网可访问）"
        else:
            listen = config.bind_host
        self.config_label.setText(
            f"监听 {listen}　·　接收目录 {config.receive_dir}　·　单文件上限 "
            f"{config.max_bytes // (1024 * 1024)} MB　·　端口 {self.service.bound_port}"
        )

    def _set_pair_enabled(self, enabled: bool) -> None:
        self.copy_button.setEnabled(enabled)
        self.refresh_button.setEnabled(enabled)
        self.link_edit.setEnabled(enabled)

    def _reset_views(self) -> None:
        available = self.service is not None
        self.start_button.setEnabled(available)
        self.stop_button.setEnabled(False)
        self._set_status(
            "未启动" if available else "请先在「扫描」页打开一个工作区",
            "neutral" if available else "warning",
        )
        self.address_label.setText("—")
        self._refresh_config()
        self.qr_label.setPixmap(QPixmap())
        self.qr_label.setText("未启动")
        self.link_edit.clear()
        self.countdown_label.clear()
        self._clear_addresses()
        self._link = ""
        self._set_pair_enabled(False)

    def _tick(self) -> None:
        if self.service is None or not self.service.running:
            self._timer.stop()
            return
        self._ticks += 1
        if self.service.seconds_left() <= 0:
            self._refresh_pair()
        else:
            self.countdown_label.setText(
                f"链接 {self.service.seconds_left()} 秒内有效；扫码后立即作废，过期会自动续期。"
            )
        if self._ticks % 3 == 0:
            self.refresh_recent()

    def refresh_recent(self) -> None:
        rows = self.service.recent(10) if self.service is not None else []
        self.recent_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            status = "完成" if row["status"] == "done" else str(row["status"])
            values = (
                format_time(row["created_at"]),
                row["file_name"],
                format_size(row["size"]),
                row["client_ip"] or "",
                status,
            )
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, row["rel_path"] or "")
                self.recent_table.setItem(index, column, item)

    def _open_recent(self, index) -> None:
        time_item = self.recent_table.item(index.row(), 0)
        rel_path = str(time_item.data(Qt.ItemDataRole.UserRole) or "") if time_item else ""
        if not rel_path:
            set_message(
                self.recent_hint, "这条记录不在当前工作区内，无法直接打开。", "warning"
            )
            return
        try:
            path = open_workspace_file(self.database, self.workspace_id, rel_path)
        except OpenFileError as exc:
            set_message(self.recent_hint, str(exc), "danger")
            return
        set_message(self.recent_hint, f"已打开：{path}", "success")
