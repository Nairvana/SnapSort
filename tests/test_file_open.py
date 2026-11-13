from __future__ import annotations

import os

import pytest

from data.repositories import workspaces
from ui import file_open
from ui.file_open import OpenFileError, launch, open_workspace_file, workspace_file


def make_workspace(database, root):
    root.mkdir()
    (root / "a.txt").write_text("hello", encoding="utf-8")
    with database.session() as conn:
        return workspaces.get_or_create(conn, root)


def test_workspace_file_resolves_inside(database, tmp_path) -> None:
    workspace_id = make_workspace(database, tmp_path / "root")
    path = workspace_file(database, workspace_id, "a.txt")
    assert path == (tmp_path / "root" / "a.txt").resolve()
    assert path.is_file()


def test_workspace_file_requires_workspace(database) -> None:
    with pytest.raises(OpenFileError, match="工作区"):
        workspace_file(database, None, "a.txt")


def test_workspace_file_rejects_traversal(database, tmp_path) -> None:
    workspace_id = make_workspace(database, tmp_path / "root")
    (tmp_path / "secret.txt").write_text("x", encoding="utf-8")
    with pytest.raises(OpenFileError, match="路径不合法"):
        workspace_file(database, workspace_id, "../secret.txt")


def test_workspace_file_reports_missing(database, tmp_path) -> None:
    workspace_id = make_workspace(database, tmp_path / "root")
    (tmp_path / "root" / "a.txt").unlink()
    with pytest.raises(OpenFileError, match="不存在"):
        workspace_file(database, workspace_id, "a.txt")


def test_open_workspace_file_launches(database, tmp_path, monkeypatch) -> None:
    workspace_id = make_workspace(database, tmp_path / "root")
    opened: list = []
    monkeypatch.setattr(file_open, "launch", opened.append)

    path = open_workspace_file(database, workspace_id, "a.txt")

    assert opened == [path]


def test_launch_reports_failure(tmp_path, monkeypatch) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")

    def fail(_target):
        raise OSError("no handler")

    if os.name == "nt":
        monkeypatch.setattr(file_open.os, "startfile", fail, raising=False)
    else:
        from PyQt6.QtGui import QDesktopServices

        monkeypatch.setattr(
            QDesktopServices, "openUrl", staticmethod(lambda _url: False)
        )

    with pytest.raises(OpenFileError, match="无法打开"):
        launch(target)
