from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from PyQt6.QtCore import QAbstractItemModel, QModelIndex, QSortFilterProxyModel, Qt
from PyQt6.QtGui import QFont

from common.format import format_size, format_time
from ui import icons
from ui.theme import current_tokens

COLUMNS = ("名称", "类型", "大小", "修改时间", "云端")

NAME_COLUMN = 0
TYPE_COLUMN = 1
SIZE_COLUMN = 2
MTIME_COLUMN = 3
PLACEHOLDER_COLUMN = 4


@dataclass
class _Node:
    name: str
    rel_path: str
    is_dir: bool
    ext: str = ""
    size: int = 0
    mtime_ns: int = 0
    placeholder: bool = False
    parent: "_Node | None" = None
    children: list["_Node"] = field(default_factory=list)
    row: int = 0
    total_files: int = 0


def _sort_tree(node: _Node) -> None:
    node.children.sort(key=lambda child: (not child.is_dir, child.name.casefold()))
    for child in node.children:
        _sort_tree(child)


def _assign_rows(node: _Node) -> None:
    for row, child in enumerate(node.children):
        child.row = row
        _assign_rows(child)


def _count_files(node: _Node) -> int:
    if not node.is_dir:
        node.total_files = 1
        return 1
    node.total_files = sum(_count_files(child) for child in node.children)
    return node.total_files


def _split_path(rel_path: str) -> list[str]:
    return [part for part in rel_path.replace("\\", "/").split("/") if part and part != "."]


def build_tree(rows: Sequence[Sequence]) -> _Node:
    """Build the sortable node tree off the UI thread."""
    root = _Node("", "", True)
    folders: dict[str, _Node] = {"": root}
    for row in rows:
        rel_path = str(row[0])
        parts = _split_path(rel_path)
        if not parts:
            continue
        current = root
        prefix = ""
        for part in parts[:-1]:
            prefix = f"{prefix}/{part}" if prefix else part
            folder = folders.get(prefix)
            if folder is None:
                folder = _Node(part, prefix, True, parent=current)
                current.children.append(folder)
                folders[prefix] = folder
            current = folder
        current.children.append(
            _Node(
                parts[-1],
                rel_path,
                False,
                ext=str(row[1] or ""),
                size=int(row[2] or 0),
                mtime_ns=int(row[3] or 0),
                placeholder=bool(row[4]),
                parent=current,
            )
        )
    _sort_tree(root)
    _assign_rows(root)
    _count_files(root)
    return root


class FileTreeModel(QAbstractItemModel):
    """Hierarchical file index: directories own their children, files are leaves."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._root = _Node("", "", True)

    def load(self, rows: Sequence[Sequence]) -> None:
        self.set_root(build_tree(rows))

    def set_root(self, root: _Node) -> None:
        self.beginResetModel()
        self._root = root
        self.endResetModel()

    def clear(self) -> None:
        self.load([])

    def matching_paths(self, needle: str) -> tuple[set[str], int]:
        """Collect matching files plus their ancestor folders in one pass."""
        needle = needle.strip().lower()
        if not needle:
            return set(), 0
        accepted: set[str] = set()
        files = 0
        stack = [self._root]
        while stack:
            node = stack.pop()
            if node.is_dir:
                stack.extend(node.children)
                continue
            if needle not in node.rel_path.lower():
                continue
            files += 1
            accepted.add(node.rel_path)
            parent = node.parent
            while parent is not None and parent is not self._root:
                accepted.add(parent.rel_path)
                parent = parent.parent
        return accepted, files

    @property
    def file_count(self) -> int:
        return self._root.total_files

    def _node(self, index: QModelIndex) -> _Node:
        if index.isValid():
            return index.internalPointer()
        return self._root

    def index(  # noqa: N802
        self,
        row: int,
        column: int,
        parent: QModelIndex = QModelIndex(),
    ) -> QModelIndex:
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        parent_node = self._node(parent)
        if row >= len(parent_node.children):
            return QModelIndex()
        return self.createIndex(row, column, parent_node.children[row])

    def parent(self, index: QModelIndex) -> QModelIndex:  # noqa: N802
        if not index.isValid():
            return QModelIndex()
        node = index.internalPointer()
        parent = node.parent
        if parent is None or parent is self._root:
            return QModelIndex()
        return self.createIndex(parent.row, 0, parent)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid() and parent.column() > 0:
            return 0
        return len(self._node(parent).children)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return len(COLUMNS)

    def headerData(  # noqa: N802
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        node: _Node = index.internalPointer()
        column = index.column()

        if role == Qt.ItemDataRole.UserRole:
            return node.rel_path
        if role == Qt.ItemDataRole.EditRole:
            return (node.rel_path, node.ext, node.size, node.mtime_ns, node.placeholder)[column]
        if role == Qt.ItemDataRole.DisplayRole:
            if column == NAME_COLUMN:
                return node.name
            if column == TYPE_COLUMN:
                return "文件夹" if node.is_dir else node.ext
            if node.is_dir:
                return ""
            if column == SIZE_COLUMN:
                return format_size(node.size)
            if column == MTIME_COLUMN:
                return format_time(node.mtime_ns // 1_000_000_000)
            if column == PLACEHOLDER_COLUMN:
                return "是" if node.placeholder else ""
            return ""
        if role == Qt.ItemDataRole.DecorationRole and column == NAME_COLUMN:
            tokens = current_tokens()
            if node.is_dir:
                return icons.glyph_icon("folder", tokens.accent, 16)
            return icons.glyph_icon("file", tokens.text_muted, 16)
        if role == Qt.ItemDataRole.FontRole and column == NAME_COLUMN and node.is_dir:
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ItemDataRole.ToolTipRole:
            if node.is_dir:
                return f"{node.rel_path}（{node.total_files} 个文件）"
            return node.rel_path
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (SIZE_COLUMN, MTIME_COLUMN):
            if not node.is_dir:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def path_for_index(self, index: QModelIndex) -> str | None:
        if not index.isValid():
            return None
        return index.internalPointer().rel_path

    def is_dir_index(self, index: QModelIndex) -> bool:
        return bool(index.isValid() and index.internalPointer().is_dir)

    def display_name(self, index: QModelIndex) -> str:
        if not index.isValid():
            return ""
        return index.internalPointer().name


class PathFilterProxy(QSortFilterProxyModel):
    """Recursive path filter: a directory survives when any descendant matches."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._needle = ""
        self._accepted: set[str] | None = None
        self._matched_files = 0
        self.setSortRole(Qt.ItemDataRole.EditRole)

    @property
    def matched_files(self) -> int:
        return self._matched_files

    def setSourceModel(self, model) -> None:  # noqa: N802
        previous = self.sourceModel()
        if previous is not None:
            try:
                previous.modelReset.disconnect(self._refresh_matches)
            except (TypeError, RuntimeError):
                pass
        super().setSourceModel(model)
        if model is not None:
            model.modelReset.connect(self._refresh_matches)
        self._refresh_matches()

    def set_needle(self, needle: str) -> None:
        self._needle = (needle or "").strip().lower()
        self._refresh_matches()
        self.invalidateFilter()

    def _refresh_matches(self) -> None:
        model = self.sourceModel()
        if not self._needle or not isinstance(model, FileTreeModel):
            self._accepted = None
            self._matched_files = 0
            return
        self._accepted, self._matched_files = model.matching_paths(self._needle)

    def _accepts(self, source: QAbstractItemModel, index: QModelIndex) -> bool:
        rel_path = str(index.data(Qt.ItemDataRole.UserRole) or "")
        if source.rowCount(index) == 0 and self._needle in rel_path.lower():
            return True
        for row in range(source.rowCount(index)):
            if self._accepts(source, source.index(row, 0, index)):
                return True
        return False

    def filterAcceptsRow(  # noqa: N802
        self, source_row: int, source_parent: QModelIndex
    ) -> bool:
        if not self._needle:
            return True
        source = self.sourceModel()
        if source is None:
            return True
        index = source.index(source_row, NAME_COLUMN, source_parent)
        if self._accepted is not None:
            return str(index.data(Qt.ItemDataRole.UserRole) or "") in self._accepted
        return self._accepts(source, index)
