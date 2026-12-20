"""Excel 占用检测：~$ 锁文件 + Windows 只读不共享句柄。Windows 上的用例在 CI 的 windows 任务里真跑。"""

import os
import sys

import pytest

from workbench.sources import excel
from workbench.sources.excel import check_excel_busy, lock_files
from workbench.state import _probe_path

win_only = pytest.mark.skipif(sys.platform != "win32", reason="只读不共享句柄只在 Windows 上有意义")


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
    monkeypatch.setattr(excel, "_try_exclusive", lambda p: excel.ERROR_SHARING_VIOLATION)
    r = check_excel_busy(xlsx)
    assert r.state == "locked" and r.busy


def test_stale_lock_on_windows_logic(xlsx, monkeypatch):
    """模拟 Windows：锁文件在但没人持有，主文件也能独占打开 → 残留锁，不阻断。"""
    (xlsx.parent / "~$database01.xlsx").write_bytes(b"owner")
    monkeypatch.setattr(excel.os, "name", "nt")
    monkeypatch.setattr(excel, "_try_exclusive", lambda p: 0)
    r = check_excel_busy(xlsx)
    assert r.state == "stale_lock" and not r.busy


def test_held_lock_on_windows_logic(xlsx, monkeypatch):
    lock = xlsx.parent / "~$database01.xlsx"
    lock.write_bytes(b"owner")
    monkeypatch.setattr(excel.os, "name", "nt")
    monkeypatch.setattr(
        excel, "_try_exclusive", lambda p: excel.ERROR_SHARING_VIOLATION if p == lock else 0
    )
    assert check_excel_busy(xlsx).state == "open_in_excel"


def test_probe_path_reports_busy(xlsx, monkeypatch):
    monkeypatch.setattr(excel, "_try_exclusive", lambda p: excel.ERROR_SHARING_VIOLATION)
    r = _probe_path(str(xlsx), "file")
    assert r["state"] == "busy" and "占用" in r["detail"]


def test_probe_path_ignores_non_excel(tmp_path, monkeypatch):
    f = tmp_path / "finance.duckdb"
    f.write_bytes(b"x")
    monkeypatch.setattr(excel, "_try_exclusive", lambda p: excel.ERROR_SHARING_VIOLATION)
    assert _probe_path(str(f), "file")["state"] == "ok"


# ---- 真实 Windows 句柄
@win_only
def test_windows_open_handle_is_detected(xlsx):
    with open(xlsx, "rb"):  # Python 的 open 允许共享读写；我们的探测要求独占，必然失败
        assert check_excel_busy(xlsx).state == "locked"
    assert check_excel_busy(xlsx).state == "free"


@win_only
def test_windows_held_lock_file_means_excel(xlsx):
    lock = xlsx.parent / "~$database01.xlsx"
    lock.write_bytes(b"owner")
    with open(lock, "rb"):
        assert check_excel_busy(xlsx).state == "open_in_excel"
    assert check_excel_busy(xlsx).state == "stale_lock"


@win_only
def test_windows_probe_does_not_modify(xlsx):
    before = os.stat(xlsx)
    check_excel_busy(xlsx)
    after = os.stat(xlsx)
    assert (before.st_mtime_ns, before.st_size) == (after.st_mtime_ns, after.st_size)
