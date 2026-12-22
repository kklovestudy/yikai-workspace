"""量化策略页签的取数：有哪些策略、某个策略的名单和说明。"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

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
        "imported_at": m.created_at if m else None,
        "warnings": m.warnings if m else [],
    }
