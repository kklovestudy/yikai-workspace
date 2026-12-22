"""日线中间缺口：日常取数只从最新日期往后补，中间缺的日子要按交易日历单独找出来。

来源里也没有的日子（停牌、台风停市）确认一次后记在日线 manifest 的 extra.no_bar，不再反复请求；
最近 RECENT_DAYS 天的不记，可能只是来源还没更新。日历表没覆盖的年份分不清节假日，不判断。
"""

from __future__ import annotations

import datetime as dt

from workbench.calendar import covered, is_trading_day
from workbench.modules.mkt.timing import CAL

RECENT_DAYS = 5
MAX_REQUESTS = 60  # 一次取数最多补这么多段，其余下次再补


def find(code: str, have: list[str], no_bar: list[list[str]]) -> list[tuple[str, str]]:
    """第一根和最后一根日线之间缺的交易日，连续的合成一段 [(起, 止)]。no_bar 是已确认没有日线的区间。"""
    if len(have) < 2:
        return []
    cal = CAL["HK" if code.endswith(".HK") else "A"]
    days, first, last = set(have), dt.date.fromisoformat(min(have)), dt.date.fromisoformat(max(have))
    out: list[tuple[str, str]] = []
    run: list[str] = []
    for i in range((last - first).days + 1):
        d = first + dt.timedelta(days=i)
        if not covered(d, cal) or not is_trading_day(d, cal):
            continue
        s = d.isoformat()
        if s in days or any(a <= s <= b for a, b in no_bar):
            if run:
                out.append((run[0], run[-1]))
            run = []
        else:
            run.append(s)
    return out


def settled(end: str, today: dt.date) -> bool:
    """这一段是否已经过去够久，来源没有就可以认定是停牌。"""
    return (today - dt.date.fromisoformat(end)).days > RECENT_DAYS
