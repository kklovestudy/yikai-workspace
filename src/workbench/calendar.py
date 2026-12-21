"""交易日历（技术设计 6.2）：A 股节假日表在 resources/calendars/cn_a.json。

从 engine.py 的 is_trading_day() 迁来，修掉一个 bug：原函数把调休补班的周末（weekend_work）
当成交易日，但 A 股补班的周末不开市。现在交易日 = 周一至周五且不是节假日。
表外的年份只按周末判断；expiry_notice() 从每年 12 月起提醒补下一年的表，行情取数时写进任务摘要。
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


def expiry_notice(today: date, market: str = "cn_a") -> str:
    """节假日表快用完时的提醒：当年没有表，或 12 月起还没有下一年的表。平时返回空串。"""
    year = today.year if not covered(today, market) else today.year + 1
    if (year > today.year and today.month < 12) or covered(date(year, 1, 1), market):
        return ""
    name = {"cn_a": "A 股", "hk": "港股"}.get(market, market)
    return f"{name}交易日历没有 {year} 年的节假日表，届时会把节假日当成交易日，请尽快补上"


def is_trading_day(d: date, market: str = "cn_a") -> bool:
    return d.weekday() < 5 and d not in _holidays(market)[0]
