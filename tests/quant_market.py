"""造一个够两套量化策略选股的 finance.duckdb：600 只股票、七年季报、一天行情。数字是随机的，没有任何含义。"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

N = 600
CODES = [f"{600000 + i}.SH" for i in range(N)]
INDUSTRIES = ["银行", "非银金融", "房地产", "煤炭", "家用电器", "医药生物", "食品饮料", "机械设备", "建筑材料", "电子", "交通运输"]


def write_market(path: Path, day: dt.date = dt.date(2026, 12, 21), last: str = "2026-09-30", seed: int = 0,
                 amount: bool = True, profit: bool = True, change=None) -> Path:
    """amount、profit：库里有没有成交额和营业利润两列。change(prices, facts, security)：改数据再写入。"""
    import duckdb

    g = np.random.default_rng(seed)
    ind = np.array(INDUSTRIES)[g.integers(0, len(INDUSTRIES), N)]
    roe, eq = g.normal(13, 5, N), g.lognormal(3.5, 1, N)
    keep, spend = g.uniform(0.6, 1.8, N), g.uniform(0, 0.8, N)
    cum = np.zeros(N)
    facts = []
    for p in pd.date_range("2019-12-31", last, freq="QE"):
        cum = cum if p.quarter > 1 else np.zeros(N)
        ni = eq * (roe + g.normal(0, 1, N)) / 400
        eq = eq + ni * 0.6
        cum = cum + ni
        cost, cash = cum.clip(0) * 6 + 1, cum * keep
        items = {"net_profit_parent": cum, "equity_parent": eq, "operating_cash_flow": cash, "capex": np.abs(cash) * spend,
                 "total_assets": eq * 2, "total_liabilities": eq, "cash": eq * 0.3, "lt_loan": eq * 0.2,
                 "operating_cost": cost, "revenue": cost + cum * 1.3}
        if profit:
            items["operating_profit"] = cum * 1.2
        facts.append(pd.DataFrame({"code": CODES, "period": p.date(), **items}).melt(
            ["code", "period"], var_name="item", value_name="value"))
    prices = {"market_cap": eq * g.lognormal(0.3, 0.4, N), "pb_reported": g.lognormal(0.3, 0.4, N)}
    pay = np.random.default_rng(seed + 1).uniform(0, 1, N)  # 另起一个随机数，不影响其他列
    prices["dy_ttm"] = np.where(pay > 0.1, pay * cum.clip(0) / prices["market_cap"] * 100, np.nan)
    if amount:
        prices["amount_6m"] = g.lognormal(0, 1, N)
    t = {
        "prices": pd.DataFrame({"code": CODES, **prices}),
        "facts": pd.concat(facts, ignore_index=True),
        "security": pd.DataFrame({"code": CODES, "name": [f"样本{i}" for i in range(N)], "sw_l1": ind,
                                  "list_date": dt.date(2010, 1, 4), "is_st": g.random(N) < 0.02, "active": True}),
    }
    if change:
        change(t["prices"], t["facts"], t["security"])
    snap = t["prices"].melt("code", var_name="item", value_name="value").assign(  # noqa: F841  DuckDB 按变量名取
        trade_date=day, source="wind")
    fact, sec = t["facts"], t["security"]  # noqa: F841
    path.unlink(missing_ok=True)
    con = duckdb.connect(str(path))
    con.execute("create table mkt_snap as select code, trade_date::date trade_date, item, value, source from snap")
    con.execute("create table fin_latest as select code, period::date period, item, value from fact")
    con.execute("create table security as select code, name, sw_l1, list_date::date list_date, is_st, active from sec")
    con.close()
    return path
