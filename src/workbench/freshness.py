"""过期判定（PRD 8“过期判定”，技术设计 12 规则单测）：首页和数据中心共用，避免周末和周一上午的假告警。

- 日频：以最近一个已收盘的交易日为准，A 股 15:30、港股 16:40 之后仍没有那天的数据才算过期；周末和节假日不报；
- 季频：法定披露截止日（4/30 一季报和年报、8/31 半年报、10/31 三季报）**之后**仍没有对应报告期才算过期；
- PB-ROE 调仓：每年 4、8、10 月末；过了调仓月还没有那一期的档案才算过期。

只判断“该不该有更新的数据”，不读数据本身；调用方把数据集里的最新日期传进来。
"""

from __future__ import annotations

import datetime as dt
from typing import Literal
from zoneinfo import ZoneInfo

from workbench.calendar import is_trading_day

TZ = ZoneInfo("Asia/Shanghai")
STALE_AFTER = {"A": dt.time(15, 30), "HK": dt.time(16, 40)}
CAL = {"A": "cn_a", "HK": "hk"}
REBALANCE_MONTHS = (4, 8, 10)

Status = Literal["ok", "stale", "missing"]


def now_cn() -> dt.datetime:
    return dt.datetime.now(TZ)


def expected_daily(market: str, now: dt.datetime | None = None) -> dt.date:
    """现在应当已经有数据的最近交易日：当天是交易日且过了 15:30（港股 16:40）才算当天。"""
    now = (now or now_cn()).astimezone(TZ)
    d = now.date()
    if not (is_trading_day(d, CAL[market]) and now.time() >= STALE_AFTER[market]):
        d -= dt.timedelta(days=1)
    while not is_trading_day(d, CAL[market]):
        d -= dt.timedelta(days=1)
    return d


def expected_period(today: dt.date) -> dt.date:
    """过了法定披露截止日、应当已经有的最新报告期。截止日当天还不算过期。"""
    y = today.year
    if today > dt.date(y, 10, 31):
        return dt.date(y, 9, 30)
    if today > dt.date(y, 8, 31):
        return dt.date(y, 6, 30)
    if today > dt.date(y, 4, 30):
        return dt.date(y, 3, 31)
    return dt.date(y - 1, 9, 30)


def expected_rebalance(today: dt.date) -> tuple[int, int]:
    """应当已经建档的最近一个调仓月（年, 月）：调仓月过完才算。"""
    for y in (today.year, today.year - 1):
        for m in reversed(REBALANCE_MONTHS):
            if (y, m) < (today.year, today.month):
                return y, m
    return today.year - 1, REBALANCE_MONTHS[-1]


def _date(v: str | dt.date | None) -> dt.date | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.date):
        return v
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def check_daily(latest: str | dt.date | None, market: str, now: dt.datetime | None = None) -> dict:
    exp = expected_daily(market, now)
    d = _date(latest)
    status: Status = "missing" if d is None else ("stale" if d < exp else "ok")
    cut = STALE_AFTER[market].strftime("%H:%M")
    mk = "A 股" if market == "A" else "港股"
    note = "" if status == "ok" else (
        "还没有数据" if d is None else f"应有 {exp.isoformat()} 的数据（{mk}交易日 {cut} 之后），最新只到 {d.isoformat()}"
    )
    return {"status": status, "latest": d.isoformat() if d else None, "expected": exp.isoformat(), "note": note}


def check_quarterly(latest_period: str | dt.date | None, today: dt.date | None = None) -> dict:
    today = today or now_cn().date()
    exp = expected_period(today)
    d = _date(latest_period)
    status: Status = "missing" if d is None else ("stale" if d < exp else "ok")
    note = "" if status == "ok" else (
        "还没有数据" if d is None else f"已过 {exp.isoformat()} 报告期的披露截止日，最新报告期只到 {d.isoformat()}"
    )
    return {"status": status, "latest": d.isoformat() if d else None, "expected": exp.isoformat(), "note": note}


def check_rebalance(latest: str | dt.date | None, today: dt.date | None = None) -> dict:
    today = today or now_cn().date()
    y, m = expected_rebalance(today)
    d = _date(latest)
    status: Status = "missing" if d is None else ("stale" if (d.year, d.month) < (y, m) else "ok")
    note = "" if status == "ok" else (
        "还没有档案" if d is None else f"{y} 年 {m} 月调仓还没有建档，最近一期是 {d.isoformat()}"
    )
    return {"status": status, "latest": d.isoformat() if d else None, "expected": f"{y}-{m:02d}", "note": note}
