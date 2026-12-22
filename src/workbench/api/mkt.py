"""行情与汇率接口（技术设计 6.5、8）。

- GET /api/mkt/status：取数范围（自选 ∪ 覆盖池）、每只的最新日期与估值、三个数据集的状态、最新汇率；
- GET/PUT /api/mkt/settings：自选池、是否自动取数、是否并入覆盖池、回补年数（存工作区 workspace.yaml）；
- GET /api/pool：统一股票池（自选 ∪ 覆盖池）；PUT/DELETE /api/pool/watchlist/{code}：加一只 / 移出一只自选；
- GET /api/stocks/{code}/quote：个股页“行情与当日估值”（港股含 EPS 换算成港元后的 PE、A/H 溢价）；
- POST /api/stocks/{code}/pull：临时拉取这一只（任务 mkt.fetch，codes=代码）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from workbench.api.deps import StateDep, TasksDep
from workbench.modules.mkt import pool
from workbench.modules.mkt.codes import CodeError, normalize
from workbench.modules.mkt.pipeline import TASK_TYPE, universe
from workbench.modules.mkt.views import MktData, status, stock_quote
from workbench.tasks.manager import TaskConflict, TaskError
from workbench.workspace import MktConfig

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


def _ws(state):
    ws = state.current_workspace()
    if not ws:
        raise HTTPException(409, "还没有打开工作区")
    return ws


@router.get("/mkt/status")
def mkt_status(tasks: TasksDep, state: StateDep) -> dict:
    ws = _ws(state)
    store = tasks.store()
    out = status(MktData(store), universe(store, ws[0]))
    out["settings"] = state.workspace.config.mkt.model_dump()
    return out


@router.get("/mkt/settings", response_model=MktConfig)
def get_settings(state: StateDep) -> MktConfig:
    _ws(state)
    return state.workspace.config.mkt


@router.put("/mkt/settings", response_model=MktConfig)
def put_settings(body: MktConfig, tasks: TasksDep, state: StateDep) -> MktConfig:
    _ws(state)
    seen, codes, bad = set(), [], []
    for c in body.watchlist:
        try:
            n = normalize(c)
        except CodeError:
            bad.append(c)
            continue
        if n not in seen:
            seen.add(n)
            codes.append(n)
    if bad:
        raise HTTPException(422, "这些代码认不出来：" + "、".join(bad))
    cfg = state.workspace.config.model_copy(update={"mkt": body.model_copy(update={"watchlist": codes})})
    state.update_workspace(cfg)
    _export(tasks, state)
    return cfg.mkt


def _export(tasks, state) -> None:
    """自选已经存好；清单文件写不出来不算保存失败，下次任务收尾时还会再写。"""
    try:
        pool.export(tasks.store(), state.current_workspace()[0])
    except Exception:
        log.warning("股票池清单没有更新", exc_info=True)


@router.get("/pool")
def get_pool(tasks: TasksDep, state: StateDep) -> dict:
    ws = _ws(state)
    try:
        return {"rows": pool.members(tasks.store(), ws[0]), "file": pool.FILE}
    except pool.PoolError as e:
        raise HTTPException(409, str(e)) from e


def _watch(code: str, watched: bool, tasks, state) -> dict:
    _ws(state)
    try:
        c = normalize(code)
    except CodeError as e:
        raise HTTPException(422, str(e)) from e
    state.edit_watchlist(c, watched)
    _export(tasks, state)
    return {"code": c, "watched": watched}


@router.put("/pool/watchlist/{code}")
def add_watch(code: str, tasks: TasksDep, state: StateDep) -> dict:
    return _watch(code, True, tasks, state)


@router.delete("/pool/watchlist/{code}")
def remove_watch(code: str, tasks: TasksDep, state: StateDep) -> dict:
    return _watch(code, False, tasks, state)


@router.get("/stocks/{code}/quote")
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
    out["watched"] = bool(state.workspace) and c in state.workspace.config.mkt.watchlist
    return out


@router.post("/stocks/{code}/pull")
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
