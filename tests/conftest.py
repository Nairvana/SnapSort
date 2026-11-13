from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from core.vcs.git_cli import probe_git
from data.db import Database


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Keep snapshot repos and logs inside the per-test tmp dir."""
    monkeypatch.setenv("SNAPSORT_DATA_DIR", str(tmp_path / "snapsort-data"))


@pytest.fixture(scope="session")
def git_probe_result():
    return probe_git()


@pytest.fixture(scope="session", autouse=True)
def themed_application(qapp):
    """UI tests should see the same theme the app ships with."""
    from ui.theme import apply_theme

    apply_theme(qapp, "light")
    return qapp


@pytest.fixture
def require_git(git_probe_result):
    if not git_probe_result.available:
        pytest.skip("git is not installed")
    return git_probe_result


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "snapsort.db")
    db.initialize()
    return db
