"""行情与汇率接口（技术设计 6.5、8）。

- GET /api/mkt/status：取数范围（自选 ∪ 覆盖池）、每只的最新日期与估值、三个数据集的状态、最新汇率；
- GET/PUT /api/mkt/settings：自选池、是否自动取数、是否并入覆盖池、回补年数（存工作区 workspace.yaml）；
- GET /api/pool：统一股票池（自选 ∪ 覆盖池）；PUT/DELETE /api/pool/watchlist/{code}：加一只（可带分组）/ 移出一只自选；
- GET /api/pool/track：首页「核心跟踪」，一个分组的最新收盘、涨跌和估值；
- POST /api/pool/watchlist：批量加自选（财务筛选勾选后用）；
- GET /api/stocks/{code}/quote：个股页“行情与当日估值”（港股含 EPS 换算成港元后的 PE、A/H 溢价）；
- POST /api/stocks/{code}/pull：临时拉取这一只（任务 mkt.fetch，codes=代码）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from workbench.api import schemas as s
from workbench.api.deps import StateDep, TasksDep
from workbench.modules.mkt import pool
from workbench.modules.mkt.codes import CodeError, normalize
from workbench.modules.mkt.pipeline import TASK_TYPE, universe
from workbench.modules.mkt.views import MktData, status, stock_quote
from workbench.tasks.manager import RunInfo, TaskConflict, TaskError
from workbench.workspace import WATCH_GROUPS, MktConfig, WorkspaceConfig

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


def _ws(state):
    ws = state.current_workspace()
    if not ws:
        raise HTTPException(409, "还没有打开工作区")
    return ws


@router.get("/mkt/status", responses=s.doc(s.MktStatus))
def mkt_status(tasks: TasksDep, state: StateDep) -> dict:
    ws = _ws(state)
    store = tasks.store()
    out = status(MktData(store), universe(store, ws[0]), state.workspace.config.mkt.groups)
    out["settings"] = state.workspace.config.mkt.model_dump()
    return out


@router.get("/mkt/settings", response_model=MktConfig)
def get_settings(state: StateDep) -> MktConfig:
    _ws(state)
    return state.workspace.config.mkt


@router.put("/mkt/settings", response_model=MktConfig)
def put_settings(body: MktConfig, tasks: TasksDep, state: StateDep) -> MktConfig:
    _ws(state)
    codes = list(dict.fromkeys(_codes(body.watchlist)))
    def change(cur: WorkspaceConfig) -> WorkspaceConfig:
        # 分组以已存的为准：页面打开后可能又在别处改过，这里只清掉移出自选的
        groups = {c: cur.mkt.groups[c] for c in codes if c in cur.mkt.groups}
        return cur.model_copy(update={"mkt": body.model_copy(update={"watchlist": codes, "groups": groups})})

    cfg = state.patch_workspace(change)
    _export(tasks, state)
    return cfg.mkt


def _export(tasks, state) -> None:
    """自选已经存好；清单文件写不出来不算保存失败，下次任务收尾时还会再写。"""
    try:
        pool.export(tasks.store(), state.current_workspace()[0])
    except Exception:
        log.warning("股票池清单没有更新", exc_info=True)


@router.get("/pool", responses=s.doc(s.PoolPayload))
def get_pool(tasks: TasksDep, state: StateDep) -> dict:
    ws = _ws(state)
    try:
        return {"rows": pool.members(tasks.store(), ws[0]), "file": pool.FILE}
    except pool.PoolError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/pool/track", responses=s.doc(s.TrackPayload))
def track_group(tasks: TasksDep, state: StateDep, group: str = WATCH_GROUPS[0]) -> dict:
    """首页「核心跟踪」：一个自选分组的最新收盘、涨跌和估值。"""
    ws = _ws(state)
    try:
        return {"group": _group(group), "rows": pool.track(tasks.store(), ws[0], group)}
    except pool.PoolError as e:
        raise HTTPException(409, str(e)) from e


class WatchBody(BaseModel):
    group: str | None = None  # None 不动分组，空串清掉分组


class WatchBatch(WatchBody):
    codes: list[str] = Field(min_length=1, max_length=200)


def _codes(raw: list[str]) -> list[str]:
    codes, bad = [], []
    for c in raw:
        try:
            codes.append(normalize(c))
        except CodeError:
            bad.append(c)
    if bad:
        raise HTTPException(422, "这些代码认不出来：" + "、".join(bad))
    return codes


def _group(group: str | None) -> str | None:
    if group and group not in WATCH_GROUPS:
        raise HTTPException(422, f"没有“{group}”这个分组，可选：{'、'.join(WATCH_GROUPS)}")
    return group


@router.post("/pool/watchlist", responses=s.doc(s.WatchAdded))
def add_watch_batch(body: WatchBatch, tasks: TasksDep, state: StateDep) -> dict:
    """筛选表勾选后一次加多只；有一个代码认不出来就整批不加。"""
    _ws(state)
    out = state.add_watchlist(_codes(body.codes), _group(body.group))
    _export(tasks, state)
    return out


@router.put("/pool/watchlist/{code}", responses=s.doc(s.WatchState))
def add_watch(code: str, tasks: TasksDep, state: StateDep, body: WatchBody | None = None) -> dict:
    _ws(state)
    c = _codes([code])[0]
    group = state.edit_watchlist(c, True, _group(body.group if body else None))
    _export(tasks, state)
    return {"code": c, "watched": True, "group": group}


@router.delete("/pool/watchlist/{code}", responses=s.doc(s.WatchState))
def remove_watch(code: str, tasks: TasksDep, state: StateDep) -> dict:
    _ws(state)
    c = _codes([code])[0]
    state.edit_watchlist(c, False)
    _export(tasks, state)
    return {"code": c, "watched": False, "group": ""}


@router.get("/stocks/{code}/quote", responses=s.doc(s.QuotePayload))
def stock_quote_api(code: str, tasks: TasksDep, state: StateDep, years: int = 1) -> dict:
    from workbench.modules.fin.views import FinData, NoData, resolve_code, stock_payload

    fd = FinData(tasks.store())
    try:
        c = normalize(code)
    except CodeError as e:
        raise HTTPException(404, str(e)) from e
    try:
        sec = resolve_code(fd, c)
    except NoData:
        sec = {"code": c, "a_code": "" if c.endswith(".HK") else c, "hk_code": c if c.endswith(".HK") else ""}
    main, meta = None, None
    try:
        sp = stock_payload(fd, c)
        main, sec = sp.get("main"), sp.get("security") or sec
        meta = fd.meta()
    except NoData:
        pass
    out = stock_quote(MktData(tasks.store()), sec, main, meta, bars=260 * max(1, min(years, 3)))
    mkt = state.workspace.config.mkt if state.workspace else MktConfig()
    out["watched"], out["watch_group"] = c in mkt.watchlist, mkt.groups.get(c, "")
    return out


@router.post("/stocks/{code}/pull", responses=s.doc(RunInfo))
def stock_pull(code: str, tasks: TasksDep) -> dict:
    try:
        c = normalize(code)
    except CodeError as e:
        raise HTTPException(422, str(e)) from e
    try:
        run = tasks.start(TASK_TYPE, {"codes": c})
    except TaskConflict as e:
        raise HTTPException(409, f"行情取数正在运行，等它结束再拉取：{e}") from e
    except TaskError as e:
        raise HTTPException(409, str(e)) from e
    return run.model_dump()
