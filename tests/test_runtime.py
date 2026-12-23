import json
import os
import socket
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from workbench import launcher, runtime, shortcut


def test_stale_lock_is_cleared(isolated_env):
    # 断电或强杀留下的锁：端口上没有工作台 → 清掉
    runtime.write_lock(port=1)  # 1 号端口不会有工作台
    assert runtime.read_lock()["pid"] == os.getpid()
    assert runtime.running_instance_port() is None
    assert not runtime.lock_file().exists()


def test_garbage_lock_is_cleared(isolated_env):
    runtime.lock_file().parent.mkdir(parents=True, exist_ok=True)
    runtime.lock_file().write_text("不是 JSON", encoding="utf-8")
    assert runtime.running_instance_port() is None
    assert not runtime.lock_file().exists()


def test_clear_lock_only_own(isolated_env):
    runtime.write_lock(port=1)
    runtime.clear_lock(only_pid=os.getpid() + 1)
    assert runtime.lock_file().exists()
    runtime.clear_lock(only_pid=os.getpid())
    assert not runtime.lock_file().exists()


def test_pick_port_skips_busy():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        busy = s.getsockname()[1]
        assert runtime.pick_port(busy) != busy


def test_开着系统代理也能探活和退出(isolated_env, monkeypatch):
    """办公室电脑常设系统代理，访问本机不能绕过去，否则会把启动成功误判为失败。"""
    seen = []

    class H(BaseHTTPRequestHandler):
        def _ok(self):
            seen.append((self.command, self.path))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"app": runtime.APP_ID}).encode())

        do_GET = do_POST = _ok

        def log_message(self, *a):
            pass

    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setattr(urllib.request, "_opener", None)  # 前面的测试可能已缓存不带代理的 opener
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert runtime.probe_health(srv.server_port)
        assert launcher._request_shutdown(srv.server_port, "t")
    finally:
        srv.shutdown()
        srv.server_close()
    assert seen == [("GET", "/api/health"), ("POST", "/api/system/shutdown")]


windows_only = pytest.mark.skipif(os.name != "nt", reason="桌面图标只在 Windows 上建")


def _read_lnk(path: Path) -> list[str]:
    import pythoncom
    from win32com.shell import shell

    link = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
    )
    link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
    return [link.GetPath(0)[0], link.GetArguments(), link.GetWorkingDirectory(), link.GetIconLocation()[0]]


@windows_only
def test_桌面图标只建一次_删掉不再建_换目录会更新(isolated_env, tmp_path, monkeypatch):
    desktop = tmp_path / "我的 桌面's 한글"
    desktop.mkdir()
    lnk = desktop / shortcut.NAME
    one, two = tmp_path / "程序 一 é한", tmp_path / "程序 二"
    for d in (one, two):
        d.mkdir()

    monkeypatch.setattr(shortcut, "PROGRAM_DIR", one)
    shortcut.ensure(sys.executable, desktop)
    target, args, cwd, icon = _read_lnk(lnk)
    assert Path(target) == Path(sys.executable)
    assert args == "-m workbench start"
    assert Path(cwd) == one
    assert Path(icon) == shortcut.ICON and shortcut.ICON.is_file()

    monkeypatch.setattr(shortcut, "PROGRAM_DIR", two)
    shortcut.ensure(sys.executable, desktop)
    assert Path(_read_lnk(lnk)[2]) == two

    lnk.unlink()
    shortcut.ensure(sys.executable, desktop)
    monkeypatch.setattr(shortcut, "PROGRAM_DIR", one)
    shortcut.ensure(sys.executable, desktop)
    assert not lnk.exists()


def test_桌面图标建不成也不报错_下次再试(isolated_env, monkeypatch):
    def boom(*a, **k):
        raise OSError("公司策略禁用")

    monkeypatch.setattr(shortcut, "_save", boom)
    shortcut.ensure("pythonw.exe", Path("桌面"))
    assert not (runtime.lock_file().parent / ".desktop_icon").exists()


@windows_only
def test_没有命令行窗口时启动失败用弹窗说明(isolated_env, monkeypatch):
    import ctypes

    shown = []
    monkeypatch.delenv("WORKBENCH_NO_BROWSER", raising=False)
    monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda *a: shown.append(a[1]), raising=False)

    def busy(port):
        raise RuntimeError("端口都被占用")

    monkeypatch.setattr(launcher, "running_instance_port", lambda: None)
    monkeypatch.setattr(launcher, "pick_port", busy)
    monkeypatch.setattr(sys, "stdout", None)
    assert launcher.start() == 1
    assert "端口都被占用" in shown[0]


def test_停止时等后台进程真正退出(isolated_env, monkeypatch):
    """锁文件删掉后进程还要一会儿才退完，期间占着程序目录，紧接着更新或改名会失败。"""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
    monkeypatch.setattr(launcher, "read_lock", lambda: {"pid": p.pid, "port": 1, "token": "t"})
    monkeypatch.setattr(launcher, "probe_health", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "_request_shutdown", lambda *a: True)
    monkeypatch.setattr(launcher, "_wait_down", lambda *a: True)
    monkeypatch.setattr(launcher, "_wait_lock_cleared", lambda *a: True)
    try:
        assert launcher.stop() == 0
        if os.name == "nt":
            assert p.poll() is not None
    finally:
        p.kill()
        p.wait()
