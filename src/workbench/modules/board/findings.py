"""看板核心结论：逐个指标看有没有越过参考线，越线的排在看板最前面，提示机会和风险。

只读 engine.py 已经算好的序列（to_legacy() 还原的结构），不改口径，也不写进数据集：读取时现算，
改规则后不用重新生成看板。规则分两类，页面上逐条写明：
- “看板原有”：参考线来自旧看板的图和摘要卡（ERP ±1σ/±2σ、五年之锚 ±20%、RSI 70/30、P90/P10 等）；
- “本次新增”：原来没有参考线的指标，进入自身历史最高或最低 5% 才提示，只说位置，不判断机会还是风险。

强弱：越过最外层的线为“强”，只越过内层的线或只是接近为“弱”；日线 RSI 噪音大，固定为“弱”。
数据比看板里最新的日期旧太多、或者没有数值的指标不下结论，写明原因。
"""

from __future__ import annotations

import calendar
import math
from collections.abc import Callable
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel

from workbench.calendar import is_trading_day
from workbench.modules.board.pages import guess_freq
from workbench.modules.board.signals import js_round

Side = Literal["opportunity", "risk", "extreme"]
Level = Literal["strong", "weak"]
Zone = tuple[Side, Level, str] | None  # 方向、强弱、结论

ORIGINAL = "看板原有"
ADDED = "本次新增"
TAIL_PCT = 5  # 没有参考线的指标：进入历史最高 / 最低 5% 才提示
MIN_SAMPLES = 40  # 样本太少时分位没有意义
# 最新值比看板里最新的日期旧这么多就不下结论（按频率；季频数据公布本来就晚）。
# 日频按 A 股交易日数，长假休市不算；其余按自然日。
STALE_DAYS = {"D": 7, "W": 14, "M": 75, "Q": 150}
UNIT = {"D": "个交易日", "W": "周", "M": "个月", "Q": "个季度"}


class FindingName(BaseModel):
    name: str
    value: float
    new: bool


class Check(BaseModel):
    """一个指标的检查结果。side 为空：没有越线，或者 reason 里写明为什么没法判断。"""

    id: str
    title: str
    page: str  # overview / rotation / style / topic
    panel: str  # 对应图表的面板 ID，点结论跳过去
    rule: str
    source: str  # 看板原有 / 本次新增
    side: Side | None = None
    level: Level | None = None
    verdict: str = ""
    value: str = ""
    date: str | None = None
    pct: int | None = None  # 历史分位：不高于最新值的样本占比
    since: str | None = None  # 分位的样本起点
    new: bool = False  # 这一期才越线（或从弱升到强）
    streak: str = ""
    names: list[FindingName] = []
    reason: str = ""


class Findings(BaseModel):
    asof: str
    triggered: list[Check]  # 越线的，已按强弱、是否新出现排好
    normal: list[Check]
    unjudged: list[Check]


# ---------------------------------------------------------------- 工具
def _sgn(v: float, nd: int = 2) -> str:
    return f"{v:+.{nd}f}".replace("-", "−")


def _iso(d: str) -> str:
    """猪周期的日期是 YYYY-MM，按月末算。"""
    if len(d) == 7:
        y, m = int(d[:4]), int(d[5:7])
        return f"{d}-{calendar.monthrange(y, m)[1]:02d}"
    return d[:10]


def _lag(asof: str, d: str) -> int:
    return (date.fromisoformat(_iso(asof)) - date.fromisoformat(_iso(d))).days


def _stale(asof: str, d: str, freq: str) -> bool:
    lag = _lag(asof, d)
    if freq == "D":
        start = date.fromisoformat(_iso(d))
        lag = sum(is_trading_day(start + timedelta(days=k)) for k in range(1, lag + 1))
    return lag > STALE_DAYS[freq]


def _judge(
    base: Check,
    asof: str,
    dates: list[str],
    values: list,
    zone: Callable[[int], Zone],
    fmt: Callable[[float], str],
    *,
    show_pct: bool = True,
    unit: str | None = None,
    min_samples: int = 1,
) -> Check:
    idx = [i for i, v in enumerate(values) if v is not None and math.isfinite(v)]
    if not idx:
        base.reason = "没有数值"
        return base
    last = idx[-1]
    base.date = dates[last]
    base.value = fmt(values[last])
    freq = guess_freq([_iso(dates[i]) for i in idx[-MIN_SAMPLES:]])
    if _stale(asof, dates[last], freq):
        base.reason = f"最新值停在 {dates[last]}，比看板最新数据早 {_lag(asof, dates[last])} 天"
        return base
    if len(idx) < min_samples:
        base.reason = f"只有 {len(idx)} 个样本，不到 {min_samples} 个"
        return base
    if show_pct:
        base.pct = js_round(sum(1 for i in idx if values[i] <= values[last]) / len(idx) * 100)
        base.since = dates[idx[0]]
    hit = zone(last)
    if hit is None:
        return base
    base.side, base.level, base.verdict = hit
    n = 0
    for i in reversed(idx):
        z = zone(i)
        # 从弱升到强算新出现；从强回落到弱不算
        if z is None or z[0] != hit[0] or (hit[1] == "strong" and z[1] == "weak"):
            break
        n += 1
    base.new = n == 1 and len(idx) > 1
    base.streak = f"持续 {n} {unit or UNIT[freq]}"
    return base


def _macro(d: dict, sheet: str, label: str) -> tuple[list[str], list]:
    for m in d["macro"]:
        if m["name"] != sheet:
            continue
        for s in m["series"]:
            if s["label"] == label:
                if "values" in s:
                    return m["dates"], s["values"]
                return [p[0] for p in s["points"]], [p[1] for p in s["points"]]
    return [], []


# ---------------------------------------------------------------- 有参考线的指标
def _erp(d: dict, asof: str) -> Check:
    dates, vals = _macro(d, "A股风险指数", "A股ERP")
    nn = [v for v in vals if v is not None]
    mean = sum(nn) / len(nn) if nn else 0.0
    sd = math.sqrt(sum((v - mean) ** 2 for v in nn) / len(nn)) if nn else 0.0  # 与图上的 σ 线同口径

    def zone(i: int) -> Zone:
        v = vals[i]
        if not sd:
            return None
        if v > mean + sd:
            strong = v > mean + 2 * sd
            return "opportunity", "strong" if strong else "weak", f"A股整体便宜，ERP 高于 +{2 if strong else 1}σ"
        if v < mean - sd:
            strong = v < mean - 2 * sd
            return "risk", "strong" if strong else "weak", f"A股整体偏贵，ERP 低于 −{2 if strong else 1}σ"
        return None

    c = Check(id="erp", title="A股风险溢价 ERP", page="overview", panel="n0", source=ORIGINAL,
              rule="高于历史均值 +1σ 机会（+2σ 强），低于 −1σ 风险（−2σ 强）")
    return _judge(c, asof, dates, vals, zone, lambda v: f"{_sgn(v)}%")


def _anchor(d: dict, asof: str) -> Check:
    a = d["anchor"]
    close, ma, up, low = a["close"], a["ma1250"], a["upper"], a["lower"]
    dev = [None if c is None or not m else (c / m - 1) * 100 for c, m in zip(close, ma, strict=True)]

    def zone(i: int) -> Zone:
        c, u, lo = close[i], up[i], low[i]
        if not c or not u or not lo:
            return None
        if c >= u:
            return "risk", "strong", "万得全A 突破五年之锚上轨（+20%）"
        if c <= lo:
            return "opportunity", "strong", "万得全A 跌破五年之锚下轨（−20%）"
        if (u / c - 1) * 100 < 2:
            return "risk", "weak", "万得全A 逼近五年之锚上轨，不到 2%"
        if (c / lo - 1) * 100 < 2:
            return "opportunity", "weak", "万得全A 逼近五年之锚下轨，不到 2%"
        return None

    c = Check(id="anchor", title="万得全A 偏离五年之锚", page="overview", panel="m1", source=ORIGINAL,
              rule="越过 MA1250 的 ±20% 为强，离上轨或下轨不到 2% 为弱（下轨 2% 是按上轨对称补的）")
    return _judge(c, asof, a["dates"], dev, zone, lambda v: f"{_sgn(v)}%", show_pct=False)


def _rsi(d: dict, asof: str, key: str) -> Check:
    dates, vals = d[key]["dates"], d[key]["rsi"]
    weekly = key == "rsi_w"
    level: Level = "strong" if weekly else "weak"
    label = "周线" if weekly else "日线"

    def zone(i: int) -> Zone:
        if vals[i] >= 70:
            return "risk", level, f"万得全A {label}超买，短期拥挤"
        if vals[i] <= 30:
            return "opportunity", level, f"万得全A {label}超卖，留意反弹"
        return None

    c = Check(id=key, title=f"万得全A {label} RSI14", page="overview", panel="m3" if weekly else "m2",
              source=ORIGINAL, rule="≥70 超买，≤30 超卖" + ("" if weekly else "；日线噪音大，只算弱提示"))
    out = _judge(c, asof, dates, vals, zone, lambda v: f"{v:.2f}")
    if weekly and out.date and out.date > asof:
        out.value += "（本周未走完）"
        out.date = asof
    return out


def _fund(d: dict, asof: str) -> Check:
    f = d["fund"]
    vals = f["rolling3y"]

    def zone(i: int) -> Zone:
        if vals[i] > 30:
            return "risk", "strong", "偏股基金三年年化进入泡沫区"
        if vals[i] < -10:
            return "opportunity", "strong", "偏股基金三年年化进入抄底区"
        return None

    c = Check(id="fund", title="偏股基金三年滚动年化", page="overview", panel="m4", source=ORIGINAL,
              rule="高于 30% 泡沫区，低于 −10% 抄底区")
    return _judge(c, asof, f["dates"], vals, zone, lambda v: f"{_sgn(v)}%")


def _odds(d: dict, asof: str, key: str, panel: str) -> Check:
    g = d["style_odds"][key]
    sp, rsi, hi, lo = g["spread"], g["rsi"], g["p90"], g["p10"]
    grow, value = g["grow"], g["value"]

    def zone(i: int) -> Zone:
        r = rsi[i]
        if sp[i] > hi:
            strong = r is not None and r > 70
            return "risk", "strong" if strong else "weak", f"{grow}相对{value}涨得过快" + ("，双共振过热" if strong else "")
        if sp[i] < lo:
            strong = r is not None and r < 30
            return "opportunity", "strong" if strong else "weak", (
                f"{grow}相对{value}超跌" + ("，双共振、赔率高" if strong else "")
            )
        return None

    c = Check(id=f"odds_{key}", title=f"{grow} vs {value} 40日差", page="style", panel=panel, source=ORIGINAL,
              rule="高于 P90 风险，低于 P10 机会；RSI14 同时 >70 或 <30（双共振）为强")
    return _judge(c, asof, g["dates"], sp, zone, lambda v: f"{_sgn(v)}%")


def _dividend(d: dict, asof: str) -> Check:
    v = d["dividend"]
    sp = v["spread"]

    def zone(i: int) -> Zone:
        b2d, b1d, b1u, b2u = (v[k][i] for k in ("band2d", "band1d", "band1u", "band2u"))
        if None in (b2d, b1d, b1u, b2u) or b2u <= b2d:
            return None
        if sp[i] < b1d:
            strong = sp[i] < b2d
            return "opportunity", "strong" if strong else "weak", f"红利资产偏便宜，低于 −{2 if strong else 1}σ"
        if sp[i] >= b1u:
            strong = sp[i] >= b2u
            return "risk", "strong" if strong else "weak", f"红利资产偏贵，高于 +{2 if strong else 1}σ"
        return None

    c = Check(id="dividend", title="红利股债收益差", page="style", panel="n5", source=ORIGINAL,
              rule="10Y 国债收益率 − 中证红利股息率：低于 −1σ 机会（−2σ 强），高于 +1σ 风险（+2σ 强）")
    return _judge(c, asof, v["dates"], sp, zone, lambda x: f"{_sgn(x)}%")


def _liquor(d: dict, asof: str) -> Check:
    p = d["liquor"]["pe"]
    pe = p["pe"]

    def zone(i: int) -> Zone:
        if pe[i] < 18:
            return "opportunity", "strong", "白酒估值进入底部区间，低于 18x"
        if pe[i] > 25:
            return "risk", "strong", "白酒估值进入高估区间，高于 25x"
        return None

    c = Check(id="liquor_pe", title="申万白酒Ⅱ PE(TTM)", page="topic", panel="lq1", source=ORIGINAL,
              rule="低于 18x 底部区间，高于 25x 高估区间")
    return _judge(c, asof, p["dates"], pe, zone, lambda v: f"{v:.2f}x")


def _sector(s: dict, i: int, asof: str) -> Check:
    dev = s["dev"]

    def zone(k: int) -> Zone:
        if dev[k] >= 0.15:
            return "risk", "strong", f"{s['name']}短线过热，高出 20 日均线 15% 以上"
        if dev[k] <= -0.15:
            return "opportunity", "strong", f"{s['name']}短线超跌，低于 20 日均线 15% 以上，等企稳"
        return None

    c = Check(id=f"sector_{i}", title=f"{s['name']}均线偏离度", page="rotation", panel=f"s{i}", source=ORIGINAL,
              rule="对数偏离度 ≥15% 过热，≤−15% 超跌")
    return _judge(c, asof, s["dates"], dev, zone, lambda v: f"{_sgn(v * 100)}%")


# ---------------------------------------------------------------- 行业偏离度：一条结论对应一组行业
def _industries(d: dict, asof: str) -> list[Check]:
    lb = d["logbias"]

    def make(id_: str, title: str, rule: str, source: str) -> Check:
        return Check(id=id_, title=title, page="rotation", panel="m5", rule=rule, source=source)

    hot = make("ind_hot", "过热行业", "LOGBIAS ≥15", ORIGINAL)
    stop = make("ind_stop", "跌破止损线的行业", "LOGBIAS ≤−5；超过全部行业 40% 为强", ORIGINAL)
    main = make("ind_main", "新进主线的行业", "LOGBIAS 前一日不高于 5，最新升到 5~15 之间", ADDED)
    out = [hot, stop, main]
    order = sorted(range(len(lb["dates"])), key=lambda k: lb["dates"][k])
    now = [row[order[-1]] for row in lb["values"]] if order else []
    prev = [row[order[-2]] for row in lb["values"]] if len(order) > 1 else [None] * len(now)
    total, have = len(now), sum(1 for v in now if v is not None)
    day = lb["dates"][order[-1]] if order else None
    for c in out:
        c.date = day
        if not have or day is None:
            c.reason = "没有数值"
        elif _stale(asof, day, "D"):
            c.reason = f"最新值停在 {day}，比看板最新数据早 {_lag(asof, day)} 天"
    if hot.reason:
        return out
    if len(order) < 2:
        main.reason = "只有一天数据，没法和前一日比"
    missing = f"；另有 {total - have} 个行业当天没有数值" if have < total else ""

    def pick(test: Callable[[float], bool]) -> list[FindingName]:
        # 前一日缺数时说不清是不是新出现，不标“新”
        return [
            FindingName(name=n, value=v, new=p is not None and not test(p))
            for n, v, p in zip(lb["names"], now, prev, strict=True)
            if v is not None and test(v)
        ]

    def fill(c: Check, names: list[FindingName], side: Side, level: Level, verdict: str) -> None:
        c.value = f"{len(names)}/{total} 个行业{missing}"
        if names:
            c.side, c.level, c.verdict, c.names = side, level, verdict, names
            c.new = any(n.new for n in names)

    hots = sorted(pick(lambda v: v >= 15), key=lambda n: -n.value)
    fill(hot, hots, "risk", "strong", f"{len(hots)} 个行业短线过热")
    stops = sorted(pick(lambda v: v <= -5), key=lambda n: n.value)
    wide = bool(total) and js_round(len(stops) / total * 100) > 40
    fill(stop, stops, "risk", "strong" if wide else "weak",
         f"{len(stops)} 个行业跌破止损线" + ("，市场广度偏弱" if wide else ""))
    if not main.reason:
        ups = [
            FindingName(name=n, value=v, new=True)
            for n, v, p in zip(lb["names"], now, prev, strict=True)
            if v is not None and p is not None and 5 < v < 15 and p <= 5
        ]
        ups.sort(key=lambda n: -n.value)
        fill(main, ups, "opportunity", "weak", f"{len(ups)} 个行业新进主线")
    return out


# ---------------------------------------------------------------- 没有参考线的指标：只看历史最高 / 最低 5%
def _tail(
    asof: str, id_: str, title: str, page: str, panel: str, series: tuple[list[str], list],
    fmt: Callable[[float], str], high: str, low: str, unit: str | None = None,
) -> Check:
    dates, vals = series
    nn = [v for v in vals if v is not None]

    def zone(i: int) -> Zone:
        v = vals[i]
        if sum(1 for x in nn if x >= v) / len(nn) * 100 <= TAIL_PCT:
            return "extreme", "weak", high
        if sum(1 for x in nn if x <= v) / len(nn) * 100 <= TAIL_PCT:
            return "extreme", "weak", low
        return None

    c = Check(id=id_, title=title, page=page, panel=panel, source=ADDED,
              rule=f"进入自身历史最高或最低 {TAIL_PCT}%，只提示位置")
    return _judge(c, asof, dates, vals, zone, fmt, unit=unit, min_samples=MIN_SAMPLES)


def _tails(d: dict, asof: str) -> list[Check]:
    def pct(v: float) -> str:
        return f"{_sgn(v)}%"

    def num(v: float) -> str:
        return f"{v:.3f}"

    out = []
    for id_, label, name in (
        ("ratio_value", "沪深300/全A（价值）", "大盘价值"),
        ("ratio_growth", "创业板指/全A（成长）", "成长"),
        ("ratio_micro", "中证2000/全A（微盘）", "微盘"),
    ):
        out.append(_tail(asof, id_, label, "style", "n1", _macro(d, "A股风格", label), num,
                         f"{name}相对全A 处在历史高位", f"{name}相对全A 处在历史低位"))
    out.append(_tail(asof, "liquidity", "剩余流动性（M2−GDP）", "overview", "n3",
                     _macro(d, "剩余流动性与股市房市", "M2同比−GDP同比"), pct,
                     "剩余流动性处在历史高位", "剩余流动性处在历史低位"))
    out.append(_tail(asof, "house_sales", "商品房销售额累计同比", "overview", "n3",
                     _macro(d, "剩余流动性与股市房市", "商品房销售额累计同比"), pct,
                     "商品房销售增速处在历史高位", "商品房销售增速处在历史低位"))
    out.append(_tail(asof, "house_price", "二手房价格同比", "style", "n2",
                     _macro(d, "中国大类资产价格走势", "二手房价格同比"), pct,
                     "二手房价格增速处在历史高位", "二手房价格增速处在历史低位"))
    out.append(_tail(asof, "us_real", "美债10Y实际收益率", "style", "n4",
                     _macro(d, "黄金与美债实际利率", "美债10Y实际收益率"), pct,
                     "美债实际利率处在历史高位，压制金价", "美债实际利率处在历史低位，利于金价"))
    mt = d["liquor"]["maotai"]
    out.append(_tail(asof, "maotai_ratio", "飞天茅台批价/出厂价", "topic", "lq2", (mt["dates"], mt["ratio"]), num,
                     "茅台渠道利润处在历史高位", "茅台渠道利润处在历史低位", "天"))
    out.append(_tail(asof, "maotai_relpe", "茅台PE/沪深300PE", "topic", "lq2", (mt["dates"], mt["relpe"]), num,
                     "茅台相对沪深300 估值处在历史高位", "茅台相对沪深300 估值处在历史低位", "天"))
    h = d["hog"]
    out.append(_tail(asof, "sow", "能繁母猪存栏同比", "topic", "hog", (h["dates"], h["sow"]), pct,
                     "能繁母猪存栏增速处在历史高位，按领先关系压制后续猪价",
                     "能繁母猪存栏收缩到历史低位，按领先关系利于后续猪价"))
    out.append(_tail(asof, "hog_cpi", "猪肉CPI同比", "topic", "hog", (h["dates"], h["cpi"]), pct,
                     "猪价涨幅处在历史高位", "猪价跌幅处在历史低位"))
    return out


def _latest(d: dict) -> str:
    """看板里日频数据的最新日期。不只看万得全A：它自己没刷新时，也要能认出它是旧的。"""
    days = [d["summary"]["asof"], *d["logbias"]["dates"], *d["fund"]["dates"][-1:]]
    days += [x for s in d["sectors"] for x in s["dates"][-1:]]
    return max(days)


def compute(d: dict) -> Findings:
    """d 是 engine.build() 的结构（或 to_legacy() 的还原结果）。"""
    asof = _latest(d)
    checks = [
        _erp(d, asof),
        _anchor(d, asof),
        _rsi(d, asof, "rsi_w"),
        _rsi(d, asof, "rsi_d"),
        _fund(d, asof),
        *_industries(d, asof),
        *(_sector(s, i, asof) for i, s in enumerate(d["sectors"])),
        _odds(d, asof, "g1", "so1"),
        _odds(d, asof, "g2", "so2"),
        _dividend(d, asof),
        _liquor(d, asof),
        *_tails(d, asof),
    ]
    hit = [c for c in checks if c.side]
    hit.sort(key=lambda c: (c.level != "strong", not c.new))  # 稳定排序：同级保持上面的顺序
    return Findings(
        asof=asof,
        triggered=hit,
        normal=[c for c in checks if not c.side and not c.reason],
        unjudged=[c for c in checks if c.reason],
    )
