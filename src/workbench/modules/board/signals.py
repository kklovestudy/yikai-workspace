"""看板关键信号：旧看板前端 computeSummary() / renderThermometer() / styleTag() 的 Python 版。

旧看板在浏览器里现算“今日摘要”；工作台改为生成看板时算好，写进 board.overview 的 charts.json，
总览页摘要卡和首页驾驶舱都读它（摘要要用到行业轮动、风格、白酒几页的数据，前端不必把 4 页都取来）。
取整按 JS 的 Math.round（.5 向上），阈值和文字与旧看板一致。
"""

from __future__ import annotations

import math
from typing import Any


def js_round(x: float) -> int:
    return math.floor(x + 0.5)


def _r(x: float | None, nd: int = 2) -> float | None:
    return None if x is None else round(x, nd)


def last_not_null(arr: list) -> tuple[Any, int]:
    for i in range(len(arr) - 1, -1, -1):
        if arr[i] is not None:
            return arr[i], i
    return None, -1


def _prev_not_null(arr: list, i: int) -> Any:
    for k in range(i - 1, -1, -1):
        if arr[k] is not None:
            return arr[k]
    return None


def _macro(d: dict, sheet: str, label: str) -> tuple[list | None, list | None]:
    """(数值列表, 对应日期)：values 型对齐表级日期轴，points 型取点对。"""
    for m in d.get("macro") or []:
        if m["name"] != sheet:
            continue
        for s in m["series"]:
            if s["label"] != label:
                continue
            if "values" in s:
                return s["values"], m["dates"]
            return [p[1] for p in s["points"]], [p[0] for p in s["points"]]
    return None, None


def style_tag(g: dict | None) -> dict:
    """风格赔率状态：hot 过热偏贵 / dip 超跌高赔率 / mid 中性 / none 无数据。"""
    if not g or not g.get("spread"):
        return {"key": "none", "text": "无数据"}
    n = len(g["spread"]) - 1
    sp, rsi = g["spread"][n], g["rsi"][n]
    if sp is None:
        return {"key": "none", "text": "无数据"}
    if sp > g["p90"]:
        if rsi is not None and rsi > 70:
            return {"key": "hot", "text": "过热 · 双共振"}
        return {"key": "hot", "text": "偏贵（>P90）"}
    if sp < g["p10"]:
        if rsi is not None and rsi < 30:
            return {"key": "dip", "text": "超跌 · 高赔率"}
        return {"key": "dip", "text": "偏宜（<P10）"}
    return {"key": "mid", "text": "中性区间"}


def _odds(g: dict | None) -> dict | None:
    if not g or not g.get("spread"):
        return None
    n = len(g["spread"]) - 1
    sp = g["spread"][n]
    prev = g["spread"][n - 1] if n > 0 else None
    return {
        "title": g["title"],
        "date": g["end"],
        "spread": sp,
        "delta": _r(sp - prev) if sp is not None and prev is not None else None,
        "rsi": g["rsi"][n],
        "pct": g["last_pct"],
        "tag": style_tag(g),
    }


def compute(d: dict) -> dict:
    a = d["anchor"]
    n = len(a["dates"]) - 1
    close, ma, upper = a["close"][n], a["ma1250"][n], a["upper"][n]
    dev = (close / ma - 1) * 100 if close is not None and ma else None
    up_dist = (upper / close - 1) * 100 if upper is not None and close else None
    roll, _ = last_not_null(d["fund"]["rolling3y"])

    # A股ERP：最新值、前值、历史分位（越低越贵）
    erp = erp_prev = erp_pct = erp_date = None
    vals, dates = _macro(d, "A股风险指数", "A股ERP")
    if vals:
        erp, i = last_not_null(vals)
        if erp is not None:
            nn = [v for v in vals if v is not None]
            erp_pct = js_round(sum(1 for v in nn if v <= erp) / len(nn) * 100) if nn else None
            erp_prev = _prev_not_null(vals, i)
            erp_date = dates[i] if dates and i < len(dates) else None

    # 剩余流动性：最新值与季度环比
    liq_last = liq_delta = None
    vals, _ = _macro(d, "剩余流动性与股市房市", "M2同比−GDP同比")
    if vals:
        vs = [v for v in vals if v is not None]
        liq_last = vs[-1] if vs else None
        liq_prev = vs[-2] if len(vs) > 1 else None
        if liq_last is not None and liq_prev is not None:
            liq_delta = round(liq_last - liq_prev, 2)

    # 周线 RSI
    rw = d.get("rsi_w", {}).get("rsi") or []
    rsi_w, iw = last_not_null(rw)
    rsi_w_prev = _prev_not_null(rw, iw) if iw >= 0 else None

    # LOGBIAS：最新列的过热 / 止损行业、前一列计数
    lb = d["logbias"]
    di = 0
    for k in range(1, len(lb["dates"])):
        if lb["dates"][k] > lb["dates"][di]:
            di = k
    order = sorted(range(len(lb["dates"])), key=lambda q: lb["dates"][q])
    di2 = order[-2] if len(order) > 1 else -1
    hot_names, stop_names = [], []
    prev_hot = prev_stop = 0
    for r, row in enumerate(lb["values"]):
        if di2 >= 0 and row[di2] is not None:
            if row[di2] >= 15:
                prev_hot += 1
            elif row[di2] <= -5:
                prev_stop += 1
        v = row[di] if lb["dates"] else None
        if v is None:
            continue
        if v >= 15:
            hot_names.append(lb["names"][r])
        elif v <= -5:
            stop_names.append(lb["names"][r])
    total = len(lb["names"])
    stop_pct = js_round(len(stop_names) / total * 100) if total else None

    # 红利股债收益差在 σ 通道里的位置
    div = None
    dv = d.get("dividend")
    if dv and dv.get("spread"):
        sp, i = last_not_null(dv["spread"])
        div = {"spread": sp, "band": None, "key": "mid", "pos": None, "date": None}
        cols = [dv[k][i] if i >= 0 else None for k in ("mean", "band1d", "band1u", "band2d", "band2u")]
        if sp is not None and all(c is not None for c in cols):
            m, b1d, b1u, b2d, b2u = cols
            div["date"] = dv["dates"][i]
            if b2u > b2d:
                div["pos"] = max(0.0, min(100.0, (sp - b2d) / (b2u - b2d) * 100))
            if sp > b2u:
                div.update(band="高于 +2σ（历史极便宜）", key="dip")
            elif sp > b1u:
                div.update(band="+1σ ~ +2σ（偏便宜）", key="dip")
            elif sp > m:
                div["band"] = "均值 ~ +1σ（中性偏宜）"
            elif sp > b1d:
                div["band"] = "−1σ ~ 均值（中性偏贵）"
            elif sp > b2d:
                div.update(band="−2σ ~ −1σ（偏贵）", key="hot")
            else:
                div.update(band="低于 −2σ（历史极贵）", key="hot")

    # 白酒 PE(TTM) 估值档：18x 底部 / 25x 高估
    liquor_pe = None
    lq = d.get("liquor")
    if lq and lq.get("pe"):
        pe, i = last_not_null(lq["pe"]["pe"])
        if pe is not None:
            tag = "低估" if pe < 18 else "高估" if pe > 25 else "中性"
            line = 18 if pe < 18 else 25
            liquor_pe = {
                "pe": pe,
                "date": lq["pe"]["dates"][i],
                "tag": tag,
                "line": line,
                "dist": (pe / line - 1) * 100,
            }

    # 刻舟求剑次月推演：同锚点后 21 个交易日的对标涨幅，±10 日加窗取中位
    boat_out = None
    if lq and lq.get("boat") and lq["boat"]["left_vals"]:
        bv = lq["boat"]["left_vals"]
        pos = len(lq["boat"]["right_vals"]) - 1
        hz = 21
        if pos >= 0 and pos + hz < len(bv) and bv[pos]:
            fwd = []
            for o in range(-10, 11):
                p = pos + o
                if p >= 0 and p + hz < len(bv) and bv[p] and bv[p + hz] is not None:
                    fwd.append((bv[p + hz] / bv[p] - 1) * 100)
            fwd.sort()
            med = fwd[len(fwd) // 2] if fwd else None
            base = (bv[pos + hz] / bv[pos] - 1) * 100 if bv[pos + hz] is not None else None
            boat_out = {
                "base": base,
                "med": med,
                "lo": fwd[0] if fwd else None,
                "hi": fwd[-1] if fwd else None,
                "n": len(fwd),
                "verdict": None
                if med is None
                else "上涨"
                if med >= 2
                else "下跌"
                if med <= -2
                else "震荡",
            }

    # 市场综合温度：估值分位 + 行业广度 + 周RSI 等权，0 冰点 / 100 过热
    h_e = 50 if erp_pct is None else 100 - erp_pct
    h_b = 50 if stop_pct is None else 100 - stop_pct
    h_m = 50 if rsi_w is None else max(0.0, min(100.0, (rsi_w - 30) / 40 * 100))
    temp = js_round((h_e + h_b + h_m) / 3)

    so = d.get("style_odds") or {}
    counts = d["summary"]["logbias_counts"]
    return {
        "asof": a["dates"][n],
        "thermo": {
            "value": temp,
            "label": "偏热" if temp >= 70 else "偏冷" if temp <= 30 else "中性",
            "parts": {"valuation": h_e, "breadth": h_b, "momentum": _r(h_m, 1)},
        },
        "anchor": {
            "close": close,
            "ma1250": ma,
            "dev": dev,
            "up_dist": up_dist,
            "near_upper": up_dist is not None and up_dist < 2,
        },
        "erp": {"value": erp, "prev": erp_prev, "pct": erp_pct, "date": erp_date},
        "roll3y": roll,
        "rsi_w": {"value": rsi_w, "prev": rsi_w_prev},
        "logbias": {
            "date": lb["dates"][di] if lb["dates"] else None,
            "overheated": counts["overheated"],
            "mainline": counts["mainline"],
            "stoploss": counts["stoploss"],
            "total": total,
            "stop_pct": stop_pct,
            "prev_hot": prev_hot,
            "prev_stop": prev_stop,
            "hot_names": hot_names,
            "stop_names": stop_names,
        },
        "liquidity": {"value": liq_last, "delta": liq_delta},
        "odds": {"g1": _odds(so.get("g1")), "g2": _odds(so.get("g2"))},
        "dividend": div,
        "liquor_pe": liquor_pe,
        "boat": boat_out,
    }


# ---------------------------------------------------------------- 首页走势线
TREND_POINTS = 60  # 一条走势线最多给前端这么多个点


def _thin(values: list | None, last: int) -> list[float]:
    """最近 last 个有数的值，等距抽到 TREND_POINTS 个以内；最新值一定保留。"""
    v = [x for x in values or [] if x is not None][-last:]
    if len(v) <= TREND_POINTS:
        return v
    step = (len(v) - 1) / (TREND_POINTS - 1)
    return [v[js_round(i * step)] for i in range(TREND_POINTS)]


def trends(d: dict) -> dict:
    """首页四个指标的走势和跌破止损线的行业明细。只从算好的序列里截取，止损线和 compute() 同一个。"""
    erp, _ = _macro(d, "A股风险指数", "A股ERP")
    liquidity, _ = _macro(d, "剩余流动性与股市房市", "M2同比−GDP同比")
    g1 = (d.get("style_odds") or {}).get("g1") or {}
    lb = d["logbias"]
    stops = []
    if lb["dates"]:
        di = max(range(len(lb["dates"])), key=lambda k: lb["dates"][k])
        stops = [{"name": n, "value": row[di]} for n, row in zip(lb["names"], lb["values"], strict=False) if row[di] is not None and row[di] <= -5]
    return {
        "erp": _thin(erp, 250),
        "rsi_w": _thin(d.get("rsi_w", {}).get("rsi"), 52),
        "growth_value": _thin(g1.get("spread"), 250),
        "liquidity": _thin(liquidity, 20),
        "stops": sorted(stops, key=lambda s: s["value"]),
    }
