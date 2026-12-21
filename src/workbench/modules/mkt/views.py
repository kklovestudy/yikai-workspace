"""行情、估值、汇率的查询（个股页、评级表共用）。所有币种换算走 currency.py。"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import pandas as pd

from workbench.modules.mkt.currency import hk_pe, price_currency
from workbench.modules.mkt.pipeline import DATA_FILE, FX, QUOTE, VALUATION

PAIRS = ("HKD/CNY", "USD/CNY")


@lru_cache(maxsize=8)
def _read(path: str) -> pd.DataFrame:
    return pd.read_parquet(path)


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
        """date 当天或之前最近的中间价；没有中间价时用即期（打标）。返回 {rate, date, kind, source}。"""
        f = self.table(FX)
        if f is None or f.empty:
            return None
        x = f[f["pair"] == pair]
        if date:
            x = x[x["date"] <= date]
        if x.empty:
            return None
        mid = x[x["kind"] == "中间价"]
        pick = mid if len(mid) else x
        r = pick.sort_values("date").iloc[-1]
        return {"pair": pair, "rate": float(r["rate"]), "date": r["date"], "kind": r["kind"], "source": r["source"]}

    def fx_map(self, date: str | None = None) -> tuple[dict[str, float], dict[str, dict]]:
        info = {p: self.fx_on(p, date) for p in PAIRS}
        return {p: v["rate"] for p, v in info.items() if v}, {p: v for p, v in info.items() if v}

    # ------------------------------------------------ 价格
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


def stock_quote(data: MktData, sec: dict, main: dict | None, fin_meta: dict | None) -> dict[str, Any]:
    """个股页“行情与当日估值”：最新收盘、涨跌、PE-TTM / PB-MRQ（标主源或换源）、汇率，
    港股另给 EPS 换算成港元后的 PE 和 A/H 溢价（A+H 才有）。"""
    code = sec["code"]
    ccy = price_currency(code)
    bars = data.bars(code)
    out: dict[str, Any] = {"code": code, "currency": ccy, "bars": bars, "last": None, "valuation": None,
                           "fx": None, "hk": None}
    qm = data.manifest(QUOTE)
    out["fetched"] = {"version": qm.version if qm else None, "created_at": qm.created_at if qm else None,
                      "failed": (qm.extra.get("failed") or {}).get(code) if qm else None,
                      "in_universe": bool(qm and code in (qm.extra.get("universe") or {}))}
    if bars:
        d, *_rest = bars[-1]
        prev = bars[-2][4] if len(bars) > 1 else None
        close = bars[-1][4]
        out["last"] = {"date": d, "close": close, "prev_close": prev, "source": bars[-1][6],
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
    """
    out: dict[str, Any] = {"ok": False}
    a_code = sec.get("a_code")
    rate = fx.get("HKD/CNY")
    rinfo = fxinfo.get("HKD/CNY") or {}
    out["fx"] = rinfo or None
    if not last:
        out["reason"] = "还没有这只港股的行情：点“临时拉取”或加入自选"
        return out
    if not a_code or not main:
        out["reason"] = "不是 A+H 公司（或 wb 个股主表里没有），没有人民币 EPS 可换算；PE 只显示公网 PE-TTM"
        return out
    snap = ((fin_meta or {}).get("数据日期") or {}).get("行情快照日")
    years = (fin_meta or {}).get("E1~E3年份") or []
    e1, mcap = main.get("E1"), main.get("market_cap")
    a_px, a_date = data.close_on(a_code, snap) if snap else (None, None)
    if not (e1 and mcap and a_px):
        out["reason"] = (f"缺 A 股 {a_code} 在行情快照日 {snap} 的收盘价" if not a_px else "wb 个股主表缺 E1 或总市值")
        return out
    shares = mcap / a_px  # 亿股
    eps = e1 / shares
    pe = hk_pe(last["close"], eps, "CNY", rate, rinfo.get("date"))
    y1 = years[0] if years else "E1"
    out.update(
        ok=pe["pe"] is not None,
        a_code=a_code,
        e1=e1,
        e1_year=y1,
        shares=shares,
        eps_cny=eps,
        eps_hkd=pe["eps_hkd"],
        pe_e1=pe["pe"],
        process=(
            f"总股本 = 总市值 {mcap:.2f} 亿元 ÷ A 股 {a_date} 收盘 {a_px:.2f} 元 = {shares:.4f} 亿股；"
            f"EPS({y1}E) = {e1:.2f} 亿元 ÷ {shares:.4f} 亿股 = {eps:.4f} 元；" + pe["process"]
        ),
    )
    a_last = data.latest_closes().get(a_code)
    if a_last and rate:
        h_cny = last["close"] * rate
        out["ah"] = {"a_price": a_last["price"], "a_date": a_last["date"], "h_price_cny": h_cny,
                     "premium": a_last["price"] / h_cny - 1,
                     "process": f"A/H 溢价 = A 股 {a_last['price']:.2f} 元 ÷（H 股 {last['close']:.3f} 港元 × {rate:.4f}）− 1"}
    if not rate:
        out["reason"] = "没有 HKD/CNY 汇率，不能换算"
    return out


def status(data: MktData, universe: dict[str, list[str]]) -> dict[str, Any]:
    closes = data.latest_closes()
    rows = []
    for c, why in sorted(universe.items()):
        lc = closes.get(c) or {}
        v = data.valuation(c) or {}
        rows.append({"code": c, "pools": why, "date": lc.get("date"), "close": lc.get("price"),
                     "source": lc.get("source"), "pe_ttm": v.get("pe_ttm"), "pb_mrq": v.get("pb_mrq"),
                     "val_primary": v.get("primary"), "val_date": v.get("date")})
    ms = {}
    for ds in (QUOTE, VALUATION, FX):
        m = data.manifest(ds)
        ms[ds] = None if not m else {"version": m.version, "created_at": m.created_at, "data_date": m.data_date,
                                     "rows": m.rows, "summary": m.summary, "failed": m.extra.get("failed"),
                                     "targets": m.extra.get("targets"), "note": m.extra.get("note")}
    _, fx = data.fx_map()
    return {"rows": rows, "datasets": ms, "fx": fx}


def price_lookup(data: MktData) -> dict[str, dict]:
    return data.latest_closes()


