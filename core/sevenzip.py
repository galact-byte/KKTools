"""Paths shared by the Windows build and the source checkout."""

from pathlib import Path
import sys

VERSION = "26.06"
DEV_DIR = Path(__file__).resolve().parents[1] / "build" / "third-party" / "7zip" / VERSION


def engine() -> Path:
    frozen = getattr(sys, "frozen", False)
    if frozen:
        bundle = getattr(sys, "_MEIPASS", None)
        if not bundle:
            raise ValueError("找不到内置 7z.exe 和 7z.dll，请检查安装包")
        folder = Path(bundle) / "7zip"
    else:
        folder = DEV_DIR
    if not all((folder / name).is_file() for name in ("7z.exe", "7z.dll")):
        hint = "请检查安装包" if frozen else "请在项目根目录运行 python scripts/build_7zip.py"
        raise ValueError(f"缺少配套的 7z.exe 和 7z.dll，{hint}")
    return folder / "7z.exe"
