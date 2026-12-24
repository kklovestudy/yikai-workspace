"""首页每日驾驶舱与防旧财务库（PRD 8、9）。

- GET  /api/home/brief：过期判定、L1 空间榜与偏离提示、近 14 天催化剂与待核查、近 7 天边际变化流；
- GET  /api/finance-db/guard：财务数据库是否比上次看到的旧（首页横幅、数据中心）；
- POST /api/finance-db/guard/accept：以手上这份为准，更新记录。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException

from workbench.api import schemas as s
from workbench.api.deps import StateDep, TasksDep
from workbench.modules import home
from workbench.modules.fin import dbguard
from workbench.modules.mkt.pipeline import TASK_TYPE
from workbench.workspace import KbConfig

router = APIRouter(prefix="/api")


def _db(state) -> Path | None:
    p = state.source_path("finance_db")
    return Path(p) if p else None


def _guard(state) -> dict:
    ws = state.current_workspace()
    if not ws:
        return {"status": "none", "message": "还没有打开工作区"}
    try:
        return dbguard.check(ws[0], _db(state))
    except OSError as e:
        return {"status": "unknown", "message": f"检查财务数据库失败：{e}"}


def _fetch_trouble(tasks) -> str:
    """行情停更时补一句原因。只看日常取数，个股页的临时拉取不算。"""
    for r in tasks.runs():
        if r.task != TASK_TYPE or r.params.get("codes") or r.status in ("queued", "running"):
            continue
        if r.status == "awaiting_confirm":
            return "有一次取数在等你到任务中心确认，确认或放弃之前不会再自动取"
        return f"最近一次取数没成功：{r.message}" if r.status == "failed" else ""
    return ""


@router.get("/home/brief", responses=s.doc(s.Brief))
def home_brief(tasks: TasksDep, state: StateDep) -> dict:
    kb = state.workspace.config.kb if state.workspace else KbConfig()
    out = home.brief(tasks.store(), _db(state), kb)
    late = [x for x in out["freshness"]
            if x["key"] in ("mkt_A", "mkt_HK", "mkt_fx") and x["status"] != "ok"]
    if late and (why := _fetch_trouble(tasks)):
        for x in late:
            x["note"] += f"。{why}"
    g = _guard(state)
    out["finance_db"] = g
    if g.get("status") == "older":
        cur, rec = g["current"], g["recorded"]
        k = dbguard.older_date(cur, rec) or "latest_period"
        out["freshness"].insert(0, {"key": "finance_db", "label": "财务数据库", "level": "warn", "link": "/data",
                                    "status": "stale", "note": g["message"],
                                    "latest": cur.get(k),
                                    "expected": rec.get(k)})
    return out


@router.get("/finance-db/guard", responses=s.doc(s.DbGuard))
def guard(state: StateDep) -> dict:
    return _guard(state)


@router.post("/finance-db/guard/accept", responses=s.doc(s.DbGuard))
def guard_accept(state: StateDep) -> dict:
    ws = state.current_workspace()
    db = _db(state)
    if not ws or not db or not db.is_file():
        raise HTTPException(409, "没有可确认的财务数据库")
    return dbguard.accept(ws[0], db)
