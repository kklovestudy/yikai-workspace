"""本机桥接：列目录（路径选择弹窗用）。打开文件、在文件管理器中定位在接入文档库时补。

不用 tkinter 等原生选择框：macOS 禁止在非主线程弹 GUI，UOS 常缺 python3-tk。
"""

from __future__ import annotations

import os
import string
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from workbench.utils.fileio import is_absolute_user_path, nfc, user_path


class Entry(BaseModel):
    name: str
    path: str
    is_dir: bool
    size: int | None = None
    mtime: str | None = None


class Listing(BaseModel):
    path: str | None  # None 表示“根”：Windows 列盘符，其他系统列 / 和主目录
    parent: str | None
    entries: list[Entry]


def _windows_drives() -> list[str]:
    """用 GetLogicalDrives 位掩码枚举盘符：毫秒级返回，不会因为断线的网络盘卡住。"""
    try:
        import ctypes

        mask = ctypes.windll.kernel32.GetLogicalDrives()  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
    return [f"{c}:\\" for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1]


def roots() -> list[Entry]:
    if os.name == "nt":
        return [Entry(name=d, path=d, is_dir=True) for d in _windows_drives()]
    home = Path.home()
    return [
        Entry(name="主目录", path=str(home), is_dir=True),
        Entry(name="/", path="/", is_dir=True),
    ]


def _fmt_mtime(ts: float) -> str | None:
    try:
        return datetime.fromtimestamp(ts).isoformat(timespec="minutes")
    except (OSError, ValueError, OverflowError):
        return None  # Windows 上损坏的时间戳


def list_dir(path: str | None, show_hidden: bool = False) -> Listing:
    if not path or not path.strip():
        return Listing(path=None, parent=None, entries=roots())
    p = user_path(path)
    if not is_absolute_user_path(p):
        raise ValueError("需要完整路径，例如 D:\\投研工作区")
    try:
        p = p.resolve()
    except OSError:
        pass  # 网络路径等解析失败时用原样路径
    if not p.is_dir():
        raise FileNotFoundError(str(p))
    entries: list[Entry] = []
    with os.scandir(p) as it:
        for e in it:
            name = nfc(e.name)
            if not show_hidden and name.startswith((".", "~$")):
                continue
            try:
                is_dir = e.is_dir()
                st = e.stat()
            except OSError:
                continue
            entries.append(
                Entry(
                    name=name,
                    path=nfc(e.path),
                    is_dir=is_dir,
                    size=None if is_dir else st.st_size,
                    mtime=_fmt_mtime(st.st_mtime),
                )
            )
    entries.sort(key=lambda x: (not x.is_dir, x.name.lower()))
    parent = None if p.parent == p else str(p.parent)
    return Listing(path=nfc(str(p)), parent=parent, entries=entries)
