"""量化策略页签的取数：有哪些策略、某个策略的名单和说明。"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pandas as pd

from workbench.calendar import is_trading_day
from workbench.modules.fin.contract import DATA_FILE
from workbench.modules.fin.views import NoData, frame
from workbench.modules.quant.contract import INFO_FILE, PREFIX


def strategy_ids(store) -> list[str]:
    if not store:
        return []
    return [d.removeprefix(PREFIX) for d in store.dataset_ids()
            if d.startswith(PREFIX) and store.current_version(d)]


def current_info(store, sid: str) -> dict[str, Any] | None:
    p = store.current_path(PREFIX + sid) if sid in strategy_ids(store) else None
    return json.loads((p / INFO_FILE).read_text(encoding="utf-8")) if p else None


def reminder(info: dict[str, Any], today: dt.date) -> str:
    """该更新名单时的提醒，不用更新时是空串。月底最后一个交易日之后还没有新名单，就提醒一次。"""
    if today.isoformat() >= info["next_rebalance"]:
        return f"已到季度调仓日 {info['next_rebalance']}，请更新数据并重新生成名单"
    day = today.replace(day=1) - dt.timedelta(days=1)
    while not is_trading_day(day):
        day -= dt.timedelta(days=1)
    return f"{day.month} 月底的名单还没更新，现在看到的是 {info['data_date']} 的" if info["data_date"] < day.isoformat() else ""


def list_strategies(store) -> list[dict[str, Any]]:
    infos = [i for sid in strategy_ids(store) if (i := current_info(store, sid))]
    return [{k: i[k] for k in ("id", "name", "data_date", "kind")} for i in infos]


def strategy_payload(store, sid: str) -> dict[str, Any]:
    # 先从已有的策略里找，请求里的 id 不直接拼路径
    p = store.current_path(PREFIX + sid) if sid in strategy_ids(store) else None
    if not p:
        raise NoData("还没有读取这个策略的结果：先运行策略生成名单，再点“读取策略结果”")
    info = json.loads((p / INFO_FILE).read_text(encoding="utf-8"))
    m = store.info(PREFIX + sid).manifest
    return {
        **info,
        "table": frame(pd.read_parquet(p / DATA_FILE)),
        "reminder": reminder(info, dt.date.today()),
        "imported_at": m.created_at if m else None,
        "warnings": m.warnings if m else [],
    }
