from __future__ import annotations

import os
from pathlib import Path

from common.errors import PathValidationError, SnapSortError
from common.winpath import extended_path, resolve_within
from data.db import Database
from data.repositories import workspaces as workspace_repo


class OpenFileError(SnapSortError):
    """The selected file is missing, outside the workspace, or cannot be opened."""


def workspace_file(database: Database, workspace_id: int | None, rel_path: str) -> Path:
    if workspace_id is None:
        raise OpenFileError("请先在「扫描」页选择工作区根目录。")
    conn = database.connect()
    try:
        workspace = workspace_repo.get(conn, workspace_id)
    finally:
        conn.close()
    if workspace is None:
        raise OpenFileError("找不到对应的工作区，请重新选择目录。")
    try:
        path = resolve_within(workspace["root_path"], rel_path)
    except PathValidationError as exc:
        raise OpenFileError(f"路径不合法：{exc}") from exc
    if not path.is_file():
        raise OpenFileError(f"文件不存在或已被移动：{path}")
    return path


def launch(path: str | os.PathLike[str]) -> None:
    target = os.fspath(path)
    try:
        if os.name == "nt":
            os.startfile(extended_path(target))  # type: ignore[attr-defined]
        else:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QDesktopServices

            if not QDesktopServices.openUrl(QUrl.fromLocalFile(target)):
                raise OSError("系统没有可以打开该文件的程序")
    except OSError as exc:
        raise OpenFileError(f"无法打开文件：{exc}") from exc


def open_workspace_file(
    database: Database, workspace_id: int | None, rel_path: str
) -> Path:
    path = workspace_file(database, workspace_id, rel_path)
    launch(path)
    return path
