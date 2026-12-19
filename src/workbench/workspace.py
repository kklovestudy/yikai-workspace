"""工作区目录：跨电脑迁移的“我的研究设置”，不放在程序仓库里。

my-research-workspace/
├── workspace.yaml   # workspace_id、名称、数据源逻辑名声明
├── config/pools/    # 股票池
├── files/           # 手工导入的文档原文（不进 Git）
├── snapshots/       # 最近一份 Parquet 快照（不进 Git）
└── .gitignore
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from workbench.env import env_dir
from workbench.utils.fileio import read_yaml, write_yaml

log = logging.getLogger(__name__)

WORKSPACE_FILE = "workspace.yaml"
SourceKind = Literal["file", "dir"]

_HEADER = "# 工作区配置：只写数据源逻辑名，本机路径登记在各电脑自己的 env.yaml 里\n"
_GITIGNORE = "# 研报原文和数据快照体量大或含授权数据，不进 Git\nfiles/\nsnapshots/\n"
# 逻辑名：小写字母数字下划线，或 obsidian:<库名>
_LOGICAL_NAME = re.compile(r"^(?:[a-z][a-z0-9_]*|obsidian:[^/\\:*?\"<>|]{1,40})$")


class SourceDecl(BaseModel):
    label: str
    kind: SourceKind
    hint: str = ""


DEFAULT_SOURCES: dict[str, SourceDecl] = {
    "board_xlsx": SourceDecl(
        label="看板取数表", kind="file", hint="Wind 取数的 Excel，例如 database01.xlsx"
    ),
    "wb_results": SourceDecl(
        label="财务工作台结果表", kind="dir", hint="wb 导出的 Parquet 结果目录"
    ),
    "finance_db": SourceDecl(label="财务数据库", kind="file", hint="finance.duckdb，工作台只读"),
}


class WorkspaceConfig(BaseModel):
    schema_version: int = 1
    workspace_id: str
    name: str = "我的研究"
    created_at: str = ""
    sources: dict[str, SourceDecl] = Field(default_factory=lambda: dict(DEFAULT_SOURCES))

    @field_validator("sources")
    @classmethod
    def _check_names(cls, v: dict[str, SourceDecl]) -> dict[str, SourceDecl]:
        for name in v:
            if not _LOGICAL_NAME.match(name):
                raise ValueError(f"数据源逻辑名不合法：{name}")
        return v


class WorkspaceError(Exception):
    pass


def is_valid_logical_name(name: str) -> bool:
    return bool(_LOGICAL_NAME.match(name))


def load_workspace(path: Path) -> WorkspaceConfig:
    f = path / WORKSPACE_FILE
    if not f.is_file():
        raise WorkspaceError(f"{path} 不是工作区：缺少 {WORKSPACE_FILE}")
    try:
        return WorkspaceConfig.model_validate(read_yaml(f))
    except Exception as e:
        raise WorkspaceError(f"{f} 读取失败：{e}") from e


def save_workspace(path: Path, cfg: WorkspaceConfig) -> None:
    write_yaml(path / WORKSPACE_FILE, cfg.model_dump(), header=_HEADER)


def runtime_dir(workspace_id: str) -> Path:
    """本机环境目录下按 workspace_id 隔离的缓存、备份、日志。"""
    d = env_dir() / "workspaces" / workspace_id
    for sub in ("cache", "backups", "logs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


class CreateResult(BaseModel):
    config: WorkspaceConfig
    git: str  # 给向导显示的一句话


def create_workspace(path: Path, name: str = "我的研究") -> CreateResult:
    """新建工作区。目录必须不存在或为空，避免把别的东西混进来。"""
    if path.exists():
        if not path.is_dir():
            raise WorkspaceError(f"{path} 已存在且不是文件夹")
        if (path / WORKSPACE_FILE).exists():
            raise WorkspaceError(f"{path} 已经是一个工作区，请选“打开已有工作区”")
        if any(path.iterdir()):
            raise WorkspaceError(f"{path} 不是空文件夹，请选一个空文件夹或新文件夹")
    for sub in ("config/pools", "files", "snapshots"):
        (path / sub).mkdir(parents=True, exist_ok=True)
    cfg = WorkspaceConfig(
        workspace_id=str(uuid.uuid4()),
        name=name.strip() or "我的研究",
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    save_workspace(path, cfg)
    (path / ".gitignore").write_text(_GITIGNORE, encoding="utf-8", newline="\n")
    runtime_dir(cfg.workspace_id)
    return CreateResult(config=cfg, git=try_git_init(path))


def try_git_init(path: Path) -> str:
    """尽力而为：没有 Git 或任何一步失败都只返回提示，不阻塞向导。"""
    git = shutil.which("git")
    if not git:
        return "未检测到 Git，修改历史未开启，可以以后再开"
    cmds = [
        [git, "init", "-q"],
        [git, "add", "-A"],
        [
            git,
            "-c",
            "user.name=Workbench",
            "-c",
            "user.email=local@workbench",
            "commit",
            "-q",
            "-m",
            "初始化工作区",
        ],
    ]
    for cmd in cmds:
        try:
            r = subprocess.run(
                cmd,
                check=False,
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
                encoding="utf-8",
                errors="replace",
            )
        except Exception as e:  # noqa: BLE001
            log.warning("git 初始化失败：%s", e)
            return f"Git 初始化没有完成（{e}），不影响使用"
        if r.returncode != 0:
            log.warning("git 初始化失败：%s %s", cmd[1:], r.stderr.strip())
            return "Git 初始化没有完成，不影响使用"
    return "已开启修改历史（本机 Git）"
