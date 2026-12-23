"""工作区目录：跨电脑迁移的“我的研究设置”，不放在程序仓库里。

my-research-workspace/
├── workspace.yaml   # workspace_id、名称、数据源逻辑名声明
├── config/pools/    # 股票池.csv：从自选和覆盖池生成，给别的程序读，不要手改
├── files/           # 手工导入的文档原文（不进 Git）
├── snapshots/       # 最近一份 Parquet 快照（不进 Git）
├── history/ratings/ # 每日评级快照，长期保留、补不回来（不进 Git）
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
# workspace_id 会拼进本机环境目录路径（runtime_dir），只允许新建时生成的 UUID 这类安全字符，
# 防止 workspace.yaml 被改成 "../../x" 之类后把缓存、备份、日志写到环境目录外面
_WORKSPACE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class SourceDecl(BaseModel):
    label: str
    kind: SourceKind
    hint: str = ""


DEFAULT_SOURCES: dict[str, SourceDecl] = {
    "board_xlsx": SourceDecl(
        label="看板取数表", kind="file", hint="Wind 取数的 Excel，例如 database01.xlsx"
    ),
    "wind_xlsx": SourceDecl(
        label="Wind 取数表（日常）",
        kind="file",
        hint="Wind取数表-日常.xlsx，每次更新前刷新；没有拆分的，登记原来的 Wind取数表.xlsx",
    ),
    "wind_fin_xlsx": SourceDecl(
        label="Wind 取数表（财报）",
        kind="file",
        hint="Wind取数表-财报.xlsx，财报季才刷新；没有拆分的不用登记",
    ),
    "finance_db": SourceDecl(
        label="财务数据库",
        kind="file",
        hint="finance.duckdb；只在你点“更新财务数据”时写入，写之前先备份",
    ),
    "wb_results": SourceDecl(
        label="财务工作台结果表（可不登记）",
        kind="dir",
        hint="旧方式：财务工作台\\导出\\工作台结果。登记了财务数据库就不需要它",
    ),
    "quant_strategies": SourceDecl(
        label="量化策略目录",
        kind="dir",
        hint="只在第一次计算时用来搬以前的调仓记录和补充数据；新电脑不用登记",
    ),
}


class KbConfig(BaseModel):
    """研究知识库编目设置（技术设计 6.4）：排除清单追加在默认清单之后，支持 * 通配。"""

    exclude: list[str] = Field(default_factory=list)
    stale_days: int = Field(default=90, ge=1, le=3650)
    pending_levels: list[str] = Field(default_factory=lambda: ["L1"])
    # 统一投资语言：空间 ≥ buy_min 对应 Buy，< sell_max 对应 Sell（首页偏离提示用）
    buy_min: float = Field(default=0.15, ge=0, le=5)
    sell_max: float = Field(default=-0.10, ge=-1, le=0)


# 自选的分组标签，一只股票最多一个；没有的算“未分组”。前端 lib/watch.ts 有同一份
WATCH_GROUPS = ("核心跟踪", "财报线索", "观察")


class MktConfig(BaseModel):
    """行情取数设置（技术设计 6.5）：自选池在这里维护；覆盖池（研究知识库 L1）自动并入。"""

    watchlist: list[str] = Field(default_factory=list)  # 唯一可编辑的自选清单
    groups: dict[str, str] = Field(default_factory=dict)  # 自选代码 → 分组，只记有分组的
    auto: bool = True  # 交易日收盘后自动取数、启动时补跑
    include_kb: bool = True  # 并入研究知识库里 kb.pending_levels 档位的覆盖公司
    backfill_years: int = Field(default=3, ge=1, le=10)


class WorkspaceConfig(BaseModel):
    schema_version: int = 1
    workspace_id: str
    name: str = "我的研究"
    created_at: str = ""
    sources: dict[str, SourceDecl] = Field(default_factory=lambda: dict(DEFAULT_SOURCES))
    kb: KbConfig = Field(default_factory=KbConfig)
    mkt: MktConfig = Field(default_factory=MktConfig)

    @field_validator("workspace_id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        if not is_valid_workspace_id(v):
            raise ValueError(f"workspace_id 不合法：{v!r}（只能是字母、数字、- 和 _，最长 64 位）")
        return v

    @field_validator("sources")
    @classmethod
    def _check_names(cls, v: dict[str, SourceDecl]) -> dict[str, SourceDecl]:
        for name in v:
            if not _LOGICAL_NAME.match(name):
                raise ValueError(f"数据源逻辑名不合法：{name}")
        # 旧工作区的 workspace.yaml 里没有后来新增的数据源，读取时补上，否则数据中心里没有地方登记
        old = v.get("wind_xlsx")
        if old and old.label == "Wind 取数表":  # 拆成两份之前的默认名称；用户自己改过的不动
            v = {**v, "wind_xlsx": DEFAULT_SOURCES["wind_xlsx"]}
        return {**DEFAULT_SOURCES, **v}


class WorkspaceError(Exception):
    pass


class NotAWorkspace(WorkspaceError):
    """文件夹存在但没有 workspace.yaml：向导会询问是否在这里初始化。"""


def is_valid_logical_name(name: str) -> bool:
    return bool(_LOGICAL_NAME.match(name))


def is_valid_workspace_id(workspace_id: object) -> bool:
    return isinstance(workspace_id, str) and bool(_WORKSPACE_ID.fullmatch(workspace_id))


def load_workspace(path: Path) -> WorkspaceConfig:
    f = path / WORKSPACE_FILE
    if not f.is_file():
        if path.is_dir():
            raise NotAWorkspace(f"{path} 还不是工作区（没有 {WORKSPACE_FILE}）")
        raise WorkspaceError(f"文件夹不存在：{path}")
    try:
        return WorkspaceConfig.model_validate(read_yaml(f))
    except Exception as e:
        raise WorkspaceError(f"{f} 读取失败：{e}") from e


def save_workspace(path: Path, cfg: WorkspaceConfig) -> None:
    write_yaml(path / WORKSPACE_FILE, cfg.model_dump(), header=_HEADER)


def runtime_dir(workspace_id: str) -> Path:
    """本机环境目录下按 workspace_id 隔离的缓存、备份、日志。"""
    # 配置校验之外再兜一层：调用方即使绕过 WorkspaceConfig 也不能逃出 workspaces/
    if not is_valid_workspace_id(workspace_id):
        raise WorkspaceError(f"workspace_id 不合法：{workspace_id!r}")
    d = env_dir() / "workspaces" / workspace_id
    for sub in ("cache", "backups", "logs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


class CreateResult(BaseModel):
    config: WorkspaceConfig
    git: str  # 给向导显示的一句话


def create_workspace(path: Path, name: str = "我的研究") -> CreateResult:
    """新建工作区。文件夹可以不存在、为空，也可以已经有东西：
    只补上缺的 workspace.yaml、config/pools/、files/、snapshots/ 和 .gitignore 条目，
    原有文件一律不动、不改名、不删除。"""
    existing = False
    if path.exists():
        if not path.is_dir():
            raise WorkspaceError(f"{path} 已存在且不是文件夹")
        if (path / WORKSPACE_FILE).exists():
            raise WorkspaceError(f"{path} 已经是一个工作区，请选“打开已有工作区”")
        existing = any(path.iterdir())
    for sub in ("config/pools", "files", "snapshots"):
        (path / sub).mkdir(parents=True, exist_ok=True)
    cfg = WorkspaceConfig(
        workspace_id=str(uuid.uuid4()),
        name=name.strip() or "我的研究",
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    save_workspace(path, cfg)
    _ensure_gitignore(path)
    runtime_dir(cfg.workspace_id)
    return CreateResult(config=cfg, git=try_git_init(path, only_own_files=existing))


def _ensure_gitignore(path: Path) -> None:
    """已有 .gitignore 时只在末尾追加缺的条目。"""
    gi = path / ".gitignore"
    if not gi.exists():
        gi.write_text(_GITIGNORE, encoding="utf-8", newline="\n")
        return
    text = gi.read_text(encoding="utf-8", errors="replace")
    have = {line.strip() for line in text.splitlines()}
    missing = [e for e in ("files/", "snapshots/") if e not in have]
    if missing:
        sep = "" if text.endswith("\n") or not text else "\n"
        add = sep + "\n# 工作台：研报原文和数据快照不进 Git\n" + "\n".join(missing) + "\n"
        with open(gi, "a", encoding="utf-8", newline="\n") as f:
            f.write(add)


def try_git_init(path: Path, only_own_files: bool = False) -> str:
    """尽力而为：没有 Git 或任何一步失败都只返回提示，不阻塞向导。

    only_own_files：文件夹里原本就有东西时，只提交工作台自己生成的文件，
    不把原有文件（可能有大文件或敏感资料）自动加进 Git。
    """
    if (path / ".git").exists():
        return "文件夹已经在 Git 管理下，没有自动提交，可以自己决定提交哪些文件"
    git = shutil.which("git")
    if not git:
        return "未检测到 Git，修改历史未开启，可以以后再开"
    add = [git, "add", "--", WORKSPACE_FILE, ".gitignore"] if only_own_files else [git, "add", "-A"]
    cmds = [
        [git, "init", "-q"],
        add,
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
    if only_own_files:
        return "已开启修改历史（本机 Git），原有文件没有自动加入，可以自己决定提交哪些"
    return "已开启修改历史（本机 Git）"
