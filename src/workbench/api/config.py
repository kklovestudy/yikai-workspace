"""工作区、本机数据源登记、首次启动向导。"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from workbench.api.deps import StateDep
from workbench.state import AppState
from workbench.workspace import (
    NotAWorkspace,
    SourceDecl,
    WorkspaceConfig,
    WorkspaceError,
    is_valid_logical_name,
)

router = APIRouter(prefix="/api")


def _require_ws(st: AppState):
    if not st.workspace:
        raise HTTPException(409, "还没有打开工作区，请先完成首次启动向导")
    return st.workspace


@router.get("/workspace", response_model=WorkspaceConfig)
def get_workspace(st: StateDep) -> WorkspaceConfig:
    return _require_ws(st).config


class WorkspacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    sources: dict[str, SourceDecl] | None = None


@router.put("/workspace", response_model=WorkspaceConfig)
def put_workspace(body: WorkspacePatch, st: StateDep) -> WorkspaceConfig:
    ws = _require_ws(st)
    update = body.model_dump(exclude_none=True)
    try:
        cfg = WorkspaceConfig.model_validate({**ws.config.model_dump(), **update})
        st.update_workspace(cfg)
    except (WorkspaceError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    return cfg


@router.get("/env/sources")
def get_env_sources(st: StateDep) -> dict[str, str]:
    return dict(st.env.sources)


@router.put("/env/sources")
def put_env_sources(body: dict[str, str | None], st: StateDep) -> dict[str, str]:
    """登记逻辑名 → 本机路径；值为空表示取消登记。"""
    ws = _require_ws(st)
    for name in body:
        if name not in ws.config.sources:
            raise HTTPException(400, f"工作区里没有声明数据源：{name}")
    st.set_source_paths(body)
    return dict(st.env.sources)


class WizardWorkspace(BaseModel):
    mode: Literal["create", "open"]
    path: str = Field(min_length=1)
    name: str = "我的研究"


class WizardResult(BaseModel):
    ok: bool
    message: str


@router.post("/wizard/workspace", response_model=WizardResult)
def wizard_workspace(body: WizardWorkspace, st: StateDep) -> WizardResult:
    path = Path(body.path.strip()).expanduser()
    if not path.is_absolute():
        raise HTTPException(400, "请填写完整路径，例如 D:\\投研工作区")
    try:
        if body.mode == "create":
            git_msg = st.create_workspace(path, body.name)
            return WizardResult(ok=True, message=f"已新建工作区。{git_msg}")
        st.open_workspace(path)
        return WizardResult(ok=True, message="已打开工作区")
    except NotAWorkspace as e:
        # 前端据 code 询问“要在这里初始化吗？”，确认后用 mode=create 重发
        raise HTTPException(409, {"code": "not_workspace", "message": str(e)}) from e
    except WorkspaceError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(400, f"无法写入 {path}：{e.strerror or e}") from e


class ObsidianLib(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@router.post("/wizard/obsidian", response_model=WorkspaceConfig)
def add_obsidian_lib(body: ObsidianLib, st: StateDep) -> WorkspaceConfig:
    """在工作区里声明一个 Obsidian 库逻辑名（obsidian:<库名>），路径随后在本机登记。"""
    ws = _require_ws(st)
    key = f"obsidian:{body.name.strip()}"
    if not is_valid_logical_name(key):
        raise HTTPException(400, '库名不能包含 / \\ : * ? " < > |')
    sources = dict(ws.config.sources)
    sources.setdefault(
        key,
        SourceDecl(label=f"Obsidian · {body.name.strip()}", kind="dir", hint="Obsidian 库根目录"),
    )
    cfg = ws.config.model_copy(update={"sources": sources})
    st.update_workspace(cfg)
    return cfg
