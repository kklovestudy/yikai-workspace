"""行情、估值、汇率的查询（个股页、评级表共用）。所有币种换算走 currency.py。"""

from __future__ import annotations

import datetime as dt
import math
from functools import lru_cache
from itertools import pairwise
from typing import Any

import pandas as pd

from workbench.modules.mkt import ah, corp
from workbench.modules.mkt.currency import hk_pe, price_currency
from workbench.modules.mkt.pipeline import CORP, DATA_FILE, FX, QUOTE, VALUATION

PAIRS = ("HKD/CNY", "USD/CNY")
FX_STALE_DAYS = 10  # 汇率比股价日期早这么多天就提示（长假最多八九天）


@lru_cache(maxsize=8)
def _read(path: str) -> pd.DataFrame:
    return pd.read_parquet(path)


@lru_cache(maxsize=4)
def _closes(path: str) -> dict[str, list[tuple[str, float]]]:
    q = _read(path)[["code", "date", "close"]].dropna(subset=["close"]).sort_values(["code", "date"])
    return {c: list(zip(g["date"], g["close"].astype(float), strict=True)) for c, g in q.groupby("code")}


@lru_cache(maxsize=4)
def _actions(path: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in _read(path).to_dict("records"):
        out.setdefault(r["code"], []).append({k: _clean(v) for k, v in r.items()})
    return out


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _rec(row: pd.Series | dict | None) -> dict | None:
    if row is None:
        return None
    d = row.to_dict() if isinstance(row, pd.Series) else row
    return {k: _clean(v) for k, v in d.items()}


class MktData:
    def __init__(self, store) -> None:
        self.store = store

    def table(self, ds: str) -> pd.DataFrame | None:
        p = self.store.current_path(ds) if self.store else None
        if not p or not (p / DATA_FILE).is_file():
            return None
        return _read(str(p / DATA_FILE))

    def manifest(self, ds: str):
        if not self.store or not self.store.current_version(ds):
            return None
        return self.store.info(ds).manifest

    # ------------------------------------------------ 汇率
    def fx_on(self, pair: str, date: str | None = None) -> dict | None:
        """date 当天或之前最近一天的汇率：同一天中间价优先，那天只有即期（中间价没取到）就用即期并打标。

        不会因为表里有更早的中间价就跳过更新的即期兜底，否则会悄悄返回过期的中间价。
        返回 {rate, date, kind, source}。"""
        f = self.table(FX)
        if f is None or f.empty:
            return None
        x = f[f["pair"] == pair]
        if date:
            x = x[x["date"] <= date]
        if x.empty:
            return None
        latest = x[x["date"] == x["date"].max()]
        mid = latest[latest["kind"] == "中间价"]
        r = (mid if len(mid) else latest).iloc[-1]
        return {"pair": pair, "rate": float(r["rate"]), "date": r["date"], "kind": r["kind"], "source": r["source"]}

    def fx_map(self, date: str | None = None) -> tuple[dict[str, float], dict[str, dict]]:
        info = {p: self.fx_on(p, date) for p in PAIRS}
        return {p: v["rate"] for p, v in info.items() if v}, {p: v for p, v in info.items() if v}

    # ------------------------------------------------ 价格
    def _cached(self, ds: str, fn) -> dict:
        p = self.store.current_path(ds) if self.store else None
        return fn(str(p / DATA_FILE)) if p and (p / DATA_FILE).is_file() else {}

    def actions(self, code: str) -> list[dict]:
        return self._cached(CORP, _actions).get(code, [])

    def adjust(self, code: str, since: str, until: str) -> corp.Adjust:
        """since 之后到 until 的除权（目标价折算、个股页共用），见 corp.py。"""
        return corp.adjust(code, self.actions(code), self._cached(QUOTE, _closes).get(code, []),
                           since, until)

    def limits_from(self, code: str) -> str:
        """第 5 根日线的日期：新股上市头 5 天没有涨跌停，之前的大跌不是除权。老股票第 5 根是几年前，不受影响。"""
        c = self._cached(QUOTE, _closes).get(code, [])
        return c[:5][-1][0] if c else ""

    def corp_checked(self) -> dict[str, str]:
        """{代码: 除权数据核对到哪天}。"""
        m = self.manifest(CORP)
        return dict((m.extra.get("checked") if m else None) or {})

    def latest_closes(self) -> dict[str, dict]:
        """{代码: {price, date, source, currency}}，取日线最新收盘。"""
        q = self.table(QUOTE)
        if q is None or q.empty:
            return {}
        last = q.sort_values("date").groupby("code").tail(1)
        return {r.code: {"price": float(r.close), "date": r.date, "source": r.source, "currency": r.currency}
                for r in last.itertuples(index=False)}

    def close_on(self, code: str, date: str) -> tuple[float | None, str | None]:
        q = self.table(QUOTE)
        if q is None or q.empty:
            return None, None
        x = q[(q["code"] == code) & (q["date"] <= date)]
        if x.empty:
            return None, None
        r = x.sort_values("date").iloc[-1]
        return float(r["close"]), r["date"]

    def bars(self, code: str, last: int = 260) -> list[list]:
        q = self.table(QUOTE)
        if q is None or q.empty:
            return []
        x = q[q["code"] == code].sort_values("date").tail(last)
        return [[r.date, _clean(r.open), _clean(r.high), _clean(r.low), float(r.close), _clean(r.volume), r.source]
                for r in x.itertuples(index=False)]

    def valuation(self, code: str) -> dict | None:
        v = self.table(VALUATION)
        if v is None or v.empty:
            return None
        x = v[v["code"] == code]
        if x.empty:
            return None
        return _rec(x.sort_values(["date", "fetched_at"]).iloc[-1])

    def valuation_on(self, code: str, date: str) -> dict | None:
        """date 当天或之前最近一条主源估值（盘中价不算）；用来比同一来源前后两天的总股本。"""
        v = self.table(VALUATION)
        if v is None or v.empty:
            return None
        x = v[(v["code"] == code) & (v["date"] <= date)]
        if "primary" in x:
            x = x[x["primary"].fillna(False).astype(bool)]
        if "intraday" in x:
            x = x[~x["intraday"].fillna(False).astype(bool)]
        if x.empty:
            return None
        return _rec(x.sort_values(["date", "fetched_at"]).iloc[-1])

    def closes(self, code: str, since: str) -> list[tuple[str, float]]:
        q = self.table(QUOTE)
        if q is None or q.empty:
            return []
        x = q[(q["code"] == code) & (q["date"] >= since)].sort_values("date")
        return [(r.date, float(r.close)) for r in x.itertuples(index=False)]


def price_limit(code: str) -> float | None:
    """A 股单日涨跌停幅度：科创板、创业板 20%，北交所 30%，其余 10%（ST 5% 更窄，按 10% 算只会少报不会误报）。
    港股没有涨跌停，返回 None。"""
    c = code.split(".")[0]
    if code.endswith(".HK"):
        return None
    if code.endswith(".BJ") or c[:1] in ("4", "8") or c.startswith("92"):
        return 0.30
    if c.startswith(("688", "689", "300", "301")):
        return 0.20
    return 0.10


def limit_breaks(code: str, closes: list[tuple[str, float]]) -> list[dict]:
    """不复权日线里单日跌幅超过涨跌停的日子：正常交易做不到，基本就是送转、拆股、大比例配股等除权。
    返回 [{date, prev_date, change}]，跌幅留 1 个百分点余量避免四舍五入误报。港股没有涨跌停，不判。"""
    lim = price_limit(code)
    if lim is None:
        return []
    out = []
    for (d0, c0), (d1, c1) in pairwise(closes):
        if c0 > 0 and c1 / c0 - 1 < -(lim + 0.01):
            out.append({"date": d1, "prev_date": d0, "change": c1 / c0 - 1})
    return out


def stock_quote(data: MktData, sec: dict, main: dict | None, fin_meta: dict | None,
                bars: int = 260) -> dict[str, Any]:
    """个股页“行情与当日估值”：最新收盘、涨跌、PE-TTM / PB-MRQ（标主源或换源）、汇率，
    港股另给 EPS 换算成港元后的 PE 和 A/H 溢价（A+H 才有）。"""
    code = sec["code"]
    ccy = price_currency(code)
    ks = data.bars(code, bars)
    out: dict[str, Any] = {"code": code, "currency": ccy, "bars": ks, "last": None, "valuation": None,
                           "fx": None, "hk": None, "corp_actions": [],
                           # 不复权日线里的疑似除权日：走势图据此判断评级时的目标价还能不能直接画
                           "ex_rights": limit_breaks(code, [(b[0], b[4]) for b in ks])}
    if ks:  # 除权表能解释的不算“疑似”，另列在 corp_actions
        out["ex_rights"] = [b for b in out["ex_rights"] if data.adjust(code, b["prev_date"], b["date"]).blocked]
        out["corp_actions"] = data.adjust(code, ks[0][0], ks[-1][0]).events
    qm = data.manifest(QUOTE)
    out["fetched"] = {"version": qm.version if qm else None, "created_at": qm.created_at if qm else None,
                      "failed": (qm.extra.get("failed") or {}).get(code) if qm else None,
                      "in_universe": bool(qm and code in (qm.extra.get("universe") or {}))}
    if ks:
        d, *_rest = ks[-1]
        prev = ks[-2][4] if len(ks) > 1 else None
        close = ks[-1][4]
        out["last"] = {"date": d, "close": close, "prev_close": prev, "source": ks[-1][6],
                       "change": (close / prev - 1) if prev else None}
    val = data.valuation(code)
    if val:
        val["note"] = "" if val.get("primary") else "主源（东方财富）失败，换源腾讯：不进同一条序列、不参与分位"
        if val.get("intraday"):
            val["note"] = (val["note"] + "；" if val["note"] else "") + "盘中价，收盘后取数会覆盖"
        out["valuation"] = val
    fx, fxinfo = data.fx_map(out["last"]["date"] if out["last"] else None)
    out["fx"] = fxinfo or None
    if code.endswith(".HK"):
        out["hk"] = hk_block(data, sec, main, fin_meta, out["last"], fx, fxinfo)
    return out


def hk_block(data: MktData, sec: dict, main: dict | None, fin_meta: dict | None, last: dict | None,
             fx: dict[str, float], fxinfo: dict[str, dict]) -> dict[str, Any]:
    """港股估值换算：EPS（人民币）由 wb 个股主表的 E1 ÷ 总股本得到，总股本 = 总市值 ÷ 行情快照日 A 股收盘价。

    wb 的 market_cap 取自 Wind「总市值2」= A 股股价 × 当日总股本（含 H 股，人民币计），
    所以除以同一天的 A 股收盘价得到的是全部股本，不是只有 A 股。

    人民币柜台（8xxxx.HK）股价本身是人民币，PE 和 A/H 溢价都不再乘汇率。
    返回里 ok 表示 PE 算出来了；reason 说明为什么没算出来；warnings 是算出来但需要留意的地方
    （两地日期不一致等）。A/H 溢价和 PE 互不依赖，PE 算不出时溢价照样给。
    """
    code = sec.get("code") or ""
    px_ccy = price_currency(code) or "HKD"
    out: dict[str, Any] = {"ok": False, "price_ccy": px_ccy, "warnings": []}
    warn: list[str] = out["warnings"]
    a_code = sec.get("a_code")
    rate = fx.get("HKD/CNY")
    rinfo = fxinfo.get("HKD/CNY") or {}
    out["fx"] = rinfo or None
    if not last:
        out["reason"] = "还没有这只港股的行情：点“临时拉取”或加入自选"
        return out
    h_px = last.get("close")
    if not h_px or h_px <= 0:
        out["reason"] = f"港股 {last.get('date')} 收盘价不合法（{h_px}），不计算"
        return out
    if not a_code or not main:
        out["reason"] = "不是 A+H 公司（或 wb 个股主表里没有），没有人民币 EPS 可换算；PE 只显示公网 PE-TTM"
        return out
    out["a_code"] = a_code
    h_rate = 1.0 if px_ccy == "CNY" else rate  # 港股价 → 人民币
    if not h_rate:
        warn.append("没有 HKD/CNY 汇率，A/H 溢价不计算")

    h_date = last.get("date")
    if h_rate and px_ccy != "CNY" and rinfo.get("date") and h_date \
            and (dt.date.fromisoformat(h_date) - dt.date.fromisoformat(rinfo["date"])).days > FX_STALE_DAYS:
        warn.append(f"汇率停在 {rinfo['date']}，比港股收盘日 {h_date} 早很多，换算结果可能有偏差")

    # 两地除权事件：人民币柜台的事件记在港股主代码下
    h_code = f"{code[1:]}" if px_ccy == "CNY" and code.startswith("8") else code
    a_last = data.latest_closes().get(a_code)
    checked = data.corp_checked()
    for c, day in ((h_code, h_date), (a_code, (a_last or {}).get("date"))):
        if day and checked.get(c, "") < day:
            when = f"只核对到 {checked[c]}" if c in checked else "还没有核对过"
            warn.append(f"{c} 的除权数据{when}，两地除权错期可能没有扣除")
    matched = ah.pairs(ah.events(data.actions(a_code), rate, False), ah.events(data.actions(h_code), rate, True))

    # A/H 溢价：只要两边都有价就算，和 PE 是否算得出无关
    if a_last and h_rate and h_date:
        _premium(data, out, matched, (a_code, a_last["price"], a_last["date"]), (h_code, h_px, h_date), h_rate, px_ccy)
        if a_last["date"] != h_date:
            warn.append(f"A 股收盘日 {a_last['date']} 与港股收盘日 {h_date} 不同，溢价按各自最新收盘计算")

    snap = ((fin_meta or {}).get("数据日期") or {}).get("行情快照日")
    years = (fin_meta or {}).get("E1~E3年份") or []
    e1, mcap = main.get("E1"), main.get("market_cap")
    a_px, a_date = data.close_on(a_code, snap) if snap else (None, None)
    if e1 is None or not mcap:
        out["reason"] = "wb 个股主表缺 E1 或总市值"
        return out
    if not a_px or a_px <= 0:
        out["reason"] = f"缺 A 股 {a_code} 在行情快照日 {snap} 的收盘价"
        return out
    if a_date != snap:
        warn.append(f"行情快照日 {snap} 没有 A 股收盘（停牌或休市），总股本按此前最近的 {a_date} 收盘倒推，可能有偏差")
    shares = mcap / a_px  # 亿股
    basis = ""
    if h_date and snap:
        first, last_day = sorted((snap, h_date))
        first = (dt.date.fromisoformat(first) - dt.timedelta(days=ah.PAIR_DAYS)).isoformat()  # 和溢价看同一段
        blocked = data.adjust(h_code, first, last_day).blocked \
            or data.adjust(a_code, max(first, data.limits_from(a_code)), last_day).blocked
        if blocked:
            out["reason"] = f"{blocked}；总股本和股价可能不是同一口径，PE 不计算"
            return out
        factor = ah.share_factor(matched, snap, h_date)
        if abs(factor - 1) > 1e-9:
            shares *= factor
            basis = f"（送转错期，总股本 × {factor:.4f} 与 H 股价同一口径）"
    eps = e1 / shares
    pe = hk_pe(h_px, eps, "CNY", h_rate, rinfo.get("date") if px_ccy != "CNY" else None,
               price_ccy=px_ccy)
    y1 = years[0] if years else "E1"
    out.update(
        ok=pe["pe"] is not None,
        e1=e1,
        e1_year=y1,
        shares=shares,
        eps_cny=eps,
        eps_hkd=pe["eps_hkd"],
        pe_e1=pe["pe"],
        process=(
            f"总股本 = 总市值 {mcap:.2f} 亿元 ÷ A 股 {a_date} 收盘 {a_px:.2f} 元{basis} = {shares:.4f} 亿股；"
            f"EPS({y1}E) = {e1:.2f} 亿元 ÷ {shares:.4f} 亿股 = {eps:.4f} 元；" + pe["process"]
        ),
    )
    if pe["pe"] is None:
        out["reason"] = pe["reason"]
    return out


def _premium(data: MktData, out: dict, matched: list, a: tuple[str, float, str], h: tuple[str, float, str],
             h_rate: float, px_ccy: str) -> None:
    """A/H 溢价写进 out["ah"]。两地除权错期时先还原到同一口径；对不上就不算，原因写进 warnings。"""
    a_code, a_price, a_date = a
    h_code, h_px, h_date = h
    warn = out["warnings"]
    for code, day in ((a_code, a_date), (h_code, h_date)):
        since = (dt.date.fromisoformat(day) - dt.timedelta(days=ah.PAIR_DAYS)).isoformat()
        if not code.endswith(".HK"):
            since = max(since, data.limits_from(code))
        blocked = data.adjust(code, since, day).blocked
        rights = [r["ex_date"] for r in data.actions(code) if r.get("kind") == "配股" and since < r["ex_date"] <= day]
        if blocked or rights:
            why = blocked or f"{rights[-1]} 配股除权，两地口径不同"
            warn.append(f"A/H 溢价不计算（{code}）：{why}")
            return
    h_cny = h_px * h_rate
    on_a, on_h = ah.pending(matched, a_date, h_date)
    a_adj, h_adj = ah.restate(a_price, on_a), ah.restate(h_cny, on_h)
    if a_adj is None or h_adj is None:
        warn.append("A/H 溢价不计算：两地除权日不同，但派现金额读不出，还原不了")
        return
    unit = "元" if px_ccy == "CNY" else "港元"
    conv = f"H 股 {h_px:.3f} 元（人民币柜台）" if px_ccy == "CNY" else f"H 股 {h_px:.3f} {unit} × {h_rate:.4f}"
    if on_a or on_h:
        side = "A" if on_a else "H"
        warn.append(f"两地除权日不同：{side} 股还没除权，已按同一笔分红送转还原（{ah.describe(on_a or on_h)}）。"
                    f"不还原直接相除是 {a_price / h_cny - 1:.1%}")
        a_text = f"A 股 {a_price:.2f} 元" + (f"还原为 {a_adj:.2f} 元" if on_a else "")
        h_text = conv + (f"，还原为 {h_adj:.3f} 元" if on_h else "")
        process = f"A/H 溢价 = {a_text} ÷（{h_text}）− 1"
    else:
        process = f"A/H 溢价 = A 股 {a_price:.2f} 元 ÷（{conv}）− 1"
    out["ah"] = {"a_price": a_price, "a_date": a_date, "h_date": h_date, "h_price_cny": h_cny,
                 "premium": a_adj / h_adj - 1, "process": process}


def status(data: MktData, universe: dict[str, list[str]], groups: dict[str, str] | None = None) -> dict[str, Any]:
    closes = data.latest_closes()
    rows = []
    for c, why in sorted(universe.items()):
        lc = closes.get(c) or {}
        v = data.valuation(c) or {}
        rows.append({"code": c, "pools": why, "date": lc.get("date"), "close": lc.get("price"),
                     "source": lc.get("source"), "pe_ttm": v.get("pe_ttm"), "pb_mrq": v.get("pb_mrq"),
                     "val_primary": v.get("primary"), "val_date": v.get("date"),
                     "group": (groups or {}).get(c, "")})
    ms = {}
    for ds in (QUOTE, VALUATION, FX):
        m = data.manifest(ds)
        ms[ds] = None if not m else {"version": m.version, "created_at": m.created_at, "data_date": m.data_date,
                                     "rows": m.rows, "summary": m.summary, "failed": m.extra.get("failed"), "gaps": m.extra.get("gaps") or {},
                                     "targets": m.extra.get("targets"), "note": m.extra.get("note")}
    _, fx = data.fx_map()
    return {"rows": rows, "datasets": ms, "fx": fx, "xcheck": last_check(data)}


def last_check(data: MktData) -> dict | None:
    """最近一次交叉核对的结论；还没有核对过返回 None。"""
    from workbench.modules.mkt import xcheck
    from workbench.modules.mkt.pipeline import XCHECK

    x = data.table(XCHECK)
    if x is None or x.empty:
        return None
    d = x["date"].max()
    return {"date": d, **xcheck.verdict([rec for r in x[x["date"] == d].to_dict("records") if (rec := _rec(r))])}


def price_lookup(data: MktData) -> dict[str, dict]:
    return data.latest_closes()




def a_live(data: MktData, sec: dict, main: dict | None, fin_meta: dict | None) -> dict[str, Any] | None:
    """A 股估值按最新收盘联动（个股页页头）：wb 的总市值、PB、动态 PE、预测股息率都按行情快照日算，
    快照可能已经过了一两周。联动的核心是总市值怎么变：

    - 总市值比例 = 价格比例（最新收盘 ÷ 快照日收盘）× 股本比例；PB、动态PE × 总市值比例，预测股息率 ÷ 总市值比例
      （净资产、利润、分红总额不因送转而变，所以都跟总市值走，而不是跟每股价格走）；
    - 股本比例用同一来源（东财主源估值）快照日前后和最新一天的 总市值 ÷ 收盘 相除得到，口径一致、送转拆股都能反映；
    - 取不到这两天的东财估值时，用除权事件表（corp.py）里的送转、配股；没有事件就假设股本不变；
      但如果快照日之后有事件表解释不了的单日跌幅超过涨跌停（不复权日线里只有除权会这样），就不联动、直接用快照值并写明原因——宁可旧一点，也不把 10 转 10 的公司算成市值腰斩、股息率翻倍。

    快照日没有 A 股收盘时用此前最近一天，并写明。只对 wb 个股主表里有的 A 股（含 A+H 公司的港股页，
    数字仍是 A 股口径）给出；缺行情时返回 None。
    """
    a_code = sec.get("a_code") or ("" if (sec.get("code") or "").endswith(".HK") else sec.get("code"))
    snap = ((fin_meta or {}).get("数据日期") or {}).get("行情快照日")
    if not a_code or not main or not snap:
        return None
    last = data.latest_closes().get(a_code)
    s_px, s_date = data.close_on(a_code, snap)
    if not last or not s_px or not s_date or s_px <= 0 or not last.get("price"):
        return None
    px_ratio = last["price"] / s_px
    notes: list[str] = []
    if s_date != snap:
        notes.append(f"快照日 {snap} 没有 A 股收盘，按此前最近的 {s_date} 收盘对齐")
    base = {"a_code": a_code, "date": last["date"], "close": last["price"], "snap_date": snap, "snap_close": s_px,
            "snap_close_date": s_date, "price_ratio": px_ratio, "same_day": last["date"] <= snap, "notes": notes}

    share_ratio, share_basis = _share_ratio(data, a_code, s_date, last)
    breaks = limit_breaks(a_code, data.closes(a_code, s_date)) if not base["same_day"] else []
    adj = data.adjust(a_code, s_date, last["date"]) if share_ratio is None else None
    if adj and not adj.blocked and adj.events:
        share_ratio, share_basis = adj.shares, f"除权数据：{adj.note}"
    if adj and adj.blocked:
        b = breaks[-1] if breaks else None
        notes.append((f"{b['date']} 单日跌 {-b['change']:.1%}，超过涨跌停，疑似送转/拆股除权；" if b else adj.blocked + "；") +
                     "没有取到前后两天的东财总市值来确认股本变化，总市值、PB、动态PE、预测股息率暂用快照值")
        return {**base, "ratio": None, "share_ratio": None, "fallback": True, "ex_rights": breaks,
                "market_cap": main.get("market_cap"), "PB": main.get("PB"), "动态PE": main.get("动态PE"),
                "预测股息率": main.get("预测股息率"),
                "process": f"快照日之后疑似除权，未联动：沿用 {snap} 快照值"}
    sr = 1.0 if share_ratio is None else share_ratio
    ratio = px_ratio * sr
    scale = lambda k, inv=False: (None if main.get(k) is None else (main[k] / ratio if inv else main[k] * ratio))
    if share_ratio is None:
        how = "假设总股本不变"
    elif abs(sr - 1) < 0.005:
        how = f"总股本未变（{share_basis}）"
    else:
        how = f"总股本 × {sr:.4f}（{share_basis}）"
        notes.append(f"快照日以来总股本变化 {sr - 1:+.1%}（送转、拆股或增发），已按股本变化调整，"
                     "不是单看股价涨跌")
    return {
        **base, "ratio": ratio, "share_ratio": share_ratio, "fallback": False, "ex_rights": breaks,
        "market_cap": scale("market_cap"), "PB": scale("PB"), "动态PE": scale("动态PE"),
        "预测股息率": scale("预测股息率", inv=True),
        "process": (f"总市值比例 = {last['date']} 收盘 {last['price']:.2f} ÷ 快照日 {s_date} 收盘 {s_px:.2f}"
                    f" = {px_ratio:.4f}，{how}，合计 {ratio:.4f}：总市值、PB、动态PE × 比例，预测股息率 ÷ 比例"),
    }


def _share_ratio(data: MktData, a_code: str, s_date: str, last: dict) -> tuple[float | None, str]:
    """同一来源（东财主源）两天的 总市值 ÷ 收盘 = 总股本，相除得到股本比例。
    前一条要在快照日当天或之前 10 天内，后一条要和最新收盘同一天；任一条缺就返回 None。"""
    v0 = data.valuation_on(a_code, s_date)
    v1 = data.valuation_on(a_code, last["date"])
    if not v0 or not v1 or v1.get("date") != last["date"] or v0.get("date") == v1.get("date"):
        return None, ""
    try:
        gap = (dt.date.fromisoformat(s_date) - dt.date.fromisoformat(v0["date"])).days
    except (TypeError, ValueError):
        return None, ""
    if gap > 10:
        return None, ""
    nums = [x for x in (v0.get("price"), v1.get("price"), v0.get("mcap"), v1.get("mcap"))
            if isinstance(x, (int, float)) and x > 0]
    if len(nums) < 4:
        return None, ""
    if v0["date"] < s_date:
        # 早于快照日的估值：中间除过权的话，它的股本不是快照日的股本
        between = data.adjust(a_code, v0["date"], s_date)
        if between.blocked or between.events:
            return None, ""
    px0, px1, m0, m1 = nums
    return (m1 / px1) / (m0 / px0), f"东财总市值 ÷ 收盘：{v0['date']} 与 {v1['date']} 相比"
