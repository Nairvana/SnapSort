from __future__ import annotations

import pytest

from app.services.plans import PlanService
from core.rules import Rule, RuleMatch, default_rules
from data.repositories import files as files_repo
from data.repositories import rules as rule_repo
from data.repositories import workspaces
from data.models import FileRecord, IndexedFile


@pytest.fixture
def seeded(database, tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    names = ["IMG_0001.jpg", "notes.txt", "sub/report.txt", "movie.mp4"]
    records = []
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("content", encoding="utf-8")
        info = path.stat()
        records.append(
            FileRecord(
                rel_path=name,
                name=path.name,
                ext=path.suffix.lower(),
                size=info.st_size,
                mtime_ns=info.st_mtime_ns,
                is_placeholder=False,
                device=None,
                inode=None,
            )
        )
    with database.session() as conn:
        session_id = files_repo.create_scan_session(conn, workspace_id)
        files_repo.upsert_batch(
            conn, workspace_id, session_id, records, files_repo.load_index(conn, workspace_id)
        )
    return database, workspace_id, root


def test_rule_repository_crud(database, tmp_path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        first = rule_repo.save(
            conn,
            workspace_id,
            Rule(None, "图片", 20, True, RuleMatch(exts=(".jpg",)), "图片/{name}"),
        )
        second = rule_repo.save(
            conn,
            workspace_id,
            Rule(None, "文档", 10, False, RuleMatch(exts=(".txt",)), "文档/{name}"),
        )
        assert rule_repo.count(conn, workspace_id) == 2
        assert [rule.name for rule in rule_repo.list_rules(conn, workspace_id)] == ["文档", "图片"]

        updated = Rule(first, "图片归档", 20, True, RuleMatch(exts=(".jpg", ".png")), "图片/{yyyy}/{name}")
        assert rule_repo.save(conn, workspace_id, updated) == first
        stored = {rule.id: rule for rule in rule_repo.list_rules(conn, workspace_id)}
        assert stored[first].name == "图片归档"
        assert stored[first].match.exts == (".jpg", ".png")
        assert stored[second].enabled is False

        rule_repo.set_enabled(conn, workspace_id, second, True)
        rule_repo.resequence(conn, workspace_id, [second, first])
        ordered = rule_repo.list_rules(conn, workspace_id)
        assert [rule.priority for rule in ordered] == [10, 20]
        assert rule_repo.delete(conn, workspace_id, first) is True
        assert rule_repo.count(conn, workspace_id) == 1


def test_save_rejects_empty_template(database, tmp_path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        with pytest.raises(ValueError):
            rule_repo.save(conn, workspace_id, Rule(None, "x", 1, True, RuleMatch(), "  "))


def test_service_generates_and_executes_plan(seeded) -> None:
    database, workspace_id, root = seeded
    service = PlanService(database)
    with database.session() as conn:
        for rule in default_rules():
            rule_repo.save(conn, workspace_id, rule)

    preview = service.preview(workspace_id)
    assert preview.move_count == 4
    targets = {item.dst_rel for item in preview.items}
    assert any(target.startswith("图片/") for target in targets)
    assert any(target.startswith("视频/") for target in targets)

    plan_id, preview = service.generate(workspace_id, note="默认规则")
    assert service.plan(workspace_id, plan_id)["status"] == "draft"
    assert service.plan_items(plan_id)

    result = service.execute(workspace_id, plan_id)
    assert result.moved == 4
    assert (root / "图片").is_dir()
    assert (root / "视频").is_dir()
    assert not (root / "notes.txt").exists()
    assert service.plan(workspace_id, plan_id)["status"] == "completed"

    undone = service.undo(workspace_id, plan_id)
    assert undone.status == "undone"
    assert (root / "notes.txt").exists()
    assert (root / "IMG_0001.jpg").exists()


def test_service_runs_plan_in_background_job(seeded) -> None:
    database, workspace_id, root = seeded
    service = PlanService(database)
    with database.session() as conn:
        rule_repo.save(conn, workspace_id, Rule(None, "全部", 1, True, RuleMatch(), "all/{name}"))

    plan_id, preview = service.generate(workspace_id)
    assert preview.move_count == 4

    job = service.start(workspace_id, plan_id)
    assert job.wait(30)
    assert job.error is None
    assert job.result is not None and job.result.moved == 4
    assert (root / "all" / "notes.txt").exists()


def test_service_discard_and_confirm(seeded) -> None:
    database, workspace_id, root = seeded
    service = PlanService(database)
    with database.session() as conn:
        rule_repo.save(conn, workspace_id, Rule(None, "全部", 1, True, RuleMatch(), "all/{name}"))
    plan_id, _ = service.generate(workspace_id)

    service.confirm(workspace_id, plan_id)
    assert service.plan(workspace_id, plan_id)["status"] == "approved"

    service.discard(workspace_id, plan_id)
    assert service.plan(workspace_id, plan_id) is None


def test_service_requires_existing_workspace(database) -> None:
    service = PlanService(database)
    with pytest.raises(LookupError):
        service.root(4242)


def test_service_reports_missing_root(database, tmp_path) -> None:
    root = tmp_path / "gone"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    root.rmdir()
    with pytest.raises(ValueError):
        PlanService(database).root(workspace_id)


def test_entries_use_indexed_files(seeded) -> None:
    database, workspace_id, root = seeded
    entries = PlanService(database).entries(workspace_id)
    assert all(isinstance(item, IndexedFile) for item in entries)
    assert {item.rel_path for item in entries} == {
        "IMG_0001.jpg",
        "notes.txt",
        "sub/report.txt",
        "movie.mp4",
    }
