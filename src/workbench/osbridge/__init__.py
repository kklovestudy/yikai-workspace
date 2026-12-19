"""本机桥接：列目录（路径选择弹窗用）。打开文件、在文件管理器中定位在接入文档库时补。

不用 tkinter 等原生选择框：macOS 禁止在非主线程弹 GUI，UOS 常缺 python3-tk。
"""

from __future__ import annotations

import os
import string
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from workbench.utils.fileio import nfc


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


def roots() -> list[Entry]:
    if os.name == "nt":
        drives = [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
        return [Entry(name=d, path=d, is_dir=True) for d in drives]
    home = Path.home()
    return [
        Entry(name="主目录", path=str(home), is_dir=True),
        Entry(name="/", path="/", is_dir=True),
    ]


def list_dir(path: str | None, show_hidden: bool = False) -> Listing:
    if not path:
        return Listing(path=None, parent=None, entries=roots())
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise ValueError("需要完整路径")
    p = p.resolve()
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
                    mtime=datetime.fromtimestamp(st.st_mtime).isoformat(timespec="minutes"),
                )
            )
    entries.sort(key=lambda x: (not x.is_dir, x.name.lower()))
    parent = None if p.parent == p else str(p.parent)
    return Listing(path=nfc(str(p)), parent=parent, entries=entries)
