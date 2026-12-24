"""FastAPI 入口：一个进程同时提供 /api 和前端静态文件，只监听 127.0.0.1。"""

from __future__ import annotations

import html
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from workbench import PROGRAM_DIR, app_version
from workbench.api import assistant as assistant_api
from workbench.api import board as board_api
from workbench.api import config as config_api
from workbench.api import datasets as datasets_api
from workbench.api import docs as docs_api
from workbench.api import events as events_api
from workbench.api import fin as fin_api
from workbench.api import home as home_api
from workbench.api import kb as kb_api
from workbench.api import mkt as mkt_api
from workbench.api import os as os_api
from workbench.api import quant as quant_api
from workbench.api import system as system_api
from workbench.api import tasks as tasks_api
from workbench.events import EventBus
from workbench.security import LocalOnlyMiddleware, SecurityPolicy
from workbench.state import AppState
from workbench.tasks import TaskDef, TaskManager
from workbench.workspace import runtime_dir

TOKEN_META = '<meta name="workbench-token" content="{}">'

_NOT_BUILT = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<title>个人投研工作台</title>
<body style="font:15px/1.6 'Microsoft YaHei',sans-serif;max-width:640px;margin:60px auto">
<h2>前端还没有构建</h2>
<p>后端已经在运行（<a href="/api/system/status">/api/system/status</a>），
但没找到 <code>{dist}</code>。</p>
<p>开发机：在 <code>frontend/</code> 下运行 <code>npm install</code> 和 <code>npm run build</code>；
使用机：请用发行包，里面已带构建好的前端。</p></body></html>"""


def _exit_when_idle(app: FastAPI, idle: float, stop: threading.Event) -> None:
    """后台实例（serve --headless）：没有任务在跑超过 idle 秒就退出。"""
    last = time.monotonic()
    while not stop.wait(min(30.0, idle / 4)):
        if app.state.tasks.busy():
            last = time.monotonic()
        elif time.monotonic() - last >= idle:
            logging.getLogger(__name__).info("后台实例空闲，自动退出")
            app.state.request_shutdown()
            return


def frontend_dist() -> Path:
    override = os.environ.get("WORKBENCH_FRONTEND_DIST")
    return Path(override) if override else PROGRAM_DIR / "frontend" / "dist"


def create_app(
    port: int,
    dev: bool = False,
    token: str | None = None,
    request_shutdown: Callable[[], None] | None = None,
    registry: dict[str, TaskDef] | None = None,
    kb_watch: bool = True,
    mkt_auto: bool | None = None,
    idle_exit: float | None = None,
) -> FastAPI:
    mkt_auto = kb_watch if mkt_auto is None else mkt_auto

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # 启动时就恢复上次留下的等待确认运行、清理半成品，不等第一次访问数据集
        try:
            app.state.tasks.store()
        except Exception:
            logging.getLogger(__name__).exception("启动恢复失败")
        # 研究知识库：启动后比对一次，之后每 10 分钟比对一次，有变化才扫描（技术设计 6.4）
        watcher = None
        if kb_watch:
            from workbench.modules.kb.watch import KbWatcher

            watcher = KbWatcher(state, app.state.tasks)
            watcher.start()
        # 财务数据库：换了新的一份时自动生成网页数据（技术设计 6.3）
        db_watcher = None
        if kb_watch:
            from workbench.modules.wb.watch import DbWatcher

            db_watcher = DbWatcher(state, app.state.tasks)
            db_watcher.start()
        # 行情取数：启动后补跑，之后每 10 分钟看是否到了新的应取数日（技术设计 6.5）
        sched = None
        if mkt_auto:
            from workbench.modules.mkt.schedule import MktScheduler

            sched = MktScheduler(state, app.state.tasks)
            sched.start()
        stopping = threading.Event()
        if idle_exit:
            threading.Thread(target=_exit_when_idle, args=(app, idle_exit, stopping),
                             name="idle-exit", daemon=True).start()
        yield
        stopping.set()
        if watcher:
            watcher.stop()
        if db_watcher:
            db_watcher.stop()
        if sched:
            sched.stop()
        # uvicorn 退出时：取消还在跑的任务（等待确认的保留到下次启动），结束 SSE 连接
        app.state.tasks.shutdown(timeout=10)
        app.state.bus.close()

    app = FastAPI(
        title="个人投研工作台",
        version=app_version(),
        docs_url="/api/swagger" if dev else None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    policy = SecurityPolicy(port=port, token=token or secrets.token_urlsafe(32), dev=dev)
    app.state.policy = policy
    state = AppState()
    app.state.wb = state
    app.state.request_shutdown = request_shutdown or (lambda: None)
    app.state.bus = bus = EventBus()
    app.state.sse_heartbeat = 15.0
    if registry is None:
        from workbench.tasks.builtin import REGISTRY as registry
    app.state.tasks = TaskManager(
        bus,
        registry,
        workspace=state.current_workspace,
        logs_dir=lambda wid: runtime_dir(wid) / "logs",
        source_path=state.source_path,
        source_ok=state.source_usable,
        source_names=state.source_names,
    )

    # 中间件后加的先执行：先查 Host / 令牌，再压缩
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(LocalOnlyMiddleware, policy=policy)

    app.include_router(system_api.router)
    app.include_router(config_api.router)
    app.include_router(os_api.router)
    app.include_router(datasets_api.router)
    app.include_router(board_api.router)
    app.include_router(fin_api.router)
    app.include_router(kb_api.router)
    app.include_router(mkt_api.router)
    app.include_router(quant_api.router)
    app.include_router(docs_api.router)
    app.include_router(home_api.router)
    app.include_router(assistant_api.router)
    app.include_router(tasks_api.router)
    app.include_router(events_api.router)

    if dev:

        @app.get("/api/dev/token", include_in_schema=False)
        def dev_token() -> dict:
            # 只在 WORKBENCH_DEV=1 时存在：Vite 托管的页面拿不到注入的令牌
            return {"token": policy.token}

    _mount_frontend(app, policy)
    return app


def _mount_frontend(app: FastAPI, policy: SecurityPolicy) -> None:
    dist = frontend_dist()
    index = dist / "index.html"

    def render_index() -> HTMLResponse:
        if not index.is_file():
            return HTMLResponse(_NOT_BUILT.format(dist=html.escape(str(dist))), status_code=503)
        text = index.read_text(encoding="utf-8")
        meta = TOKEN_META.format(html.escape(policy.token, quote=True))
        text = text.replace("<head>", "<head>\n    " + meta, 1)
        # 令牌每次启动都变，index.html 不能被缓存
        return HTMLResponse(text, headers={"Cache-Control": "no-store"})

    app.add_api_route("/", render_index, methods=["GET"], include_in_schema=False)
    app.add_api_route("/index.html", render_index, methods=["GET"], include_in_schema=False)

    @app.api_route(
        "/api/{rest:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse({"detail": f"接口不存在：/api/{rest}"}, status_code=404)

    # check_dir=False：后端先启动、之后才构建前端时，/assets 也能直接取到，不用重启
    app.mount("/", StaticFiles(directory=dist, check_dir=False), name="frontend")
