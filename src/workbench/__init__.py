"""个人投研工作台。"""

from __future__ import annotations

from pathlib import Path

__version__ = "0.1.0"

# 程序目录：开发时是仓库根目录，发行包里是解压后的目录
PROGRAM_DIR = Path(__file__).resolve().parents[2]


def app_version() -> str:
    """发行包里有 VERSION 文件时用它（含 git 标签或提交号），否则用包版本。"""
    f = PROGRAM_DIR / "VERSION"
    if f.is_file():
        text = f.read_text(encoding="utf-8").strip()
        if text:
            return text
    return f"{__version__}+dev"
