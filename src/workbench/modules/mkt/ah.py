"""A+H 两地除权日不同：把两边收盘价还原到同一口径，再算溢价和港股 PE。

同一笔分红、送转，两地除权日常差几天到两个月（多数是 H 股在前）。这段时间一边的价格已经扣掉、另一边还没有，
直接相除会多出或少掉一截假的溢价；送转时能差一倍。做法是找出“一边已除权、另一边还没有”的事件，
把还没除权那一边按除权公式还原：（价格 − 每股派现）÷（1 + 每股送转）。

配对：同一天的多行先合并；送转比例相同、每股派现折人民币相差 5% 以内（两地折算汇率不同）、除权日相差不超过
120 天的，算同一笔。H 股先除权而 A 股还没公告除权日时，只认最近 90 天的 H 股事件。
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

PAIR_DAYS = 120
H_ALONE_DAYS = 90
CASH_TOL = 0.05


@dataclass
class Event:
    ex: str
    cash: float | None  # 每股派现，人民币；读不出是 None
    ratio: float  # 每 1 股新增股数


def _days(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def hk_cash_cny(text: str, rate: float | None) -> float | None:
    """港股方案文字 → 每股派现（人民币）。没有派现返回 0；写了派现却读不懂返回 None。"""
    head = re.match(r"每([\d.]*)股派", text or "")
    per = float(head.group(1) or 1) if head else 1.0
    m = re.search(r"人民币\s*([\d.]+)元", text or "")
    if m:
        return float(m.group(1)) / per
    m = re.search(r"港币\s*([\d.]+)元", text or "")
    if m:
        return float(m.group(1)) * rate / per if rate else None
    return None if re.search(r"派[^,，;；]*元", text or "") else 0.0


def events(actions: list[dict], rate: float | None, hk: bool) -> list[Event]:
    """按除权日合并后的分红送转；配股不在这里（见 rights_dates）。"""
    by: dict[str, Event] = {}
    for r in actions:
        if r.get("kind") == "配股":
            continue
        cash = hk_cash_cny(r.get("text") or "", rate) if hk else (r.get("cash") or 0.0)
        ratio = r.get("share_ratio") or 0.0
        e = by.setdefault(r["ex_date"], Event(r["ex_date"], 0.0, 0.0))
        e.cash = None if cash is None or e.cash is None else e.cash + cash
        e.ratio += ratio
    return sorted((e for e in by.values() if e.cash != 0 or e.ratio), key=lambda e: e.ex)


def _same(a: Event, h: Event) -> bool:
    if a.cash is None or h.cash is None or abs(a.ratio - h.ratio) > 1e-6:
        return False
    return abs(a.cash - h.cash) <= max(0.002, CASH_TOL * max(a.cash, h.cash))


def pairs(a: list[Event], h: list[Event]) -> list[tuple[Event | None, Event]]:
    """每个 H 股事件配上对应的 A 股事件，除权日最近的先配；配不上的 A 为 None。"""
    cand = sorted((abs(_days(x.ex, y.ex)), i, j) for i, x in enumerate(a) for j, y in enumerate(h) if _same(x, y))
    used: set[int] = set()
    got: dict[int, Event] = {}
    for gap, i, j in cand:
        if gap <= PAIR_DAYS and i not in used and j not in got:
            used.add(i)
            got[j] = a[i]
    return [(got.get(j), y) for j, y in enumerate(h)]


def pending(matched: list[tuple[Event | None, Event]], a_date: str,
            h_date: str) -> tuple[list[Event], list[Event]]:
    """(A 股价里还没扣的, H 股价里还没扣的)。"""
    on_a: list[Event] = []
    on_h: list[Event] = []
    for a, h in matched:
        h_done = h.ex <= h_date
        if a is None:
            if h_done and _days(h.ex, h_date) <= H_ALONE_DAYS:
                on_a.append(h)
            continue
        a_done = a.ex <= a_date
        if h_done and not a_done:
            on_a.append(h)  # 用 H 股事件里的金额：A 股这笔可能还没公告
        elif a_done and not h_done:
            on_h.append(a)
    return on_a, on_h


def restate(price: float, todo: list[Event]) -> float | None:
    """把 todo 里的事件从价格里扣掉；有读不出的金额或扣完不是正数返回 None。"""
    for e in todo:
        if e.cash is None:
            return None
        price = (price - e.cash) / (1 + e.ratio)
    return price if price > 0 else None


def describe(todo: list[Event]) -> str:
    out = []
    for e in todo:
        parts = [f"每股派 {e.cash:.4g} 元" if e.cash else "", f"每股送转 {e.ratio:.4g} 股" if e.ratio else ""]
        out.append(f"H 股 {e.ex} " + "、".join(x for x in parts if x))
    return "；".join(out)


def share_factor(matched: list[tuple[Event | None, Event]], snap: str, h_date: str) -> float:
    """快照日倒推出的总股本要乘几，才和 h_date 的 H 股价同一口径。快照按 A 股是否已除权认。"""
    factor = 1.0
    for a, h in matched:
        if not h.ratio:
            continue
        in_price = h.ex <= h_date
        in_snap = a.ex <= snap if a else _days(h.ex, snap) >= H_ALONE_DAYS
        if in_price and not in_snap:
            factor *= 1 + h.ratio
        elif in_snap and not in_price:
            factor /= 1 + h.ratio
    return factor
