"""连接 AI 工具：查看和修改投研助手的开放范围，取各工具的配置文字（docs/tech/投研助手.md）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from workbench.env import EnvError, load_env, logs_dir
from workbench.modules.assistant import connect, scope

router = APIRouter(prefix="/api/assistant")


class AssistantScope(BaseModel):
    key: str
    label: str
    open: bool


class AssistantClient(BaseModel):
    key: str
    label: str
    command: str | None
    file: str | None
    snippet: str | None
    entry: str | None
    steps: list[str]


class AssistantView(BaseModel):
    scopes: list[AssistantScope]
    clients: list[AssistantClient]
    log: str


class AssistantPatch(BaseModel):
    open: list[str]


@router.get("", response_model=AssistantView)
def get_assistant() -> dict:
    try:
        load_env()  # 配置文件有误时报出位置和原因
        on = scope.allowed()
    except EnvError as e:
        raise HTTPException(409, str(e)) from e
    return {"scopes": [{"key": k, "label": v, "open": k in on} for k, v in scope.SCOPES.items()],
            "clients": connect.clients(), "log": str(logs_dir() / scope.LOG_FILE)}


@router.put("", response_model=AssistantView)
def put_assistant(body: AssistantPatch) -> dict:
    try:
        scope.set_allowed(set(body.open))
    except scope.AssistantError as e:
        raise HTTPException(400, str(e)) from e
    except EnvError as e:
        raise HTTPException(409, str(e)) from e
    return get_assistant()
