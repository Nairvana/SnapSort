from __future__ import annotations

from PyQt6.QtCore import QEvent, QRectF, QSize, QTimer, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.bootstrap import StartupReport
from data.db import Database
from ui.icons import app_icon, nav_icon
from ui.pages.duplicates_page import DuplicatesPage
from ui.pages.grouping_page import GroupingPage
from ui.pages.history_page import HistoryPage
from ui.pages.logs_page import LogsPage
from ui.pages.plan_page import PlanPage
from ui.pages.report_page import ReportPage
from ui.pages.rules_page import RulesPage
from ui.pages.scan_page import ScanPage
from ui.pages.settings_page import SettingsPage
from ui.pages.transfer_page import TransferPage
from ui.theme import current_stylesheet, current_tokens, restyle, style_views
from ui.widgets.backdrop import GlassBackdrop
from ui.widgets.nav_delegate import NavDelegate
from ui.widgets.theme_transition import ThemeWipe
from ui.widgets.title_bar import TitleBar

PAGE_NAMES = (
    "扫描",
    "整理规则",
    "整理计划",
    "查找分组",
    "重复检测",
    "快照历史",
    "统计报表",
    "设置",
    "手机传输",
    "运行日志",
)
NAV_ICONS = (
    "scan",
    "rules",
    "plan",
    "group",
    "duplicates",
    "history",
    "report",
    "settings",
    "transfer",
    "logs",
)
NAV_GROUPS = {0: "工作区", 7: "应用"}


_RESIZE_THICKNESS = 5
_RESIZE_CORNER = 12
_WINDOW_RADIUS = 14.0


class _ResizeHandle(QWidget):
    def __init__(self, edges: Qt.Edge, cursor: Qt.CursorShape, parent: QWidget) -> None:
        super().__init__(parent)
        self.edges = edges
        self.setCursor(cursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and handle.startSystemResize(self.edges):
                event.accept()
                return
        event.ignore()


class MainWindow(QMainWindow):
    def __init__(self, database: Database, report: StartupReport, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self.report = report
        self._theme_wipe: ThemeWipe | None = None
        self._styled_widgets: dict[QWidget, str] = {}
        self.setWindowTitle(f"SnapSort {__version__}")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(760, 520)
        self._apply_default_geometry()

        central = GlassBackdrop(self)
        self.backdrop = central
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        tokens = current_tokens()
        self.setWindowIcon(app_icon(tokens.accent))

        self.title_bar = TitleBar(central)
        outer.addWidget(self.title_bar)

        body = QWidget(central)
        layout = QHBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        outer.addWidget(body, 1)

        sidebar = QWidget(body)
        sidebar.setObjectName("sidebar")
        self.sidebar = sidebar
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(0, 8, 0, 0)
        side_layout.setSpacing(0)

        self.nav = QListWidget(sidebar)
        self.nav.setObjectName("nav")
        self.nav.setFrameShape(QFrame.Shape.NoFrame)
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setSpacing(0)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for name, icon_name in zip(PAGE_NAMES, NAV_ICONS):
            icon = nav_icon(
                icon_name,
                tokens.text_secondary,
                tokens.accent,
                tokens.text_muted,
            )
            item = QListWidgetItem(icon, name)
            item.setToolTip(name)
            self.nav.addItem(item)
        self.nav.setItemDelegate(NavDelegate(NAV_GROUPS, self.nav))
        self.nav.setCurrentRow(0)
        side_layout.addWidget(self.nav, 1)

        footer = QLabel(f"v{__version__}　·　本地优先", sidebar)
        footer.setObjectName("brandVersion")
        footer.setContentsMargins(20, 8, 16, 16)
        side_layout.addWidget(footer)

        sidebar.setMinimumWidth(168)
        sidebar.setMaximumWidth(238)
        layout.addWidget(sidebar)

        self.pages = QStackedWidget(body)
        self.scan_page = ScanPage(database, self.pages)
        self.rules_page = RulesPage(database, self.pages)
        self.plan_page = PlanPage(database, self.pages)
        self.grouping_page = GroupingPage(database, self.pages)
        self.duplicates_page = DuplicatesPage(database, self.pages)
        self.report_page = ReportPage(database, self.pages)
        self.history_page = HistoryPage(database, report, self.pages)
        self.settings_page = SettingsPage(database, report, self.pages)
        self.transfer_page = TransferPage(database, self.pages)
        self.logs_page = LogsPage(report.log_file, self.pages)
        self.pages.addWidget(self.scan_page)
        self.pages.addWidget(self.rules_page)
        self.pages.addWidget(self.plan_page)
        self.pages.addWidget(self.grouping_page)
        self.pages.addWidget(self.duplicates_page)
        self.pages.addWidget(self.history_page)
        self.pages.addWidget(self.report_page)
        self.pages.addWidget(self.settings_page)
        self.pages.addWidget(self.transfer_page)
        self.pages.addWidget(self.logs_page)
        layout.addWidget(self.pages, 1)
        style_views(self)

        self.scan_page.workspace_changed.connect(self._on_workspace_changed)
        self.scan_page.workspace_loaded.connect(self._on_workspace_loaded)
        self.grouping_page.plan_created.connect(self._on_group_plan_created)
        self.plan_page.controller.completed.connect(self._on_plan_finished)
        self.settings_page.theme_changing.connect(self._begin_theme_transition)
        self.settings_page.theme_changed.connect(self._on_theme_changed)
        workspace_id = self.scan_page.workspace_id
        self.rules_page.set_workspace(workspace_id)
        self.plan_page.set_workspace(workspace_id)
        self.grouping_page.set_workspace(workspace_id)
        self.duplicates_page.set_workspace(workspace_id)
        self.report_page.set_workspace(workspace_id)
        self.transfer_page.set_workspace(workspace_id)

        self.nav.currentRowChanged.connect(self._on_page_changed)
        self.setCentralWidget(central)

        self.title_bar.minimize_requested.connect(self.showMinimized)
        self.title_bar.maximize_requested.connect(self._toggle_maximize)
        self.title_bar.close_requested.connect(self.close)
        self._resize_handles = self._create_resize_handles()

        git_state = (
            self.report.git.raw_version
            if self.report.git.available
            else "不可用（快照功能已降级）"
        )
        self.statusBar().showMessage(
            f"数据目录 {self.report.data_dir}　·　Git {git_state}"
        )
        self._apply_theme_scope(all_pages=True)
        self._sync_window_corners()

    def _apply_theme_scope(self, *, all_pages: bool = False) -> None:
        qss = current_stylesheet()
        mode = current_tokens().mode
        targets = [self.title_bar, self.sidebar, self.statusBar()]
        if all_pages:
            targets.extend(
                self.pages.widget(index) for index in range(self.pages.count())
            )
        else:
            targets.append(self.pages.currentWidget())
        for widget in targets:
            if widget is None:
                continue
            restyle(widget, qss)
            self._styled_widgets[widget] = mode
        self.backdrop.set_mode(mode)

    def _apply_default_geometry(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1120, 720)
            return
        area = screen.availableGeometry()
        width = min(1440, max(880, int(area.width() * 0.86)), area.width())
        height = min(920, max(620, int(area.height() * 0.86)), area.height())
        self.resize(width, height)
        frame = self.frameGeometry()
        frame.moveCenter(area.center())
        self.move(frame.topLeft())

    def _on_workspace_changed(self, workspace_id: int) -> None:
        self.rules_page.set_workspace(workspace_id)
        self.plan_page.set_workspace(workspace_id)
        self.grouping_page.set_workspace(workspace_id)
        self.duplicates_page.set_workspace(workspace_id)
        self.report_page.set_workspace(workspace_id)
        self.transfer_page.set_workspace(workspace_id)

    def _on_workspace_loaded(self, workspace_id: int) -> None:
        self.grouping_page.on_workspace_loaded(workspace_id)

    def _on_plan_finished(self, _result) -> None:
        self.grouping_page.invalidate()

    def _on_group_plan_created(self, plan_id: int, preview) -> None:
        workspace_id = self.grouping_page.workspace_id
        if workspace_id is None:
            return
        if self.plan_page.workspace_id != workspace_id:
            self.plan_page.set_workspace(workspace_id)
        self.nav.setCurrentRow(2)
        self.plan_page.open_preview(
            workspace_id,
            preview,
            plan_id=plan_id,
            note="来自“查找分组”",
        )

    def _on_theme_changed(self) -> None:
        self._apply_theme_scope()
        tokens = current_tokens()
        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(app_icon(tokens.accent))
        self.setWindowIcon(app_icon(tokens.accent))
        self.title_bar.refresh()
        for row, icon_name in enumerate(NAV_ICONS):
            self.nav.item(row).setIcon(
                nav_icon(
                    icon_name,
                    tokens.text_secondary,
                    tokens.accent,
                    tokens.text_muted,
                )
            )
        self.report_page.reload_if_visible()
        self.logs_page.refresh_theme()
        if self._theme_wipe is not None:
            self._theme_wipe.reveal()

    def _begin_theme_transition(self) -> None:
        if not self.isVisible() or self.isMinimized():
            return
        self._dispose_theme_wipe()
        wipe = ThemeWipe(self)
        wipe.set_snapshot(self.grab())
        wipe.setGeometry(self.rect())
        wipe.show()
        wipe.raise_()
        wipe.finished.connect(lambda: self._on_theme_wipe_finished(wipe))
        self._theme_wipe = wipe

    def _on_theme_wipe_finished(self, wipe: ThemeWipe) -> None:
        if wipe is self._theme_wipe:
            self._theme_wipe = None
            wipe.deleteLater()

    def _dispose_theme_wipe(self) -> None:
        wipe = self._theme_wipe
        self._theme_wipe = None
        if wipe is not None:
            wipe.hide()
            wipe.deleteLater()

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._sync_window_corners()
        QTimer.singleShot(0, self._sync_window_corners)

    def _sync_window_corners(self) -> None:
        maximized = self.isMaximized() or self.isFullScreen()
        self.backdrop.set_rounded(not maximized)
        value = "true" if maximized else "false"
        for widget in (self.title_bar, self.statusBar()):
            if widget.property("windowMaximized") == value:
                continue
            widget.setProperty("windowMaximized", value)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
        self.update()

    def _create_resize_handles(self) -> list[_ResizeHandle]:
        edge = Qt.Edge
        specs = (
            (edge.TopEdge | edge.LeftEdge, Qt.CursorShape.SizeFDiagCursor),
            (edge.TopEdge | edge.RightEdge, Qt.CursorShape.SizeBDiagCursor),
            (edge.BottomEdge | edge.LeftEdge, Qt.CursorShape.SizeBDiagCursor),
            (edge.BottomEdge | edge.RightEdge, Qt.CursorShape.SizeFDiagCursor),
            (edge.TopEdge, Qt.CursorShape.SizeVerCursor),
            (edge.BottomEdge, Qt.CursorShape.SizeVerCursor),
            (edge.LeftEdge, Qt.CursorShape.SizeHorCursor),
            (edge.RightEdge, Qt.CursorShape.SizeHorCursor),
        )
        return [_ResizeHandle(edges, cursor, self) for edges, cursor in specs]

    def _layout_resize_handles(self) -> None:
        if not getattr(self, "_resize_handles", None):
            return
        hidden = self.isMaximized() or self.isFullScreen()
        edge = Qt.Edge
        thickness = _RESIZE_THICKNESS
        corner = _RESIZE_CORNER
        width, height = self.width(), self.height()
        for handle in self._resize_handles:
            left = bool(handle.edges & edge.LeftEdge)
            right = bool(handle.edges & edge.RightEdge)
            top = bool(handle.edges & edge.TopEdge)
            bottom = bool(handle.edges & edge.BottomEdge)
            if (left or right) and (top or bottom):
                x = 0 if left else width - corner
                y = 0 if top else height - corner
                rect = (x, y, corner, corner)
            elif top or bottom:
                rect = (corner, 0 if top else height - thickness, width - 2 * corner, thickness)
            else:
                rect = (0 if left else width - thickness, corner, thickness, height - 2 * corner)
            handle.setGeometry(*rect)
            handle.setVisible(not hidden and width > 2 * corner)
            if not hidden:
                handle.raise_()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        rounded = not (self.isMaximized() or self.isFullScreen())
        radius = _WINDOW_RADIUS if rounded else 0.0
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillPath(path, QColor(current_tokens().window))
        painter.end()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_resize_handles()
        if self._theme_wipe is not None:
            self._theme_wipe.setGeometry(self.rect())

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.Type.WindowStateChange:
            maximized = self.isMaximized() or self.isFullScreen()
            self.title_bar.set_maximized(maximized)
            self._layout_resize_handles()
            self._sync_window_corners()
            QTimer.singleShot(0, self._sync_window_corners)
        super().changeEvent(event)

    def _on_page_changed(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        page = self.pages.widget(index)
        mode = current_tokens().mode
        if page is not None and self._styled_widgets.get(page) != mode:
            restyle(page)
            self._styled_widgets[page] = mode
        if page is self.rules_page:
            self.rules_page.reload()
        elif page is self.transfer_page:
            self.transfer_page.refresh_recent()
        elif page is self.logs_page:
            self.logs_page.refresh()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.transfer_page.shutdown()
        super().closeEvent(event)
