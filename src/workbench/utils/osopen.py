"""按平台在文件管理器里定位文件（技术设计 10.5：按平台打开 / 定位）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def reveal(path: Path) -> tuple[bool, str]:
    try:
        if sys.platform == "win32":
            # explorer 定位成功时也常返回 1，不看返回码
            subprocess.Popen(["explorer", f"/select,{path}"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
    except OSError as e:
        return False, f"打不开文件管理器：{e}"
    return True, ""
