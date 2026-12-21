"""疑似除权识别：目标价是除权前给的、现价已是除权后的不复权价时，两者不能直接相除（10 转 10 会把空间算成虚高一倍）。

公网复权因子的口径还没核对过，这里只用本地的不复权日线判断：相邻两根日线的收盘跌幅超过涨跌停限制，
正常交易做不到，按疑似除权处理。只负责识别，不折算目标价；调用方停算空间并提示核对。

识别不到的：幅度在涨跌停以内的小比例送转（如主板 10 送 1）和现金分红。
港股没有涨跌停，只认收盘价变成原来的 55% 以下或 1.8 倍以上（拆股、合股），少数真实暴跌也会被标出来。
"""

from __future__ import annotations

import pandas as pd

MARGIN = 0.01  # 涨跌停价四舍五入到分，低价股会略超限制
HK_LOW, HK_HIGH = 0.55, 1.8


def _bounds(code: str) -> tuple[float, float]:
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


def find_events(quote: pd.DataFrame | None) -> dict[str, list[dict]]:
    """{代码: [{date, prev_close, close}]}，按日期升序。quote 是不复权日线表（code、date、close）。"""
    if quote is None or quote.empty:
        return {}
    q = quote[["code", "date", "close"]].sort_values(["code", "date"])
    prev = q.groupby("code")["close"].shift(1)
    ratio = q["close"] / prev.where(prev > 0)
    bounds = {c: _bounds(c) for c in q["code"].unique()}
    low = q["code"].map({c: b[0] for c, b in bounds.items()})
    high = q["code"].map({c: b[1] for c, b in bounds.items()})
    hit = (q["close"] > 0) & ((ratio < low) | (ratio > high))
    out: dict[str, list[dict]] = {}
    for code, d, p, c in zip(q["code"][hit], q["date"][hit], prev[hit], q["close"][hit], strict=True):
        out.setdefault(code, []).append({"date": d, "prev_close": float(p), "close": float(c)})
    return out


def since(events: dict[str, list[dict]], code: str, date: str) -> dict | None:
    """date 之后最近一次疑似除权；没有日期时无从判断，返回 None。"""
    if not date:
        return None
    later = [e for e in events.get(code, []) if e["date"] > date]
    return later[-1] if later else None


def note(e: dict) -> str:
    return (f"疑似除权，不计算空间：{e['date']} 收盘价由 {e['prev_close']:g} 变为 {e['close']:g}，"
            "目标价可能还是除权前的口径。核对后更新目标价和评级日期即可恢复")
