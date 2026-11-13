from __future__ import annotations

from pathlib import Path
from typing import Any

from core.vcs.whitelist import DEFAULT_TEXT_EXTENSIONS

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def default_settings() -> dict[str, Any]:
    return {
        "log.level": "INFO",
        "ui.theme": "auto",
        "workspace.last_id": None,
        "scan.exclude_names": [
            ".git",
            "node_modules",
            ".venv",
            "venv",
            "__pycache__",
            "$RECYCLE.BIN",
            "System Volume Information",
        ],
        "scan.exclude_patterns": [],        "plan.confirm_required": True,
        "git.executable": "git",
        "git.whitelist_extensions": sorted(DEFAULT_TEXT_EXTENSIONS),
        "git.snapshot_before_plan": True,
        "git.snapshot_after_plan": True,
        "git.snapshot_after_upload": True,
        "server.enabled": False,
        "server.port": 8765,
        "server.bind_host": "auto",
        "transfer.receive_dir": str(Path.home() / "Downloads" / "SnapSort"),
        "transfer.max_upload_mb": 512,
        "transfer.pair_token_ttl_seconds": 300,
    }


DEFAULT_SETTINGS = default_settings()
