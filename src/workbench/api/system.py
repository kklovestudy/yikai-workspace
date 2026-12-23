"""系统接口：探活、状态、应用可用级别、退出。"""

from __future__ import annotations

import os
import threading

from fastapi import APIRouter, Request
from pydantic import BaseModel

from workbench import PROGRAM_DIR, app_version
from workbench.api.deps import StateDep
from workbench.apps import AppStatus, app_statuses
from workbench.env import env_dir
from workbench.runtime import APP_ID, DRAIN_TIMEOUT
from workbench.state import SourceStatus

router = APIRouter(prefix="/api")


class WorkspaceInfo(BaseModel):
    path: str
    workspace_id: str
    name: str


class SystemStatus(BaseModel):
    version: str
    program_dir: str
    env_dir: str
    port: int
    dev: bool
    workspace: WorkspaceInfo | None
    workspace_error: str | None
    sources: list[SourceStatus]
    apps: list[AppStatus]


@router.get("/health")
def health() -> dict:
    return {"ok": True, "app": APP_ID, "pid": os.getpid()}


@router.get("/system/status", response_model=SystemStatus)
def system_status(request: Request, st: StateDep) -> SystemStatus:
    ws, ws_error, sources = st.snapshot()
    return SystemStatus(
        version=app_version(),
        program_dir=str(PROGRAM_DIR),
        env_dir=str(env_dir()),
        port=request.app.state.policy.port,
        dev=request.app.state.policy.dev,
        workspace=(
            WorkspaceInfo(
                path=str(ws.path), workspace_id=ws.config.workspace_id, name=ws.config.name
            )
            if ws
            else None
        ),
        workspace_error=ws_error,
        sources=sources,
        apps=app_statuses(sources, ws.path if ws else None),
    )


@router.get("/system/apps", response_model=list[AppStatus])
def system_apps(st: StateDep) -> list[AppStatus]:
    ws, _, sources = st.snapshot()
    return app_statuses(sources, ws.path if ws else None)


@router.post("/system/shutdown")
def shutdown(request: Request) -> dict:
    """优雅停机：不再接新任务，取消排队和运行中的任务、等它们在步骤之间退出（最多 30 秒），
    结束 SSE 连接，再通知 uvicorn 退出。先返回响应，收尾在后台线程里做。"""
    app = request.app
    busy = [r.id for r in app.state.tasks.runs(20) if r.status in ("queued", "running")]

    def _bye() -> None:
        app.state.tasks.shutdown(timeout=DRAIN_TIMEOUT)
        app.state.bus.close()
        app.state.request_shutdown()

    threading.Thread(target=_bye, name="shutdown", daemon=True).start()
    return {"ok": True, "cancelling": busy}
