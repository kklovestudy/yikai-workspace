"""交易日历（技术设计 6.2）：A 股节假日表在 resources/calendars/cn_a.json。

从 engine.py 的 is_trading_day() 迁来，修掉一个 bug：原函数把调休补班的周末（weekend_work）
当成交易日，但 A 股补班的周末不开市。现在交易日 = 周一至周五且不是节假日。
表外的年份只按周末判断，并在 covered() 里能查出来，调度用到时再补表。
"""

from __future__ import annotations

import json
from datetime import date
from functools import cache
from pathlib import Path

CALENDAR_DIR = Path(__file__).resolve().parent / "resources" / "calendars"


@cache
def _holidays(market: str = "cn_a") -> tuple[frozenset[date], frozenset[int]]:
    doc = json.loads((CALENDAR_DIR / f"{market}.json").read_text(encoding="utf-8"))
    days = frozenset(date.fromisoformat(d) for v in doc["holidays"].values() for d in v)
    years = frozenset(int(y) for y in doc["holidays"])
    return days, years


def covered(d: date, market: str = "cn_a") -> bool:
    """节假日表是否覆盖这一年。"""
    return d.year in _holidays(market)[1]


def is_trading_day(d: date, market: str = "cn_a") -> bool:
    return d.weekday() < 5 and d not in _holidays(market)[0]
