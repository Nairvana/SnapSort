"""Workspace statistics plus CSV/HTML export used by the report page."""

from __future__ import annotations

import csv
import html
import io
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from common.format import format_size, format_time
from common.winpath import extended_path

_UNSAFE_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")

_HTML_STYLE = (
    "body{font-family:'Microsoft YaHei',Segoe UI,Arial,sans-serif;margin:24px;color:#222}"
    "h1{font-size:20px}h2{font-size:16px;margin-bottom:6px}"
    ".meta{color:#666;font-size:13px;margin-bottom:18px}"
    "table{border-collapse:collapse;margin-bottom:20px;width:100%;max-width:760px}"
    "th,td{border:1px solid #d8d8d8;padding:5px 9px;font-size:13px;text-align:left}"
    "th{background:#f2f4f7}td.num{text-align:right}"
)


@dataclass(frozen=True)
class Breakdown:
    key: str
    count: int
    bytes: int


@dataclass(frozen=True)
class DuplicateSummary:
    groups: int
    files: int
    reclaimable_bytes: int
    confirmed: int
    indexed: int

    @property
    def coverage(self) -> str:
        if not self.indexed:
            return "尚未建立内容指纹"
        return f"{self.confirmed}/{self.indexed} 个文件已计算内容指纹"


@dataclass(frozen=True)
class SnapshotSummary:
    count: int
    changed_files: int
    last_at: int | None


@dataclass(frozen=True)
class WorkspaceReport:
    workspace_id: int
    root_path: str
    generated_at: int
    last_scan_at: int | None
    files: int
    total_bytes: int
    placeholders: int
    extensions: tuple[Breakdown, ...]
    directories: tuple[Breakdown, ...]
    largest: tuple[Breakdown, ...]
    duplicates: DuplicateSummary
    plans: tuple[Breakdown, ...]
    operations: tuple[Breakdown, ...]
    snapshots: SnapshotSummary

    @property
    def headline(self) -> str:
        parts = [f"{self.files} 个文件", format_size(self.total_bytes)]
        if self.placeholders:
            parts.append(f"云端占位 {self.placeholders} 个")
        return "　·　".join(parts)

    def overview(self) -> list[tuple[str, str]]:
        scan = format_time(self.last_scan_at) if self.last_scan_at else "从未扫描"
        return [
            ("工作区根目录", self.root_path),
            ("文件总数", f"{self.files}"),
            ("占用空间", format_size(self.total_bytes)),
            ("最近扫描", scan),
            ("重复文件", f"{self.duplicates.groups} 组 / {self.duplicates.files} 个"),
            ("重复可回收", format_size(self.duplicates.reclaimable_bytes)),
            ("内容指纹", self.duplicates.coverage),
            ("快照数量", f"{self.snapshots.count}"),
            (
                "最近快照",
                format_time(self.snapshots.last_at) if self.snapshots.last_at else "无",
            ),
            ("生成时间", format_time(self.generated_at)),
        ]

    def sections(self) -> list[tuple[str, tuple[str, ...], tuple[tuple[str, ...], ...]]]:
        """(title, headers, rows) blocks shared by the CSV and HTML renderers."""
        blocks: list[tuple[str, tuple[str, ...], tuple[tuple[str, ...], ...]]] = []

        def add(
            title: str,
            headers: tuple[str, ...],
            rows: list[tuple[str, ...]],
        ) -> None:
            if rows:
                blocks.append((title, headers, tuple(rows)))

        if self.files:
            add(
                f"扩展名分布（前 {len(self.extensions)} 项）",
                ("扩展名", "文件数", "占用", "占比"),
                [
                    (item.key, str(item.count), format_size(item.bytes), self._share(item.bytes))
                    for item in self.extensions
                ],
            )
            add(
                f"一级目录分布（前 {len(self.directories)} 项）",
                ("目录", "文件数", "占用", "占比"),
                [
                    (
                        item.key if item.key else "（根目录）",
                        str(item.count),
                        format_size(item.bytes),
                        self._share(item.bytes),
                    )
                    for item in self.directories
                ],
            )
            add(
                "最大的文件",
                ("路径", "大小"),
                [(item.key, format_size(item.bytes)) for item in self.largest],
            )
        add(
            "整理计划",
            ("状态", "计划数", "条目数"),
            [(item.key, str(item.count), str(item.bytes)) for item in self.plans],
        )
        add(
            "操作记录",
            ("操作 / 结果", "次数"),
            [(item.key, str(item.count)) for item in self.operations],
        )
        return blocks

    def _share(self, value: int) -> str:
        if not self.total_bytes:
            return "-"
        return f"{value / self.total_bytes:.1%}"


def _safe_cell(value: object) -> str:
    """Neutralise spreadsheet formula injection before writing a cell."""
    text = str(value)
    if text.startswith(_UNSAFE_PREFIXES):
        return "'" + text
    return text


def csv_text(report: WorkspaceReport) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(["SnapSort 工作区报表"])
    writer.writerow([])
    for label, value in report.overview():
        writer.writerow([_safe_cell(label), _safe_cell(value)])
    for title, headers, rows in report.sections():
        writer.writerow([])
        writer.writerow([_safe_cell(title)])
        writer.writerow([_safe_cell(name) for name in headers])
        for row in rows:
            writer.writerow([_safe_cell(cell) for cell in row])
    return buffer.getvalue()


def html_text(report: WorkspaceReport) -> str:
    out: list[str] = [
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">",
        f"<title>SnapSort 报表 {html.escape(_stamp(report.generated_at))}</title>",
        f"<style>{_HTML_STYLE}</style></head><body>",
        "<h1>SnapSort 工作区报表</h1>",
        f"<div class=\"meta\">{html.escape(report.headline)}　·　"
        f"{html.escape(report.root_path)}</div>",
        "<table>",
    ]
    for label, value in report.overview():
        out.append(
            f"<tr><th>{html.escape(label)}</th>"
            f"<td>{html.escape(str(value))}</td></tr>"
        )
    out.append("</table>")

    for title, headers, rows in report.sections():
        out.append(f"<h2>{html.escape(title)}</h2><table><thead><tr>")
        for name in headers:
            out.append(f"<th>{html.escape(name)}</th>")
        out.append("</tr></thead><tbody>")
        for row in rows:
            out.append("<tr>")
            for position, cell in enumerate(row):
                css = " class=\"num\"" if position else ""
                out.append(f"<td{css}>{html.escape(str(cell))}</td>")
            out.append("</tr>")
        out.append("</tbody></table>")

    out.append("</body></html>")
    return "".join(out)


def _stamp(epoch: int) -> str:
    return datetime.fromtimestamp(epoch).strftime("%Y%m%d-%H%M%S")


def suggested_filename(epoch: int, suffix: str) -> str:
    return f"snapsort-report-{_stamp(epoch)}{suffix}"


def write_text(path: str | os.PathLike[str], text: str, *, bom: bool = False) -> Path:
    target = Path(os.fspath(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    encoding = "utf-8-sig" if bom else "utf-8"
    with open(extended_path(target), "w", encoding=encoding, newline="") as handle:
        handle.write(text)
    return target


def write_csv(report: WorkspaceReport, path: str | os.PathLike[str]) -> Path:
    return write_text(path, csv_text(report), bom=True)


def write_html(report: WorkspaceReport, path: str | os.PathLike[str]) -> Path:
    return write_text(path, html_text(report))
