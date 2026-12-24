"""运行态：workbench.lock（单实例与残留锁识别）和端口选择。"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import IO

from workbench.env import env_dir
from workbench.utils.fileio import atomic_write_text

APP_ID = "invest-workbench"
PORT_SPAN = 20  # 默认端口被占用时本次运行最多往后顺延几个
DRAIN_TIMEOUT = 30.0  # 退出时最多等任务多久；stop 命令要等得比它长


def lock_file() -> Path:
    return env_dir() / "workbench.lock"


class LockUnreadable(RuntimeError):
    """锁文件在，但读不出来（多半被杀毒软件短暂占用）：不知道有没有实例在跑，不能当成没有。"""


def acquire_instance_lock() -> IO[bytes] | None:
    """后端进程整个生命周期持有，保证只有一个进程在写数据；被别的进程占着就返回 None。

    进程退出（包括被强杀）系统自动放掉，不会像锁文件那样残留。关闭返回的文件即放锁。"""
    env_dir().mkdir(parents=True, exist_ok=True)
    f = open(env_dir() / "instance.lock", "a+b")  # noqa: SIM115
    try:
        f.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def read_lock() -> dict | None:
    """没有锁文件或内容不是锁 → None；一直读不了 → LockUnreadable。"""
    delay = 0.05
    for attempt in range(6):  # 合计约 1.5 秒
        try:
            data = json.loads(lock_file().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and "port" in data else None
        except (FileNotFoundError, ValueError):
            return None
        except OSError as e:
            if attempt == 5:
                raise LockUnreadable(f"读不了 {lock_file()}：{e}") from e
            time.sleep(delay)
            delay *= 2
    return None


def write_lock(port: int, token: str | None = None, headless: bool = False) -> None:
    """token 只写进本机用户目录下的锁文件，供 `python -m workbench stop` 走优雅停机；
    网页拿不到这个文件，所以不削弱第 11 节的令牌防护。"""
    f = lock_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "pid": os.getpid(),
        "port": port,
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if os.name == "nt" and sys.prefix != sys.base_prefix:
        # venv 里的 python.exe 只是个外壳，真正的进程是它的子进程；外壳退出得更晚，也占着程序目录
        payload["launcher_pid"] = os.getppid()
    if token:
        payload["token"] = token
    if headless:
        payload["headless"] = True  # AI 工具用的后台实例，用户打开工作台时换成正常实例
    atomic_write_text(f, json.dumps(payload))


def clear_lock(only_pid: int | None = None) -> None:
    """only_pid 给定时只删自己写的锁，避免误删后来启动的实例的锁。"""
    if only_pid is not None:
        try:
            cur = read_lock()
        except LockUnreadable:
            return  # 核对不了是不是自己的就留着；残留的锁下次启动会清掉
        if cur and cur.get("pid") != only_pid:
            return
    try:
        lock_file().unlink()
    except FileNotFoundError:
        pass


# 访问本机一律不走系统代理：Windows 的“本地地址不走代理”不含 127.0.0.1，绕出去会探活失败
local_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe_health(port: int, timeout: float = 0.5) -> bool:
    """请求 /api/health，确认端口上跑的就是工作台。"""
    try:
        with local_opener.open(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as r:
            return r.status == 200 and json.loads(r.read()).get("app") == APP_ID
    except Exception:  # noqa: BLE001
        return False


def running_instance_port() -> int | None:
    """锁文件在且探活通过 → 返回端口；锁是断电或强杀留下的残留 → 清掉并返回 None。
    锁文件读不了时抛 LockUnreadable。"""
    lock = read_lock()
    if not lock:
        if lock_file().exists():
            clear_lock()
        return None
    port = int(lock["port"])
    if probe_health(port):
        return port
    clear_lock()
    return None


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def pick_port(preferred: int) -> int:
    """只在本次运行顺延，不改写 env.yaml（端口一变浏览器本地存储的界面偏好就丢了）。"""
    for p in range(preferred, min(preferred + PORT_SPAN, 65536)):
        if port_free(p):
            return p
    raise RuntimeError(f"端口 {preferred}–{preferred + PORT_SPAN - 1} 都被占用")
