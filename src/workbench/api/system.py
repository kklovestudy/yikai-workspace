"""系统接口：探活、状态、应用可用级别、退出。"""

from __future__ import annotations

import os

from fastapi import APIRouter, Request
from pydantic import BaseModel

from workbench import PROGRAM_DIR, app_version
from workbench.api.deps import StateDep
from workbench.apps import AppStatus, app_statuses
from workbench.env import env_dir
from workbench.runtime import APP_ID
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
    ws = st.workspace
    sources = st.source_statuses()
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
        workspace_error=st.workspace_error,
        sources=sources,
        apps=app_statuses(sources, ws.path if ws else None),
    )


@router.get("/system/apps", response_model=list[AppStatus])
def system_apps(st: StateDep) -> list[AppStatus]:
    ws = st.workspace
    return app_statuses(st.source_statuses(), ws.path if ws else None)


@router.post("/system/shutdown")
def shutdown(request: Request) -> dict:
    """优雅停机：M0 还没有任务框架，直接通知 uvicorn 退出；任务框架上线后先等写入完成。"""
    request.app.state.request_shutdown()
    return {"ok": True}
