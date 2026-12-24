"""按平台在文件管理器里定位文件（技术设计 10.5：按平台打开 / 定位）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def reveal(path: Path) -> tuple[bool, str]:
    try:
        if sys.platform == "win32":
            # explorer 按逗号拆参数，只给路径加引号（Windows 路径里不会有引号）；定位成功时也常返回 1，不看返回码
            subprocess.Popen(f'explorer /select,"{path}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
    except OSError as e:
        return False, f"打不开文件管理器：{e}"
    return True, ""


# 技术设计 11：只用默认程序打开这些扩展名，绝不打开可执行文件
OPEN_EXT = {".pdf", ".doc", ".docx", ".md", ".xlsx", ".xls", ".csv"}


def open_file(path: Path) -> tuple[bool, str]:
    """用系统默认程序打开（文档库预览）。扩展名不在白名单里的一律拒绝。"""
    if path.suffix.lower() not in OPEN_EXT:
        return False, f"不打开这种文件：{path.suffix}"
    try:
        if sys.platform == "win32":
            import os

            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError as e:
        return False, f"打不开：{e}"
    return True, ""
