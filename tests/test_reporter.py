from __future__ import annotations

import csv
import io
import time

import pytest

from app.services.duplicates import DuplicateService
from app.services.reporting import ReportService
from app.services.reporting import UnknownFormat
from app.services.scanning import ScanService
from core.reporter import (
    Breakdown,
    DuplicateSummary,
    SnapshotSummary,
    WorkspaceReport,
    csv_text,
    html_text,
    suggested_filename,
    write_csv,
    write_html,
)
from data.repositories import workspaces

NOW = 1_700_000_000


def make_report(**overrides) -> WorkspaceReport:
    base = {
        "workspace_id": 1,
        "root_path": "D:/data/工作区",
        "generated_at": NOW,
        "last_scan_at": NOW - 600,
        "files": 3,
        "total_bytes": 3_000,
        "placeholders": 0,
        "extensions": (
            Breakdown(".txt", 2, 2_000),
            Breakdown(".jpg", 1, 1_000),
        ),
        "directories": (
            Breakdown("docs", 2, 2_000),
            Breakdown("", 1, 1_000),
        ),
        "largest": (Breakdown("docs/notes.txt", 1, 1_500),),
        "duplicates": DuplicateSummary(
            groups=1, files=2, reclaimable_bytes=1_500, confirmed=3, indexed=3
        ),
        "plans": (Breakdown("completed", 1, 3),),
        "operations": (Breakdown("move · done", 3, 0),),
        "snapshots": SnapshotSummary(count=2, changed_files=5, last_at=NOW - 30),
    }
    base.update(overrides)
    return WorkspaceReport(**base)


def test_overview_rows_are_readable() -> None:
    report = make_report()
    overview = dict(report.overview())
    assert overview["文件总数"] == "3"
    assert overview["工作区根目录"] == "D:/data/工作区"
    assert overview["重复可回收"] == "1.5 KB"
    assert overview["内容指纹"] == "3/3 个文件已计算内容指纹"
    assert "1 组 / 2 个" in overview["重复文件"]


def test_headline_mentions_placeholders() -> None:
    assert "云端占位" not in make_report().headline
    assert "云端占位 4 个" in make_report(placeholders=4).headline


def test_sections_skip_empty_blocks() -> None:
    empty = make_report(
        files=0,
        total_bytes=0,
        extensions=(),
        directories=(),
        largest=(),
        plans=(),
        operations=(),
    )
    assert empty.sections() == []
    assert len(make_report().sections()) == 5


def test_share_column_uses_total_bytes() -> None:
    def shares(report: WorkspaceReport) -> dict[str, str]:
        return {
            row[0]: row[3]
            for title, _headers, block_rows in report.sections()
            if "扩展名" in title
            for row in block_rows
        }

    assert shares(make_report()) == {".txt": "66.7%", ".jpg": "33.3%"}
    assert shares(make_report(total_bytes=0)) == {".txt": "-", ".jpg": "-"}


def test_csv_renders_overview_and_sections() -> None:
    text = csv_text(make_report())
    rows = list(csv.reader(io.StringIO(text)))
    flat = [cell for row in rows for cell in row]
    assert "SnapSort 工作区报表" in flat
    assert "扩展名分布（前 2 项）" in flat
    assert ".jpg" in flat
    assert "（根目录）" in flat


def test_csv_neutralises_formula_cells() -> None:
    report = make_report(
        largest=(Breakdown("=HYPERLINK(\"http://evil\")", 1, 10),),
        extensions=(Breakdown("+cmd", 1, 10),),
    )
    text = csv_text(report)
    assert "'=HYPERLINK" in text
    assert "'+cmd" in text


def test_html_escapes_and_stays_self_contained() -> None:
    report = make_report(
        root_path="D:/<script>alert(1)</script>",
        largest=(Breakdown("a&b.txt", 1, 10),),
    )
    text = html_text(report)
    assert "&lt;script&gt;" in text
    assert "<script>" not in text
    assert "a&amp;b.txt" in text
    assert "http://" not in text and "https://" not in text
    assert "<table>" in text


def test_suggested_filename_is_timestamped() -> None:
    assert suggested_filename(NOW, ".csv").startswith("snapsort-report-")
    assert suggested_filename(NOW, ".csv").endswith(".csv")


def test_write_helpers_create_files_with_expected_bytes(tmp_path) -> None:
    csv_path = write_csv(make_report(), tmp_path / "out" / "report.csv")
    html_path = write_html(make_report(), tmp_path / "out" / "report.html")
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert "扩展名分布" in csv_path.read_text(encoding="utf-8-sig")
    assert html_path.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


@pytest.fixture
def seeded(database, tmp_path):
    root = tmp_path / "files"
    payload = b"dup content" * 30
    for rel_path in ("docs/a.txt", "docs/sub/b.txt", "img/pic.jpg"):
        path = root.joinpath(*rel_path.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload if rel_path != "img/pic.jpg" else b"jpeg bytes")
    (root / "top.md").write_bytes(b"# note")
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    ScanService(database).scan(workspace_id)
    return database, workspace_id, root


def test_service_aggregates_index_statistics(seeded) -> None:
    database, workspace_id, root = seeded
    report = ReportService(database).build(workspace_id)
    assert report.root_path == str(root)
    assert report.files == 4
    assert report.extensions[0].key == ".txt"
    assert {item.key for item in report.directories} == {"docs", "img", ""}
    assert report.largest[0].count == 1
    assert report.duplicates.groups == 0
    assert report.duplicates.confirmed == 0
    assert report.snapshots.count == 0


def test_service_counts_cached_duplicates(seeded) -> None:
    database, workspace_id, _root = seeded
    DuplicateService(database).detect(workspace_id)
    report = ReportService(database).build(workspace_id)
    assert report.duplicates.groups == 1
    assert report.duplicates.files == 2
    assert report.duplicates.reclaimable_bytes == len(b"dup content" * 30)
    # Only files that share a size reach the SHA-256 stage, so coverage is partial.
    assert report.duplicates.confirmed == 2
    assert report.duplicates.indexed == report.files


def test_service_reports_recent_scan_and_exports(seeded, tmp_path) -> None:
    database, workspace_id, _root = seeded
    report = ReportService(database).build(workspace_id)
    assert report.last_scan_at and report.last_scan_at <= int(time.time())

    csv_path = ReportService(database).export(workspace_id, tmp_path / "r.csv", kind="csv")
    assert csv_path.read_text(encoding="utf-8-sig").count("\n") > 10
    html_path = ReportService(
        database
    ).export(workspace_id, tmp_path / "nested" / "r.html", kind="HTML")
    assert html_path.exists()


def test_service_rejects_unknown_kind(seeded, tmp_path) -> None:
    database, workspace_id, _root = seeded
    with pytest.raises(UnknownFormat):
        ReportService(database).export(workspace_id, tmp_path / "r.pdf", kind="pdf")


def test_service_requires_known_workspace(database) -> None:
    with pytest.raises(LookupError):
        ReportService(database).build(999)
