"""首页每日驾驶舱（PRD 8“首页驾驶舱：今天要看什么”）：把各应用已经算好的结果浮上来，不另算数据。

- freshness：按 PRD 过期判定（日频 A 股 15:30 / 港股 16:40，季频 4/30、8/31、10/31，PB-ROE 4/8/10 月末）；
- coverage：L1 覆盖公司的评级、目标价、现价、空间，加统一投资语言的偏离提示（currency.rating_signal）；
- catalysts：近 14 天的催化剂和已过期待核查（按今天重新判过期，不依赖扫描那天）；
- changes：近 7 天新出现的边际变化（三库合并，新的在前）。

某个应用没有数据时对应块返回 None 和原因，首页照常显示其他块。
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from workbench import freshness as fr

UPCOMING_DAYS = 14
CHANGE_DAYS = 7


def _freshness(store, kb_settings) -> list[dict]:
    from workbench.modules.fin.views import FinData, NoData
    from workbench.modules.mkt.views import MktData, last_check

    out: list[dict] = []
    if not store:
        return out
    # 看板：board.* 的最新数据日期
    board = [store.info(ds).manifest for ds in store.dataset_ids() if ds.startswith("board.")]
    dates = [m.data_date for m in board if m and m.data_date]
    if board:
        out.append({"key": "board", "label": "A股看板", "level": "warn", "link": "/board",
                    **fr.check_daily(max(dates) if dates else None, "A")})
    # 行情：按市场分别看。全市场最新日期正常不代表每只都正常：上次取数失败、保留旧数据的个股单独判
    mkt = MktData(store)
    q = mkt.table("mkt.daily_quote")
    if q is not None and len(q):
        qm = mkt.manifest("mkt.daily_quote")
        failed = dict((qm.extra or {}).get("failed") or {}) if qm else {}
        last_by = q.groupby("code")["date"].max()
        hk = q["code"].str.endswith(".HK")
        for mk, sel, label in (("A", ~hk, "行情 · A股"), ("HK", hk, "行情 · 港股")):
            if sel.any():
                item = {"key": f"mkt_{mk}", "label": label, "level": "warn", "link": "/data",
                        **fr.check_daily(q.loc[sel, "date"].max(), mk)}
                if item["status"] == "ok":
                    lag = _lagging(failed, last_by, mk, item["expected"])
                    if lag:
                        item["status"] = "stale"
                        item["failed"] = lag
                        item["note"] = (f"{len(lag)} 只上次取数失败，仍停在旧数据：" +
                                        "、".join(f"{c}（{d or '无'}）" for c, d in list(lag.items())[:6]) +
                                        ("等" if len(lag) > 6 else "") + "；这些股票的现价、空间和估值不是最新的")
                out.append(item)
    out += _fx_freshness(mkt, has_quotes=q is not None and len(q) > 0)
    x = last_check(mkt)
    if x and x["bad"]:
        out.append({"key": "mkt_xcheck", "label": "行情源核对", "level": "warn", "link": "/data", "status": "stale",
                    "latest": x["date"], "expected": None, "note": f"{x['date']} {x['text']}"})
    # 财务结果
    try:
        meta = FinData(store).meta()
    except NoData:
        meta = None
    if meta:
        d = meta.get("数据日期") or {}
        out.append({"key": "fin_period", "label": "财务报告期", "level": "warn", "link": "/screen",
                    **fr.check_quarterly(d.get("财务最新报告期"))})
        snap = fr.check_daily(d.get("行情快照日"), "A")
        if snap["status"] == "stale":
            snap["note"] += "；个股页估值已按最新收盘联动，筛选名单仍按快照"
        out.append({"key": "fin_snap", "label": "wb 行情快照", "level": "info", "link": "/screen", **snap})
        pb = (meta.get("PB-ROE") or {}).get("最近建档调仓日")
        out.append({"key": "pbroe", "label": "PB-ROE 调仓", "level": "warn", "link": "/screen?tab=pbroe",
                    **fr.check_rebalance(pb)})
    return out


def _fx_freshness(mkt, has_quotes: bool) -> list[dict]:
    """汇率单独判：行情照常更新时汇率也可能停住。两个币种取旧的那个。"""
    fx = mkt.table("mkt.fx")
    have = fx is not None and len(fx) > 0
    if not have and not has_quotes:
        return []
    latest = fx.groupby("pair")["date"].max().min() if have else None
    item = {"key": "mkt_fx", "label": "汇率", "level": "warn", "link": "/data",
            **fr.check_daily(latest, "A")}
    return [item]


def _lagging(failed: dict, last_by, market: str, expected: str) -> dict[str, str | None]:
    """上次取数失败、最新日线早于应有日期的个股 {代码: 最新日期}。"""
    out: dict[str, str | None] = {}
    for code in failed:
        if code.endswith(".HK") != (market == "HK"):
            continue
        d = last_by.get(code)
        if d is None or d < expected:
            out[code] = d
    return out


def _coverage(store, db_path: Path | None, kb_settings) -> dict[str, Any]:
    from workbench.modules.kb.views import KbData, ratings
    from workbench.modules.mkt.currency import rating_signal

    levels = set(kb_settings.pending_levels or ["L1"])
    r = ratings(KbData(store), db_path)
    rows = []
    for x in r["rows"]:
        lvl = x.get("coverage_level") or "L1"
        if lvl not in levels:
            continue
        sig = rating_signal(x.get("rating"), x.get("upside"), kb_settings.buy_min, kb_settings.sell_max)
        rows.append({k: x.get(k) for k in (
            "company", "code", "vault", "industry", "rating", "rating_raw", "target_raw", "target_adj", "target_factor", "currency", "price",
            "price_currency", "price_date", "upside", "upside_note", "rating_date", "latest_change_date",
            "latest_change_direction", "price_source", "n_overdue")} | sig)
    return {"rows": rows, "price_date": r["price_date"], "levels": sorted(levels),
            "buy_min": kb_settings.buy_min, "sell_max": kb_settings.sell_max}


def _catalysts(store, today: dt.date) -> dict[str, Any]:
    from workbench.modules.kb.parse import is_overdue
    from workbench.modules.kb.views import KbData, records

    data = KbData(store)
    cat = data.table("kb.catalysts")
    roots = {v["lib"]: v["root"] for v in data.meta().get("vaults", [])}
    end = (today + dt.timedelta(days=UPCOMING_DAYS)).isoformat()
    t = today.isoformat()
    upcoming, broad, overdue = [], [], []
    for c in records(cat):
        c["vault_dir"] = Path(roots.get(c["vault"], "")).name
        if is_overdue(c.get("due"), c.get("status") or "", today):
            c["overdue"] = True
            overdue.append(c)
            continue
        start = c.get("start") or c.get("due") or ""
        due = c.get("due") or c.get("start") or ""
        if start and start <= end and due >= t:
            c["overdue"] = False
            (broad if _span_days(start, due) > UPCOMING_DAYS else upcoming).append(c)
    upcoming.sort(key=lambda c: (c.get("start") or c.get("due") or "", c["company"]))
    overdue.sort(key=lambda c: (c.get("due") or "", c["company"]))
    broad.sort(key=lambda c: (c.get("due") or "", c["company"]))
    return {"upcoming": upcoming, "broad": broad, "overdue": overdue, "days": UPCOMING_DAYS}


def _span_days(start: str, due: str) -> int:
    """日期区间跨几天：“2026H2”“2027年”“12月”这类宽泛日期跨度远超 14 天，一直落在“近 14 天”里，
    单独放一栏，免得长期占住精确日期事件的位置。"""
    try:
        return (dt.date.fromisoformat(due[:10]) - dt.date.fromisoformat(start[:10])).days
    except ValueError:
        return 0


def _changes(store, today: dt.date) -> dict[str, Any]:
    from workbench.modules.kb.views import KbData, records

    data = KbData(store)
    ch = data.table("kb.marginal_change")
    roots = {v["lib"]: v["root"] for v in data.meta().get("vaults", [])}
    since = (today - dt.timedelta(days=CHANGE_DAYS)).isoformat()
    cols = ["vault", "folder", "company", "code", "date", "seq", "title", "direction", "direction_raw", "path"]
    rows = [r for r in records(ch, [c for c in cols if c in ch.columns]) if (r.get("date") or "") >= since]
    for r in rows:
        r["vault_dir"] = Path(roots.get(r["vault"], "")).name
    rows.sort(key=lambda x: (x["date"] or "", -(x.get("seq") or 0)), reverse=True)
    return {"rows": rows, "days": CHANGE_DAYS, "since": since}


def brief(store, db_path: Path | None, kb_settings, today: dt.date | None = None) -> dict[str, Any]:
    from workbench.modules.kb.views import NoKb

    today = today or fr.now_cn().date()
    out: dict[str, Any] = {"today": today.isoformat(), "freshness": _freshness(store, kb_settings),
                           "coverage": None, "catalysts": None, "changes": None, "kb_reason": None}
    if not store:
        out["kb_reason"] = "还没有打开工作区"
        return out
    try:
        out["coverage"] = _coverage(store, db_path, kb_settings)
        out["catalysts"] = _catalysts(store, today)
        out["changes"] = _changes(store, today)
    except NoKb as e:
        out["kb_reason"] = str(e)
    return out
