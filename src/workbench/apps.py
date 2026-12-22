"""应用声明：每个应用依赖哪些数据源，据此算出本机的可用级别（PRD 7 降级规则）。

- full：数据源齐全，可完整运行（刷新、生成）
- view：缺数据源但工作区里有上次的快照，只能查看
- unavailable：缺数据源且没有快照
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from workbench.datasets import SNAPSHOTS_DIR, DatasetStore
from workbench.state import SourceStatus

Level = Literal["full", "view", "unavailable"]
# 被 Excel 占用只是暂时读不了，应用仍算“数据源齐全”，刷新时再提示关闭 Excel
USABLE = ("ok", "busy")


@dataclass(frozen=True)
class AppDecl:
    id: str
    label: str
    requires: tuple[str, ...]  # 逻辑名；"obsidian:*" 表示至少一个 Obsidian 库
    domain: str  # 数据集 ID 的领域前缀（技术设计 4.2：board.overview、fin.stock_main …）


APPS: tuple[AppDecl, ...] = (
    AppDecl("board", "A股看板", ("board_xlsx",), "board"),
    AppDecl("screen", "财务筛选", ("finance_db",), "fin"),
    AppDecl("kb", "研究知识库", ("obsidian:*",), "kb"),
)


class AppStatus(BaseModel):
    id: str
    label: str
    level: Level
    missing: list[str]


def _has_snapshot(workspace: Path | None, domain: str) -> bool:
    """工作区 snapshots/<domain>.<名称>/ 下有生效版本（current.json 指向的版本目录存在）
    才算有可查看的快照；命名规则与 datasets/store.py 一致。"""
    if not workspace:
        return False
    return DatasetStore(workspace / SNAPSHOTS_DIR).has_current(domain)


def app_statuses(sources: list[SourceStatus], workspace: Path | None) -> list[AppStatus]:
    by_name = {s.name: s for s in sources}
    out = []
    for app in APPS:
        missing = []
        for req in app.requires:
            if req == "obsidian:*":
                libs = [s for s in sources if s.name.startswith("obsidian:")]
                if not any(s.state in USABLE for s in libs):
                    missing.append("Obsidian 库")
            else:
                s = by_name.get(req)
                if not s or s.state not in USABLE:
                    missing.append(s.label if s else _default_label(req))
        if not missing:
            level: Level = "full"
        elif _has_snapshot(workspace, app.domain):
            level = "view"
        else:
            level = "unavailable"
        out.append(AppStatus(id=app.id, label=app.label, level=level, missing=missing))
    return out


def _default_label(name: str) -> str:
    from workbench.workspace import DEFAULT_SOURCES

    decl = DEFAULT_SOURCES.get(name)
    return decl.label if decl else name
