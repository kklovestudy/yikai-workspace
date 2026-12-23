"""目标价按除权折算：把评级日的目标价换到现价所在日的不复权口径。

- 送转、拆股：目标价 ÷（1 + 每股新增股数）；
- 配股：目标价 × 除权参考价 ÷ 除权前收盘，要有除权前那天的收盘价；
- 现金分红：不从目标价里扣，只在说明里写明评级日以来派了多少。

折算前先和不复权日线对一遍：除权日前后的价格变化要和方案吻合；日线里超过涨跌停的跌幅都要有事件能解释。
任何一处对不上、方案读不懂，或者目标价没有日期，就不折算也不计算空间（blocked 写明原因），不给一个可能错一倍的数。
港股没有涨跌停，只能核对出 55% 以下、1.8 倍以上的偏差（见 exright.py）。
"""

from __future__ import annotations

import datetime as dt
from bisect import bisect_left
from dataclasses import dataclass, field
from itertools import groupby

from workbench.modules.mkt import exright

STALE_DAYS = 20  # 配股缴款期停牌约一周，碰上长假也不超过这个天数


@dataclass
class Adjust:
    factor: float = 1.0  # 目标价要除以它
    shares: float = 1.0  # 每 1 股变成几股
    cash: float = 0.0  # A 股：期间每股税前派现合计，按各次派现时的股数，未折算
    events: list[dict] = field(default_factory=list)  # 改变股数的事件 {date, text, factor}
    blocked: str = ""

    @property
    def note(self) -> str:
        return "、".join(f"{e['date']} {e['text']}（÷{e['factor']:.4g}）" for e in self.events)


def adjust(code: str, actions: list[dict], closes: list[tuple[str, float]], since: str, until: str) -> Adjust:
    """since（目标价日期）之后到 until（现价日期）为止的除权。actions 是这只证券的事件，
    closes 是它的不复权收盘 [(日期, 收盘)]，按日期升序。除权当天给的目标价算新口径。"""
    if not since:
        year_ago = (dt.date.fromisoformat(until) - dt.timedelta(days=365)).isoformat()
        recent = adjust(code, actions, closes, year_ago, until)
        if recent.events or recent.blocked:
            return Adjust(blocked="疑似除权，不计算空间：近一年有过送转或拆股，但目标价没有评级日期，分不清是哪个口径")
        return Adjust()
    out = Adjust()
    low, high = exright.bounds(code)
    if high == float("inf"):
        high = 2 - low
    days = [d for d, _ in closes]
    explained: set[str] = set()
    mine = sorted((a for a in actions if since < a["ex_date"] <= until), key=lambda a: a["ex_date"])
    for ex, rows in groupby(mine, key=lambda a: a["ex_date"]):
        same = list(rows)
        text = "；".join(r["text"] for r in same)
        if any(r["share_ratio"] is None for r in same):
            out.blocked = f"疑似除权，不计算空间：{ex} 的方案“{text}”读不出比例，请核对后更新目标价和评级日期"
            return out
        ratio = sum(r["share_ratio"] for r in same)
        cash = sum(r["cash"] or 0.0 for r in same)
        paid = sum(r["share_ratio"] * r["rights_price"] for r in same if r["rights_price"])
        i = bisect_left(days, ex)
        base = closes[i - 1][1] - cash if i > 0 else None  # 除息后、送转配股前
        after = closes[i] if i < len(days) and days[i] <= until else None
        if base is not None and base > 0 and after:
            if low <= after[1] / ((base + paid) / (1 + ratio)) <= high:
                explained.add(after[0])
            elif ratio:
                out.blocked = (f"疑似除权，不计算空间：{ex} 的方案“{text}”和日线对不上"
                               f"（收盘由 {closes[i - 1][1]:g} 变为 {after[1]:g}），请核对")
                return out
        out.cash += cash
        if not ratio:
            continue
        factor = 1 + ratio
        if paid:
            # 配股折算要用除权前最后一个收盘价；日线没跟到除权日、或这个价隔得太远，就不拿旧价硬算
            stale = after is None or (i > 0 and (dt.date.fromisoformat(ex) - dt.date.fromisoformat(days[i - 1])).days > STALE_DAYS)
            if stale:
                out.blocked = f"疑似除权，不计算空间：{ex} {text}，日线缺除权日附近的收盘价，算不出折算比例"
                return out
            if base is None or base <= 0:
                out.blocked = f"疑似除权，不计算空间：{ex} {text}，缺除权前收盘价，算不出折算比例"
                return out
            factor = base * (1 + ratio) / (base + paid)
        out.factor *= factor
        out.shares *= 1 + ratio
        out.events.append({"date": ex, "text": text, "factor": factor})
    gaps = [e for e in exright.breaks(code, closes) if e["date"] <= until and e["date"] not in explained]
    left = exright.since({code: gaps}, code, since)
    if left:
        out.blocked = exright.note(left)
    return out
