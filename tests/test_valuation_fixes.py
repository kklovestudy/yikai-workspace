"""估值计算缺陷的回归测试：一致预期打折后的汇总口径、DCF 边界、PB 历史口径和几处错标。数字都是编的。"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest
from wb_sample import SRC, make_root

from workbench.modules.fin import valuation, views
from workbench.modules.wb.core import dcf

D = dt.date


# ---------------------------------------------------------------- DCF
def test_terminal_value_grows():
    """永续段从第 N 年的下一年开始，第一笔是 L×(1+g)。用逐年加总核对。"""
    E, r, g, N, t1 = (10.0, 11.0, 12.0), 0.1, 0.03, 7, 0.7
    for target in (20.0, -4.0):  # 等比、线性各一个
        mode = "geo" if target > 12 else "lin"
        flows = [*E, *dcf.path(E[2], target, mode, N), *(target * (1 + g) ** j for j in range(1, 800))]
        V = sum(v / (1 + r) ** (t1 + i) for i, v in enumerate(flows))
        L, got = dcf.solve_L([V], [E[0]], [E[1]], [E[2]], r, g, N, t1)
        assert got[0] == mode and L[0] == pytest.approx(target)
        assert dcf.value_check(V, *E, target, mode, r, g, N, t1) == pytest.approx(V)


def test_narrative_without_base_year_profit():
    th = [0.6, 0.9, 1.2, 2, 4]
    assert dcf.narrative(1.0, np.nan, 10, "geo", th) == "平台叙事"  # 新股还没有基准年年报，不等于亏损
    assert dcf.narrative(1.0, -1.0, 10, "geo", th) == "困境反转（当前亏损）"
    assert dcf.narrative(1.0, 0.0, 10, "geo", th) == "困境反转（当前亏损）"
    assert dcf.narrative(1.0, np.nan, -1, "geo", th) == "困境反转（当前亏损）"


# ---------------------------------------------------------------- PB 历史
def test_dual_listed_history_is_not_mixed():
    old, new = D(2026, 9, 30), D(2026, 12, 4)
    apart = [(old, 65.0, "ifind"), (new, 100.0, "wind")]  # 两个来源没有重合的日子，比不出差别
    assert valuation.same_basis(apart, dual=True) == ([(new, 100.0)], True)
    assert valuation.same_basis(apart) == ([(old, 65.0), (new, 100.0)], False)
    near = [(old, 65.0, "ifind"), (new, 100.0, "ifind"), (new, 100.0, "wind")]  # 现在溢价很小，以前未必
    assert valuation.same_basis(near, dual=True) == ([(new, 100.0)], True)


def test_dual_listed_flag_comes_from_database(tmp_path):
    duckdb = pytest.importorskip("duckdb")
    db = tmp_path / "f.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table pbroe_pb (code varchar, month_end date, snap_date date, pb double)")
    con.execute("create table mkt_snap (code varchar, trade_date date, item varchar, value double, source varchar, fetched_at timestamp)")
    con.execute("create table fin_latest (code varchar, period date, item varchar, value double)")
    con.execute("create table chip_universe (code varchar, hk_code varchar)")
    con.execute("insert into chip_universe values ('000001.SZ', '9999.HK'), ('000002.SZ', '')")
    for code in ("000001.SZ", "000002.SZ"):
        con.execute("insert into fin_latest values (?, '2024-12-31', 'equity_parent', 50)", [code])
        for day, source in ((D(2025, 6, 30), "ifind"), (D(2026, 12, 4), "wind")):
            con.execute("insert into mkt_snap values (?, ?, 'market_cap', 100, ?, now())", [code, day, source])
    con.close()
    both = valuation.pb_history(db, "000002.SZ")
    dual = valuation.pb_history(db, "000001.SZ")
    assert len(both["series"]) == 2 and len(dual["series"]) == 1
    assert "没有采用" in dual["source"] and "没有采用" not in both["source"]


def test_no_future_perpetual_balance():
    """第一次取到永续债之前的报告期：有永续债的公司不知道当时的数，不拿后来的顶。"""
    eq = [(D(2019, 12, 31), 100.0), (D(2020, 12, 31), 100.0), (D(2021, 3, 31), 100.0)]
    assert valuation.common_equity(eq, {D(2020, 12, 31): 30.0}) == [(D(2020, 12, 31), 70.0), (D(2021, 3, 31), 70.0)]
    assert valuation.common_equity(eq, {D(2020, 12, 31): 0.0}) == eq  # 没发过的公司照旧


def test_shortened_history_needs_four_quarters():
    days = [(D(2026, 12, d), 1.0) for d in (4, 11, 18, 21)]
    assert valuation.summarize(days, "Q", None, None, None)["percentile"] == 1.0
    cut = valuation.summarize(days, "Q", None, None, None, cut=True)
    assert cut["percentile"] is None and "四个季度" in cut["note"]
    year = [(D(2026, m, 28), 1.0) for m in (3, 6, 9, 12)]
    assert valuation.summarize(year, "Q", None, None, None, cut=True)["percentile"] == 1.0


def test_even_sample_median():
    s = [(D(2025, m, 28), float(m)) for m in (1, 2, 3, 4)]
    assert valuation.summarize(s, "Q", None, None, None)["median"] == 2.5


# ---------------------------------------------------------------- 页面
def _main(**over):
    row = {"code": "A", "sw_l1": "食品饮料", "market_cap": 100.0, "E3": 10.0, "L_mid": 12.0, "L/E3_mid": 1.5,
           "mode_mid": "geo", "低估命中数": 0, "净现金/总市值": 0.0, "PB": 1.0, "动态PE": 10.0, "兑现率_中位数": 1.0,
           "兑现型_我的规则": False, "纳入筛选": 1, **over}
    return pd.DataFrame([row])


def test_industry_uses_discounted_forecast():
    """打 8 折时 L_mid 是按 E3×0.8 = 8 算的：合计 E3 也要用 8，合计 L 就是 L_mid。"""
    r = views.industry_summary(_main(), 0.8).iloc[0]
    assert (r["合计E3"], r["合计L"], r["合计L/E3"]) == (8.0, 12.0, 1.5)
    r = views.industry_summary(_main().drop(columns="L_mid"), 0.8).iloc[0]  # 旧结果没有 L_mid
    assert (r["合计L"], r["合计L/E3"]) == (pytest.approx(12.0), pytest.approx(1.5))


def test_annual_report_is_not_short_history():
    q = {"q": 4, "period": "2026-12-31", "外推/一致预期": 0.9, "外推误差": None}
    detail = views.screen_hits(None, q, pd.DataFrame())[0]["detail"]
    assert "年报" in detail and "历史不足" not in detail and views.beat_tag(q) == ""
    old = {"period": "2026-12-31", "外推/一致预期": 0.9}  # 旧结果没有季度和误差两列
    assert "年报" in views.screen_hits(None, old, pd.DataFrame())[0]["detail"]


def test_exchange_suffix_is_respected():
    class Data:
        def master(self):
            return pd.DataFrame({"code": ["000001.SZ", "600519.SH"], "name": ["甲", "乙"]})

    assert views.resolve_code(Data(), "000001.SH")["name"] == ""  # 指数，不是同号的股票
    assert views.resolve_code(Data(), "000001")["name"] == "甲"
    assert views.resolve_code(Data(), "600519.sh")["name"] == "乙"


# ---------------------------------------------------------------- 要连数据库的计算
CORE = """
import datetime as dt, json, math
import numpy as np, pandas as pd
from workbench.modules.wb.core import calc, db, pbroe, report
from workbench.modules.wb.core.config import load_params

con, p, code, out = db.connect(), load_params(), "000333.SZ", {}
D = dt.date
def add(table, **row):
    con.execute(f"insert into {table} by name select " + ", ".join(f"? as {k}" for k in row), list(row.values()))

# 打 8 折：行业汇总和产业链合计都用 L_mid 和 E3×0.8
p["e_haircut"] = 0.8
res = calc.master(con, p)
m = res["master"]
ind = calc.industry_summary(m, 0.8).set_index("sw_l1").loc["家用电器"]
one = m.set_index("code").loc[code]
out["ind"] = [ind["合计E3"] / one["E3"], ind["合计L/E3"] / one["L/E3_mid"]]
page = report.chain_report(con, p, "整机:000333.SZ").read_text(encoding="utf-8")
sum_table = page.split("表 1-1")[1].split("表 1-2")[0]
out["chain"] = [f"<td class=\\"\\">{report.fmt(one['E3'] * 0.8)}</td>" in sum_table, report.fmt(one["L/E3_mid"], "x") in sum_table]
p["e_haircut"] = 1.0

# 1–4 月、派息时间填 0：折现年数不能是负的
p["pay_lag"] = 0
out["first"] = calc.first_period(p, D(2026, 4, 30), 2025)
p["pay_lag"] = 0.5

# 稳定性年数调到 9：库里有 2014 年起的年报，要读得到
p["rate_years"] = 9
out["tier9"] = calc.business_type(con, p).set_index("code").at[code, "折现率档"]
p["rate_years"] = 5

# 永续债剔除：按多数公司已披露的年份定窗口；利息按平均余额
def annual(codes, years, other):
    return [{"code": c, "year": y, "equity_parent": 1000.0, "net_profit_parent": 100.0, "other_equity": other} for c in codes for y in years]
many = [f"C{i}" for i in range(40)]
a = pd.DataFrame(annual(many, [2020], np.nan) + annual(many, range(2021, 2026), 100.0) + annual(many[:1], [2026], 100.0))
out["early_filer"] = bool(calc.common_equity(a, 5)["equity_parent"].equals(a["equity_parent"]))  # 2020 年没取过，一家先发新年报不改变这一点
b = pd.DataFrame(annual(many, range(2020, 2026), 100.0) + annual(["N"], [2024], np.nan) + annual(["N"], [2025], 100.0))
got = calc.common_equity(b, 5).set_index(["code", "year"])
out["avg"] = [got.at[("N", 2025), "net_profit_parent"], got.at[("N", 2025), "equity_parent"],
              got.at[("C0", 2020), "net_profit_parent"]]

# 叙事变化：市值取实际交易日；反算市值不为正的公司跳过
for asof, e in ((D(2026, 7, 4), (-1e7, -1e7, 1000.0)), (D(2026, 9, 30), (1000.0, 1100.0, 1200.0))):
    for k, v in enumerate(e, 1):
        add("cons_snap", code=code, asof_date=asof, fiscal_year=2025 + k, item="np_mean", value=v, source="wind_west90")
seen = []
first = calc.first_period
calc.first_period = lambda pp, day, y1: seen.append(day) or first(pp, day, y1)
d = calc.master(con, p)["master"]
d = d[d["code"] == code].assign(组="整机")
seen.clear()
text = report._narrative_change(con, p, d, [D(2026, 7, 4), D(2026, 9, 30)], {})
calc.first_period = first
out["change"] = [str(x) for x in seen]
out["skipped"] = "没有可比较" in text

# 报告评级：扣非占比 0% 不是“没有数”
ann = pd.DataFrame({"revenue": [100.0, 100.0], "operating_cost": [60.0, 50.0], "net_profit_parent": [10.0, 10.0],
                    "np_deducted": [10.0, 0.0]}, index=[2024, 2025])
out["quality"] = report._quality5(ann, [2024, 2025])[0][3]

# PB-ROE：负 PB 不进分位；顺延建仓的报告期按取值月
pbroe.ensure(con)
pbroe.sync_live(con, p)
con.execute("update pbroe_pb set pb = -1 where code=? and month_end=date '2015-01-31'", [code])
PB, MV = pbroe._panels(con)[:2]
out["neg"] = [bool(pd.isna(PB.at[pd.Timestamp("2015-01-31"), code])), bool(MV.at[pd.Timestamp("2015-01-31"), code] > 0)]
con.execute("delete from pbroe_pb where month_end in (date '2026-08-31', date '2026-09-30')")
sel = pbroe.compute(con, p)["sel"]
late = sel[sel["调仓日"] == D(2026, 8, 31)]
out["late"] = sorted({f"{e} {r}" for e, r in zip(late["取值月"], late["报告期"])})
print(json.dumps(out, ensure_ascii=False))
"""


@pytest.fixture(scope="module")
def core(tmp_path_factory):
    root = make_root(tmp_path_factory.mktemp("wb") / "财务工作台")
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(SRC), "WB_ROOT": str(root)}
    r = subprocess.run([sys.executable, "-c", CORE], check=False, env=env, capture_output=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.splitlines()[-1])


def test_core_industry_and_chain(core):
    assert core["ind"] == [pytest.approx(0.8), pytest.approx(1)] and core["chain"] == [True, True]


def test_core_discount_years_and_tiers(core):
    assert core["first"] == 0
    assert core["tier9"] == "low"


def test_core_common_equity(core):
    assert core["early_filer"]
    assert core["avg"] == [pytest.approx(100 - 50 * 0.04), 900, pytest.approx(96)]


def test_core_narrative_change(core):
    assert core["change"] == ["2026-06-30", "2026-09-30"] and core["skipped"]


def test_core_quality_and_pbroe(core):
    assert core["quality"] != "优秀"
    assert core["neg"] == [True, True]
    assert core["late"] == ["2026-10-31 2026-09-30"]
