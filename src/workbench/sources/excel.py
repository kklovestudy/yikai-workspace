"""Excel 文件占用检测（技术设计 6.1）。

读 Excel 前做两步，都不带写权限（只读优先，也不容易触发网盘和杀软）：
1. 同目录的 `~$` 锁文件：Excel 打开工作簿时会建它，关闭时删掉；在就说明可能正开着、可能有没保存的改动；
2. Windows 上用只读句柄试开一次（CreateFileW，GENERIC_READ，允许别人读和删除、不允许别人写），立即关闭。
   别的程序有写权限（Excel 编辑、同步盘正在写）或独占时会失败，错误码 32（共享冲突）或 33（锁冲突）。
   别的程序只是在读（同步盘上传、杀毒、索引、工作台自己）不算占用，所以不能用 dwShareMode=0：
   那样任何只读句柄都会让它失败，两次探测撞在一起也会互相误报。
   被占用时用 Windows 的 Restart Manager 查出是哪个程序，写进提示；只查询，不会关闭任何程序。

`~$` 锁文件在 Excel 崩溃后会残留。Windows 上 Excel 运行时一直以可写方式持有锁文件，
所以再对锁文件本身试开一次：能打开说明没人在写，是残留的锁文件，不阻断读取。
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


def _win_try_open(path: Path) -> int:
    """返回 0 表示没有别的程序在写或独占（打开后随即关闭），否则返回 Windows 错误码。"""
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
    FILE_SHARE_READ, FILE_SHARE_DELETE = 0x1, 0x4
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    INVALID = wintypes.HANDLE(-1).value
    h = k32.CreateFileW(
        str(path),
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_DELETE,
        None,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if h == INVALID or h is None:
        return ctypes.get_last_error()
    k32.CloseHandle(h)
    return 0


def _try_open(path: Path) -> int:
    if os.name != "nt":
        return 0
    return _win_try_open(path)


def _win_holders(path: Path) -> list[str]:
    """用 Restart Manager 查询哪些程序开着这个文件（只查询，不调用 RmShutdown）。"""
    import ctypes
    from ctypes import wintypes

    class UniqueProcess(ctypes.Structure):
        _fields_ = [("pid", wintypes.DWORD), ("start_time", wintypes.FILETIME)]

    class ProcessInfo(ctypes.Structure):
        _fields_ = [
            ("process", UniqueProcess),
            ("app_name", wintypes.WCHAR * 256),
            ("service_name", wintypes.WCHAR * 64),
            ("app_type", ctypes.c_int),
            ("app_status", wintypes.ULONG),
            ("session_id", wintypes.DWORD),
            ("restartable", wintypes.BOOL),
        ]

    rm = ctypes.WinDLL("rstrtmgr")
    session = wintypes.DWORD()
    key = ctypes.create_unicode_buffer(33)
    if rm.RmStartSession(ctypes.byref(session), 0, key):
        return []
    try:
        files = (wintypes.LPCWSTR * 1)(str(path))
        if rm.RmRegisterResources(session, 1, files, 0, None, 0, None):
            return []
        needed, reasons = wintypes.UINT(), wintypes.DWORD()
        count = wintypes.UINT(16)
        infos = (ProcessInfo * 16)()
        # 超过 16 个程序时返回 ERROR_MORE_DATA，当作查不到，不影响占用判断
        if rm.RmGetList(
            session, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons)
        ):
            return []
        return sorted({i.app_name for i in infos[: count.value] if i.app_name})
    finally:
        rm.RmEndSession(session)


def _holders(path: Path) -> list[str]:
    """正开着这个文件的程序名；查不到就返回空，不影响占用判断。"""
    if os.name != "nt":
        return []
    try:
        return _win_holders(path)
    except (OSError, AttributeError):
        return []


def check_excel_busy(path: Path) -> BusyResult:
    locks = [p for p in lock_files(path) if p.exists()]
    if locks:
        if os.name != "nt":
            return BusyResult("open_in_excel", "Excel 正打开这个文件，请保存并关闭后再读取")
        held = any(
            _try_open(p) in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION) for p in locks
        )
        if held:
            return BusyResult("open_in_excel", "Excel 正打开这个文件，请保存并关闭后再读取")
    code = _try_open(path)
    if code in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION):
        names = _holders(path)
        who = f"正开着它的程序：{'、'.join(names)}" if names else "没查到是哪个程序，可能是 Excel、Wind 或同步盘"
        return BusyResult(
            "locked", f"文件正被其他程序占用（{who}），请等它写完或关闭后再读取"
        )
    if code:
        return BusyResult("free", f"占用检测没有完成（Windows 错误码 {code}），按未占用处理")
    if locks:
        return BusyResult(
            "stale_lock", f"发现残留的锁文件 {locks[0].name}（Excel 异常退出留下的），不影响读取"
        )
    return BusyResult("free")


EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xls"}
