"""计算层：从数据库读出 → 单季化 / 兑现率 / 波动率 / DCF 反算 / 低估与兑现型筛选。

所有结果都是 DataFrame，供工作台和报告共用。金额单位：亿元。
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from . import dcf
from .config import Params


# ================================================================ 读数
def fin_wide(con, items: list[str] | None = None, since: int = 2018) -> pd.DataFrame:
    q = "select code, period, item, value from fin_latest where year(period) >= ?"
    df = con.execute(q, [since]).df()
    if items:
        df = df[df["item"].isin(items)]
    w = df.pivot_table(index=["code", "period"], columns="item", values="value", aggfunc="first").reset_index()
    w["period"] = pd.to_datetime(w["period"])
    w["year"] = w["period"].dt.year
    w["q"] = w["period"].dt.month // 3
    return w


FLOW_ITEMS = ["revenue", "operating_cost", "net_profit_parent", "np_deducted", "selling_expense", "admin_expense",
              "rd_expense", "fin_expense", "operating_cash_flow", "capex"]


def single_quarter(w: pd.DataFrame) -> pd.DataFrame:
    """累计值 → 单季值（Q1=Q1；Q2=H1−Q1；Q3=Q3−H1；Q4=年报−Q3）。前一期缺失则为空。"""
    cols = [c for c in FLOW_ITEMS if c in w.columns]
    w = w.sort_values(["code", "period"]).copy()
    prev = w.groupby(["code", "year"])[cols].shift(1)
    prev_q = w.groupby(["code", "year"])["q"].shift(1)
    sq = w[["code", "period", "year", "q"]].copy()
    for c in cols:
        v = w[c] - prev[c]
        v = v.where(prev_q == w["q"] - 1)
        sq[c] = np.where(w["q"] == 1, w[c], v)
    return sq


def latest_mkt(con) -> tuple[pd.DataFrame, dt.date | None]:
    d = con.execute("select max(trade_date) from mkt_snap where item='market_cap'").fetchone()[0]
    if d is None:
        return pd.DataFrame(columns=["code"]), None
    df = con.execute("""
        select code, item, value from (
          select *, row_number() over (partition by code, item order by
                 case source when 'wind' then 1 when 'ifind' then 2 else 3 end) rn
          from mkt_snap where trade_date = ?) where rn = 1""", [d]).df()
    return df.pivot_table(index="code", columns="item", values="value").reset_index(), d


def consensus_at(con, asof: dt.date | None = None, source="wind_west90") -> tuple[pd.DataFrame, dt.date | None]:
    """某一快照（默认最新）的 E1..E3 均值与标准差，宽表。"""
    if asof is None:
        asof = con.execute("select max(asof_date) from cons_snap where source=?", [source]).fetchone()[0]
    if asof is None:
        return pd.DataFrame(columns=["code"]), None
    df = con.execute("select code, fiscal_year, item, value from cons_snap where asof_date=? and source=?",
                     [asof, source]).df()
    df["col"] = df["item"] + "_" + df["fiscal_year"].astype(str)
    return df.pivot_table(index="code", columns="col", values="value").reset_index(), asof


def positive(s: pd.Series) -> pd.Series:
    """分母不为正的置空：亏损或资不抵债时，负数除以负数会得出好看的正比率。"""
    return s.where(s > 0)


# ================================================================ 兑现率
def realisation(con, p: Params) -> tuple[pd.DataFrame, pd.DataFrame]:
    """兑现率 = 全年实际归母净利润 ÷ 当年 Q1 末（3 月 31 日前后）卖方一致预期。

    预期快照选取：同一年度、截止日在 3/1–4/30 之间、离 3/31 最近的一次；
    同时存在 90 天领先预测与旧库口径时优先 90 天领先预测。
    返回 (逐年明细长表, 每只股票汇总)。
    """
    cons = con.execute("""
        select code, fiscal_year as y, asof_date, value as e_q1, source,
               row_number() over (partition by code, fiscal_year order by
                   case source when 'wind_west90' then 1 else 2 end,
                   abs(date_diff('day', asof_date, make_date(fiscal_year, 3, 31)))) rn
        from cons_snap
        where item = 'np_mean' and year(asof_date) = fiscal_year
          and month(asof_date) between 3 and 4 and not (month(asof_date) = 4 and day(asof_date) > 30)
          and source in ('wind_west90', 'wind_legacy')""").df()
    cons = cons[cons["rn"] == 1]
    act = con.execute("""
        select code, year(period) as y, value as act from fin_latest
        where item = 'net_profit_parent' and month(period) = 12 and day(period) = 31""").df()
    d = cons.merge(act, on=["code", "y"], how="inner")
    d = d[d["e_q1"] > 0]
    d["ratio"] = d["act"] / d["e_q1"]
    years = int(p["my_years"])
    # 窗口按每家公司自己最新的年报算；按全市场最大年份算，第一家公司发年报后其他公司都会少一年样本
    recent = d[d["y"] > d["code"].map(act.groupby("code")["y"].max()) - years]
    g = recent.groupby("code")["ratio"]
    s = pd.DataFrame({
        "兑现率_样本年数": g.count(),
        "兑现率_中位数": g.median(),
        "兑现率_均值": g.mean(),
        "兑现率_最差": g.min(),
        "兑现率_最好": g.max(),
        "兑现率_±10%内占比": recent.assign(h=(recent["ratio"] - 1).abs() <= 0.10).groupby("code")["h"].mean(),
    }).reset_index()
    return d.sort_values(["code", "y"]), s


def earnings_volatility(con, p: Params) -> pd.DataFrame:
    """业绩波动率 = 最近 N 年归母净利润对数增速的标准差（任一年亏损则记“曾亏损”，不计算）。"""
    n = int(p["my_vol_years"])
    a = con.execute("""select code, year(period) as y, value as np from fin_latest
                       where item='net_profit_parent' and month(period)=12""").df()
    if a.empty:
        return pd.DataFrame(columns=["code"])
    last = a.groupby("code")["y"].transform("max")  # 每家公司自己最新的年报，理由同 realisation
    a = a[a["y"] > last - n].sort_values(["code", "y"])

    def one(s):
        v = s["np"].values
        loss = int((v <= 0).sum())
        if len(v) < 3:
            return pd.Series({"业绩波动率": np.nan, "亏损年数": loss, "波动率样本年数": len(v)})
        if loss:
            return pd.Series({"业绩波动率": np.nan, "亏损年数": loss, "波动率样本年数": len(v)})
        growth = np.diff(np.log(v))[np.diff(s["y"].values) == 1]  # 中间缺年份的不算一年增速
        return pd.Series({"业绩波动率": float(np.std(growth, ddof=1)) if len(growth) > 1 else np.nan, "亏损年数": 0,
                          "波动率样本年数": len(v)})

    return a.groupby("code")[["y", "np"]].apply(one).reset_index()


def payout_ratio(m: pd.DataFrame, base: int) -> pd.Series:
    """分红率 = 近 12 个月派息总额 ÷ E0，最高按 100%。

    不用年报的现金分红比例：它不含中期分红。派息总额 = 股息率TTM × 总市值；Wind 的总市值就是 A 股价 × 总股本，A+H 公司也是。
    平时约三分之二的公司有股息率，空着就是近 12 个月没有派息，按 0。不到三成有值说明这次没刷新好，退回年报口径。
    """
    profit = m["E0"].where(m["E0"] > 0)
    if m["dy_ttm"].notna().mean() >= 0.3:
        r = m["dy_ttm"].fillna(0) / 100 * m["market_cap"] / profit
    else:
        r = (m[f"payout_ratio_{base}"] / 100).fillna(m[f"dps_pretax_{base}"] * m["total_shares"] / profit)
    return r.clip(0, 1)


def first_period(p: Params, mkt_date: dt.date | None, y1: int) -> float:
    """E1 折现几年。一年的利润大多在次年年中派息，除息前都还在市值里，所以算到年底再加 pay_lag 年。"""
    if not p.yes("t1_auto") or mkt_date is None:
        return float(p["t1"])
    lag = float(p["pay_lag"])
    # pay_lag 填 0 时，1–4 月的行情日已经过了 E1 那年的年底：折现年数不能是负的，否则利润被反向放大
    return max(min(max((dt.date(y1, 12, 31) - mkt_date).days / 365.25, -1 / 3), 1.0) + lag, 0.0)


def unpaid_dividend(m: pd.DataFrame, p: Params, mkt_date: dt.date | None, base: int) -> pd.Series:
    """市值里还没派的基准年年报股息。5 月 1 日起 E1 换成新一年，到年中除息前市值仍含上年股息，不扣会让 L/E3 突然跳高。"""
    zero = pd.Series(0.0, index=m.index)
    if not p.yes("t1_auto") or mkt_date is None or not (dt.date(base, 12, 31) - mkt_date).days / 365.25 + float(p["pay_lag"]) > 0:
        return zero
    profit = m[f"net_profit_parent_{base}"].clip(lower=0)
    paid = (m[f"payout_ratio_{base}"] / 100 * profit).fillna(m[f"dps_pretax_{base}"] * m["total_shares"])
    return paid.clip(0, profit).fillna(0)


OTHER_RATE = 0.04  # 永续债、优先股没有逐只的利率，统一按 4% 估，和量化策略相同


def common_equity(a: pd.DataFrame, n: int) -> pd.DataFrame:
    """年报的归母净资产、净利剔除其他权益工具。没发过的公司是空的，所以按年判断有没有取过数：
    近 n+1 年里有一年没取过就都不剔除，不然前后几年口径不同，ROE 的波动是假的。
    这 n+1 年从多数公司已经披露到的年份往前数：年报季里少数公司先发新一年的，不能把最早一年挤出检查。
    利息按年初、年末的平均余额算，和量化策略一致；没有上年数的按年末。"""
    years = a[a["equity_parent"].notna()].groupby("year").size()
    full = years[years >= years.max() / 2]
    used = full[full.index >= full.index.max() - n].index
    if a[a["other_equity"].notna()].groupby("year").size().reindex(used).fillna(0).lt(30).any():
        return a
    other = a["other_equity"].fillna(0)
    known = a.assign(other=other)[a["year"] >= used.min()].set_index(["code", "year"])["other"]
    prev = known.reindex(pd.MultiIndex.from_arrays([a["code"], a["year"] - 1])).to_numpy()
    average = (other + np.where(np.isnan(prev), other, prev)) / 2
    return a.assign(equity_parent=a["equity_parent"] - other, net_profit_parent=a["net_profit_parent"] - average * OTHER_RATE)


def cash_ratio(w: pd.DataFrame) -> pd.Series:
    """经营现金流 ÷ 归母净利，截至每家最新报告期的滚动三年合计。
    w：fin_wide 的累计数。例如最新是三季报：今年前三季 + 前三个年报 − 三年前的前三季；缺中间某期的退回最近三个年报。"""
    items = ["operating_cash_flow", "net_profit_parent"]
    w = w.dropna(subset=items)
    year = w[w["q"] == 4].set_index(["code", "year"])[items]

    def at(d: pd.DataFrame, back: int, table: pd.DataFrame = year) -> pd.DataFrame:
        keys = pd.MultiIndex.from_arrays([d["code"], d["year"] - back, *([d["q"]] if table.index.nlevels == 3 else [])])
        return table.reindex(keys).set_axis(d["code"])

    last = w.sort_values(["year", "q"]).drop_duplicates("code", keep="last")
    roll = last.set_index("code")[items] + at(last, 1) + at(last, 2) + at(last, 3) - at(last, 3, w.set_index(["code", "year", "q"])[items])
    done = last[last["q"] == 4]
    roll.loc[done["code"]] = at(done, 0) + at(done, 1) + at(done, 2)
    ann = w[w["q"] == 4].sort_values("year").drop_duplicates("code", keep="last")
    s = roll.fillna((at(ann, 0) + at(ann, 1) + at(ann, 2)).reindex(roll.index))
    return s["operating_cash_flow"] / positive(s["net_profit_parent"])


def business_type(con, p: Params) -> pd.DataFrame:
    """按近几年年报分杜邦类型和折现率档。

    杜邦类型：净利率、资产周转率、权益乘数各取近几年中位数，看在全部非金融公司里哪一项的百分位最高。只作标签。
    ROE 的净资产减去永续债等其他权益工具，净利减去按 OTHER_RATE 估的利息，和量化策略一致。
    折现率档：low = 每年 ROE 都高且波动小，负债率不高，利润收得回现金（用报表原数，缺数不算达标）；high = 有过亏损、净资产为负或 ROE 大起大落；其余 mid。
    """
    n = int(p["rate_years"])
    items = ["revenue", "net_profit_parent", "total_assets", "equity_parent", "other_equity", "total_liabilities"]
    latest = con.execute("select max(year(period)) from fin_latest where item='net_profit_parent' and month(period)=12").fetchone()[0]
    # 统计年数调大时跟着多读几年（多读一年作年初数），不然全市场都凑不够年数、被当成中档
    w = fin_wide(con, [*items, "operating_cash_flow"], since=min(2018, (latest or 2018) - n - 1))
    a = w[w["q"] == 4].reindex(columns=["code", "year", *items])
    a["负债率"] = a["total_liabilities"] / positive(a["total_assets"])
    a = common_equity(a.dropna(subset=["net_profit_parent"]).sort_values(["code", "year"]), n)
    prev = a[["code", "year", "total_assets", "equity_parent"]].assign(year=a["year"] + 1)
    a = a.merge(prev, on=["code", "year"], how="left", suffixes=("", "_0"))
    assets, equity = ((a[c] + a[f"{c}_0"]) / 2 for c in ("total_assets", "equity_parent"))
    a["净利率"] = a["net_profit_parent"] / positive(a["revenue"])
    a["资产周转率"] = a["revenue"] / positive(assets)
    a["权益乘数"] = assets / positive(equity)
    a["ROE"] = a["net_profit_parent"] / positive(equity)
    a["坏年份"] = (a["net_profit_parent"] < 0) | (equity <= 0)
    a = a[a["year"] > a.groupby("code")["year"].transform("max") - n]
    g = a.groupby("code")
    d = g[["净利率", "资产周转率", "权益乘数", "ROE"]].median()
    d["最差"], d["波动"], d["坏年份"] = g["ROE"].min(), g["ROE"].std() / positive(d["ROE"]), g["坏年份"].any()
    d["负债率"] = a.sort_values("year").drop_duplicates("code", keep="last").set_index("code")["负债率"]
    d["现金流比"] = cash_ratio(w)
    enough = (g["ROE"].count() >= n - 1) | (d["坏年份"] & (g.size() >= n - 1))
    ind = con.execute("select code, sw_l1 from security").df().set_index("code")["sw_l1"].reindex(d.index)
    fin = ind.isin(p.financial_industries)
    names = {"净利率": "高净利率", "资产周转率": "高周转", "权益乘数": "高杠杆"}
    rank = d.loc[enough & ~fin, list(names)].rank(pct=True).dropna()
    d["杜邦类型"] = rank.idxmax(axis=1).map(names) if len(rank) else None
    d.loc[fin, "杜邦类型"] = "金融"
    low = (d["最差"] >= float(p["rate_low_roe"])) & (d["波动"] <= float(p["rate_low_cv"])) & ~d["坏年份"]
    low &= (d["负债率"] <= float(p["rate_low_debt"])) & (d["现金流比"] >= float(p["rate_low_cash"]))
    high = d["坏年份"] | (d["波动"] > float(p["rate_high_cv"]))
    d["折现率档"] = np.where(enough & ~fin & low, "low", np.where(enough & ~fin & high, "high", "mid"))
    return d[["杜邦类型", "折现率档"]].reset_index()


# ================================================================ 主表：估值 + 叙事 + 筛选
def master(con, p: Params) -> dict:
    sec = con.execute("select code, name, sw_l1, is_st, list_date from security where coalesce(active, true)").df()
    mkt, mkt_date = latest_mkt(con)
    cons, cons_date = consensus_at(con)
    base = p.base_year(cons_date or dt.date.today())
    y1, y2, y3 = base + 1, base + 2, base + 3

    # 最新一期资产负债表（以归母权益有值的最新报告期为准）
    bs_items = ["equity_parent", "cash", "trading_fin_assets", "lt_loan", "bonds_payable", "total_assets",
                "total_liabilities", "st_loan", "ncl_due_1y", "other_equity"]
    bs = con.execute(f"""
        with e as (select code, max(period) as period from fin_latest where item='equity_parent' group by code)
        select f.code, e.period as bs_period, f.item, f.value from fin_latest f join e using (code, period)
        where f.item in ({",".join("'" + i + "'" for i in bs_items)})""").df()
    bsw = bs.pivot_table(index=["code", "bs_period"], columns="item", values="value").reset_index()

    ann = con.execute(f"""select code, year(period) as y, item, value from fin_latest
        where month(period)=12 and item in ('net_profit_parent','payout_ratio','dps_pretax')
          and year(period) between {base - 1} and {base}""").df()
    annw = ann.pivot_table(index="code", columns=["item", "y"], values="value")
    annw.columns = [f"{a}_{b}" for a, b in annw.columns]
    annw = annw.reset_index()

    m = sec.merge(mkt, on="code", how="left").merge(bsw, on="code", how="left") \
        .merge(annw, on="code", how="left").merge(cons, on="code", how="left")
    for c in [f"np_mean_{y}" for y in (y1, y2, y3)] + [f"np_std_{y3}", f"net_profit_parent_{base}",
                                                        f"payout_ratio_{base}", f"dps_pretax_{base}",
                                                        "market_cap", "total_shares", "close", "dy_ttm"] + bs_items:
        if c not in m:
            m[c] = np.nan

    m["E0"] = m[f"net_profit_parent_{base}"]
    m["E1"], m["E2"], m["E3"] = m[f"np_mean_{y1}"], m[f"np_mean_{y2}"], m[f"np_mean_{y3}"]
    hc = float(p["e_haircut"])
    E1, E2, E3 = m["E1"] * hc, m["E2"] * hc, m["E3"] * hc
    V = m["market_cap"]
    m["分歧度"] = m[f"np_std_{y3}"] / m["E3"].abs()
    m.loc[m[f"np_std_{y3}"] <= 0, "分歧度"] = np.nan
    m["动态PE"] = np.where(E1 > 0, V / E1, np.nan)

    m["未派年报股息"] = unpaid_dividend(m, p, mkt_date, base)
    W = V - m["未派年报股息"]  # 反算用的市值
    N, t1, g = int(p["N"]), first_period(p, mkt_date, y1), float(p["g"])
    m = m.merge(business_type(con, p), on="code", how="left")
    tier = m["折现率档"].fillna("mid") if p.yes("rate_auto") else pd.Series("mid", index=m.index)
    m["折现率"] = tier.map(p.rates)
    for tag, r in p.rates.items():
        L, mode = dcf.solve_L(W, E1, E2, E3, r, g, N, t1)
        m[f"L_{tag}"] = L
        m[f"mode_{tag}"] = mode
        m[f"L/E3_{tag}"] = np.where(E3 > 0, L / E3, np.nan)
    # 判断一律用每家公司适用的折现率；三档结果都留着作对照
    m["L"], m["求解"] = dcf.solve_L(W, E1, E2, E3, m["折现率"], g, N, t1)
    m["L/E3"] = np.where(E3 > 0, m["L"] / E3, np.nan)
    m["L/E0"] = np.where(m["E0"] > 0, m["L"] / m["E0"], np.nan)
    m["过渡期年化增速"] = np.where((E3 > 0) & (m["L"] > 0), (m["L"] / E3) ** (1 / N) - 1, np.nan)
    th = [float(p[f"nt_{i}"]) for i in range(5)]
    m["叙事类型"] = [dcf.narrative(le, e0, e1, md, th) for le, e0, e1, md in
                   zip(m["L/E3"], m["E0"], E1, m["求解"])]
    m["商业模式"] = m["code"].map(p.biz_models).fillna("")

    # ---- 估值类
    fin_ind = p.financial_industries
    is_fin = m["sw_l1"].isin(fin_ind)
    m["PB"] = V / positive(m["equity_parent"] - m["other_equity"].fillna(0))  # 永续债、优先股不属于普通股东
    tfa = m["trading_fin_assets"]
    m["交易性金融资产缺失"] = tfa.isna() & m["cash"].notna()
    debt = m[["st_loan", "ncl_due_1y", "lt_loan", "bonds_payable"]].fillna(0).sum(axis=1)
    m["净现金"] = m["cash"].fillna(0) + tfa.fillna(0) - debt
    m.loc[m["cash"].isna() | is_fin, "净现金"] = np.nan
    m["净现金/总市值"] = m["净现金"] / V
    m["预测PE"] = m["动态PE"]
    m["分红率"] = payout = payout_ratio(m, base)
    m["预测股息率"] = np.where((E1 > 0) & (payout >= 0), E1 * payout / V, np.nan)
    m["股息率TTM"] = m["dy_ttm"] / 100

    # ---- 兑现率 & 波动率
    real_detail, real = realisation(con, p)
    vol = earnings_volatility(con, p)
    m = m.merge(real, on="code", how="left").merge(vol, on="code", how="left")

    # 兑现折扣版 L/E3：E1..E3 × 个股历史兑现率中位数（限制在 0.5–1.2）
    disc = m["兑现率_中位数"].clip(0.5, 1.2).where(m["兑现率_样本年数"] >= int(p["my_min_years"]))
    Ld, md = dcf.solve_L(W, E1 * disc, E2 * disc, E3 * disc, m["折现率"], g, N, t1)
    m["L/E3_兑现折扣"] = np.where((E3 * disc) > 0, Ld / (E3 * disc), np.nan)

    # ---- 兑现型：模板规则，统一用折现率-中，作对照
    m["兑现型_模板规则"] = (
        m["动态PE"].between(float(p["tpl_pe_min"]), float(p["tpl_pe_max"]))
        & m["L/E3_mid"].between(float(p["tpl_le3_min"]), float(p["tpl_le3_max"]))
        & (m["E0"] > 0) & (E1 >= m["E0"] * float(p["tpl_e1e0_min"]))
        & (m["分歧度"].isna() | (m["分歧度"] <= float(p["tpl_div_max"])))
        & (m["mode_mid"] == "geo"))
    # ---- 兑现型：我的规则（L/E3 + 兑现率 + 波动率）
    c_le3 = m["L/E3"].between(float(p["my_le3_min"]), float(p["my_le3_max"]))
    c_real = (m["兑现率_样本年数"] >= int(p["my_min_years"])) & (m["兑现率_中位数"] >= float(p["my_real_med_min"])) \
        & (m["兑现率_最差"] >= float(p["my_real_worst_min"]))
    c_vol = m["业绩波动率"] <= float(p["my_vol_max"])
    m["条件_L/E3"], m["条件_兑现率"], m["条件_波动率"] = c_le3, c_real, c_vol
    m["兑现型_我的规则"] = c_le3 & c_real & c_vol & (m["求解"] == "geo")
    m["兑现型_满足条件数"] = c_le3.astype(int) + c_real.astype(int) + c_vol.astype(int)

    # ---- 低估命中
    m["命中_PB"] = m["PB"] < float(p["pb_max"])
    m["命中_净现金"] = m["净现金/总市值"] >= float(p["netcash_min"])
    m["命中_预测股息率"] = m["预测股息率"] >= float(p["fdy_min"])
    m["命中_预测PE"] = m["预测PE"].between(float(p["fpe_min"]), float(p["fpe_max"]))
    m["低估命中数"] = m[["命中_PB", "命中_净现金", "命中_预测股息率", "命中_预测PE"]].sum(axis=1)

    if p.exclude_st:
        m["纳入筛选"] = ~m["is_st"].fillna(False)
    else:
        m["纳入筛选"] = True

    meta = {"mkt_date": mkt_date, "cons_date": cons_date, "base": base, "years": (y1, y2, y3),
            "haircut": hc, "t1": t1}
    return {"master": m, "real_detail": real_detail, "meta": meta}


# ================================================================ 季报跟踪
def forecast_year(w: pd.DataFrame) -> pd.DataFrame:
    """按已披露季报外推全年归母净利，并给出这家公司往年用同样方法的误差。

    全年 = 今年累计 + 去年剩余季度利润 × √(今年累计 ÷ 去年同期累计)，同比倍数限在 0~2。开方是因为前几个季度的
    增速通常不会全部延续。剩余季度往年是亏的，按不赚不亏算：回测里这类公司照搬往年亏损，误差比按 0 大三成以上。去年同期完成度不在 15%~100% 的（四季度大额减值等），剩余季度利润改用近三年中位数。
    去年同期亏损的不外推；今年累计亏损的，按剩余季度不赚不亏算。
    外推误差 = 前三年同一报告期 |外推 ÷ 实际 − 1| 的中位数，至少两年、不低于 5%。
    """
    x = w[["code", "year", "q", "net_profit_parent"]].rename(columns={"net_profit_parent": "ytd"})
    x = x.merge(x[x["q"] == 4][["code", "year", "ytd"]].rename(columns={"ytd": "fy"}), on=["code", "year"], how="left")
    hist = x[["code", "year", "q", "ytd", "fy"]]
    for k in (1, 2, 3):
        x = x.merge(hist.assign(year=hist["year"] + k).rename(columns={"ytd": f"ytd{k}", "fy": f"fy{k}"}),
                    on=["code", "year", "q"], how="left")
    rest = pd.concat([x[f"fy{k}"] - x[f"ytd{k}"] for k in (1, 2, 3)], axis=1)
    done = x["ytd1"] / positive(x["fy1"])
    left = rest.iloc[:, 0].where(done.between(0.15, 1), rest.median(axis=1).where(rest.notna().sum(axis=1) >= 2))
    x["外推"] = x["ytd"] + left.clip(lower=0) * np.sqrt((x["ytd"] / positive(x["ytd1"])).clip(0, 2))
    x.loc[x["q"] == 4, "外推"] = x["ytd"]
    past = x[(x["q"] < 4) & (x["fy"] > 0)]
    past = past.assign(e=(past["外推"] / past["fy"] - 1).abs())[["code", "year", "q", "e"]].dropna()
    err = pd.concat([past.assign(year=past["year"] + k) for k in (1, 2, 3)]) \
        .groupby(["code", "year", "q"])["e"].agg(["median", "count"]).reset_index()
    x = x.merge(err, on=["code", "year", "q"], how="left")
    x["外推误差"] = x["median"].where(x["count"] >= 2).clip(lower=0.05)
    x.loc[x["q"] == 4, "外推误差"] = np.nan  # 年报就是实际数，不判断超预期
    return x[["code", "year", "q", "外推", "外推误差"]]


def quarterly_tracking(con, p: Params, w: pd.DataFrame | None = None) -> pd.DataFrame:
    """最新报告期：单季同比、YTD 对全年一致预期的完成度（与去年同期季节性对比）。"""
    if w is None:
        w = fin_wide(con, ["revenue", "net_profit_parent", "operating_cash_flow"], since=dt.date.today().year - 7)  # 误差看前三年，每年外推又要往前三年
    sq = single_quarter(w)
    latest = w.groupby("code")["period"].max().rename("最新报告期").reset_index()
    cur = w.merge(latest, left_on=["code", "period"], right_on=["code", "最新报告期"])
    cur = cur[["code", "period", "year", "q", "revenue", "net_profit_parent", "operating_cash_flow"]]
    cur.columns = ["code", "period", "year", "q", "YTD营收", "YTD归母净利", "YTD经营现金流"]
    ly = w[["code", "year", "q", "revenue", "net_profit_parent"]].copy()
    ly["year"] += 1
    ly.columns = ["code", "year", "q", "去年同期YTD营收", "去年同期YTD归母净利"]
    lya = w[w["q"] == 4][["code", "year", "net_profit_parent"]].copy()
    lya["year"] += 1
    lya.columns = ["code", "year", "去年全年归母净利"]
    t = cur.merge(ly, on=["code", "year", "q"], how="left").merge(lya, on=["code", "year"], how="left")
    s_now = sq[["code", "year", "q", "revenue", "net_profit_parent"]].rename(
        columns={"revenue": "单季营收", "net_profit_parent": "单季归母净利"})
    s_ly = s_now.copy()
    s_ly["year"] += 1
    s_ly = s_ly.rename(columns={"单季营收": "去年同季营收", "单季归母净利": "去年同季归母净利"})
    t = t.merge(s_now, on=["code", "year", "q"], how="left").merge(s_ly, on=["code", "year", "q"], how="left")
    cons, _ = consensus_at(con)
    t["当年一致预期"] = [cons.set_index("code").get(f"np_mean_{y}", pd.Series(dtype=float)).get(c, np.nan)
                    if len(cons) else np.nan for c, y in zip(t["code"], t["year"])]

    def yoy(a, b):
        return np.where(b > 0, a / b - 1, np.nan)

    t["单季营收同比"] = yoy(t["单季营收"], t["去年同季营收"])
    t["单季归母同比"] = yoy(t["单季归母净利"], t["去年同季归母净利"])
    t["YTD归母同比"] = yoy(t["YTD归母净利"], t["去年同期YTD归母净利"])
    t["完成度"] = np.where(t["当年一致预期"] > 0, t["YTD归母净利"] / t["当年一致预期"], np.nan)
    t["去年同期完成度"] = np.where(t["去年全年归母净利"] > 0, t["去年同期YTD归母净利"] / t["去年全年归母净利"], np.nan)
    t["剩余需完成"] = t["当年一致预期"] - t["YTD归母净利"]
    rem_ly = t["去年全年归母净利"] - t["去年同期YTD归母净利"]
    t["剩余期隐含同比"] = np.where((rem_ly > 0) & (t["q"] < 4), t["剩余需完成"] / rem_ly - 1, np.nan)
    t = t.merge(forecast_year(w).rename(columns={"外推": "季节性外推全年"}), on=["code", "year", "q"], how="left")
    t["外推/一致预期"] = np.where(t["当年一致预期"] > 0, t["季节性外推全年"] / t["当年一致预期"], np.nan)
    return t


def industry_summary(m: pd.DataFrame, haircut: float = 1.0) -> pd.DataFrame:
    """haircut：一致预期统一折扣。L_mid 是按打折后的 E 反算的，合计 E3 要用同一口径。"""
    x = m[m["纳入筛选"] & m["sw_l1"].notna()].copy()
    x["E3_pos"] = (x["E3"] * haircut).where(x["mode_mid"] == "geo")
    x["L_pos"] = x["L_mid"].where(x["mode_mid"] == "geo")
    g = x.groupby("sw_l1")
    out = pd.DataFrame({
        "公司数": g.size(),
        "总市值": g["market_cap"].sum(),
        "有预期公司数": g["E3_pos"].count(),
        "合计E3": g["E3_pos"].sum(),
        "合计L(10%)": g["L_pos"].sum(),
        "PB中位数": g["PB"].median(),
        "动态PE中位数": g["动态PE"].median(),
        "兑现率中位数": g["兑现率_中位数"].median(),
        "低估命中≥2家数": g["低估命中数"].apply(lambda s: int((s >= 2).sum())),
        "兑现型(我的规则)家数": g["兑现型_我的规则"].sum(),
    })
    out["合计L/E3"] = out["合计L(10%)"] / out["合计E3"]
    return out.reset_index().sort_values("总市值", ascending=False)
