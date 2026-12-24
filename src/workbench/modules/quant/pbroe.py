"""PB-ROE 基本面选股：找连续五年 ROE 稳定、现在价格低于合理 PB 的公司。A 股，等权，目标 40 只。

- 便宜程度一半看合理 PB ÷ 实际 PB（三种类型各有公式，见 pbroe_value.py），一半看同行业里的相对位置；
- ROE = 最近 12 个月归母净利 ÷ 最近 5 个季末归母净资产的平均；
- 不检查成交额和停牌：用户 2026-12-22 定的，页面上写明；
- 财务数据库 2024 年以前只有年末净资产。补充数据 `季末净资产_补.csv` 补了一部分，没补到的用期初、期末两点平均；
- 归母净资产含永续债等其他权益工具，而 PB 已经剔除。库里有这一项时剔除，没有时不动，页面写明（见 common_equity）。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from workbench.modules.quant import cadence, source
from workbench.modules.quant import pbroe_value as value

ID, NAME = "pbroe", "PB-ROE 基本面选股"
SUMMARY = "找连续五年 ROE 稳定的公司，按三种类型算合理 PB，买现价相对便宜的；高增长公司只列观察名单。"
PRICE_ITEM = "pb_reported"
FINANCIAL = {"银行", "非银金融"}
FLOWS = {"net_profit_parent": "ni_cum", "operating_cash_flow": "cfo_cum", "revenue": "rev_cum"}
YEARS = [f"roe_y{i}" for i in range(1, 6)]
START = [f"start_y{i}" for i in range(1, 6)]
OTHER, OTHER_MIN = "other_equity", 20  # 其他权益工具，亿元
OTHER_RATE = 0.04  # 其他权益工具一年的利息率。库里没有实际利息，按偏高的估，免得高估普通股股东的 ROE
ODD = 0.10  # 一年里净资产的变动，扣掉利润后多出（或分光利润后还少掉）年初的这个比例，就当有增发、回购或并购


@dataclass
class Config:
    # 质量门槛（ROE 均为百分数）
    roe_ttm_min: float = 9.0
    roe_mean_min: float = 10.0
    roe_floor: float = 8.0  # 五个完整年度里最差一年
    roe_keep: float = 0.75  # 当前 ROE 至少是五年均值的这个比例
    cfo_ni_min: float = 0.7
    debt_max: float = 75.0
    # 估值
    yield_min: float = 8.0  # 保守 ROE ÷ PB，百分数
    w_value: float = 0.5  # 合理 PB ÷ 实际 PB 的权重，其余给行业内便宜程度
    fair_pass: float = 1.0  # 合理 PB ÷ 实际 PB 达到它，就不要求 yield_min
    fair_min: float = 0.0  # 合理 PB ÷ 实际 PB 至少多少才合格，0 为不设门槛
    coe: float = 10.0  # 股权要求回报率，百分数
    growth_min: float = 5.0  # 近三年净利年化增速达到多少算有增长，百分数
    growth_band: float = 2.0  # 增速在 growth_min 上下这么多个百分点以内时，合理 PB 平滑过渡
    reinvest: float = 6.0  # 稳定增长公司留存利润再投资的回报率，百分数；公司自己的 ROE 更低时用 ROE
    fast_growth: float = 20.0  # 近三年营收年化增速达到它的算高增长，只观察不选
    payout_high: float = 50.0  # 没有增长的公司，分红率达到它算高分红
    drop_max: float = 5.0  # 利润在降的公司，假设以后每年最多降多少，百分数
    std_penalty: float = 0.5
    list_days_min: int = 365 * 5
    # 组合
    n_hold: int = 40
    n_min: int = 20  # 合格股票少于此数时，每只 1/n_min，其余留现金
    buffer: float = 2.0  # 老持仓名次在 n_hold × buffer 以内就保留
    max_industry: float = 0.20
    max_financial: float = 0.25


PARAM_TEXT = {
    "roe_ttm_min": "当前 ROE 下限，%", "roe_mean_min": "五年平均 ROE 下限，%", "roe_floor": "最差一年 ROE 下限，%",
    "roe_keep": "当前 ROE 至少是五年平均的几成", "cfo_ni_min": "三年经营现金流 ÷ 净利下限（金融除外）",
    "debt_max": "资产负债率上限，%（金融除外）", "yield_min": "保守 ROE ÷ PB 下限，%",
    "fair_pass": "合理 PB ÷ 实际 PB 达到多少，就不要求上面的下限",
    "w_value": "合理 PB ÷ 实际 PB 的权重，其余给行业内便宜程度", "fair_min": "合理 PB ÷ 实际 PB 下限（0 为不设门槛）",
    "coe": "股权要求回报率，%", "growth_min": "近三年净利年化增速达到多少算有增长，%",
    "growth_band": "增速在分界上下多少个百分点以内时，合理 PB 平滑过渡",
    "reinvest": "再投资回报率：稳定增长公司留下的利润能赚多少，%",
    "fast_growth": "近三年营收年化增速达到多少算高增长（只观察不选），%",
    "payout_high": "没有增长时，分红率达到多少算“高分红”，%",
    "drop_max": "利润在降的公司，假设以后每年最多降多少，%", "std_penalty": "ROE 波动的扣分系数",
    "list_days_min": "上市天数下限", "n_hold": "目标持股数",
    "n_min": "合格股票少于此数时留现金", "buffer": "老持仓排名在目标持股数的几倍以内就保留",
    "max_industry": "单一行业上限", "max_financial": "银行加非银上限",
}
COLUMNS = [  # key、列名、数字格式、说明
    ("name", "股票", "text", ""), ("sw_l1", "申万一级", "text", ""),
    ("状态", "状态", "text", "入选是现在的持仓；候补是过了全部门槛但不在持仓里的；观察是高增长公司，不参与选股"),
    ("weight", "权重", "pct", "等权"), ("rank", "名次", "int", "合格股票里的综合得分名次"),
    ("market_cap", "总市值(亿)", "yi", ""), ("PB", "PB", "x", "数据源口径 PB(MRQ)"),
    ("增长模式", "增长模式", "text", "近三年营收增速达到 20% 的是高增长，不算合理 PB；其余按净利增速和分红率归类，各用不同的合理 PB 公式"),
    ("维持年数", "要求ROE维持(年)", "int", ("只有高增长公司有：现价要求现在的 ROE 再维持几年，假设之后先降到 15%，再降到 10%。"
     f"空着表示 {value.HOLD_MAX} 年也撑不起现价。年数少不等于便宜，可能是现在的 ROE 正处在高点")),
    ("合理PB", "合理PB", "x", "用年初口径的保守 ROE 和该类公式算出，要求回报率见参数。增速在 5% 上下 2 个百分点以内的，两类公式按位置加权"),
    ("合理比实际", "合理PB÷PB", "x", "大于 1 表示现价低于合理 PB"),
    ("年初ROE", "ROE(年初口径)", "pct", "最近 12 个月归母净利 ÷ 一年前归母净资产，可以直接和隐含 ROE 比"),
    ("口径来源", "年初口径来源", "text", "换算：缺一年前的净资产，或这一年有大额增发、回购、并购，改由平均口径和分红率换算"),
    ("隐含ROE", "隐含ROE", "pct", "按永续增长公式，现价要求公司长期做到的年初口径 ROE。分红率越低，它越接近要求回报率，和 PB 高低几乎无关，这时不能用来比贵贱"),
    ("反推ROE", "反推ROE(三类公式)", "pct", ("按这家公司自己的类型公式，年初口径 ROE 长期要到多少，合理 PB 才等于现价。比 ROE(年初口径) 低得越多，"
     "说明现价要求越低。高增长公司，或 ROE 到 100% 也不够的为空")),
    ("分红率", "分红率", "pct", "近 12 个月分红（含中期）÷ 最近 12 个月归母净利，最高算 100%"),
    ("净利增速", "三年净利增速", "spct", "最近 12 个月归母净利比三年前，折成每年"),
    ("营收增速", "三年营收增速", "spct", "最近 12 个月营收比三年前，折成每年。达到 20% 的归为高增长"),
    ("保守回报", "保守ROE÷PB", "pct", "按现价买入，保守 ROE 对应的净资产回报率"),
    ("保守ROE", "保守ROE", "pct", "当前与五年平均取低，再减半个标准差"),
    ("ROE_TTM", "ROE(TTM)", "pct", "最近 12 个月归母净利 ÷ 最近 5 个季末归母净资产平均"),
    ("ROE五年平均", "五年平均ROE", "pct", "最近五个完整年度"), ("ROE最差一年", "最差一年ROE", "pct", "最近五个完整年度"),
    ("行业内偏离", "行业内偏离", "spct", "PB 相对同行业、同等 ROE 应有水平的偏离，负数表示更便宜"),
    ("现金流净利比", "现金流÷净利", "x", "最近三个年度合计；金融股不看"),
    ("负债率", "负债率", "pct", "最新一期；金融股不看"),
]


# ---------------------------------------------------------------- 取数
def load(con, date: dt.date, extra: Path) -> dict[str, Any]:
    m = source.snapshot(con, date, ["market_cap", "pb_reported"], ["dy_ttm"])
    if m["dy_ttm"].notna().mean() < 0.3:  # 平时约三分之二的公司有股息
        raise source.DataMissing(f"缺 {date} 的股息率（要用它算分红率）。在取数表《行情》页刷新“股息率TTM”，再更新财务数据")
    m = m.rename(columns={"sw_l1": "industry", "pb_reported": "pb", "market_cap": "mcap"})
    m["list_days"] = (pd.Timestamp(date) - m["list_date"]).dt.days.fillna(-1)
    f = source.facts(con, [*FLOWS, "equity_parent", "total_liabilities", "total_assets", "payout_ratio", OTHER])
    p = extra / "季末净资产_补.csv"
    if p.is_file():
        x = source.read_extra(p, ["code", "period", "equity_yi"]).set_index(["code", "period"])["equity_yi"]
        f = f.reindex(f.index.union(x.index))
        f["equity_parent"] = f["equity_parent"].fillna(x)  # 库里有的以库为准
    out = pd.DataFrame({new: f[old] * source.YI for old, new in FLOWS.items()})
    out["equity"] = f["equity_parent"] * source.YI
    out["debt_ratio"] = f["total_liabilities"] / f["total_assets"].where(f["total_assets"] > 0) * 100
    out["payout"] = f["payout_ratio"]
    out, missing = common_equity(out, f[OTHER], m.index[m["industry"].isin(FINANCIAL)], extra)
    out = out.reset_index()
    out["ann_date"] = source.published(out["period"], date)
    return {"m": m.rename_axis("code").reset_index(), "f": out, "other_missing": missing}


def common_equity(out: pd.DataFrame, other: pd.Series, fin: pd.Index, extra: Path) -> tuple[pd.DataFrame, list[str]]:
    """剔除永续债等其他权益工具：净资产减去它，净利减去按 OTHER_RATE 估的利息。返回（数据，还缺哪几期）。

    数据源的 PB 已经剔除了它，不剔除的话 PB 和 ROE 口径不同。没有发过的公司在数据源里是空的，所以按期判断：金融股大多发过，
    一期里至少 OTHER_MIN 只金融股（fin）有数，才算这一期取过，其余已披露财报、这一项空着的当 0。最新一期和最近六个年末都取过才剔除，不然前后
    几年口径不同，五年 ROE 没法比；中间没取的季度按前后两期估。"""
    p = extra / "其他权益工具_补.csv"
    if p.is_file():
        # 同一家同一期都有数时以库为准
        other = other.combine_first(source.read_extra(p, ["code", "period", "other_yi"]).set_index(["code", "period"])["other_yi"])
    t = other.dropna().unstack("code")
    t = t[(t[t.columns.intersection(fin)] > 0).sum(axis=1) >= OTHER_MIN]
    have = out.index[out["equity"].notna() & out.index.get_level_values("code").isin(fin)].get_level_values("period")
    n = have.value_counts()
    days = sorted(n.index[n >= OTHER_MIN])
    need = {days[-1], *[x for x in days if x.month == 12][-6:]} if days else set()
    if missing := sorted(need - set(t.index)):
        return out, [f"{x:%Y-%m-%d}" for x in missing]
    if not days:
        return out, []
    # 这一期披露了财报的公司，空着才当 0；还没披露的留空，按前后两期估，不能当成永续债归零
    disclosed = out["equity"].unstack("code").reindex(index=t.index, columns=t.columns).notna()
    t = t.mask(t.isna() & disclosed, 0)
    t = t.reindex(pd.date_range(min(t.index), max(t.index), freq="QE")).interpolate("time")
    # 利息按每季的平均余额算，再从年初累加：季末刚发或刚赎回的，不会多扣或少扣整段利息
    paid = ((t + t.shift(1).fillna(t)) / 2 * OTHER_RATE / 4).groupby(t.index.year).cumsum()

    def fit(x: pd.DataFrame) -> pd.Series:
        return x.stack().rename_axis(["period", "code"]).swaplevel().reindex(out.index).fillna(0) * source.YI

    out = out.copy()
    out["equity"] -= fit(t)
    out["ni_cum"] -= fit(paid)
    return out, []


# ---------------------------------------------------------------- 规则
def fundamentals(fin: pd.DataFrame, date: dt.date, two_point: bool = True) -> pd.DataFrame:
    """只用 date 当天及以前已披露的报告，计算 ROE(TTM)、五个完整年度 ROE、现金流比和负债率。

    two_point：缺季末净资产时，退回用期初、期末两点平均，roe_2pt 记下五个完整年度里有几年这样算。"""
    asof = pd.Timestamp(date)
    f = fin[(fin["ann_date"] <= asof) & (fin["period"] >= asof - pd.DateOffset(years=9))]
    f = f.assign(k=f["period"].dt.year * 4 + f["period"].dt.quarter - 1)  # 季度序号，便于取前几期
    last = f.groupby("code")["k"].max()
    codes = last.index
    by = {c: f.set_index(["code", "k"])[c] for c in ("ni_cum", "equity", "cfo_cum", "rev_cum", "debt_ratio", "payout")}

    def at(col: str, k) -> pd.Series:
        s = by[col].reindex(pd.MultiIndex.from_arrays([codes, np.asarray(k)]))
        return pd.Series(s.values, index=codes, dtype=float)

    def ttm(k, col: str = "ni_cum") -> pd.Series:
        k = pd.Series(k, index=codes)
        qn = k % 4  # 0 为一季报，3 为年报
        return at(col, k) + np.where(qn == 3, 0.0, at(col, k - qn - 1) - at(col, k - 4))

    def roe(k) -> tuple[pd.Series, pd.Series]:
        """截至季度 k 的 ROE：滚动 12 个月归母净利 ÷ 最近 5 个季末归母净资产均值。"""
        k = pd.Series(k, index=codes)
        ni = ttm(k)
        eq = pd.concat([at("equity", k - j) for j in range(5)], axis=1, keys=range(5))
        avg = eq.mean(axis=1, skipna=False)  # 缺任何一个季末就不算
        fell = pd.Series(False, index=codes)
        if two_point:
            two = eq[[0, 4]].mean(axis=1, skipna=False)
            fell = avg.isna() & two.notna()
            avg = avg.fillna(two)
        return (ni / avg.where(avg > 0)) * 100, fell

    o = pd.DataFrame(index=codes)
    o["report"] = last
    # 最新报告最多落后一个季度，否则视为没有按时披露
    o["roe_ttm"] = roe(last)[0].where(last >= source.due_quarter(date) - 1)
    fy1 = last - (last + 1) % 4  # 最近一个已披露年报
    o["roe_2pt"] = 0
    for i, col in enumerate(YEARS):
        o[col], fell = roe(fy1 - 4 * i)
        o["roe_2pt"] += fell.astype(int)
    cfo, ni3 = (at(c, fy1) + at(c, fy1 - 4) + at(c, fy1 - 8) for c in ("cfo_cum", "ni_cum"))
    o["cfo_ni"] = cfo / ni3.where(ni3 > 0)
    o["debt_ratio"] = at("debt_ratio", last)
    def start(k) -> pd.Series:
        """截至 k 的一年净利 ÷ 一年前的归母净资产。缺数，或这一年有大额增发、回购、并购时为空，另用平均口径换算。"""
        k = pd.Series(k, index=codes)
        ni, b0, b1 = ttm(k), at("equity", k - 4), at("equity", k)
        b0 = b0.where(b0 > 0)
        normal = (b1 - b0 - ni <= ODD * b0) & (b1 - b0 >= -ODD * b0)
        return (ni / b0 * 100).where(normal)

    o["start_ttm"] = start(last)
    for i, c in enumerate(START):
        o[c] = start(fy1 - 4 * i)
    o["ni_ttm"], before = ttm(last), ttm(last - 12)
    o["growth"] = (o["ni_ttm"].where(o["ni_ttm"] > 0) / before.where(before > 0)) ** (1 / 3) - 1
    now, before = ttm(last, "rev_cum"), ttm(last - 12, "rev_cum")
    o["sales_growth"] = (now.where(now > 0) / before.where(before > 0)) ** (1 / 3) - 1
    o["payout_fy"] = at("payout", fy1) / 100
    return o


def assumptions(cfg: Config) -> tuple[float, float, tuple[float, float], float]:
    """合理 PB 公式的共同假设：要求回报率、利润每年最多降多少、平滑过渡的增速区间、再投资回报率。"""
    band = ((cfg.growth_min - cfg.growth_band) / 100, (cfg.growth_min + cfg.growth_band) / 100)
    return cfg.coe / 100, cfg.drop_max / 100, band, cfg.reinvest / 100


def score(snap: pd.DataFrame, fund: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """打分排名。"""
    d = snap.merge(fund, left_on="code", right_index=True, how="left")
    y = d[YEARS]
    d["roe_mean"], d["roe_min"], d["roe_std"] = y.mean(axis=1), y.min(axis=1), y.std(axis=1, ddof=0)
    isfin = d["industry"].isin(FINANCIAL)
    d["ok_trade"] = (d["is_st"] == 0) & (d["list_days"] >= cfg.list_days_min) & (d["pb"] > 0)
    d["ok_quality"] = (y.notna().all(axis=1) & (d["roe_ttm"] >= cfg.roe_ttm_min)
                       & (d["roe_mean"] >= cfg.roe_mean_min) & (d["roe_min"] >= cfg.roe_floor)
                       & (d["roe_ttm"] >= cfg.roe_keep * d["roe_mean"])
                       & (isfin | ((d["cfo_ni"] >= cfg.cfo_ni_min) & (d["debt_ratio"] <= cfg.debt_max))))
    # 保守 ROE：当前值与五年均值取低，再按波动打折
    d["roe_c"] = np.minimum(d["roe_ttm"], d["roe_mean"]) - cfg.std_penalty * d["roe_std"]
    d["ep_c"] = d["roe_c"] / d["pb"]
    # 归类。库里的年度分红率不含中期分红，所以先用股息率倒推；近 12 个月没有分红记录的再看年度分红率，都没有算 0
    pay = d["dy_ttm"] / 100 * d["mcap"] * source.YI / d["ni_ttm"].where(d["ni_ttm"] > 0)
    d["payout"] = pay.fillna(d["payout_fy"]).fillna(0).clip(0, 1)
    r = cfg.coe / 100
    # 年初口径的 ROE：有年初净资产就直接算，缺数或净资产大幅变动的年份由平均口径换算。模型用可持续的水平，取法同保守 ROE
    d["roe_direct"] = d["start_ttm"].notna()
    d["roe_start"] = (d["start_ttm"] / 100).fillna(value.start_roe(d["roe_ttm"] / 100, d["payout"]))
    d["kind"] = value.classify(d["growth"], d["payout"], d["sales_growth"], cfg.growth_min / 100, cfg.payout_high / 100,
                               cfg.fast_growth / 100)
    d["watch"] = (d["kind"] == value.GROWTH) & d["ok_trade"] & d["ok_quality"]
    d["years"] = value.hold_years(d["pb"], d["roe_start"], d["payout"], r).where(d["kind"] == value.GROWTH)
    y = pd.DataFrame({a: (d[a] / 100).fillna(value.start_roe(d[b] / 100, d["payout"])) for a, b in zip(START, YEARS, strict=True)})
    d["roe_model"] = np.minimum(d["roe_start"], y.mean(axis=1, skipna=False)) - cfg.std_penalty * y.std(axis=1, ddof=0, skipna=False)
    d["roe_implied"] = value.implied_roe(d["pb"].where(d["pb"] > 0), d["payout"], r)
    d["fair"] = value.fair_pb(d["kind"], d["roe_model"], d["payout"], d["growth"], *assumptions(cfg))
    d["upside"] = d["fair"] / d["pb"].where(d["pb"] > 0)
    # 行业内便宜程度：ln(PB) 对保守 ROE 和行业回归，残差越低越便宜
    d["resid"] = np.nan
    fit = d["ok_trade"] & d["roe_c"].between(-20, 50) & d["pb"].between(0.1, 50)
    if fit.sum() >= 50:
        ind = pd.get_dummies(d.loc[fit, "industry"], dtype=float)
        x = np.column_stack([d.loc[fit, "roe_c"], ind.values])
        beta = np.linalg.lstsq(x, np.log(d.loc[fit, "pb"]).values, rcond=None)[0]
        # 极端值只是不参加回归，残差用同一组系数算；同行业没有一只进回归的没法对照，留空
        use = d["ok_trade"] & d["roe_c"].notna() & d["industry"].isin(ind.columns)
        own = pd.get_dummies(d.loc[use, "industry"], dtype=float).reindex(columns=ind.columns, fill_value=0)
        d.loc[use, "resid"] = np.log(d.loc[use, "pb"]).values - np.column_stack([d.loc[use, "roe_c"], own.values]) @ beta
    d["ok_price"] = d["resid"].notna() & ((d["ep_c"] >= cfg.yield_min) | (d["upside"] >= cfg.fair_pass))
    e = d["eligible"] = d["ok_trade"] & d["ok_quality"] & ~d["watch"] & d["ok_price"]
    e = d["eligible"] = e & (d["upside"] >= cfg.fair_min)
    d["score"] = np.nan
    d.loc[e, "score"] = (cfg.w_value * d.loc[e, "upside"].rank(pct=True)
                         + (1 - cfg.w_value) * d.loc[e, "resid"].rank(pct=True, ascending=False))
    d["rank"] = d["score"].rank(ascending=False, method="first")
    return d


def funnel(d: pd.DataFrame, cfg: Config) -> list[dict[str, Any]]:
    """逐条加条件后还剩几只，看清名单是被哪一关筛下来的。"""
    isfin = d["industry"].isin(FINANCIAL)
    steps = [
        ("全部股票", pd.Series(True, index=d.index)),
        ("非 ST，PB 为正", (d["is_st"] == 0) & (d["pb"] > 0)),
        (f"上市满 {cfg.list_days_min // 365} 年", d["list_days"] >= cfg.list_days_min),
        ("五个完整年度 ROE 齐全", d[YEARS].notna().all(axis=1)),
        (f"五年平均 ROE ≥ {cfg.roe_mean_min:g}%", d["roe_mean"] >= cfg.roe_mean_min),
        (f"最差一年 ROE ≥ {cfg.roe_floor:g}%", d["roe_min"] >= cfg.roe_floor),
        (f"当前 ROE ≥ {cfg.roe_ttm_min:g}%，且不低于五年平均的 {cfg.roe_keep:.0%}",
         (d["roe_ttm"] >= cfg.roe_ttm_min) & (d["roe_ttm"] >= cfg.roe_keep * d["roe_mean"])),
        (f"三年现金流 ÷ 净利 ≥ {cfg.cfo_ni_min:g}，负债率 ≤ {cfg.debt_max:g}%（金融除外）",
         isfin | ((d["cfo_ni"] >= cfg.cfo_ni_min) & (d["debt_ratio"] <= cfg.debt_max))),
        ("不是高增长公司（单列观察名单）", ~d["watch"]),
        (f"保守 ROE ÷ PB ≥ {cfg.yield_min:g}%，或合理 PB ÷ PB ≥ {cfg.fair_pass:g}", d["ok_price"]),
    ]
    if cfg.fair_min > 0:
        steps.append((f"合理 PB ÷ PB ≥ {cfg.fair_min:g}", d["eligible"]))
    elif (steps[-1][1] & d["ok_trade"] & d["ok_quality"] & ~d["watch"] & ~d["eligible"]).any():
        steps.append(("合理 PB 算得出（三年前的净利有数且为正）", d["eligible"]))
    ok, out = pd.Series(True, index=d.index), []
    for name, c in steps:
        ok &= c.fillna(False).astype(bool)
        out.append({"step": name, "count": int(ok.sum())})
    return out


def build(d: pd.DataFrame, held: pd.Series, cfg: Config) -> pd.Series:
    """选股并等权，返回各股权重。held 是调仓前的持仓。"""
    d = d.set_index("code")
    el = d[d["eligible"]].sort_values("rank")
    stay = [c for c in el.index if c in held.index and el.at[c, "rank"] <= cfg.n_hold * cfg.buffer]
    order = stay + [c for c in el.index if c not in stay]

    def pick(m: int) -> list[str]:
        """在 m 只等权的前提下选股，使行业和金融合计权重都不超上限。"""
        x, fw, out = 1 / m, 0.0, []
        ind: dict[str, float] = {}
        for c in order:
            i = d.at[c, "industry"]
            fin = i in FINANCIAL
            if ind.get(i, 0) + x > cfg.max_industry + 1e-9 or (fin and fw + x > cfg.max_financial + 1e-9):
                continue
            out.append(c)
            ind[i] = ind.get(i, 0) + x
            fw += x if fin else 0
            if len(out) == m:
                break
        return out

    chosen: list[str] = []
    for m in range(cfg.n_hold, cfg.n_min - 1, -1):  # 凑不满就减少只数，仍然等权满仓
        chosen = pick(m)
        if len(chosen) == m:
            break
    else:
        m = cfg.n_min
    return pd.Series(1 / m, index=chosen, dtype=float)


# ---------------------------------------------------------------- 说明
def why_wait(r: pd.Series, w: pd.Series, d: pd.DataFrame, cfg: Config) -> str:
    """合格股票为什么没有入选。"""
    x = 1 / max(len(w), cfg.n_min)
    ind = w.groupby(d.loc[w.index, "industry"]).sum()
    fin = sum(v for k, v in ind.items() if k in FINANCIAL)
    if ind.get(r["industry"], 0) + x > cfg.max_industry + 1e-9:
        return f"候补：{r['industry']}已到上限"
    if r["industry"] in FINANCIAL and fin + x > cfg.max_financial + 1e-9:
        return "候补：金融已到上限"
    return "候补：名次靠后"


def why_watch(r: pd.Series) -> str:
    return "观察：高增长" if pd.notna(r["years"]) else f"观察：高增长，维持 {value.HOLD_MAX} 年也撑不起现价"


def why_drop(c: str, by: pd.DataFrame, cfg: Config) -> str:
    """老持仓为什么保不住：逐条看门槛，写出没过的那几条。"""
    if c not in by.index:
        return "行情里没有这只，可能已退市"
    r, bad = by.loc[c], []
    fin = r["industry"] in FINANCIAL
    if r["is_st"]:
        bad.append("被 ST")
    if not r["pb"] > 0:
        bad.append("PB 缺数据" if pd.isna(r["pb"]) else "PB 不为正")
    for key, name, low in (("roe_ttm", "当前 ROE", cfg.roe_ttm_min), ("roe_mean", "五年平均 ROE", cfg.roe_mean_min),
                           ("roe_min", "最差一年 ROE", cfg.roe_floor)):
        if not r[key] >= low:
            bad.append(f"{name}缺数据" if pd.isna(r[key]) else f"{name} {r[key]:.1f}%，低于 {low:g}%")
    if r["roe_ttm"] < cfg.roe_keep * r["roe_mean"]:
        bad.append(f"当前 ROE 不到五年平均的 {cfg.roe_keep:.0%}")
    if not fin and not r["cfo_ni"] >= cfg.cfo_ni_min:
        bad.append("现金流 ÷ 净利不达标")
    if not fin and not r["debt_ratio"] <= cfg.debt_max:
        bad.append("负债率不达标")
    if r["watch"]:
        bad.append("归为高增长公司，只观察，不参与选股")
    elif not (r["ep_c"] >= cfg.yield_min or r["upside"] >= cfg.fair_pass):
        fair = "合理 PB 算不出" if pd.isna(r["upside"]) else f"合理 PB ÷ PB 为 {r['upside']:.2f}，低于 {cfg.fair_pass:g}"
        bad.append("估值缺数据" if pd.isna(r["ep_c"]) else f"保守 ROE ÷ PB 为 {r['ep_c']:.1f}%，低于 {cfg.yield_min:g}%，且{fair}")
    if not bad and pd.isna(r["resid"]):
        bad.append("算不出行业内偏离（同行业没有可对照的股票，或能做回归的股票太少）")
    if not bad and not r["upside"] >= cfg.fair_min:
        bad.append("合理 PB 算不出" if pd.isna(r["upside"]) else f"合理 PB ÷ PB 为 {r['upside']:.2f}，低于 {cfg.fair_min:g}")
    if bad:
        return "；".join(bad)
    if not r["eligible"]:
        return "没有过全部门槛"
    if r["rank"] > cfg.n_hold * cfg.buffer:
        return f"名次降到 {r['rank']:.0f}，超出 {cfg.n_hold * cfg.buffer:.0f} 名的保留范围"
    return f"名次 {r['rank']:.0f}，行业或金融上限已被排在前面的占满"


def rows(d: pd.DataFrame, w: pd.Series, new: pd.Series, cfg: Config) -> pd.DataFrame:
    """w 是现在的持仓，new 是按今天的数据重选的结果；正式调仓时两者相同。"""
    e = pd.concat([d[d["eligible"] | d["code"].isin(w.index)].sort_values("rank"),
                   d[d["watch"] & ~d["code"].isin(w.index)].sort_values(["years", "code"])])
    by = d.set_index("code")
    fin = e["industry"].isin(FINANCIAL)
    need = value.required_roe(e["pb"], e["kind"], e["payout"], e["growth"], *assumptions(cfg))
    return pd.DataFrame({
        "code": e["code"], "name": e["name"], "sw_l1": e["industry"],
        "状态": ["入选" if c in w.index else why_watch(by.loc[c]) if by.at[c, "watch"]
                 else "候补：现在调仓会调入" if c in new.index
                 else why_wait(by.loc[c], new, by, cfg) for c in e["code"]],
        "weight": e["code"].map(w), "rank": e["rank"], "market_cap": e["mcap"], "PB": e["pb"],
        "增长模式": e["kind"].map({**value.TYPES, value.GROWTH: value.WATCH}).astype(object).where(e["kind"].notna(), None),
        "维持年数": e["years"], "合理PB": e["fair"], "合理比实际": e["upside"], "年初ROE": e["roe_start"],
        "口径来源": np.where(e["roe_direct"], "直接算", "换算"), "隐含ROE": e["roe_implied"], "反推ROE": need,
        "分红率": e["payout"], "净利增速": e["growth"], "营收增速": e["sales_growth"],
        "保守回报": e["ep_c"] / 100, "保守ROE": e["roe_c"] / 100, "ROE_TTM": e["roe_ttm"] / 100,
        "ROE五年平均": e["roe_mean"] / 100, "ROE最差一年": e["roe_min"] / 100, "行业内偏离": np.expm1(e["resid"]),
        "现金流净利比": e["cfo_ni"].where(~fin), "负债率": e["debt_ratio"].where(~fin) / 100})


def stability(m: pd.DataFrame, fund: pd.DataFrame, cfg: Config) -> list[dict[str, Any]]:
    """每次只改一个参数重选一遍，和原参数重选的名单比还剩多少只相同。只说明名单稳不稳，不说明赚不赚钱。

    两边都不带老持仓缓冲，差别才只来自改的那个参数。"""

    def pick(c: Config) -> pd.Series:
        return build(score(m, fund, c), pd.Series(dtype=float), c)

    base = pick(cfg).index
    grid: dict[str, list[Any]] = {"roe_mean_min": [8, 12], "roe_floor": [6, 10], "roe_keep": [0.65, 0.85],
                                    "yield_min": [6, 10], "w_value": [0.0, 1.0], "std_penalty": [0.0, 1.0],
                                    "fair_min": [1.0], "coe": [8.0, 12.0], "growth_min": [3.0, 8.0],
                                    "reinvest": [4.0, 8.0], "fast_growth": [15.0, 30.0]}
    out = []
    for k, vs in grid.items():
        for v in vs:
            w = pick(replace(cfg, **{k: v}))
            out.append({"参数": PARAM_TEXT[k], "原值": getattr(cfg, k), "改为": v, "入选": len(w),
                        "相同": len(set(w.index) & set(base))})
    return out


def compute(data: dict[str, Any], date: dt.date, prev: pd.DataFrame, current: pd.DataFrame | None,
            cfg: Config | None = None) -> dict[str, Any]:
    """prev：上次调仓的持仓。current：名单里算作“入选”的持仓；None 表示这次就是调仓，按新选出的来。"""
    cfg = cfg or Config()
    m, f = data["m"], data["f"]
    fund = fundamentals(f, date)
    d = score(m, fund, cfg)
    by = d.set_index("code")
    new = build(d, prev["weight"], cfg)
    w = new if current is None else current["weight"]
    target = pd.DataFrame({"name": by["name"].reindex(new.index)})
    t = rows(d, w, new, cfg)
    n2 = int((by["roe_2pt"].reindex(w.index) > 0).sum())
    good = by[by["ok_trade"] & by["ok_quality"]]
    kinds = [f"{v} {int((good['kind'] == k).sum())} 只（持仓 {int((by['kind'].reindex(w.index) == k).sum())}）"
             for k, v in value.TYPES.items()]
    held_fast = [str(by.at[c, "name"]) for c in w.index if c in by.index and by.at[c, "watch"]]
    n_fast = int(by["watch"].sum())
    blind = int(good["sales_growth"].isna().sum())
    cheap = int((by["upside"].reindex(w.index) >= 1).sum())
    notes = [
        f"过了质量门槛的 {len(good)} 只里：{'、'.join(kinds)}。",
        (f"还有 {n_fast} 只近三年营收每年增长 {cfg.fast_growth:g}% 以上，不参与选股，单列在“观察”里，由你自己判断。那里不给合理 PB，只反推现价要求现在的 ROE "
         "再维持几年。只看财务数字分不清成长股和周期股，请结合申万行业看。"
         + (f"另有 {blind} 只缺营收，没法判断是不是高增长，仍按普通公司处理。" if blind else "")
         + (f"其中{'、'.join(held_fast)}还在持仓里，到下次调仓才会调出。" if held_fast and current is not None else "")),
        (f"按 {cfg.coe:g}% 的要求回报率，持仓里有 {cheap} 只的现价不高于合理 PB。合理 PB 主要用来排名，不是必须达到的门槛；"
         "它只说明现价低于这组假设下的价值，对要求回报率很敏感。"),
        (f"稳定增长公司留下的利润，假设只能赚 {cfg.reinvest:g}%（自己的 ROE 更低时用 ROE），不再假设能赚到原来的 ROE。"
         + ("它低于要求回报率，所以分红越多，合理 PB 越高。" if cfg.reinvest < cfg.coe else "")),
        "没有检查成交额和停牌，名单里可能有成交很少或正在停牌的股票，调仓前请看一眼。",
        "只用当期数据选股，不再做回测。2026 年 12 月做过一次，只有 9 期，超额在统计上不显著，不能说明规则有效。",
        "2024 年以前的季末净资产库里不全，入围和临界的股票用 iFinD 补过"
        + (f"；仍有 {n2} 只入选股票用期初、期末两点平均代替。" if n2 else "，入选股票的 ROE 都按 5 个季末平均计算。"),
        (f"归母净资产含永续债等其他权益工具，会压低 ROE，还没有剔除：缺 {'、'.join(data['other_missing'])} 的数据。"
         if data["other_missing"] else
         f"归母净资产已剔除永续债等其他权益工具，净利也减去了按平均余额、每年 {OTHER_RATE:.0%} 估的利息。"),
        "五年窗口含 2021 年以来的资源品高景气，有色、煤炭的五年平均 ROE 可能高于长期水平。",
    ]
    return {
        "new": pd.DataFrame({"name": target["name"], "weight": new, "rank": by["rank"].reindex(new.index)}),
        "rows": t, "columns": COLUMNS, "funnel": funnel(d, cfg),
        "changes": cadence.changes(prev, target, lambda c: why_drop(c, by, cfg), lambda c: f"名次 {by.at[c, 'rank']:.0f}"),
        "params": [{"key": k, "label": PARAM_TEXT[k], "value": v} for k, v in asdict(cfg).items()],
        "stability": stability(m, fund, cfg),
        "report_period": source.quarter_text(int(fund["report"].reindex(t["code"]).max())) if len(t) else "-",
        "notes": notes, "warnings": [],
        "sources": ["财务数据库（财务、行情、行业）", "补充数据（部分 2021～2023 年季末净资产，来自同花顺 iFinD）"],
    }
