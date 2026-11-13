from __future__ import annotations

from app.bootstrap import bootstrap
from data.repositories import settings


def _bootstrap(tmp_path, monkeypatch, *, git_executable: str | None = None):
    monkeypatch.setenv("SNAPSORT_DATA_DIR", str(tmp_path / "data"))
    if git_executable is not None:
        db, _ = bootstrap(log_level="WARNING")
        with db.session() as conn:
            settings.set(conn, "git.executable", git_executable)
    return bootstrap(log_level="WARNING")


def test_bootstrap_initializes_environment(tmp_path, monkeypatch, git_probe_result) -> None:
    db, report = _bootstrap(tmp_path, monkeypatch)

    assert report.schema_version == 1
    assert report.database_path.is_file()
    assert report.log_file.is_file()
    assert report.data_dir.is_dir()
    assert report.git.available == git_probe_result.available

    with db.session() as conn:
        assert settings.get(conn, "server.port") == 8765
        assert settings.get(conn, "git.available") == git_probe_result.available
        assert settings.get(conn, "git.checked_at") is not None


def test_bootstrap_degrades_when_git_is_missing(tmp_path, monkeypatch) -> None:
    _, report = _bootstrap(
        tmp_path,
        monkeypatch,
        git_executable="snapsort-no-such-git-executable",
    )

    assert report.git.available is False
    assert report.git_degraded is True
    assert report.git.error
    assert report.schema_version == 1
