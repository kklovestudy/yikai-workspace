"""疑似除权识别：目标价是除权前给的、现价已是除权后的不复权价时，两者不能直接相除（10 转 10 会把空间算成虚高一倍）。

除权事件表（corp.py）能解释的会折算目标价；这里只用本地的不复权日线，找出表里可能漏掉的：相邻两根日线的收盘跌幅超过涨跌停限制，
正常交易做不到，按疑似除权处理。事件表解释不了的，由 corp.py 停算空间并提示核对。

识别不到的：幅度在涨跌停以内的小比例送转（如主板 10 送 1）和现金分红。
港股没有涨跌停，只认收盘价变成原来的 55% 以下或 1.8 倍以上（拆股、合股），少数真实暴跌也会被标出来。
"""

from __future__ import annotations

from itertools import pairwise

import pandas as pd

MARGIN = 0.01  # 涨跌停价四舍五入到分，低价股会略超限制
HK_LOW, HK_HIGH = 0.55, 1.8


def bounds(code: str) -> tuple[float, float]:
    """相邻收盘价之比的正常范围 (下限, 上限)。A 股只看下限：新股上市初期没有涨幅限制。"""
    if code.endswith(".HK"):
        return HK_LOW, HK_HIGH
    if code.endswith(".BJ"):
        limit = 0.30
    elif code.startswith(("30", "68")):
        limit = 0.20
    else:
        limit = 0.10
    return 1 - limit - MARGIN, float("inf")


def breaks(code: str, closes: list[tuple[str, float]]) -> list[dict]:
    """[{date, prev_close, close}]，按日期升序。closes 是一只证券按日期升序的不复权收盘。"""
    low, high = bounds(code)
    return [{"date": d1, "prev_close": float(p0), "close": float(p1)} for (_, p0), (d1, p1) in pairwise(closes)
            if p0 > 0 and p1 > 0 and not low <= p1 / p0 <= high]


def find_events(quote: pd.DataFrame | None) -> dict[str, list[dict]]:
    """{代码: 疑似除权}。quote 是不复权日线表（code、date、close）。"""
    if quote is None or quote.empty:
        return {}
    q = quote[["code", "date", "close"]].sort_values(["code", "date"])
    got = {c: breaks(c, list(zip(g["date"], g["close"], strict=True))) for c, g in q.groupby("code")}
    return {c: e for c, e in got.items() if e}


def since(events: dict[str, list[dict]], code: str, date: str) -> dict | None:
    """date 之后最近一次疑似除权；没有日期时无从判断，返回 None。"""
    if not date:
        return None
    later = [e for e in events.get(code, []) if e["date"] > date]
    return later[-1] if later else None


def note(e: dict) -> str:
    return (f"疑似除权，不计算空间：{e['date']} 收盘价由 {e['prev_close']:g} 变为 {e['close']:g}，"
            "除权数据里没有对应的事件，目标价可能还是除权前的口径。核对后更新目标价和评级日期即可恢复")
