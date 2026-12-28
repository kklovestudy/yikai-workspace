"""A股看板接口（技术设计 8）：只读 board.* 数据集的当前版本，时间窗在前端裁剪。

- GET /api/board：各分页的版本与数据日期，加总览页算好的关键信号和现算的核心结论（首页驾驶舱也用它）；
- GET /api/board/{page}：一个分页的全部序列（按序列 ID 给出日期和数值两列）、表格和图表元数据。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from workbench.api.deps import TasksDep
from workbench.datasets import DatasetStore
from workbench.modules.board.catalog import PAGE_LABELS
from workbench.modules.board.findings import Findings
from workbench.modules.board.findings import compute as compute_findings
from workbench.modules.board.pages import ALL_PAGE_IDS, PAGE_IDS, read_page, to_legacy
from workbench.modules.board.signals import trends as compute_trends

router = APIRouter(prefix="/api/board")


class PageInfo(BaseModel):
    id: str
    key: str
    label: str
    version: str | None = None
    data_date: str | None = None
    created_at: str | None = None
    quality: str | None = None


class StopName(BaseModel):
    name: str
    value: float


class Trends(BaseModel):
    erp: list[float]
    rsi_w: list[float]
    growth_value: list[float]
    liquidity: list[float]
    stops: list[StopName]


class SystemBrief(BaseModel):
    """首页用的投资体系结论，取自 board.chips；data_date 和总览页不一致时说明它是旧的。"""

    head: str
    run: str
    guard: bool
    direction: str
    stage: str
    style: str | None = None
    data_date: str | None = None


class BoardIndex(BaseModel):
    pages: list[PageInfo]
    signals: dict[str, Any] | None = None
    source: dict[str, Any] | None = None
    findings: Findings | None = None
    findings_error: str | None = None  # 看板已生成但结论算不出来的原因
    trends: Trends | None = None  # 首页走势线和止损明细；和结论读的是同一份数据
    system: SystemBrief | None = None


def _key(pid: str) -> str:
    return pid.split(".", 1)[1]


@lru_cache(maxsize=8)
def _load(folder: str) -> dict:
    # 版本目录不可变，按路径缓存；新版本生效后路径变了自然重新读
    return read_page(Path(folder))


def _legacy(folders: tuple[str, ...]) -> dict:
    return to_legacy(dict(zip(PAGE_IDS, map(_load, folders), strict=True)))


@lru_cache(maxsize=4)
def _findings(folders: tuple[str, ...]) -> Findings:
    return compute_findings(_legacy(folders))


@lru_cache(maxsize=4)
def _trends(folders: tuple[str, ...]) -> Trends:
    return Trends.model_validate(compute_trends(_legacy(folders)))


def _brief(folder: str, data_date: str | None) -> SystemBrief | None:
    try:
        meta = _load(folder)["charts"]["meta"]
        s = meta["system"]
        return SystemBrief(
            head=s["head"], run=s["run"], guard=s["guard"], direction=s["direction"]["verdict"],
            stage=meta["chips"]["stage"]["final"],
            style=(meta.get("regime") or {}).get("style"), data_date=data_date,
        )
    except (OSError, ValueError, KeyError, TypeError):  # 旧引擎生成的分页没有这些内容
        return None


def _current(store: DatasetStore | None, pid: str):
    if not store:
        return None, None
    path = store.current_path(pid)
    if not path or not path.is_dir():
        return None, None
    return path, store.manifest(pid, path.name)


@router.get("", response_model=BoardIndex)
def board_index(tasks: TasksDep) -> BoardIndex:
    store = tasks.store()
    pages, signals, source, system = [], None, None, None
    folders: list[str] = []
    for pid in ALL_PAGE_IDS:
        path, m = _current(store, pid)
        info = PageInfo(id=pid, key=_key(pid), label=PAGE_LABELS[pid])
        if path and m:
            if pid in PAGE_IDS:
                folders.append(str(path))
            info.version, info.data_date = m.version, m.data_date
            info.created_at, info.quality = m.created_at, m.quality
            if pid == "board.chips":
                system = _brief(str(path), m.data_date)
            if pid == "board.overview":
                try:
                    signals = _load(str(path))["charts"].get("signals")
                except (OSError, ValueError):
                    signals = None
                source = m.extra.get("source")
        pages.append(info)
    findings, error, trends = None, None, None
    if folders:
        try:
            if len(folders) < len(PAGE_IDS):
                raise ValueError("4 个分页不齐，请重新生成看板")
            findings = _findings(tuple(folders))
            trends = _trends(tuple(folders))
        except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
            error = f"核心结论算不出来：{e}"
    return BoardIndex(pages=pages, signals=signals, source=source, findings=findings, findings_error=error, trends=trends, system=system)


@router.get("/{page}")
def board_page(page: str, tasks: TasksDep) -> dict:
    pid = page if page.startswith("board.") else f"board.{page}"
    if pid not in ALL_PAGE_IDS:
        raise HTTPException(404, f"没有这个看板分页：{page}")
    path, m = _current(tasks.store(), pid)
    if not path or not m:
        raise HTTPException(404, "还没有生成看板：到任务中心运行「生成A股看板」，或在看板页点“生成看板”")
    try:
        data = _load(str(path))
    except (OSError, ValueError) as e:
        raise HTTPException(500, f"读取 {pid} {m.version} 失败：{e}") from e
    return {
        "id": pid,
        "key": _key(pid),
        "label": PAGE_LABELS[pid],
        "version": m.version,
        "created_at": m.created_at,
        "data_date": m.data_date,
        "quality": m.quality,
        "warnings": m.warnings,
        "host": m.host,
        "source": m.extra.get("source"),
        "sheets": m.extra.get("sheets"),
        "engine": m.extra.get("engine"),
        **data,
    }
