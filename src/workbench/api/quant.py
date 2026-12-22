"""量化策略接口（财务筛选的“量化策略”页签）。

- GET /api/quant：已经读取的策略；一个都没有时是空列表；
- GET /api/quant/{strategy_id}：某个策略的名单、漏斗、参数和说明。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from workbench.api import schemas as s
from workbench.api.deps import TasksDep
from workbench.modules.fin.views import NoData
from workbench.modules.quant.views import list_strategies, strategy_payload

router = APIRouter(prefix="/api/quant")


@router.get("", responses=s.doc(s.QuantList))
def quant_list(tasks: TasksDep) -> dict:
    return {"strategies": list_strategies(tasks.store())}


@router.get("/{strategy_id}", responses=s.doc(s.QuantStrategy))
def quant_strategy(strategy_id: str, tasks: TasksDep) -> dict:
    try:
        return strategy_payload(tasks.store(), strategy_id)
    except NoData as e:
        raise HTTPException(404, str(e)) from e
