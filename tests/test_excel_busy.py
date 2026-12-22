"""Excel 占用检测：~$ 锁文件 + Windows 只读句柄试开。Windows 上的用例在 CI 的 windows 任务里真跑。"""

import os
import sys

import pytest

from workbench.sources import excel
from workbench.sources.excel import check_excel_busy, lock_files
from workbench.state import _probe_path

win_only = pytest.mark.skipif(sys.platform != "win32", reason="句柄共享方式只在 Windows 上有意义")


@pytest.fixture
def xlsx(tmp_path):
    p = tmp_path / "database01.xlsx"
    p.write_bytes(b"PK\x03\x04 fake")
    return p


def test_free(xlsx):
    assert check_excel_busy(xlsx).state == "free"


def test_lock_file_names(xlsx):
    names = [p.name for p in lock_files(xlsx)]
    assert "~$database01.xlsx" in names and "~$tabase01.xlsx" in names


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 上会再判断锁文件是否残留")
def test_lock_file_means_open_elsewhere(xlsx):
    (xlsx.parent / "~$database01.xlsx").write_bytes(b"owner")
    r = check_excel_busy(xlsx)
    assert r.busy and r.state == "open_in_excel" and "保存并关闭" in r.detail


def test_share_violation_reported(xlsx, monkeypatch):
    monkeypatch.setattr(excel, "_try_open", lambda p: excel.ERROR_SHARING_VIOLATION)
    r = check_excel_busy(xlsx)
    assert r.state == "locked" and r.busy


def test_locked_message_names_the_program(xlsx, monkeypatch):
    monkeypatch.setattr(excel, "_try_open", lambda p: excel.ERROR_SHARING_VIOLATION)
    monkeypatch.setattr(excel, "_holders", lambda p: ["某同步盘"])
    assert "某同步盘" in check_excel_busy(xlsx).detail
    monkeypatch.setattr(excel, "_holders", lambda p: [])
    assert "没查到是哪个程序" in check_excel_busy(xlsx).detail


def test_stale_lock_on_windows_logic(xlsx, monkeypatch):
    """模拟 Windows：锁文件在但没人持有，主文件也能独占打开 → 残留锁，不阻断。"""
    (xlsx.parent / "~$database01.xlsx").write_bytes(b"owner")
    monkeypatch.setattr(excel.os, "name", "nt")
    monkeypatch.setattr(excel, "_try_open", lambda p: 0)
    r = check_excel_busy(xlsx)
    assert r.state == "stale_lock" and not r.busy


def test_held_lock_on_windows_logic(xlsx, monkeypatch):
    lock = xlsx.parent / "~$database01.xlsx"
    lock.write_bytes(b"owner")
    monkeypatch.setattr(excel.os, "name", "nt")
    monkeypatch.setattr(
        excel, "_try_open", lambda p: excel.ERROR_SHARING_VIOLATION if p == lock else 0
    )
    assert check_excel_busy(xlsx).state == "open_in_excel"


def test_probe_path_reports_busy(xlsx, monkeypatch):
    monkeypatch.setattr(excel, "_try_open", lambda p: excel.ERROR_SHARING_VIOLATION)
    r = _probe_path(str(xlsx), "file")
    assert r["state"] == "busy" and "占用" in r["detail"]


def test_probe_path_ignores_non_excel(tmp_path, monkeypatch):
    f = tmp_path / "finance.duckdb"
    f.write_bytes(b"x")
    monkeypatch.setattr(excel, "_try_open", lambda p: excel.ERROR_SHARING_VIOLATION)
    assert _probe_path(str(f), "file")["state"] == "ok"


# ---- 真实 Windows 句柄
def _win_hold(path, access, share):
    """用指定的访问权限和共享方式打开并持有，返回关闭函数。"""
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
    h = k32.CreateFileW(str(path), access, share, None, 3, 0x80, None)
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    return lambda: k32.CloseHandle(h)


READ, WRITE, DELETE = 0x80000000, 0x40000000, 0x00010000
SHARE_NONE, SHARE_READ, SHARE_ALL = 0, 1, 7


@win_only
@pytest.mark.parametrize("access", [READ, READ | DELETE])
def test_windows_readers_do_not_block(xlsx, access):
    """同步盘上传、杀毒、索引，或工作台自己在读：都只是读，不能报“被占用”。"""
    close = _win_hold(xlsx, access, SHARE_ALL)
    try:
        assert check_excel_busy(xlsx).state == "free"
    finally:
        close()


@win_only
def test_windows_concurrent_probe_does_not_block(xlsx):
    """页面轮询状态和任务检查可能同时探测同一个文件，互相不能误报。"""
    close = _win_hold(xlsx, READ, SHARE_READ)
    try:
        assert check_excel_busy(xlsx).state == "free"
    finally:
        close()


@win_only
@pytest.mark.parametrize(
    ("access", "share"),
    [(READ | WRITE, SHARE_READ), (READ | WRITE, SHARE_ALL), (READ, SHARE_NONE)],
)
def test_windows_writer_or_exclusive_is_detected(xlsx, access, share):
    """有写权限的（Excel 编辑、同步盘正在写）和独占的仍然要拦下。"""
    close = _win_hold(xlsx, access, share)
    try:
        assert check_excel_busy(xlsx).state == "locked"
    finally:
        close()
    assert check_excel_busy(xlsx).state == "free"


@win_only
def test_windows_holders_finds_this_process(xlsx):
    assert excel._holders(xlsx) == []
    close = _win_hold(xlsx, READ | WRITE, SHARE_ALL)
    try:
        assert excel._holders(xlsx)  # 就是正在跑测试的 Python
    finally:
        close()


@win_only
def test_windows_held_lock_file_means_excel(xlsx):
    lock = xlsx.parent / "~$database01.xlsx"
    lock.write_bytes(b"owner")
    close = _win_hold(lock, READ | WRITE, SHARE_READ)
    try:
        assert check_excel_busy(xlsx).state == "open_in_excel"
    finally:
        close()
    assert check_excel_busy(xlsx).state == "stale_lock"


@win_only
def test_windows_probe_does_not_modify(xlsx):
    before = os.stat(xlsx)
    check_excel_busy(xlsx)
    after = os.stat(xlsx)
    assert (before.st_mtime_ns, before.st_size) == (after.st_mtime_ns, after.st_size)
