from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.executable)
SPEC = ROOT / "packaging" / "SnapSort.spec"
ISS = ROOT / "packaging" / "SnapSort.iss"


def run(command: list[str]) -> None:
    print("+", " ".join(command))
    subprocess.run(command, cwd=ROOT, check=True)


def find_iscc() -> Path | None:
    override = os.environ.get("ISCC")
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    candidates = [
        Path(override) if override else None,
        Path(r"D:\tmp\inno\ISCC.exe"),
        local / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
        shutil.which("ISCC"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Build SnapSort onedir and installer")
    parser.add_argument("--skip-icon", action="store_true")
    parser.add_argument("--skip-installer", action="store_true")
    args = parser.parse_args()

    if not args.skip_icon:
        run([str(PYTHON), str(ROOT / "tools" / "make_icon.py")])
    run([str(PYTHON), "-m", "PyInstaller", "--clean", "--noconfirm", str(SPEC)])
    if args.skip_installer:
        return 0

    iscc = find_iscc()
    if iscc is None:
        print("ISCC.exe not found; onedir build is ready, installer skipped.")
        print("Install Inno Setup 6 or set ISCC to the compiler path.")
        return 2
    run([str(iscc), "/Qp", str(ISS)])
    print(f"installer: {ROOT / 'dist' / 'installer'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
