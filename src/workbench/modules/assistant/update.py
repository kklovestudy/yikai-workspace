"""让 AI 工具触发本机更新：行情与汇率取数、扫描研究知识库。

写数据的进程只有工作台后端一个。它开着就交给它跑；关着就先在后台把它拉起来（不开窗口，
serve --headless），走同一套任务框架：同一任务不会跑两份，运行记录在任务中心看得到。
有的 AI 工具退出时会连它拉起的子进程一起结束（Windows 作业对象，脱离不了），所以后台实例可能
半途没了：没生效的暂存数据下次启动会清掉，当前数据不受影响。
只开放下面两类任务，会写财务数据库的任务不在其中。

返回给 AI 工具的只有状态、时间和固定的几句说明，不带任务摘要和报错原文
（里面可能有证券代码、家数和本机路径）。
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from workbench import runtime
from workbench.env import logs_dir
from workbench.launcher import ALREADY_RUNNING, spawn_server
from workbench.modules.assistant import scope
from workbench.modules.assistant.scope import AssistantError
from workbench.state import AppState
from workbench.tasks.manager import read_history
from workbench.workspace import runtime_dir

TARGETS = {"notes": ("kb.scan", "研究知识库"), "market": ("mkt.fetch", "行情与汇率")}
WAIT = 45.0  # 一次调用最多等这么久：有的工具 60 秒就判超时
ACTIVE = ("queued", "running")
# 这些失败原因是程序里写死的文字，不带数据，可以原样给出
_SAFE_REASONS = (
    "登记的 Obsidian 库都打不开，编目没有更新",
    "登记的 Obsidian 库都读不到内容，编目没有更新，当前数据不变",
    "本机没有登记 Obsidian 库",
    "行情与汇率都没有取到，保留上次数据",
    "没有要取数的证券",
    "还没有打开工作区",
    "工作台正在退出",
)
# 任务摘要里出现左边的字样时，给 AI 工具右边这句
_NOTES = (
    ("取数失败、保留旧数据", "有个别证券没取到，保留旧数据"),
    ("没补上", "有个别证券中间缺的日线没补上，下次再试"),
    ("没有当日估值", "有个别证券没有当日估值"),
    ("中间价取数失败", "汇率中间价没取到"),
    ("日线新增 0 行", "日线没有新增"),
    ("库读不到", "有的库读不到，沿用上次内容"),
)
_lock = threading.Lock()  # 同一个 AI 工具并发调两次时只拉起一个进程


# ---------------------------------------------------------------- 和后端通话
def _connect() -> tuple[int, str] | None:
    """正在运行的工作台的 (端口, 令牌)；没在运行返回 None。"""
    try:
        lock = runtime.read_lock()
    except runtime.LockUnreadable as e:
        raise AssistantError("暂时读不出工作台是否在运行，过一会儿再试") from e
    if not lock or not lock.get("token") or not runtime.probe_health(int(lock["port"]), timeout=2.0):
        return None
    return int(lock["port"]), lock["token"]


def _spawn():
    return spawn_server(["--headless"], logs_dir() / "headless.log", mode="a")


def _ensure_server(deadline: float) -> tuple[int, str]:
    with _lock:
        if found := _connect():
            return found
        try:
            proc = _spawn()
        except OSError as e:
            raise AssistantError("工作台在后台没能启动，请用户手动打开工作台看原因") from e
        while time.monotonic() < deadline:
            if found := _connect():
                return found
            if proc.poll() not in (None, ALREADY_RUNNING):
                raise AssistantError("工作台在后台没能启动，请用户手动打开工作台看原因")
            time.sleep(0.25)
    raise AssistantError("工作台还在启动，过一两分钟再调一次")


def _http(server: tuple[int, str], path: str, post: bool = False) -> tuple[int, Any]:
    port, token = server
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if post:
        req.data, req.method = b"{}", "POST"
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Workbench-Token", token)
    try:
        with runtime.local_opener.open(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {}
    except (OSError, ValueError) as e:
        raise AssistantError("和工作台的连接断了，过一会儿用 update_status 查结果") from e


# ---------------------------------------------------------------- 结果只留状态
def _reason(message: str) -> str:
    if message.startswith("本机没有可用的数据源：obsidian"):
        return "本机没有可用的 Obsidian 库（没登记，或库文件夹已经不在）"
    if message.startswith(_SAFE_REASONS):
        return message
    return "没有成功，原因看工作台任务中心的日志"


def _row(target: str, run: dict[str, Any] | None, state: str = "", note: str = "") -> dict[str, Any]:
    run = run or {}
    status = run.get("status", "")
    if not state:
        if status in ACTIVE:
            state = "running"
        elif status == "succeeded":
            # 没写出新版本就是没有新数据
            state = "done" if run.get("datasets") else "no_new_data"
            summary = run.get("summary") or ""
            note = "；".join(text for key, text in _NOTES if key in summary)
        elif status == "failed":
            state, note = "failed", _reason(run.get("message") or "")
        elif status == "awaiting_confirm":
            state, note = status, "数据核对有疑问，要用户到工作台任务中心确认或放弃；确认前不生效"
        else:
            state = status
    return {"target": target, "label": TARGETS[target][1], "state": state, "run_id": run.get("id"),
            "started_at": run.get("started_at") or run.get("created_at"), "finished_at": run.get("finished_at"),
            "note": note}


def _start(server: tuple[int, str], target: str) -> tuple[dict[str, Any] | None, str]:
    """(这次或正在进行的运行, 起不来的原因)。"""
    task = TARGETS[target][0]
    code, body = _http(server, f"/api/tasks/{task}/run", post=True)
    if code == 202:
        return body, ""
    if code == 409:  # 多半是已经有一份在排队、运行或等确认
        _, overview = _http(server, "/api/tasks?limit=200")
        active = next((t["active_run"] for t in overview["types"] if t["type"] == task), None)
        if active:
            return _http(server, f"/api/tasks/runs/{active}")[1], ""
    return None, _reason(str(body.get("detail") or ""))


def _wait(server: tuple[int, str], run: dict[str, Any], deadline: float) -> dict[str, Any]:
    while run["status"] in ACTIVE and time.monotonic() < deadline:
        time.sleep(0.2)
        code, body = _http(server, f"/api/tasks/runs/{run['id']}")
        if code != 200:
            break
        run = body
    return run


def _out(data: Any) -> dict[str, Any]:
    return {"data": data, "sources": ["工作台任务记录"], "warnings": []}


# ---------------------------------------------------------------- 工具
def start_update(target: str = "all") -> dict[str, Any]:
    """target：notes 扫描 Obsidian 库，market 取行情和汇率，all 两个都做（先笔记，覆盖公司才是最新的）。"""
    scope.require_update()
    if target != "all" and target not in TARGETS:
        raise AssistantError(f"target 只能是 all、{'、'.join(TARGETS)}")
    if not AppState().current_workspace():
        raise AssistantError("工作台还没有打开工作区，或工作区读不出来")
    deadline = time.monotonic() + WAIT
    server = _ensure_server(deadline)
    rows = []
    for name in TARGETS if target == "all" else [target]:
        run, why = _start(server, name)
        rows.append(_row(name, _wait(server, run, deadline)) if run else _row(name, None, "failed", why))
    return _out({"results": rows})


def update_status() -> dict[str, Any]:
    """两类更新最近一次运行的状态和上次成功时间。只查，不启动任何东西。"""
    scope.require_update()
    server = _connect()
    if server:
        runs = _http(server, "/api/tasks?limit=200")[1]["runs"]
    else:
        ws = AppState().current_workspace()
        runs = [r.model_dump() for r in read_history(runtime_dir(ws[1]) / "logs", 200)] if ws else []
        runs.sort(key=lambda r: r["created_at"], reverse=True)
    rows = []
    for name, (task, _) in TARGETS.items():
        # 个股页的临时拉取只取几只，不算一次更新
        mine = [r for r in runs if r["task"] == task and not r["params"].get("codes")]
        row = _row(name, mine[0]) if mine else _row(name, None, "never", "最近两个月没有运行记录")
        row["last_success_at"] = next((r["finished_at"] for r in mine if r["status"] == "succeeded"), None)
        rows.append(row)
    return _out({"workbench_running": server is not None, "results": rows})
