"""启动器：python -m workbench [start|serve|stop|mcp|assistant]

- start（默认，start.bat / start.sh 调用）：单实例检测 → 选端口 → 在后台拉起 serve
  （Windows 用 pythonw，不留黑框）→ 轮询 /api/health → 打开 Edge 应用窗口。
  进程退出或 60 秒内不通就把 startup.log 最后 20 行打出来，返回非 0，start.bat 会停住让人看到；
  从桌面图标打开时没有命令行窗口，改用弹窗显示。
- serve：在当前进程里运行后端（开发时直接用：python -m workbench serve --dev）。
  --headless 是投研助手触发更新时用的后台实例：不开窗口、不跑定时任务、用另一段端口，空闲 10 分钟自己退出；
  这时用户打开工作台，会先请它退出，换成正常实例。
- stop：结束锁文件里记录的后台进程（正常退出请用网页右上角“退出工作台”）。
- mcp：投研助手的查询和触发更新服务，由 Codex、WorkBuddy、Pi、Claude 等 AI 工具拉起，不用手动运行；
- assistant：查看、打开、关闭投研助手可以外发的内容（docs/tech/投研助手.md）。
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import IO

from workbench import PROGRAM_DIR, app_version, shortcut
from workbench.env import EnvError, env_dir, load_env, logs_dir
from workbench.runtime import (
    DRAIN_TIMEOUT,
    PORT_SPAN,
    LockUnreadable,
    acquire_instance_lock,
    clear_lock,
    local_opener,
    pick_port,
    probe_health,
    read_lock,
    running_instance_port,
    write_lock,
)

# 进程中途退出会立刻报错，所以这里可以放宽：第一次启动时杀毒软件扫描依赖可能要几十秒
STARTUP_TIMEOUT = 60.0
WINDOW_SIZE = "1440,900"
ALREADY_RUNNING = 3  # serve 的退出码：别的实例在跑
IDLE_EXIT = 600.0  # 后台实例没任务多久后退出


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------- serve
class _RedactHome(logging.Filter):
    """日志路径脱敏：用户目录替换成 ~（技术设计 10.4）。"""

    def __init__(self) -> None:
        super().__init__()
        home = str(Path.home())
        self._needles = {home, home.replace("\\", "/")} if len(home) > 3 else set()

    def filter(self, record: logging.LogRecord) -> bool:
        if self._needles:
            msg = record.getMessage()
            for n in self._needles:
                msg = msg.replace(n, "~")
            record.msg, record.args = msg, None
        return True


def _setup_logging(interactive: bool) -> None:
    d = logs_dir()
    d.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    redact = _RedactHome()
    file_h = logging.handlers.TimedRotatingFileHandler(
        d / "app.log", when="midnight", backupCount=14, encoding="utf-8"
    )
    file_h.setFormatter(fmt)
    file_h.addFilter(redact)
    root = logging.getLogger()
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    root.setLevel(level if level in logging.getLevelNamesMapping() else "INFO")
    root.addHandler(file_h)
    if sys.stderr is not None:
        # 前台运行时完整输出到控制台；后台（stderr 重定向到 startup.log）只留警告和错误，
        # 让启动失败的原因能在 start.bat 里打印出来，又不把 app.log 整份镜像一遍
        err_h = logging.StreamHandler(sys.stderr)
        err_h.setFormatter(fmt)
        err_h.addFilter(redact)
        err_h.setLevel(logging.NOTSET if interactive else logging.WARNING)
        root.addHandler(err_h)


def _is_headless(lock: dict | None) -> bool:
    return bool(lock and lock.get("headless"))


def _only_instance(replace_headless: bool) -> tuple[IO[bytes] | None, int | None]:
    """(单实例锁, 已在运行的端口)，保证写数据的进程只有一个。

    别的实例正在启动或收尾时等一等。replace_headless：正常启动遇到 AI 工具的后台实例，请它退出后接替
    （它可能随 AI 工具一起被结束，不能把页面挂在它上面）。"""
    deadline = time.monotonic() + DRAIN_TIMEOUT + 15
    asked = False
    while True:
        held = acquire_instance_lock()
        lock = read_lock()
        port = int(lock["port"]) if lock and probe_health(int(lock["port"])) else None
        if port and replace_headless and _is_headless(lock):
            asked = asked or _request_shutdown(port, str((lock or {}).get("token")))
        elif port:  # 旧版本的实例不拿单实例锁，仍按健康检查认
            if held:
                held.close()
            return None, port
        elif held:
            if lock:
                clear_lock()  # 拿到了单实例锁又没人应答：残留的
            return held, None
        if held:
            held.close()
        if time.monotonic() > deadline:
            raise RuntimeError("另一个工作台进程还没退出，过一会儿再试")
        time.sleep(0.5)


def serve(port: int | None, dev: bool, headless: bool = False) -> int:
    import uvicorn

    from workbench.server import create_app

    # pythonw 没有控制台时 sys.stdout / stderr 可能是 None
    if sys.stdout is None or sys.stderr is None:
        logs_dir().mkdir(parents=True, exist_ok=True)
        sink = open(logs_dir() / "startup.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or sink
        sys.stderr = sys.stderr or sink

    interactive = bool(getattr(sys.stderr, "isatty", lambda: False)())
    _setup_logging(interactive)
    log = logging.getLogger("workbench")

    held = None
    try:
        if not dev:
            held, other = _only_instance(replace_headless=not headless)
            if other:
                print(f"工作台已在运行：http://127.0.0.1:{other}", file=sys.stderr)
                return ALREADY_RUNNING
        if port is None:
            # 后台实例让开默认端口那一段：正常实例换了端口会丢浏览器里的界面偏好
            port = pick_port(load_env().port + (PORT_SPAN if headless else 0))
        token = secrets.token_urlsafe(32)
        server: uvicorn.Server | None = None

        def request_shutdown() -> None:
            log.info("收到退出请求")
            if server is not None:
                server.should_exit = True

        app = create_app(port=port, dev=dev, token=token, request_shutdown=request_shutdown,
                         kb_watch=not headless, idle_exit=IDLE_EXIT if headless else None)
    except (EnvError, RuntimeError) as e:
        print(f"启动失败：{e}", file=sys.stderr)
        return 2

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_config=None,
        access_log=False,
        server_header=False,
        date_header=False,
        timeout_graceful_shutdown=5,
    )
    server = _make_server(config, port=port, token=token, headless=headless)
    log.info("工作台 %s 启动于 http://127.0.0.1:%s（开发模式=%s）", app_version(), port, dev)
    try:
        server.run()
    finally:
        clear_lock(only_pid=os.getpid())
        log.info("工作台已退出")
        if held:
            held.close()
    return 0


def _make_server(config, port: int, token: str, headless: bool = False):
    """端口真正绑定成功后才写 workbench.lock，避免还没监听就被另一次启动当成残留锁。"""
    import uvicorn

    class LockingServer(uvicorn.Server):
        async def startup(self, sockets=None):  # type: ignore[override]
            await super().startup(sockets=sockets)
            if self.started and not self.should_exit:
                write_lock(port, token, headless)

    return LockingServer(config)


# ---------------------------------------------------------------- start
def spawn_server(args: list[str], log_path: Path, mode: str = "w") -> subprocess.Popen:
    """在后台拉起 serve，脱离当前进程；标准输出写进 log_path，不占调用方的输入输出。"""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, mode, encoding="utf-8") as out:
        return subprocess.Popen(
            [_background_python(), "-m", "workbench", "serve", *args],
            cwd=PROGRAM_DIR,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            close_fds=True,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
            **_detach_kwargs(),
        )


def _find_edge() -> str | None:
    if os.name != "nt":
        return None
    candidates = [shutil.which("msedge")]
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            candidates.append(str(Path(base) / "Microsoft/Edge/Application/msedge.exe"))
    return next((c for c in candidates if c and Path(c).is_file()), None)


def open_window(port: int) -> None:
    url = f"http://127.0.0.1:{port}/"
    if _truthy("WORKBENCH_NO_BROWSER"):
        return
    edge = _find_edge()
    if edge:
        args = [edge, f"--app={url}"]
        marker = env_dir() / ".window_initialized"
        if not marker.exists():
            # 只在第一次指定窗口大小，之后由 Edge 记住用户调整过的大小
            args.append(f"--window-size={WINDOW_SIZE}")
        try:
            subprocess.Popen(args, close_fds=True, **_detach_kwargs())
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
            return
        except OSError:
            pass  # 公司策略禁用等情况，退回默认浏览器
    webbrowser.open(url)


def _detach_kwargs() -> dict:
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        return {"creationflags": flags}
    return {"start_new_session": True}


def _background_python() -> str:
    exe = Path(sys.executable)
    if os.name == "nt":
        w = exe.with_name("pythonw.exe")
        if w.is_file():
            return str(w)
    return str(exe)


def _tail(path: Path, n: int = 20) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "（没有找到启动日志）"
    return "\n".join(lines[-n:]) or "（启动日志为空）"


def _fail(message: str) -> int:
    """启动失败：有命令行窗口就打印，从桌面图标（pythonw）打开时弹窗，不能双击后什么都没发生。"""
    print(message)
    if os.name == "nt" and sys.stdout is None and not _truthy("WORKBENCH_NO_BROWSER"):
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "投研工作台没能启动", 0x10)  # type: ignore[attr-defined]
    return 1


def start(no_browser: bool = False) -> int:
    if no_browser:
        os.environ["WORKBENCH_NO_BROWSER"] = "1"
    try:
        running = running_instance_port()
    except LockUnreadable as e:
        return _fail(f"启动失败：{e}。过一会儿再试。")
    if running and not _is_headless(read_lock()):
        print(f"工作台已在运行，打开窗口：http://127.0.0.1:{running}/")
        open_window(running)
        return 0

    try:
        env = load_env()
    except EnvError as e:
        return _fail(f"启动失败：{e}")
    try:
        port = pick_port(env.port)
    except RuntimeError as e:
        return _fail(f"启动失败：{e}。请关掉占用端口的程序，或在 {env_dir() / 'env.yaml'} 里改 port。")
    if port != env.port:
        print(f"默认端口 {env.port} 被占用，本次改用 {port}（不影响下次）")

    startup_log = logs_dir() / "startup.log"
    print(f"正在启动工作台 {app_version()} …")
    proc = spawn_server(["--port", str(port)], startup_log)

    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if probe_health(port):
            print(f"已启动：http://127.0.0.1:{port}/")
            print("如果没有弹出窗口，把上面的地址复制到浏览器打开。")
            open_window(port)
            if os.name == "nt" and not _truthy("WORKBENCH_NO_BROWSER"):
                shortcut.ensure(_background_python())
            return 0
        if proc.poll() is not None:
            # AI 工具刚好也在后台拉起了一个：打开它
            if proc.returncode == ALREADY_RUNNING and (other := running_instance_port()):
                open_window(other)
                return 0
            break
        time.sleep(0.25)

    code = proc.poll()
    why = f"后台进程已退出，代码 {code}" if code is not None else f"等了 {STARTUP_TIMEOUT:.0f} 秒没有响应"
    if code is None:
        proc.terminate()
    line = "-" * 60
    return _fail(
        f"\n工作台没能启动（端口 {port}，{why}）。启动日志最后 20 行：\n"
        f"{line}\n{_tail(startup_log)}\n{line}\n"
        f"完整日志：{startup_log}\n应用日志：{logs_dir() / 'app.log'}\n"
        "如果刚更新过程序，请双击程序目录里的 start.bat 启动一次。"
    )


# ---------------------------------------------------------------- stop
def _request_shutdown(port: int, token: str) -> bool:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/system/shutdown",
        data=b"{}",
        method="POST",
        headers={"Content-Type": "application/json", "X-Workbench-Token": token},
    )
    try:
        with local_opener.open(req, timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _wait_down(port: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not probe_health(port, timeout=0.25):
            return True
        time.sleep(0.25)
    return False


def _wait_lock_cleared(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            lock = read_lock()
            if not lock or int(lock.get("pid", 0)) != pid:
                return True
        except LockUnreadable:
            pass  # 读不了不代表已经删掉
        time.sleep(0.2)
    return False


def _process_handles(pids: list[int]) -> list[int]:
    """先拿到句柄再发停机请求，免得进程退出后编号被别的程序用掉。只有 Windows 上正在运行的程序会占住目录。"""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    k32.OpenProcess.restype = wintypes.HANDLE
    synchronize = 0x00100000
    return [h for h in (k32.OpenProcess(synchronize, False, pid) for pid in pids if pid) if h]


def _wait_exited(handles: list[int], seconds: float) -> None:
    if not handles:
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    deadline = time.monotonic() + seconds
    for h in handles:
        k32.WaitForSingleObject(wintypes.HANDLE(h), max(0, int((deadline - time.monotonic()) * 1000)))
        k32.CloseHandle(wintypes.HANDLE(h))


def stop() -> int:
    """先走和“退出工作台”按钮相同的优雅停机；超时才强制结束进程。"""
    try:
        lock = read_lock()
    except LockUnreadable as e:
        print(f"无法确认工作台是否在运行，没有做任何操作。{e}。过一会儿再试，或在网页右上角“退出工作台”。")
        return 1
    if not lock:
        print("工作台没有在运行")
        return 0
    pid, port = int(lock.get("pid", 0)), int(lock["port"])
    if not probe_health(port):
        clear_lock()
        print("清理了残留的锁文件")
        return 0
    token = lock.get("token")
    handles = _process_handles([pid, int(lock.get("launcher_pid", 0))])
    # 端口关闭后服务进程还要跑完停机收尾（结束后台线程、取消任务），最后才删 workbench.lock；
    # 等它删掉再返回，否则紧接着的启动或检查会看到还没删的锁。超时就按没能正常退出处理。
    # 端口要等任务收完才关（最多 DRAIN_TIMEOUT），等得短了会在写数据的半途强杀进程
    if (token and _request_shutdown(port, token) and _wait_down(port, DRAIN_TIMEOUT + 10)
            and _wait_lock_cleared(pid, 15)):
        _wait_exited(handles, 10)  # 进程退完才放开程序目录，之后才能更新或改名
        print("工作台已退出")
        return 0
    print("没能正常退出，强制结束进程")
    try:
        os.kill(pid, signal.SIGTERM)  # Windows 上等同 TerminateProcess
    except OSError as e:
        print(f"结束进程 {pid} 失败：{e}")
        return 1
    _wait_down(port, 10)
    _wait_exited(handles, 10)
    clear_lock()
    print("工作台已退出")
    return 0


# ---------------------------------------------------------------- 投研助手
def assistant(action: str, only: list[str] | None, update: str | None = None) -> int:
    from workbench.modules.assistant import scope

    try:
        load_env()  # 配置文件有误时先报出位置和原因
        if action == "on":
            scope.set_allowed(set(only or scope.SCOPES))
        elif action == "off":
            scope.set_allowed(set())
            scope.set_update(False)
        if update:
            scope.set_update(update == "on")
        on = scope.allowed()
        updating = scope.update_allowed()
    except EnvError as e:
        print(e)
        return 1
    print("投研助手可以把下列内容发给云端模型：" if on else "投研助手已关闭，不会发送任何内容。")
    for k, label in scope.SCOPES.items():
        print(f"  [{'开' if k in on else '关'}] {k}：{label}")
    print(f"  [{'开' if updating else '关'}] 触发更新：{'开' if updating else '关'}（{scope.UPDATE_LABEL}）")
    print(f"每次查询的记录：{logs_dir() / scope.LOG_FILE}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    p = argparse.ArgumentParser(prog="python -m workbench", description="个人投研工作台")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("start", help="后台启动并打开窗口（默认）")
    s.add_argument("--no-browser", action="store_true", help="只启动后端，不打开窗口")
    v = sub.add_parser("serve", help="在前台运行后端")
    v.add_argument("--port", type=int, default=None)
    v.add_argument("--dev", action="store_true", help="开发模式：放行 Vite 开发服务器")
    v.add_argument("--headless", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("stop", help="结束后台运行的工作台")
    sub.add_parser("mcp", help="投研助手的查询和触发更新服务（由 AI 工具拉起）")
    a = sub.add_parser("assistant", help="查看或开关投研助手可以外发的内容")
    a.add_argument("action", nargs="?", choices=["status", "on", "off"], default="status")
    a.add_argument("--only", nargs="+", choices=["notes", "filings"], help="和 on 一起用：只开放这几类，其余关闭")
    a.add_argument("--update", choices=["on", "off"], help="单独开关“让 AI 工具触发更新”")
    args = p.parse_args(argv)

    if args.cmd == "mcp":
        from workbench.modules.assistant.server import build

        build().run("stdio")
        return 0
    if args.cmd == "assistant":
        return assistant(args.action, args.only, args.update)
    if args.cmd == "serve":
        return serve(args.port, dev=args.dev or _truthy("WORKBENCH_DEV"), headless=args.headless)
    if args.cmd == "stop":
        return stop()
    return start(no_browser=getattr(args, "no_browser", False))
