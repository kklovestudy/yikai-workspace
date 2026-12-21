"""取数时点（技术设计 6.5）：A 股 15:00 收盘后、港股 16:10 收盘竞价结束后取数，按北京时间。

“应取数日” = 最近一个已经收盘的交易日。日历用 workbench.calendar（cn_a、hk 两张表）；
台风等临时停市日历里没有，当天取不到新日期就按休市记，不报错（见 pipeline）。
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from workbench.calendar import is_trading_day

TZ = ZoneInfo("Asia/Shanghai")
# 取数时刻：收盘后留 5 分钟给数据源落库
FETCH_AFTER = {"A": dt.time(15, 5), "HK": dt.time(16, 15)}
CAL = {"A": "cn_a", "HK": "hk"}


def now_cn() -> dt.datetime:
    return dt.datetime.now(TZ)


def target_date(market: str, now: dt.datetime | None = None) -> dt.date:
    """最近一个已收盘的交易日。"""
    now = (now or now_cn()).astimezone(TZ)
    d = now.date()
    if not (is_trading_day(d, CAL[market]) and now.time() >= FETCH_AFTER[market]):
        d -= dt.timedelta(days=1)
    while not is_trading_day(d, CAL[market]):
        d -= dt.timedelta(days=1)
    return d


def trading_days(market: str, start: dt.date, end: dt.date) -> list[dt.date]:
    out, d = [], start
    while d <= end:
        if is_trading_day(d, CAL[market]):
            out.append(d)
        d += dt.timedelta(days=1)
    return out
