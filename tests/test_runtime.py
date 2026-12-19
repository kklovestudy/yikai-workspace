import os
import socket

from workbench import runtime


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
