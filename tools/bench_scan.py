"""扫描与索引性能基准。

构造合成目录树，测量首次扫描、纯增量重扫、以及部分文件变更后的重扫耗时。

用法:
    python tools/bench_scan.py --files 10000
    python tools/bench_scan.py --files 10000 --keep   # 保留临时目录以便复查
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.scanning import ScanService
from data.db import Database
from data.repositories import workspaces

EXTENSIONS = (".txt", ".md", ".py", ".json", ".csv", ".log")


def build_tree(root: Path, file_count: int, dir_count: int = 100) -> int:
    per_dir = max(1, file_count // dir_count)
    remainder = file_count - per_dir * dir_count
    created = 0
    for index in range(dir_count):
        current = root / f"folder_{index:03d}"
        if index % 7 == 0:
            current = current / "nested"
        current.mkdir(parents=True, exist_ok=True)
        count = per_dir + (1 if index < remainder else 0)
        for offset in range(count):
            extension = EXTENSIONS[(index + offset) % len(EXTENSIONS)]
            path = current / f"file_{offset:04d}{extension}"
            path.write_bytes(b"x" * 64)
            created += 1
    return created


def touch_files(root: Path, count: int) -> int:
    touched = 0
    for path in sorted(root.rglob("*")):
        if touched >= count:
            break
        if path.is_file():
            path.write_bytes(b"y" * 128)
            touched += 1
    return touched


def timed_scan(service: ScanService, workspace_id: int):
    started = time.perf_counter()
    outcome = service.scan(workspace_id)
    return outcome, time.perf_counter() - started


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="SnapSort 扫描基准")
    parser.add_argument("--files", type=int, default=10_000, help="合成文件数量")
    parser.add_argument("--change", type=int, default=500, help="变更文件数量")
    parser.add_argument("--keep", action="store_true", help="保留临时目录")
    args = parser.parse_args()

    workspace_root = Path(tempfile.mkdtemp(prefix="snapsort-bench-"))
    tree = workspace_root / "tree"
    tree.mkdir()

    print(f"基准目录: {workspace_root}")
    started = time.perf_counter()
    created = build_tree(tree, args.files)
    print(f"构造 {created} 个文件耗时 {time.perf_counter() - started:.1f}s")

    database = Database(workspace_root / "bench.db")
    database.initialize()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, tree)

    service = ScanService(database)

    first, first_seconds = timed_scan(service, workspace_id)
    print(
        f"首次扫描: {first.scanned_files} 文件 / {first.directories} 目录 "
        f"-> 入库 {first.inserted} 条，耗时 {first_seconds:.2f}s"
    )

    second, second_seconds = timed_scan(service, workspace_id)
    print(
        f"增量重扫: 未变更 {second.unchanged} 条，写库 {second.inserted + second.updated} 条，"
        f"耗时 {second_seconds:.2f}s"
    )

    changed = touch_files(tree, args.change)
    third, third_seconds = timed_scan(service, workspace_id)
    print(
        f"变更后重扫: 修改 {changed} 个文件 -> 更新 {third.updated} 条，"
        f"耗时 {third_seconds:.2f}s"
    )

    conn = database.connect()
    try:
        from data.repositories import files as files_repo

        print(f"索引总数: {files_repo.stats(conn, workspace_id)}")
    finally:
        conn.close()

    if args.keep:
        print("已保留临时目录")
    else:
        shutil.rmtree(workspace_root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
