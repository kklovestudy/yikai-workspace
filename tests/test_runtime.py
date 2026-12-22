import json
import os
import socket
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from workbench import launcher, runtime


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
