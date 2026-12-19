"""进程内的当前状态：本机环境配置 + 当前工作区，以及数据源的简单探测。"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from workbench.env import EnvConfig, load_env, save_env
from workbench.workspace import (
    WorkspaceConfig,
    WorkspaceError,
    create_workspace,
    load_workspace,
    runtime_dir,
)

SourceState = Literal["ok", "missing", "wrong_kind", "unconfigured"]


class SourceStatus(BaseModel):
    name: str
    label: str
    kind: str
    hint: str = ""
    path: str | None = None
    state: SourceState
    mtime: str | None = None


@dataclass
class OpenWorkspace:
    path: Path
    config: WorkspaceConfig


class AppState:
    """所有读写 env.yaml / workspace.yaml 的入口，串行化避免并发写坏文件。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.env: EnvConfig = load_env()
        self.workspace: OpenWorkspace | None = None
        self.workspace_error: str | None = None
        self._open_from_env()

    def _open_from_env(self) -> None:
        self.workspace = None
        self.workspace_error = None
        if not self.env.workspace:
            return
        p = Path(self.env.workspace)
        try:
            cfg = load_workspace(p)
        except WorkspaceError as e:
            self.workspace_error = str(e)
            return
        runtime_dir(cfg.workspace_id)
        self.workspace = OpenWorkspace(p, cfg)

    # ---- 工作区 ----
    def create_workspace(self, path: Path, name: str) -> str:
        with self._lock:
            res = create_workspace(path, name)
            self._switch_to(path)
            return res.git

    def open_workspace(self, path: Path) -> None:
        with self._lock:
            load_workspace(path)  # 先校验，失败抛 WorkspaceError
            self._switch_to(path)

    def _switch_to(self, path: Path) -> None:
        self.env = self.env.model_copy(update={"workspace": str(path)})
        save_env(self.env)
        self._open_from_env()

    def update_workspace(self, cfg: WorkspaceConfig) -> None:
        from workbench.workspace import save_workspace

        with self._lock:
            if not self.workspace:
                raise WorkspaceError("还没有打开工作区")
            if cfg.workspace_id != self.workspace.config.workspace_id:
                raise WorkspaceError("workspace_id 不能修改")
            save_workspace(self.workspace.path, cfg)
            self.workspace = OpenWorkspace(self.workspace.path, cfg)

    # ---- 数据源 ----
    def set_source_paths(self, paths: dict[str, str | None]) -> None:
        with self._lock:
            sources = dict(self.env.sources)
            for k, v in paths.items():
                if v:
                    sources[k] = v.strip()
                else:
                    sources.pop(k, None)
            self.env = self.env.model_copy(update={"sources": sources})
            save_env(self.env)
            self.env = load_env()

    def source_statuses(self) -> list[SourceStatus]:
        if not self.workspace:
            return []
        out = []
        for name, decl in self.workspace.config.sources.items():
            path = self.env.sources.get(name)
            out.append(
                SourceStatus(
                    name=name,
                    label=decl.label,
                    kind=decl.kind,
                    hint=decl.hint,
                    path=path,
                    **_probe_path(path, decl.kind),
                )
            )
        return out


def _probe_path(path: str | None, kind: str) -> dict:
    """M0 只看路径在不在、类型对不对；占用检测和内容校验在各数据源接入时补。"""
    if not path:
        return {"state": "unconfigured"}
    p = Path(path)
    if not p.exists():
        return {"state": "missing"}
    if (kind == "dir") != p.is_dir():
        return {"state": "wrong_kind"}
    mtime = datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    return {"state": "ok", "mtime": mtime}
