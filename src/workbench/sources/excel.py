"""Excel 文件占用检测（技术设计 6.1）。

读 Excel 前做两步，都不带写权限（只读优先，也不容易触发网盘和杀软）：
1. 同目录的 `~$` 锁文件：Excel 打开工作簿时会建它，关闭时删掉；在就说明可能正开着、可能有没保存的改动；
2. Windows 上用只读、不共享的句柄试开一次（CreateFileW，GENERIC_READ，dwShareMode=0），立即关闭。
   别的程序（Excel、Wind 插件、同步盘）持有任何句柄时会失败，错误码 32（共享冲突）或 33（锁冲突）。

`~$` 锁文件在 Excel 崩溃后会残留。Windows 上 Excel 运行时独占持有锁文件，
所以再对锁文件本身试开一次：能打开说明没人持有，是残留的锁文件，不阻断读取。
Mac / UOS 只做锁文件检查。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

BusyState = Literal["free", "open_in_excel", "locked", "stale_lock"]

ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33


@dataclass(frozen=True)
class BusyResult:
    state: BusyState
    detail: str = ""

    @property
    def busy(self) -> bool:
        return self.state in ("open_in_excel", "locked")


def lock_files(path: Path) -> list[Path]:
    """Excel 的锁文件是 `~$` + 完整文件名；Word 系的长文件名会把前两个字符替换掉，一并检查。"""
    names = {"~$" + path.name}
    if len(path.name) > 2:
        names.add("~$" + path.name[2:])
    return [path.with_name(n) for n in sorted(names)]


def _win_try_exclusive(path: Path) -> int:
    """返回 0 表示能以只读不共享方式打开（随即关闭），否则返回 Windows 错误码。"""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    GENERIC_READ = 0x80000000
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    INVALID = wintypes.HANDLE(-1).value
    h = k32.CreateFileW(
        str(path), GENERIC_READ, 0, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None
    )
    if h == INVALID or h is None:
        return ctypes.get_last_error()
    k32.CloseHandle(h)
    return 0


def _try_exclusive(path: Path) -> int:
    if os.name != "nt":
        return 0
    return _win_try_exclusive(path)


def check_excel_busy(path: Path) -> BusyResult:
    locks = [p for p in lock_files(path) if p.exists()]
    if locks:
        if os.name != "nt":
            return BusyResult("open_in_excel", "Excel 正打开这个文件，请保存并关闭后再读取")
        held = any(
            _try_exclusive(p) in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION) for p in locks
        )
        if held:
            return BusyResult("open_in_excel", "Excel 正打开这个文件，请保存并关闭后再读取")
    code = _try_exclusive(path)
    if code in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION):
        return BusyResult(
            "locked", "文件正被其他程序占用（Excel、Wind 或同步盘），请保存并关闭后再读取"
        )
    if code:
        return BusyResult("free", f"占用检测没有完成（Windows 错误码 {code}），按未占用处理")
    if locks:
        return BusyResult(
            "stale_lock", f"发现残留的锁文件 {locks[0].name}（Excel 异常退出留下的），不影响读取"
        )
    return BusyResult("free")


EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xls"}
