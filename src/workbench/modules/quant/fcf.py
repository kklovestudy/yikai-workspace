"""自由现金流：找赚到的现金多、相对企业价值又便宜的公司，按自由现金流多少分配权重。

规则照国证自由现金流指数（980092）的编制方案，方案没写明的口径见 Config；调仓日改用各策略共用的 4、8、10 月底。

财务数据库里没有的几项，先看库里有没有（取数表加了列就有），没有再看工作区的补充数据：
- 近半年日均成交额：行情科目 `amount_6m`，或 `成交额_YYYYMMDD.csv`（日期要等于行情日）。都没有就停下；
- 营业利润：财务科目 `operating_profit`，或 `营业利润_YYYYQn.csv`。最新一期有数的不到 50 只就停下。有数的不全时，
  其余用利润表科目估算，再按有数的股票校准；
- 审计意见、立案调查：`剔除_YYYYMMDD.csv`，用不晚于行情日的最新一份，页面写明是哪天查的；
- 官方样本：`官方样本_YYYYMMDD.csv`，只作对照，不参与选股。
"""

from __future__ import annotations

import datetime as dt
import warnings
from collections.abc import Collection
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from workbench.modules.quant import cadence, source
from workbench.modules.quant.source import YI, DataMissing

ID, NAME = "fcf", "自由现金流"
SUMMARY = "找赚到的现金多、相对企业价值又便宜的公司，按自由现金流多少分配权重。"
PRICE_ITEM = "market_cap"
AMOUNT_ITEM, OP_ITEM = "amount_6m", "operating_profit"
MIN_OP = 50  # 最新一期至少有这么多只的营业利润是实际数，才够校准
N_CAND = 100  # 候补只列名次紧跟在后面的这么多只
INDUSTRY = {"银行": "金融", "非银金融": "金融", "房地产": "房地产"}  # 申万一级里对应国证“金融”“房地产”的
FLOWS = {"operating_cash_flow": "cfo_cum", "capex": "capex_cum", "net_profit_parent": "ni_cum"}
STOCKS = {"equity_parent": "equity", "cash": "cash", "total_liabilities": "total_liab"}
DEBT = ["st_loan", "ncl_due_1y", "lt_loan", "bonds_payable"]
COST = ["operating_cost", "selling_expense", "admin_expense", "rd_expense", "fin_expense"]


@dataclass
class Config:
    # 编制方案写明的数字
    amount_drop: float = 0.20  # 剔除日均成交额后 20%
    roe_drop: float = 0.10  # 剔除 ROE 稳定性后 10%
    cfo_op_drop: float = 0.30  # 剔除经营现金流/营业利润后 30%
    n: int = 100
    cap: float = 0.10
    reserve: float = 0.05  # 备选样本 = 样本数的 5%
    # 方案没写明、由本策略补的口径
    ev: str = "debt"  # debt：总市值+带息债务-货币资金；liab：总市值+总负债-货币资金（中证口径）
    roe: str = "quarter"  # quarter：12 个单季 ROE 的标准差；ttm：12 个滚动 ROE 的标准差
    roe_min_q: int = 8  # 12 个季度里至少有几个能算
    cfo3y: str = "ttm"  # ttm：最近三个滚动 12 个月都为正；annual：最近三份年报都为正
    order: str = "sequential"  # sequential：按原文先后逐步剔除；parallel：每项都在选样空间内排名，再合并剔除
    loss_max: float = 0.10  # 近一年归母亏损超过上年同期净资产 10% 视为重大亏损
    buffer: float = 1.0  # 大于 1 时，老样本排在 n*buffer 以内就保留


BAD_INDUSTRY = ("金融", "房地产")
WAY = {"debt": "加带息债务", "liab": "加总负债", "quarter": "单季 ROE", "ttm": "滚动 12 个月",
       "annual": "最近三份年报", "sequential": "逐步剔除", "parallel": "同时排名"}
PARAM_TEXT = {
    "amount_drop": "成交额剔除比例", "roe_drop": "ROE 波动剔除比例",
    "cfo_op_drop": "现金流÷营业利润剔除比例", "n": "样本数", "cap": "单只权重上限", "reserve": "备选占样本数的比例",
    "ev": "企业价值算法", "roe": "ROE 稳定性算法", "roe_min_q": "12 个季度里至少有几个能算",
    "cfo3y": "三年现金流算法", "order": "剔除先后", "loss_max": "一年亏损超过净资产的这个比例算重大亏损",
    "buffer": "老样本名次在样本数的几倍以内就保留（1 为不保留）",
}
COLUMNS = [  # key、列名、数字格式、说明
    ("name", "股票", "text", ""), ("sw_l1", "申万一级", "text", ""),
    ("状态", "状态", "text", "入选是现在的持仓；候补是过了全部筛选但不在持仓里的"),
    ("weight", "权重", "pct", "按自由现金流分配，单只不超过 10%"), ("rank", "名次", "int", "自由现金流率从高到低"),
    ("自由现金流率", "自由现金流率", "pct", "近一年自由现金流 ÷ 企业价值。企业价值很小时会特别高"),
    ("自由现金流", "自由现金流(亿)", "yi", "近 12 个月经营现金流净额减购建长期资产支付的现金"),
    ("企业价值", "企业价值(亿)", "yi", "总市值加带息债务减货币资金"),
    ("market_cap", "总市值(亿)", "yi", "A 股价格 × 总股本"),
    ("现金利润比", "经营现金流÷营业利润", "x", "近 12 个月；营业利润没有实际数的按利润表估算"),
    ("ROE波动", "ROE波动", "pct", "近 12 个季度单季 ROE 的标准差"),
    ("归母净利", "归母净利(亿)", "yi", "近 12 个月"),
    ("官方样本", "官方样本", "flag", "是否在国证自由现金流指数的样本里，只作对照"),
]


# ---------------------------------------------------------------- 取数
def board(code: str) -> str:
    if code.endswith(".BJ"):
        return "北交所"
    return "科创板" if code[:3] in ("688", "689") else "创业板" if code[:2] == "30" else "主板"


def estimate_op(w: pd.DataFrame) -> pd.Series:
    """营业利润累计值的估算，亿元。研发和财务费用有的季度库里没有，用当年或上年年报按季度数折算。"""
    code, period = w.index.get_level_values(0), w.index.get_level_values(1)
    refs = [pd.MultiIndex.from_arrays([code, pd.to_datetime([f"{p.year - i}-12-31" for p in period])]) for i in (0, 1)]
    part = period.quarter.to_numpy() / 4
    out = w["revenue"].to_numpy(float).copy()
    for c in COST:
        v = w[c].to_numpy(float)
        if c in ("rd_expense", "fin_expense"):
            for ref in refs:
                v = np.where(np.isnan(v), w[c].reindex(ref).to_numpy(float) * part, v)
        out = out - (v if c == "operating_cost" else np.nan_to_num(v))
    return pd.Series(out, index=w.index)


def finance(w: pd.DataFrame, act: pd.Series, date: dt.date) -> tuple[pd.DataFrame, float]:
    """w：财务事实，亿元；act：营业利润实际数，元，index 同 w。返回（财务表，校准系数）。

    缺实际数的期用估算数补上（op_cum），op_est 标出哪几期是估的。实际数和估算数混着算滚动 12 个月是有意的：
    见决策记录。"""
    est = estimate_op(w) * YI
    ok = act.notna() & est.notna() & (act > 0) & (est > 0)
    ratio = float((act[ok] / est[ok]).median()) if ok.sum() >= MIN_OP else 1.0
    f = pd.DataFrame({new: w[old] * YI for old, new in {**FLOWS, **STOCKS}.items()})
    f["capex_cum"] = f["capex_cum"].clip(lower=0)
    f["debt"] = w[DEBT].fillna(0).sum(axis=1) * YI
    f["op_cum"] = act.fillna(est.where(est <= 0, est * ratio))
    f["op_est"] = (act.isna() & est.notna()).astype(float)
    f = f[f["equity"].notna() | f["ni_cum"].notna()].reset_index()
    f["ann_date"] = source.published(f["period"], date)
    return f, ratio


def _profit(w: pd.DataFrame, total: int, extra: Path) -> pd.Series:
    """营业利润实际数，元。库里有的以库为准，其余用补充数据，新文件优先。"""
    act = w[OP_ITEM] * YI
    for p in sorted(extra.glob("营业利润_????Q?.csv"), reverse=True):
        x = source.read_extra(p, ["code", "period", "op_cum"]).drop_duplicates(["code", "period"])
        act = act.fillna(x.set_index(["code", "period"])["op_cum"].reindex(w.index))
    n = w["net_profit_parent"].groupby(level=1).count()
    q = n.index[n >= total / 2].max()
    got = int(act[act.index.get_level_values(1) == q].notna().sum())
    if got < MIN_OP:
        raise DataMissing(f"缺 {source.quarter_text(q.year * 4 + q.quarter - 1)} 的营业利润（有数的只有 {got} 只）。"
                          "在取数表《财务》页刷新“营业利润”一列（导入键 fin:operating_profit），再更新财务数据")
    return act


def _amount(s: pd.DataFrame, date: dt.date, extra: Path) -> tuple[pd.Series, str]:
    """近半年日均成交额。只用来排名，单位不影响结果。"""
    p = extra / f"成交额_{date:%Y%m%d}.csv"
    if s[AMOUNT_ITEM].notna().mean() >= 0.97:
        return s[AMOUNT_ITEM], "财务数据库"
    if not p.is_file():
        raise DataMissing(f"缺 {date} 的近半年日均成交额（要用它剔除成交最少的 20%）。"
                          "在取数表《行情》页刷新“近N个交易日成交额合计”一列（导入键 mkt:amount_nd），再更新财务数据")
    a = source.read_extra(p, ["code", "amount6m"]).drop_duplicates("code").set_index("code")["amount6m"].reindex(s.index)
    if a.isna().mean() > 0.03:
        raise DataMissing(f"补充数据 {p.name} 没有覆盖全市场：缺 {int(a.isna().sum())} 只")
    return a, "Tushare，抽样约 20 个交易日"


def load(con, date: dt.date, extra: Path) -> dict[str, Any]:
    s = source.snapshot(con, date, ["market_cap"], [AMOUNT_ITEM])
    s = s[s["market_cap"].notna() & s["list_date"].notna()]
    amount, amount_from = _amount(s, date, extra)
    bad_files = source.dated(extra, "剔除", date)
    bad = set(source.read_extra(bad_files[-1][1], ["code"])["code"]) if bad_files else set()
    sec = pd.DataFrame({
        "name": s["name"], "board": [board(c) for c in s.index], "list_date": s["list_date"], "is_st": s["is_st"],
        "industry": s["sw_l1"].map(INDUSTRY).fillna(s["sw_l1"]), "sw_l1": s["sw_l1"], "amount6m": amount,
        "mktcap": s["market_cap"] * YI, "excluded": s.index.isin(list(bad)).astype(int)}, index=s.index)
    since = (pd.Timestamp(date) - pd.DateOffset(years=5)).date()
    w = source.facts(con, [*FLOWS, *STOCKS, *DEBT, *COST, "revenue", OP_ITEM], since)
    w = w[w.index.get_level_values(1) <= pd.Timestamp(date)]
    fin, ratio = finance(w, _profit(w, len(s), extra), date)
    off = source.dated(extra, "官方样本")
    return {"sec": sec.rename_axis("code"), "fin": fin, "ratio": ratio, "amount_from": amount_from,
            "checked": bad_files[-1][0] if bad_files else None,
            "official": (off[-1][0], set(source.read_extra(off[-1][1], ["code"])["code"])) if off else (None, set())}


# ---------------------------------------------------------------- 规则
def fundamentals(fin: pd.DataFrame, date: dt.date, cfg: Config) -> pd.DataFrame:
    """只用 date 当天及以前披露的报告。流量都是滚动 12 个月。"""
    asof = pd.Timestamp(date)
    f = fin[(fin["ann_date"] <= asof) & (fin["period"] >= asof - pd.DateOffset(years=6))]
    f = f.assign(k=f["period"].dt.year * 4 + f["period"].dt.quarter - 1)
    last = f.groupby("code")["k"].max()
    codes, pos = last.index, np.arange(len(last))
    lo, hi = int(f["k"].min()) - 24, int(f["k"].max())
    full = {c: f.pivot(index="code", columns="k", values=c).reindex(index=codes, columns=range(lo, hi + 1)).to_numpy(float)
            for c in ("cfo_cum", "capex_cum", "op_cum", "op_est", "ni_cum", "equity", "cash", "debt", "total_liab")}

    def at(c: str, k) -> np.ndarray:
        j = np.asarray(k) - lo
        ok = (j >= 0) & (j < full[c].shape[1])
        return np.where(ok, full[c][pos, np.clip(j, 0, full[c].shape[1] - 1)], np.nan)

    def ttm(c: str, k) -> np.ndarray:
        k = np.asarray(k)
        q = k % 4
        return at(c, k) + np.where(q == 3, 0.0, at(c, k - q - 1) - at(c, k - 4))

    def single(c: str, k) -> np.ndarray:
        k = np.asarray(k)
        return at(c, k) - np.where(k % 4 == 0, 0.0, at(c, k - 1))

    now = last.to_numpy()
    o = pd.DataFrame(index=codes)
    o["report_k"] = now
    o["cfo"], o["capex"] = ttm("cfo_cum", now), ttm("capex_cum", now)
    o["fcf"] = o["cfo"] - o["capex"]
    o["op"], o["ni"] = ttm("op_cum", now), ttm("ni_cum", now)
    # 是否用了估算，只看算这 12 个月用到的几期：当期，以及（当期不是年报时）上年年报和上年同期
    est = at("op_est", now) == 1
    past = (at("op_est", now - now % 4 - 1) == 1) | (at("op_est", now - 4) == 1)
    o["op_guess"] = o["op"].notna() & (est | ((now % 4 != 3) & past))
    for c in ("equity", "cash", "debt", "total_liab"):
        o[c] = at(c, now)
    o["equity_1y"] = at("equity", now - 4)
    fy = now - (now + 1) % 4  # 最近一份已披露年报
    c3 = [ttm("cfo_cum", now - 4 * i) if cfg.cfo3y == "ttm" else at("cfo_cum", fy - 4 * i) for i in range(3)]
    o["cfo3_min"] = np.min(np.vstack(c3), axis=0)  # 任一年缺数即为缺失，不会通过
    each = []
    for i in range(12):
        k = now - i
        if cfg.roe == "quarter":
            num, den = single("ni_cum", k), (at("equity", k) + at("equity", k - 1)) / 2
        else:
            num, den = ttm("ni_cum", k), (at("equity", k) + at("equity", k - 4)) / 2
        each.append(np.where(den > 0, num / np.where(den > 0, den, np.nan), np.nan))
    roe = np.vstack(each)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 全缺的股票
        sd = np.nanstd(roe, axis=0)
    o["roe_std"] = np.where(np.isfinite(roe).sum(axis=0) >= cfg.roe_min_q, sd, np.nan)
    return o


def _tail(s: pd.Series, p: float, worst_low: bool = True) -> pd.Series:
    """排名后 p 的掩码。只数 = floor(p × 总数)；缺失值视为最差。"""
    n = int(np.floor(p * len(s) + 1e-9))
    r = (s if worst_low else -s).fillna(-np.inf).rank(method="first")
    return (r <= n) | s.isna()


def cap_weights(raw: pd.Series, cap: float) -> pd.Series:
    """按 raw 比例分配，单只不超过 cap，超出部分按比例分给未触顶的。"""
    w = raw / raw.sum()
    if len(w) * cap <= 1 + 1e-12:
        return pd.Series(1 / len(w), index=w.index)
    fixed = pd.Series(False, index=w.index)
    while (w > cap + 1e-12).any():
        fixed |= w > cap + 1e-12
        w = w.where(~fixed, cap)
        w = w.where(fixed, raw / raw[~fixed].sum() * (1 - cap * fixed.sum()))
    return w


STEPS = ["ST", "上市时间不够", "审计意见或立案等问题", "净资产为负或重大亏损", "最近一期财报缺失", "净资产或净利缺数据",
         "成交额排在最后", "金融或房地产", "ROE 波动最大", "自由现金流不为正", "企业价值不为正", "近三年有经营现金流不为正",
         "经营现金流占营业利润比例偏低"]


def screen(sec: pd.DataFrame, fund: pd.DataFrame, date: dt.date, cfg: Config) -> pd.DataFrame:
    """逐步筛选。out 是被哪一步剔除（空串表示留到最后）；rank 是自由现金流率名次，只有留到最后的才有。"""
    asof = pd.Timestamp(date)
    d = sec.join(fund, how="left")
    d["out"] = ""

    def cut(name: str, bad: pd.Series) -> None:
        """还留着的里面 bad 的剔除；已被前面剔除的不改原因。"""
        i = d.index[d["out"] == ""]
        d.loc[i[bad.reindex(i).fillna(False).to_numpy(bool)], "out"] = name

    def left() -> pd.DataFrame:
        return d[d["out"] == ""]

    # 选样空间
    age = np.where(d["board"].isin(["科创板", "北交所"]), 12, 6)
    young = [not ld + pd.DateOffset(months=int(a)) < asof for ld, a in zip(d["list_date"], age, strict=True)]
    cut("ST", d["is_st"] != 0)
    cut("上市时间不够", pd.Series(young, index=d.index))
    cut("审计意见或立案等问题", d["excluded"] != 0)
    cut("净资产为负或重大亏损", (d["equity"] <= 0) | (d["ni"] < -cfg.loss_max * d["equity_1y"].clip(lower=0)))
    cut("最近一期财报缺失", ~(d["report_k"] >= source.due_quarter(date)))
    # 缺数时上面的比较都是假，不能当成通过；盈利的公司不需要上年同期净资产来判断重大亏损
    cut("净资产或净利缺数据", d["equity"].isna() | d["ni"].isna() | ((d["ni"] < 0) & d["equity_1y"].isna()))
    # 第一步
    x = left()
    low = _tail(x["amount6m"], cfg.amount_drop)
    if cfg.order == "parallel":
        shaky = _tail(x["roe_std"], cfg.roe_drop, worst_low=False)
        cut("成交额排在最后", low)
        cut("金融或房地产", d["industry"].isin(BAD_INDUSTRY))
    else:
        cut("成交额排在最后", low)
        cut("金融或房地产", d["industry"].isin(BAD_INDUSTRY))
        shaky = _tail(left()["roe_std"], cfg.roe_drop, worst_low=False)
    cut("ROE 波动最大", shaky)
    # 第二步
    d["ev"] = d["mktcap"] + (d["debt"] if cfg.ev == "debt" else d["total_liab"]) - d["cash"]
    d["cfo_op"] = d["cfo"] / d["op"].where(d["op"] != 0)
    d["yield_"] = d["fcf"] / d["ev"].where(d["ev"] > 0)
    cut("自由现金流不为正", ~(d["fcf"] > 0))
    cut("企业价值不为正", ~(d["ev"] > 0))
    cut("近三年有经营现金流不为正", ~(d["cfo3_min"] > 0))
    cut("经营现金流占营业利润比例偏低", _tail(left()["cfo_op"], cfg.cfo_op_drop))
    # 第三步
    r = left().sort_values(["yield_", "fcf"], ascending=False)
    d["rank"] = pd.Series(np.arange(1, len(r) + 1), index=r.index)
    return d


def pick(d: pd.DataFrame, cfg: Config, prev: Collection[str] = ()) -> tuple[pd.DataFrame, pd.DataFrame]:
    """从筛选结果里取样本和备选，都按名次排。"""
    d = d[d["rank"].notna()].sort_values("rank")
    chosen = set(d.index[: cfg.n])
    if cfg.buffer > 1 and len(prev):
        stay = list(d.index[d.index.isin(list(prev)) & (d["rank"] <= cfg.n * cfg.buffer)][: cfg.n])
        chosen = set(stay) | set([c for c in d.index if c not in stay][: cfg.n - len(stay)])
    got = d.index.isin(list(chosen))
    return d[got], d[~got].head(round(cfg.n * cfg.reserve))


# ---------------------------------------------------------------- 说明
def why_drop(c: str, d: pd.DataFrame, cfg: Config) -> str:
    """老持仓为什么保不住。"""
    if c not in d.index:
        return "行情里没有这只，可能已退市"
    r = d.loc[c]
    if not r["out"]:
        return f"名次降到 {r['rank']:.0f}，超出前 {cfg.n * cfg.buffer:.0f} 名"
    if r["out"] == STEPS[-1]:
        return f"{r['out']}：现在是 {r['cfo_op']:.2f} 倍" if pd.notna(r["cfo_op"]) else f"{r['out']}：缺数据"
    if r["out"] == "自由现金流不为正":
        return f"{r['out']}：近一年 {r['fcf'] / YI:.1f} 亿元" if pd.notna(r["fcf"]) else "自由现金流缺数据"
    return str(r["out"])


def funnel(d: pd.DataFrame) -> list[dict[str, Any]]:
    """每一步剩余只数。和 screen 的先后一致。"""
    n = len(d)
    out: list[dict[str, Any]] = [{"step": "全部 A 股", "count": n}]
    for s in STEPS:
        k = int((d["out"] == s).sum())
        n -= k
        if k:
            out.append({"step": f"剔除{s}", "count": n})
    return out


def rows(d: pd.DataFrame, w: pd.Series, new: pd.Series, spare: pd.Index, off: set[str]) -> pd.DataFrame:
    left = d[d["rank"].notna()].sort_values("rank")
    show = pd.concat([d[d.index.isin(w.index)].sort_values("rank"), left[~left.index.isin(w.index)].head(N_CAND)])
    return pd.DataFrame({
        "code": show.index, "name": show["name"], "sw_l1": show["sw_l1"],
        "状态": ["入选" if c in w.index else "候补：现在调仓会调入" if c in new.index
                 else "候补：备选" if c in spare else "候补：名次靠后" for c in show.index],
        "weight": show.index.map(w), "rank": show["rank"], "自由现金流率": show["yield_"], "自由现金流": show["fcf"] / YI,
        "企业价值": show["ev"] / YI, "market_cap": show["mktcap"] / YI, "现金利润比": show["cfo_op"],
        "ROE波动": show["roe_std"], "归母净利": show["ni"] / YI,
        "官方样本": [int(c in off) for c in show.index]}).reset_index(drop=True)


def stability(sec: pd.DataFrame, fin: pd.DataFrame, date: dt.date, cfg: Config) -> list[dict[str, Any]]:
    """每次只改一个口径或参数重选一遍，和原参数重选的名单比还剩多少只相同。只说明名单稳不稳，不说明赚不赚钱。

    两边都不带老样本缓冲。"""
    base = pick(screen(sec, fundamentals(fin, date, cfg), date, cfg), cfg)[0].index
    grid: dict[str, list[Any]] = {"ev": ["liab"], "roe": ["ttm"], "cfo3y": ["annual"], "order": ["parallel"],
                                  "amount_drop": [0.1, 0.3], "roe_drop": [0.0, 0.2], "cfo_op_drop": [0.2, 0.4]}
    out = []
    for k, vs in grid.items():
        for v in vs:
            c = replace(cfg, **{k: v})
            m, _ = pick(screen(sec, fundamentals(fin, date, c), date, c), c)
            old = getattr(cfg, k)
            out.append({"参数": PARAM_TEXT[k], "原值": WAY.get(old, old), "改为": WAY.get(v, v), "入选": len(m),
                        "相同": len(set(m.index) & set(base))})
    return out


def _notes(d: pd.DataFrame, m: pd.DataFrame, data: dict[str, Any], cfg: Config) -> list[str]:
    off_date, off = data["official"]
    guess, checked = set(d.index[d["op_guess"].eq(True)]), data["checked"]
    out = [(f"规则照国证自由现金流指数（980092）的编制方案，调仓日改用各策略共用的 {'、'.join(map(str, cadence.MONTHS))} 月底，"
           "官方是 3、6、9、12 月。没有做回测。")]
    if off:
        big = [f"{r['name']}（第 {r['rank']:.0f} 名）" if pd.notna(r["rank"]) else f"{r['name']}（{r['out']}）"
               for _, r in d[d.index.isin(list(off - set(m.index)))].sort_values("mktcap", ascending=False).head(3).iterrows()]
        out.append(f"和指数官网 {off_date} 的 {len(off)} 只样本比，有 {len(set(m.index) & off)} 只相同。"
                   + (f"官方有而这里没有的，市值最大的是{'、'.join(big)}。" if big else "")
                   + "差异来自数据日期、行业分类和官方没有公布的细节，这份名单不等于指数。")
    known = int((d["op"].notna() & ~d.index.isin(list(guess))).sum())
    n = len(set(m.index) & guess)
    near = d[d["out"].isin(["", STEPS[-1]])].sort_values("yield_", ascending=False).head(cfg.n * 2)
    n2 = int(near.index.isin(list(guess)).sum())
    out.append(f"经营现金流 ÷ 营业利润的剔除线靠估算：{known} 只近 12 个月的营业利润全是实际数，其余有一期或几期用利润表估算（已乘 {data['ratio']:.2f} 校准）。"
               + (f"入选里有 {n} 只用的是估算值。" if n else "入选股票都是实际数。")
               + (f"自由现金流率前 {cfg.n * 2} 名里有 {n2} 只是估算的，可能影响名单。" if n2 else ""))
    out.append(f"审计意见和立案调查查到 {checked}，之后的变化没有反映。" if checked
               else "没有检查审计意见和立案调查，名单里可能有这类股票，调仓前请看一眼。")
    thin = m.index[m["ev"] < 0.2 * m["mktcap"]]
    if len(thin):
        out.append(f"{len(thin)} 只入选股票的货币资金接近市值，企业价值很小，自由现金流率会虚高，例如"
                   f"{'、'.join(m.loc[thin[:3], 'name'])}。其中的现金可能是客户预付款或受限资金，要逐只看。")
    out.append("自由现金流只看近 12 个月，煤炭、有色、航运这类周期股在景气高点会显得特别便宜。")
    return out


def compute(data: dict[str, Any], date: dt.date, prev: pd.DataFrame, current: pd.DataFrame | None,
            cfg: Config | None = None) -> dict[str, Any]:
    """prev、current 的含义同 pbroe.compute。"""
    cfg = cfg or Config()
    sec, fin = data["sec"], data["fin"]
    d = screen(sec, fundamentals(fin, date, cfg), date, cfg)
    m, spare = pick(d, cfg, tuple(prev.index))
    if len(m) < cfg.n:
        raise DataMissing(f"只选出 {len(m)} 只，不到 {cfg.n} 只，先检查财务数据是否完整")
    new = cap_weights(m["fcf"], cfg.cap)
    w = new if current is None else current["weight"]
    off = data["official"][1]
    warn = []
    if current is None and (data["checked"] is None or (date - data["checked"]).days > 31):
        warn.append("这次是正式调仓，但" + (f"审计意见和立案调查是 {data['checked']} 查的，已超过一个月"
                                  if data["checked"] else "没有审计意见和立案调查的检查结果"))
    return {
        "new": pd.DataFrame({"name": m["name"], "weight": new, "rank": m["rank"]}),
        "rows": rows(d, w, new, spare.index, off),
        "columns": [c for c in COLUMNS if off or c[0] != "官方样本"], "funnel": funnel(d),
        "changes": cadence.changes(prev, m, lambda c: why_drop(c, d, cfg), lambda c: f"名次 {m.at[c, 'rank']:.0f}"),
        "params": [{"key": k, "label": PARAM_TEXT[k], "value": WAY.get(v, v)} for k, v in asdict(cfg).items()],
        "stability": stability(sec, fin, date, cfg),
        "report_period": source.quarter_text(int(m["report_k"].max())),
        "notes": _notes(d, m, data, cfg), "warnings": warn,
        "sources": ["财务数据库（财务、市值、行业）", f"近半年成交额（{data['amount_from']}）",
                    *(["补充数据（营业利润、审计意见、立案调查，来自同花顺 iFinD）"] if data["checked"] else []),
                    *(["国证指数网（官方样本，只作对照）"] if off else [])],
    }
