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
    SourceDecl,
    WorkspaceConfig,
    WorkspaceError,
    create_workspace,
    load_workspace,
    runtime_dir,
)

SourceState = Literal["ok", "missing", "wrong_kind", "unconfigured", "error"]


class SourceStatus(BaseModel):
    name: str
    label: str
    kind: str
    hint: str = ""
    path: str | None = None
    state: SourceState
    mtime: str | None = None
    detail: str | None = None  # state 为 error 时的原因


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
            self._require_ws()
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

    def add_source(self, name: str, decl: SourceDecl, path: str | None) -> None:
        """声明逻辑名（已有则保留）并可同时登记本机路径，整个过程持锁。"""
        with self._lock:
            ws = self._require_ws()
            if name not in ws.config.sources:
                sources = {**ws.config.sources, name: decl}
                self.update_workspace(ws.config.model_copy(update={"sources": sources}))
            if path:
                self.set_source_paths({name: path})

    def remove_source(self, name: str) -> None:
        """从工作区移除逻辑名声明，同时清掉本机登记的路径。"""
        with self._lock:
            ws = self._require_ws()
            if name not in ws.config.sources:
                raise WorkspaceError(f"工作区里没有数据源：{name}")
            sources = {k: v for k, v in ws.config.sources.items() if k != name}
            self.update_workspace(ws.config.model_copy(update={"sources": sources}))
            if name in self.env.sources:
                self.set_source_paths({name: None})

    def _require_ws(self) -> OpenWorkspace:
        if not self.workspace:
            raise WorkspaceError("还没有打开工作区")
        return self.workspace

    def snapshot(self) -> tuple[OpenWorkspace | None, str | None, list[SourceStatus]]:
        """一次性取当前工作区、错误和数据源状态，避免并发修改时读到一半。"""
        with self._lock:
            ws, err = self.workspace, self.workspace_error
            decls = dict(ws.config.sources) if ws else {}
            paths = dict(self.env.sources)
        # 探测文件系统可能慢（网络盘），放在锁外
        out = [
            SourceStatus(
                name=name,
                label=d.label,
                kind=d.kind,
                hint=d.hint,
                path=paths.get(name),
                **_probe_path(paths.get(name), d.kind),
            )
            for name, d in decls.items()
        ]
        return ws, err, out

    def source_statuses(self) -> list[SourceStatus]:
        return self.snapshot()[2]


def _probe_path(path: str | None, kind: str) -> dict:
    """M0 只看路径在不在、类型对不对；占用检测和内容校验在各数据源接入时补。"""
    if not path:
        return {"state": "unconfigured"}
    p = Path(path)
    # 断开的网络盘、拔掉的 U 盘、无权限目录都可能抛 OSError，不能让状态接口整体失败
    try:
        if not p.exists():
            return {"state": "missing"}
        if (kind == "dir") != p.is_dir():
            return {"state": "wrong_kind"}
        ts = p.stat().st_mtime
    except OSError as e:
        return {"state": "error", "detail": e.strerror or str(e)}
    try:
        mtime = datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")
    except (OSError, ValueError, OverflowError):
        mtime = None
    return {"state": "ok", "mtime": mtime}
