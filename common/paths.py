from __future__ import annotations

import json
import os
from pathlib import Path

APP_NAME = "SnapSort"
DB_FILENAME = "snapsort.db"
LOCATION_FILENAME = "data_location.json"

_active_data_dir: Path | None = None


def _env_data_dir() -> Path | None:
    override = os.environ.get("SNAPSORT_DATA_DIR")
    if override:
        return Path(override).expanduser()
    return None


def default_app_data_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if not base:
            base = str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    base = os.environ.get("XDG_DATA_HOME")
    if not base:
        base = str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME


def location_config_file() -> Path:
    return default_app_data_dir() / LOCATION_FILENAME


def custom_data_dir() -> Path | None:
    """Path persisted by the settings page, if the user picked one."""
    try:
        payload = json.loads(location_config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    raw = payload.get("data_dir")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return Path(os.path.expandvars(raw)).expanduser()


def set_custom_data_dir(directory: str | Path | None) -> None:
    """Persist the data location for the next start; the current process keeps its paths."""
    config = location_config_file()
    if directory is None:
        try:
            config.unlink()
        except FileNotFoundError:
            pass
        return
    config.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "data_dir": str(Path(directory).expanduser())}
    temp = config.with_name(config.name + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temp, config)


def _resolve_data_dir() -> Path:
    env = _env_data_dir()
    if env is not None:
        return env
    custom = custom_data_dir()
    return custom if custom is not None else default_app_data_dir()


def activate() -> Path:
    """Freeze the resolved location for this process, before the database is opened."""
    global _active_data_dir
    _active_data_dir = _resolve_data_dir()
    return _active_data_dir


def app_data_dir() -> Path:
    env = _env_data_dir()
    if env is not None:
        return env
    if _active_data_dir is not None:
        return _active_data_dir
    return _resolve_data_dir()


def using_custom_location() -> bool:
    return _env_data_dir() is None and custom_data_dir() is not None


def db_path() -> Path:
    return app_data_dir() / DB_FILENAME


def logs_dir() -> Path:
    return app_data_dir() / "logs"


def log_file() -> Path:
    return logs_dir() / "snapsort.log"


def snapshots_dir() -> Path:
    return app_data_dir() / "snapshots"


def snapshot_repo_dir(workspace_id: int) -> Path:
    return snapshots_dir() / str(workspace_id)


def ensure_app_dirs() -> None:
    for directory in (app_data_dir(), logs_dir(), snapshots_dir()):
        directory.mkdir(parents=True, exist_ok=True)
