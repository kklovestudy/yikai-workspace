"""量化策略：结果的约定、节奏和调仓记录、两套规则、计算任务和接口。"""

import datetime as dt
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from quant_market import CODES, write_market
from quant_sample import sample

from workbench.modules.quant import cadence, fcf, pbroe, source
from workbench.modules.quant import pbroe_value as value
from workbench.modules.quant.contract import compare, validate
from workbench.modules.quant.pipeline import adopt, run_one
from workbench.modules.quant.views import reminder
from workbench.server import create_app
from workbench.utils.fileio import read_yaml, write_yaml
from workbench.workspace import create_workspace, load_workspace

PORT = 18797
TOKEN = "test-token"
H = {"X-Workbench-Token": TOKEN}


# ---------------------------------------------------------------- 约定
def _issues(data) -> str:
    return "；".join(validate(data).issues)


def test_contract_ok():
    s = validate(sample())
    assert s.issues == []
    assert s.selected == 2 and len(s.rows) == 4 and s.count("观察") == 1
    assert "多写的列" not in s.rows[0]  # 约定以外的内容不带进来
    assert s.rows[1]["负债率"] is None  # 算不出的数保持空，不变成 0


def _row(**kw) -> dict:
    d = sample()
    d["rows"][0].update(kw)
    return d


@pytest.mark.parametrize(("data", "text"), [
    (sample(schema_version=2), "schema_version 是 2"),
    (sample(id="PB/ROE"), "不合法"),
    (sample(kind="回测"), "kind 是“回测”"),
    (sample(kind="监测"), "kind 是“监测”"),
    (sample(data_date="12月4日"), "不是日期"),
    (sample(next_rebalance=None), "缺少 next_rebalance"),
    (sample(next_rebalance="2026-12-04"), "应晚于行情日"),
    (sample(changes=None), "changes 应为列表"),
    (sample(changes=[{"code": "601398.SH", "name": "乙银行", "动作": "卖出", "原因": ""}]), "动作“卖出”"),
    (sample(generated_at="2026-12-05T18:00:00"), "不是带时区的时间"),
    (sample(notes=None), "notes 应为文字列表"),
    (sample(funnel=[{"step": "全部"}]), "funnel 第 1 项的 count"),
    (sample(rows=None), "rows 应为列表"),
    (_row(code="600519"), "代码“600519”不合法"),
    (_row(code="601398.SH"), "601398.SH 重复"),
    (_row(PB="1.2"), "“PB”类型不对"),
    (_row(PB=float("nan")), "“PB”类型不对"),
    (_row(状态=""), "应以“入选”“候补”或“观察”开头"),
    (_row(weight=0.9), "权重合计 140.0%"),
])
def test_contract_blocks(data, text):
    assert text in _issues(data)


def test_contract_missing_column():
    d = sample()
    del d["rows"][2]["PB"]
    assert "000333.SZ 缺少“PB”" in _issues(d)


def test_compare():
    s = validate(sample())
    assert compare(s, None) == []
    assert "相同" in compare(s, s.info)[0]
    # 同一时刻换个时区写法，也认得出是同一份
    assert "相同" in compare(s, {**s.info, "generated_at": "2026-12-05T10:00:00+00:00"})[0]
    newer = {**s.info, "generated_at": "2026-12-08T18:00:00+08:00", "data_date": "2026-12-08"}
    assert [w[:6] for w in compare(s, newer)] == ["生成时间倒退", "行情日倒退："]
    none = validate(sample(rows=[]))
    assert "一只股票都没有入选" in compare(none, None)[0]


@pytest.mark.parametrize(("today", "text"), [
    ((2026, 12, 22), ""),  # 12 月 4 日的名单已经晚于 11 月底，不用催
    ((2026, 12, 31), ""),  # 当月还没过完
    ((2027, 1, 4), "12 月底的名单还没更新"),
    ((2027, 1, 29), "12 月底的名单还没更新"),  # 1 月底不调仓
    ((2027, 4, 30), "已到调仓日 2027-04-30"),
    ((2027, 6, 1), "已到调仓日 2027-04-30"),  # 一直没更新，不能只催月度的
])
def test_reminder(today, text):
    got = reminder({"data_date": "2026-12-04", "next_rebalance": "2027-04-30"}, dt.date(*today))
    assert got.startswith(text) and bool(got) == bool(text)


def test_reminder_uses_trading_day():
    # 2026-01-31 是周六，1 月 30 日的名单就是月底名单
    info = {"data_date": "2026-01-30", "next_rebalance": "2026-04-30"}
    assert reminder(info, dt.date(2026, 2, 2)) == ""


# ---------------------------------------------------------------- 节奏和调仓记录
D = dt.date
NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


def test_cadence():
    assert [cadence.next_day(x) for x in (D(2026, 12, 4), D(2027, 4, 30), D(2027, 8, 31), D(2027, 10, 29))] == [
        D(2027, 4, 30), D(2027, 8, 31), D(2027, 10, 29), D(2028, 4, 28)]
    cases = [(D(2026, 12, 4), None, "调仓"), (D(2026, 12, 31), D(2026, 12, 4), "月度提示"),
             (D(2027, 1, 29), D(2026, 12, 4), "月度提示"),  # 1 月底不调仓
             (D(2027, 4, 30), D(2026, 12, 4), "调仓"), (D(2027, 5, 31), D(2027, 4, 30), "月度提示"),
             (D(2027, 9, 6), D(2027, 4, 30), "调仓")]  # 计划日没算，晚几天也算这次调仓
    assert [cadence.kind(a, b) for a, b, _ in cases] == [k for *_, k in cases]


def _held(*codes) -> pd.DataFrame:
    return pd.DataFrame({"code": codes, "name": "甲", "weight": 1 / len(codes), "rank": 1.0}).set_index("code")


def test_ledger(tmp_path):
    x = cadence.Ledger(tmp_path, "pbroe")
    assert x.before(D(2026, 12, 21))[0] is None and x.dates() == []
    assert x.save(D(2026, 12, 4), _held("600000.SH")) and not x.save(D(2026, 12, 4), _held("600001.SH"))
    day, held = x.before(D(2026, 12, 21))
    assert day == D(2026, 12, 4) and list(held.index) == ["600000.SH"]  # 存下后不改写
    assert x.before(D(2026, 12, 4))[0] is None
    assert (tmp_path / "history" / ".gitignore").is_file()
    (x.folder / "20261208.csv").write_text("code,name,weight,rank\n600000.SH,甲,0.7,1\n600001.SH,乙,0.7,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="内容不对"):
        x.before(D(2026, 12, 21))


def test_adopt_old_folder(tmp_path):
    src = tmp_path / "旧" / "PB-ROE基本面选股"
    (src / "导出" / "历史").mkdir(parents=True)
    (src / "数据").mkdir()
    for day, kind in (("20261204", "调仓"), ("20261221", "月度提示")):
        (src / "导出" / "历史" / f"{day}.csv").write_text(
            f"code,name,weight,rank,类型\n600000.SH,甲,1.0,1,{kind}\n", encoding="utf-8-sig")
    (src / "数据" / "季末净资产_补.csv").write_text("code,period,equity_yi\n", encoding="utf-8")
    x = cadence.Ledger(tmp_path / "ws", "pbroe")
    assert len(adopt(tmp_path / "旧", x, "pbroe")) == 2
    assert x.dates() == [D(2026, 12, 4)]  # 月度提示不是持仓变动，不搬
    assert adopt(tmp_path / "旧", x, "pbroe") == [] and adopt(None, x, "pbroe") == []


# ---------------------------------------------------------------- 规则
def test_published_uses_reports_already_in_db():
    p = pd.Series(pd.to_datetime(["2026-09-30", "2026-06-30"]))
    # 10 月最后一个交易日早于 10 月 31 日，库里已有的三季报要用上
    assert list(source.published(p, D(2026, 10, 30))) == [pd.Timestamp("2026-10-30"), pd.Timestamp("2026-08-31")]


def _load(mod, tmp_path, **kw):
    day = kw.get("day", D(2026, 12, 21))
    with source.connect(write_market(tmp_path / "f.duckdb", **kw)) as con:
        return mod.load(con, day, tmp_path)


def test_pbroe_rules(tmp_path):
    data, day, cfg = _load(pbroe, tmp_path), D(2026, 12, 21), pbroe.Config()
    f, o = data["f"], pbroe.fundamentals(data["f"], day)
    code = CODES[7]
    z = f[f["code"] == code].set_index("period")
    single = z["ni_cum"] - z["ni_cum"].shift(1).where(z.index.quarter != 1, 0)
    assert o.at[code, "roe_ttm"] == pytest.approx(single.iloc[-4:].sum() / z["equity"].iloc[-5:].mean() * 100)
    fy = z.index.get_loc(pd.Timestamp("2023-12-31"))
    assert o.at[code, "roe_y3"] == pytest.approx(z["ni_cum"].iloc[fy] / z["equity"].iloc[fy - 4:fy + 1].mean() * 100)
    # 缺季末净资产：用期初、期末两点平均，并记下来
    g = f.copy()
    g.loc[(g["code"] == code) & (g["period"] == "2023-06-30"), "equity"] = np.nan
    o2 = pbroe.fundamentals(g, day)
    assert o2.at[code, "roe_2pt"] == 1 and o2.drop(code)["roe_2pt"].eq(0).all()
    assert o2.at[code, "roe_y3"] == pytest.approx(z["ni_cum"].iloc[fy] / z["equity"].iloc[[fy - 4, fy]].mean() * 100)

    r = pbroe.compute(data, day, cadence.empty_held(), None)
    w = r["new"]["weight"]
    ind = data["m"].set_index("code")["industry"].reindex(w.index)
    assert w.nunique() == 1 and w.sum() == pytest.approx(1) and len(w) <= cfg.n_hold
    assert w.groupby(ind).sum().max() <= cfg.max_industry + 1e-9
    assert w[ind.isin(pbroe.FINANCIAL)].sum() <= cfg.max_financial + 1e-9
    n = [x["count"] for x in r["funnel"]]
    assert n == sorted(n, reverse=True) and n[-1] == (~r["rows"]["状态"].str.startswith("观察")).sum()
    assert any("没有检查成交额和停牌" in x for x in r["notes"])

    # 三种类型加高增长：每只都归了类，合理 PB 和排名对得上；两个新列能还原出平均口径的 ROE
    d = pbroe.score(data["m"], o, cfg).set_index("code")
    good = d[d["ok_quality"] & d["ok_trade"]]
    assert set(good["kind"]) <= {*value.TYPES, value.GROWTH} and good["fair"].notna().equals(~good["watch"])
    assert good["fair"].dropna().ge(0).all()  # 没有增长又不分红时为 0
    pay = (z["ni_cum"].iloc[-1] + z["ni_cum"].iloc[-4] - z["ni_cum"].iloc[-5]) / source.YI
    assert d.at[code, "roe_start"] == pytest.approx(pay * source.YI / z["equity"].iloc[-5]) and d.at[code, "roe_direct"]
    h = f.copy()  # 一年里净资产翻倍（增发）：不直接算，改由平均口径换算
    h.loc[(h["code"] == code) & (h["period"] == z.index[-1]), "equity"] *= 2
    o3 = pbroe.fundamentals(h, day)
    d3 = pbroe.score(data["m"], o3, cfg).set_index("code")
    assert pd.isna(o3.at[code, "start_ttm"]) and not d3.at[code, "roe_direct"] and d3.at[code, "roe_start"] > 0
    m = data["m"].set_index("code").loc[code]
    want = 0 if pd.isna(m["dy_ttm"]) else min(1, m["dy_ttm"] / 100 * m["mcap"] / pay)
    assert d.at[code, "payout"] == pytest.approx(want)
    el = d[d["eligible"]]
    want = 0.5 * el["upside"].rank(pct=True) + 0.5 * el["resid"].rank(pct=True, ascending=False)
    assert el["score"].tolist() == pytest.approx(want.tolist())
    # 设了门槛：低于合理 PB 的才合格，漏斗多一步，落选原因写得出来
    gate = pbroe.Config(fair_min=1.0)
    r1 = pbroe.compute(data, day, cadence.empty_held(), None, gate)
    d1 = pbroe.score(data["m"], o, gate).set_index("code")
    assert len(r1["funnel"]) == len(r["funnel"]) + 1 and (d1.loc[d1["eligible"], "upside"] >= 1).all()
    out = d1.index[d["eligible"] & ~d1["eligible"]][0]
    assert "合理 PB ÷ PB 为" in pbroe.why_drop(out, d1, gate)


@pytest.mark.parametrize("day,year,k", [
    (D(2027, 1, 29), 2027, -2), (D(2027, 4, 15), 2027, -2), (D(2027, 4, 30), 2027, 0), (D(2027, 7, 30), 2027, 0),
    (D(2027, 8, 30), 2027, 0), (D(2027, 8, 31), 2027, 1), (D(2027, 10, 28), 2027, 1),
    (D(2027, 10, 29), 2027, 2), (D(2028, 4, 28), 2028, 0), (D(2027, 12, 31), 2027, 2)])  # 10-31、4-30 逢周末
def test_due_quarter(day, year, k):
    assert source.due_quarter(day) == year * 4 + k


def test_april_keeps_unpublished(tmp_path):
    """4 月中旬年报还没到截止日：没披露年报的公司仍按上年三季报算，不能当成逾期。"""
    late = CODES[7]

    def change(prices, facts, security):
        facts.drop(facts.index[(facts["code"] == late) & (facts["period"] == D(2026, 12, 31))], inplace=True)

    data = _load(pbroe, tmp_path, day=D(2027, 4, 15), last="2026-12-31", change=change)
    assert pbroe.fundamentals(data["f"], D(2027, 4, 15))["roe_ttm"].notna()[late]
    assert pd.isna(pbroe.fundamentals(data["f"], D(2027, 4, 30))["roe_ttm"][late])  # 过了截止日就算逾期


def test_funnel_counts_missing_growth(tmp_path):
    """三年前的净利缺数时算不出合理 PB：不合格，漏斗要多写一步，最后一步和合格只数一致。"""
    data, day, cfg = _load(pbroe, tmp_path), D(2026, 12, 21), pbroe.Config()
    d = pbroe.score(data["m"], pbroe.fundamentals(data["f"], day), cfg)
    gone = d.loc[d["eligible"], "code"].iloc[:3]
    f = data["f"].copy()
    f.loc[f["code"].isin(gone) & (f["period"] == "2023-09-30"), "ni_cum"] = np.nan
    d2 = pbroe.score(data["m"], pbroe.fundamentals(f, day), cfg)
    steps = pbroe.funnel(d2, cfg)
    assert steps[-1]["count"] == d2["eligible"].sum() < steps[-2]["count"] and "算得出" in steps[-1]["step"]
    assert "合理 PB 算不出" in pbroe.why_drop(gone.iloc[0], d2.set_index("code"), cfg)


def test_fast_growers_only_watched(tmp_path):
    """高增长公司不参与选股，单列观察；已经在持仓里的留到下次调仓，并写明会调出。"""
    data, day, cfg = _load(pbroe, tmp_path), D(2026, 12, 21), pbroe.Config()
    first = pbroe.compute(data, day, cadence.empty_held(), None)["new"]
    e = pbroe.score(data["m"], pbroe.fundamentals(data["f"], day), cfg).set_index("code")
    ok = e.index[e["eligible"]]
    held, other = next(c for c in ok if c in first.index), next(c for c in ok if c not in first.index)
    fast = [held, other]
    old = data["f"]["code"].isin(fast) & (data["f"]["period"] <= "2023-09-30")
    data["f"].loc[old, "rev_cum"] *= 0.4  # 三年前的营收只有四成，三年增速就超过 20%；利润不动
    r = pbroe.compute(data, day, first, first, cfg)
    t = r["rows"].set_index("code")
    assert not set(fast) & set(r["new"].index)
    assert t.at[held, "状态"] == "入选" and t.at[other, "状态"].startswith("观察：高增长")
    assert t.loc[fast, "增长模式"].eq(value.WATCH).all() and t.loc[fast, "合理PB"].isna().all()
    assert t.at[other, "sw_l1"] and pd.isna(t.at[other, "rank"]) and pd.isna(t.at[other, "weight"])
    move = next(x for x in r["changes"] if x["code"] == held)
    assert move["动作"] == "调出" and "高增长" in move["原因"]
    assert any("到下次调仓才会调出" in x for x in r["notes"])
    n = {x["step"]: x["count"] for x in r["funnel"]}
    assert "不是高增长公司（单列观察名单）" in n and r["funnel"][-1]["count"] == t["rank"].notna().sum()


def test_price_gate_either_way(tmp_path):
    """保守 ROE ÷ PB 达到 8%，或现价不高于合理 PB，有一条就算过；两条都不过时原因写全。"""
    data, day = _load(pbroe, tmp_path), D(2026, 12, 21)
    f, cfg = pbroe.fundamentals(data["f"], day), pbroe.Config(reinvest=100)  # 再投资不设上限，样本里才有靠第二条过的
    d = pbroe.score(data["m"], f, cfg).set_index("code")
    good = d[d["ok_quality"] & d["ok_trade"] & ~d["watch"] & d["upside"].notna()]
    assert good["eligible"].equals((good["ep_c"] >= 8) | (good["upside"] >= 1))
    assert (good["eligible"] & (good["ep_c"] < 8)).any()  # 样本里确实有靠第二条过的
    out = good.index[~good["eligible"]][0]
    why = pbroe.why_drop(out, d, cfg)
    assert "低于 8%，且合理 PB ÷ PB 为" in why
    # 反推的 ROE 不高于模型用的 ROE，和合理 PB 不低于现价是一回事
    t = pbroe.compute(data, day, cadence.empty_held(), None, cfg)["rows"].set_index("code")
    t = t[t["反推ROE"].notna()]
    assert len(t) > 20 and ((t["反推ROE"] <= d["roe_model"].reindex(t.index)) == (t["合理比实际"] >= 1)).all()


def test_other_equity(tmp_path):
    """永续债：各期都取过才剔除；缺一期就一只都不动，并写明缺哪期。"""
    ends = ["2020-12-31", "2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31", "2026-09-30"]

    fin_codes = set(_load(pbroe, tmp_path)["m"].query("industry in ['银行', '非银金融']")["code"])

    def with_periods(use):
        def change(prices, facts, security):
            fin = security.loc[security["sw_l1"].isin(pbroe.FINANCIAL), "code"]
            has = [*fin.iloc[1:], other]  # 第一只没发过，数据源里是空的；other 不是金融股，一样要剔除
            e = facts[(facts["item"] == "equity_parent") & facts["code"].isin(has) & facts["period"].astype(str).isin(use)]
            for i, r in enumerate(e.itertuples()):
                facts.loc[len(facts) + 10**6 + i] = [r.code, r.period, "other_equity", r.value * 0.1]
        return change

    other = next(c for c in CODES if c not in fin_codes)
    base = _load(pbroe, tmp_path)
    fin = base["m"].loc[base["m"]["industry"].isin(pbroe.FINANCIAL), "code"].tolist()
    part = _load(pbroe, tmp_path, change=with_periods(ends[1:]))
    assert base["other_missing"] == ends and part["other_missing"] == ends[:1]
    pd.testing.assert_frame_equal(part["f"], base["f"])
    r = pbroe.compute(part, D(2026, 12, 21), cadence.empty_held(), None)
    assert any("还没有剔除：缺 2020-12-31" in x for x in r["notes"])

    full = _load(pbroe, tmp_path, change=with_periods(ends))
    assert full["other_missing"] == []
    a, b = (x["f"].set_index(["code", "period"]) for x in (base, full))
    last = pd.Timestamp("2026-09-30")
    start = pd.Timestamp("2025-12-31")
    for c in (fin[1], other):
        x0, x1 = (a.at[(c, k), "equity"] * 0.1 for k in (start, last))
        assert b.at[(c, last), "equity"] == pytest.approx(a.at[(c, last), "equity"] - x1)
        # 利息按每季平均余额：年初 x0，中间按天数估，三个季度各算四分之一年
        q1, q2 = (x0 + (x1 - x0) * n / 273 for n in (90, 181))
        paid = (x0 / 2 + q1 + q2 + x1 / 2) * 0.04 / 4
        assert b.at[(c, last), "ni_cum"] == pytest.approx(a.at[(c, last), "ni_cum"] - paid)
    mid = pd.Timestamp("2025-06-30")  # 没取的季度按前后两期估
    assert 0.08 < 1 - b.at[(fin[1], mid), "equity"] / a.at[(fin[1], mid), "equity"] < 0.12
    rest = [c for c in CODES if c not in fin and c != other] + fin[:1]
    pd.testing.assert_frame_equal(a.loc[rest], b.loc[rest])  # 没发过的不动
    # 从补充文件来也一样
    x = b.loc[(slice(None), pd.to_datetime(ends)), :].loc[[*fin[1:], other]]
    y = a.loc[x.index, "equity"] - x["equity"]
    y.div(source.YI).rename("other_yi").reset_index().to_csv(tmp_path / "其他权益工具_补.csv", index=False, encoding="utf-8-sig")
    again = _load(pbroe, tmp_path)["f"].set_index(["code", "period"])
    assert again["equity"].to_numpy() == pytest.approx(b["equity"].to_numpy(), nan_ok=True)


def test_pbroe_needs_yield(tmp_path):
    def none(prices, facts, security):
        prices["dy_ttm"] = np.nan

    with pytest.raises(source.DataMissing, match="股息率"):
        _load(pbroe, tmp_path, change=none)


def _naive(data, day, cfg):
    """自由现金流规则另写一遍：最直白的逐只循环，核对向量化实现。"""
    out = []
    for code, r in data["sec"].iterrows():
        z = data["fin"][data["fin"]["code"] == code].sort_values("period").set_index("period")
        q = pd.DataFrame({k: z[f"{k}_cum"] - z[f"{k}_cum"].shift(1).where(z.index.quarter != 1, 0)
                          for k in ("cfo", "capex", "op", "ni")})
        t, e = q.iloc[-4:].sum(), z["equity"]
        if r["is_st"] or r["excluded"] or e.iloc[-1] <= 0 or t["ni"] < -0.1 * e.iloc[-5]:
            continue
        roe = (q["ni"] / ((e + e.shift(1)) / 2)).iloc[-12:]
        out.append({"code": code, "amt": r["amount6m"], "ind": r["industry"], "sd": roe.std(ddof=0),
                    "fcf": t["cfo"] - t["capex"], "ev": r["mktcap"] + z["debt"].iloc[-1] - z["cash"].iloc[-1],
                    "c3": min(q["cfo"].iloc[a:b].sum() for a, b in ((-4, None), (-8, -4), (-12, -8))),
                    "x": t["cfo"] / t["op"]})
    d = pd.DataFrame(out).sort_values("amt")
    d = d.iloc[int(len(d) * cfg.amount_drop):]
    d = d[~d["ind"].isin(["金融", "房地产"])].sort_values("sd")
    d = d.iloc[:len(d) - int(len(d) * cfg.roe_drop)]
    d = d[(d["fcf"] > 0) & (d["ev"] > 0) & (d["c3"] > 0)].sort_values("x")
    d = d.iloc[int(len(d) * cfg.cfo_op_drop + 1e-9):]
    return d.assign(y=d["fcf"] / d["ev"]).sort_values("y", ascending=False)["code"].tolist()


def test_fcf_rules(tmp_path):
    data, day, cfg = _load(fcf, tmp_path), D(2026, 12, 21), fcf.Config()
    d = fcf.screen(data["sec"], fcf.fundamentals(data["fin"], day, cfg), day, cfg)
    assert d[d["rank"].notna()].sort_values("rank").index.tolist() == _naive(data, day, cfg)
    r = fcf.compute(data, day, cadence.empty_held(), None)
    w = r["new"]["weight"]
    assert len(w) == cfg.n and w.sum() == pytest.approx(1) and w.max() <= cfg.cap + 1e-9
    assert r["funnel"][-1]["count"] == int(d["rank"].notna().sum())
    assert all(c[0] != "官方样本" for c in r["columns"]) and any("没有检查审计意见" in x for x in r["notes"])
    # 权重触顶：超出的部分按比例分给别人
    assert fcf.cap_weights(pd.Series([90.0] + [1.0] * 20), 0.1).round(6).tolist() == [0.1] + [0.045] * 20


def test_fcf_extra_files(tmp_path):
    with pytest.raises(source.DataMissing, match="近半年日均成交额"):
        _load(fcf, tmp_path, amount=False)
    pd.DataFrame({"code": CODES, "amount6m": range(1, 601)}).to_csv(tmp_path / "成交额_20261221.csv", index=False)
    with pytest.raises(source.DataMissing, match="2026Q3 的营业利润"):
        _load(fcf, tmp_path, amount=False, profit=False)
    full = _load(fcf, tmp_path, amount=False)["fin"]
    # 只查到 60 只：其余按利润表估算，再用这 60 只校准。样本里估算值是归母的 1.3 倍，实际是 1.2 倍
    op = full[full["code"].isin(CODES[:60]) & full["period"].isin(pd.to_datetime(["2025-09-30", "2025-12-31", "2026-09-30"]))]
    op[["code", "period", "op_cum"]].to_csv(tmp_path / "营业利润_2026Q3.csv", index=False)
    pd.DataFrame({"code": [CODES[0]]}).to_csv(tmp_path / "剔除_20261204.csv", index=False)
    data = _load(fcf, tmp_path, amount=False, profit=False)
    assert data["ratio"] == pytest.approx(1.2 / 1.3)
    assert fcf.fundamentals(data["fin"], D(2026, 12, 21), fcf.Config())["op_guess"].sum() == 540
    pos = full["op_cum"] > 0
    assert np.allclose(data["fin"]["op_cum"][pos], full["op_cum"][pos])
    assert data["sec"].at[CODES[0], "excluded"] == 1 and data["checked"] == D(2026, 12, 4)


def test_partial_market_blocks(tmp_path):
    def half(prices, facts, security):
        prices.loc[prices.index > 300, "pb_reported"] = np.nan

    with pytest.raises(source.DataMissing, match="行情不完整"):
        _load(pbroe, tmp_path, change=half)


@pytest.mark.parametrize("mod", [pbroe, fcf])
def test_full_cycle(tmp_path, mod):
    """起始持仓 → 月度提示 → 正式调仓。"""
    x = cadence.Ledger(tmp_path / "ws", mod.ID)

    def run(**kw):
        with source.connect(write_market(tmp_path / "f.duckdb", **kw)) as con:
            info, warns = run_one(mod, con, x, NOW)
        assert validate(info).issues == []
        return info, warns, {r["code"]: r for r in info["rows"] if r["状态"] == "入选"}

    info, warns, held = run()
    assert info["kind"] == "调仓" and "没有调仓记录" in warns[0] and x.dates() == []  # 没确认前不存
    x.save(D(2026, 12, 21), pd.DataFrame(held.values()).set_index("code"))
    assert run()[0]["kind"] == "调仓"  # 同一天重算，还是这次调仓
    gone, st = list(held)[:2]

    def shock(prices, facts, security):
        prices.loc[prices["code"] == gone, ["market_cap", "pb_reported", "amount_6m", "dy_ttm"]] = np.nan
        security.loc[security["code"] == st, "is_st"] = True

    info, warns, now = run(day=D(2027, 1, 29), change=shock)
    assert info["kind"] == "月度提示" and warns == [] and info["previous_rebalance"] == "2026-12-21"
    assert {c: r["weight"] for c, r in now.items()} == {c: r["weight"] for c, r in held.items()}  # 持仓不动
    out = {c["code"]: c["原因"] for c in info["changes"] if c["动作"] == "调出"}
    assert "退市" in out[gone] and "ST" in out[st] and now[gone]["rank"] is None
    # 到了 4 月底，一季报还没更新进来，不能拿旧财报调仓
    with pytest.raises(source.DataMissing, match="2027Q1 财报只有 0 只"):
        run(day=D(2027, 4, 30))
    info, warns, now = run(day=D(2027, 4, 30), last="2027-03-31", change=shock)
    assert info["kind"] == "调仓" and gone not in now and st not in now
    with pytest.raises(source.DataMissing, match="早于上次调仓"):
        run(day=D(2026, 12, 4))


# ---------------------------------------------------------------- 任务与接口
@pytest.fixture
def client(tmp_path, monkeypatch):
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(d))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}", headers=H) as c:
        r = c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "测试"})
        assert r.status_code == 200, r.text
        yield c


def _run(client, db) -> dict:
    client.put("/api/env/sources", json={"finance_db": str(db)})
    r = client.post("/api/tasks/quant.compute/run", json={"params": {}})
    assert r.status_code == 202, r.text
    end = time.monotonic() + 60
    while time.monotonic() < end:
        info = client.get(f"/api/tasks/runs/{r.json()['id']}").json()
        if info["status"] not in ("queued", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("quant.compute 超时")


def test_compute_and_api(client, tmp_path):
    assert client.get("/api/quant").json() == {"strategies": []}
    assert client.get("/api/quant/pbroe").status_code == 404
    ledger = cadence.Ledger(tmp_path / "ws", "pbroe")
    db = write_market(tmp_path / "f.duckdb")
    info = _run(client, db)
    assert info["status"] == "awaiting_confirm" and ledger.dates() == []  # 新电脑没有记录，不自己开新仓
    assert client.post(f"/api/tasks/runs/{info['id']}/confirm").status_code == 200
    assert ledger.dates() == [D(2026, 12, 21)]
    p = client.get("/api/quant/pbroe").json()
    rows = [dict(zip(p["table"]["columns"], r)) for r in p["table"]["rows"]]
    assert {r["code"] for r in rows if r["状态"] == "入选"} == set(ledger.at(D(2026, 12, 21)).index)
    assert [x["id"] for x in client.get("/api/quant").json()["strategies"]] == ["fcf", "pbroe"]
    assert client.get("/api/quant/..%5Cfin.meta").status_code == 404

    # 下个月：直接生效，只提示，不新增调仓记录
    info = _run(client, write_market(tmp_path / "f.duckdb", day=D(2027, 1, 29)))
    assert info["status"] == "succeeded", info
    assert client.get("/api/quant/fcf").json()["kind"] == "月度提示" and ledger.dates() == [D(2026, 12, 21)]


def test_missing_data_keeps_old(client, tmp_path):
    info = _run(client, write_market(tmp_path / "f.duckdb"))
    client.post(f"/api/tasks/runs/{info['id']}/confirm")
    # 缺成交额：自由现金流不算，写明原因，等人确认后只更新 PB-ROE
    info = _run(client, write_market(tmp_path / "f.duckdb", day=D(2027, 1, 29), amount=False))
    assert info["status"] == "awaiting_confirm"
    assert any("自由现金流没有算" in w and "mkt:amount_nd" in w for w in info["warnings"])
    client.post(f"/api/tasks/runs/{info['id']}/confirm")
    assert client.get("/api/quant/pbroe").json()["data_date"] == "2027-01-29"
    assert client.get("/api/quant/fcf").json()["data_date"] == "2026-12-21"

    def none(prices, facts, security):
        prices["market_cap"] = np.nan

    info = _run(client, write_market(tmp_path / "f.duckdb", day=D(2027, 2, 26), change=none))
    assert info["status"] == "failed" and len(info["details"]) == 2
    assert client.get("/api/quant/pbroe").json()["data_date"] == "2027-01-29"


# ---------------------------------------------------------------- 旧工作区
def test_old_workspace_gets_new_source(tmp_path):
    ws = tmp_path / "ws"
    create_workspace(ws, "测试")
    raw = read_yaml(ws / "workspace.yaml")
    del raw["sources"]["quant_strategies"]
    raw["sources"]["finance_db"]["label"] = "我改过的名字"
    del raw["sources"]["wind_fin_xlsx"]
    raw["sources"]["wind_xlsx"]["label"] = "Wind 取数表"  # 拆成两份之前建的工作区
    write_yaml(ws / "workspace.yaml", raw)
    src = load_workspace(ws).sources
    assert src["quant_strategies"].kind == "dir"
    assert src["finance_db"].label == "我改过的名字"
    assert [src[k].label for k in ("wind_xlsx", "wind_fin_xlsx")] == ["Wind 取数表（日常）", "Wind 取数表（财报）"]


# ---------------------------------------------------------------- 缺数据和极端值
def test_pbroe_extreme_values_still_priced(tmp_path):
    """ROE 或 PB 超出回归样本范围的不进回归，但用同一组系数算行业内偏离，不能悄悄淘汰。"""
    data, day, cfg = _load(pbroe, tmp_path), D(2026, 12, 21), pbroe.Config()
    fund = pbroe.fundamentals(data["f"], day)
    high, lonely = CODES[7], CODES[8]
    fund.loc[[high, lonely], ["roe_ttm", *pbroe.YEARS]] = 80.0
    m = data["m"].set_index("code")
    m.loc[[high, lonely], ["pb", "is_st"]] = [5.0, 0]
    m.loc[lonely, "industry"] = "独一行业"
    d = pbroe.score(m.reset_index(), fund, cfg).set_index("code")
    assert d.at[high, "roe_c"] > 50 and pd.notna(d.at[high, "resid"]) and d.at[high, "ok_price"]
    # 同行业没有一只进回归的，没法对照：留空，并说明原因
    assert pd.isna(d.at[lonely, "resid"]) and not d.at[lonely, "eligible"]
    d.loc[lonely, ["watch", "cfo_ni", "debt_ratio"]] = [False, 1.0, 30.0]  # 其余门槛都过
    assert "算不出行业内偏离" in pbroe.why_drop(lonely, d, cfg)


def test_other_equity_undisclosed_is_not_zero():
    """别的公司先发了新一期财报：还没披露的公司不能当成永续债归零，中间没取的季度也不能被拉低。"""
    codes = [f"{600000 + i}.SH" for i in range(pbroe.OTHER_MIN + 1)]
    late = codes[-1]
    periods = pd.date_range("2020-12-31", "2026-09-30", freq="QE")
    idx = pd.MultiIndex.from_product([codes, periods], names=["code", "period"])
    out = pd.DataFrame({"equity": 100 * source.YI, "ni_cum": 10 * source.YI}, index=idx)
    out.loc[(late, periods[-1]), :] = np.nan
    fetched = [*[p for p in periods if p.month == 12], periods[-1]]
    other = pd.Series({(c, p): 10.0 for c in codes for p in fetched if (c, p) != (late, periods[-1])})
    other.index.names = ["code", "period"]
    got, missing = pbroe.common_equity(out, other, pd.Index(codes), Path("没有补充数据"))
    assert missing == []
    for p in ("2026-03-31", "2026-06-30"):
        assert got.at[(late, pd.Timestamp(p)), "equity"] == pytest.approx(90 * source.YI)


def test_fcf_missing_values_do_not_pass(tmp_path):
    data, day, cfg = _load(fcf, tmp_path), D(2026, 12, 21), fcf.Config()
    fund = fcf.fundamentals(data["fin"], day, cfg)
    base = fcf.screen(data["sec"], fund, day, cfg)
    a, b, c, e = base.index[base["rank"].notna()][:4]
    fund.loc[a, "equity"] = np.nan
    fund.loc[b, "ni"] = np.nan
    fund.loc[c, ["ni", "equity_1y"]] = [-1.0, np.nan]  # 亏损，但没法判断是否重大
    fund.loc[e, "equity_1y"] = np.nan  # 盈利的不受影响
    d = fcf.screen(data["sec"], fund, day, cfg)
    assert d.loc[[a, b, c], "out"].eq("净资产或净利缺数据").all() and d.at[e, "out"] != "净资产或净利缺数据"
    assert fcf.funnel(d)[-1]["count"] == d["rank"].notna().sum()


def test_fcf_flags_estimate_by_ttm_periods(tmp_path):
    """“用了估算数”只看滚动 12 个月用到的几期：缺别的期不算，缺其中一期就算，数值仍用实际数加估算数。"""
    used, unused, day = CODES[7], CODES[8], D(2026, 12, 21)

    def change(prices, facts, security):
        op = facts["item"] == "operating_profit"
        facts.loc[op & (facts["code"] == used), "value"] *= 3  # 实际数和估算数差得远，看得出用了哪个
        gone = ((facts["code"] == used) & (facts["period"] == D(2025, 9, 30))
                | (facts["code"] == unused) & (facts["period"] == D(2023, 9, 30)))
        facts.drop(facts.index[op & gone], inplace=True)

    data = _load(fcf, tmp_path, change=change)
    o = fcf.fundamentals(data["fin"], day, fcf.Config())
    assert o.index[o["op_guess"]].tolist() == [used]
    z = data["fin"][data["fin"]["code"] == used].set_index("period")["op_cum"]
    want = z[pd.Timestamp("2026-09-30")] + z[pd.Timestamp("2025-12-31")] - z[pd.Timestamp("2025-09-30")]
    assert o.at[used, "op"] == pytest.approx(want)


def test_extra_codes_are_normalised(tmp_path):
    p = tmp_path / "剔除_20261204.csv"
    p.write_text("code\n 600000.sh \n000001.Sz\n", encoding="utf-8-sig")
    assert list(source.read_extra(p, ["code"])["code"]) == ["600000.SH", "000001.SZ"]


@pytest.mark.parametrize("item", ["equity_parent", "operating_cash_flow", "revenue", "capex"])
def test_check_reports_needs_every_item(tmp_path, item):
    def change(prices, facts, security):
        gone = (facts["item"] == item) & (facts["period"] == D(2027, 3, 31)) & facts["code"].isin(CODES[:100])
        facts.drop(facts.index[gone], inplace=True)

    with source.connect(write_market(tmp_path / "f.duckdb", day=D(2027, 4, 30), last="2027-03-31", change=change)) as con, pytest.raises(source.DataMissing, match="2027Q1 财报只有 500 只"):
        source.check_reports(con, D(2027, 4, 30))


def test_check_reports_empty_market(tmp_path):
    def change(prices, facts, security):
        security["active"] = False

    with source.connect(write_market(tmp_path / "f.duckdb", change=change)) as con, pytest.raises(source.DataMissing, match="没有在市股票"):
        source.check_reports(con, D(2026, 10, 30))


@pytest.mark.parametrize("held", [
    cadence.empty_held(),
    pd.DataFrame({"code": ["600000.SH"], "name": "甲", "weight": np.nan, "rank": 1.0}).set_index("code"),
    pd.DataFrame({"code": ["600000.SH"] * 2, "name": "甲", "weight": 0.5, "rank": 1.0}).set_index("code"),
])
def test_ledger_refuses_bad_holdings(tmp_path, held):
    x = cadence.Ledger(tmp_path, "pbroe")
    with pytest.raises(ValueError, match="内容不对"):
        x.save(D(2026, 12, 4), held)
    assert x.dates() == []


def test_rebalance_with_nothing_selected_stops(tmp_path):
    def change(prices, facts, security):
        security["is_st"] = True

    x = cadence.Ledger(tmp_path / "ws", "pbroe")
    with source.connect(write_market(tmp_path / "f.duckdb", change=change)) as con, pytest.raises(source.DataMissing, match="一只股票都没选出来"):
        run_one(pbroe, con, x, NOW)


def test_adopt_moves_other_equity_file(tmp_path):
    src = tmp_path / "旧" / "PB-ROE基本面选股" / "数据"
    src.mkdir(parents=True)
    (src / "其他权益工具_补.csv").write_text("code,period,other_yi\n", encoding="utf-8")
    x = cadence.Ledger(tmp_path / "ws", "pbroe")
    assert adopt(tmp_path / "旧", x, "pbroe") == ["其他权益工具_补.csv"]


def test_stability_ignores_holding_buffer(tmp_path):
    """稳定性只看改参数带来的变化：老持仓缓冲换进换出的股票不能算进去。"""
    data, day, cfg = _load(pbroe, tmp_path), D(2026, 12, 21), pbroe.Config()
    d = pbroe.score(data["m"], pbroe.fundamentals(data["f"], day), cfg).set_index("code")
    low = d[d["rank"].between(cfg.n_hold + 1, cfg.n_hold * cfg.buffer)].index
    held = pd.DataFrame({"name": "甲", "weight": 1 / len(low), "rank": 1.0}, index=pd.Index(low, name="code"))
    a, b = (pbroe.compute(data, day, x, None) for x in (cadence.empty_held(), held))
    assert set(a["new"].index) != set(b["new"].index)  # 缓冲确实改变了名单
    assert a["stability"] == b["stability"]
