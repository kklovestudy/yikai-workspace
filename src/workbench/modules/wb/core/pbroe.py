"""PB-ROE 双低PB-ROE选股（消费大市值）：B组 = 双低 + ROE回升；C组 = 双低 + ROE仍在下滑。

口径与 2026-12 的回测一致（D:\\Claude Workspace\\消费PB-ROE对比_底稿，"修正口径"）：
- 调仓日：每年 4/8/10 月末（年报+一季报、中报、三季报的法定披露截止之后）。
- 样本池：申万一级属于参数「PB-ROE选股-行业」，调仓日总市值 ≥ 参数（默认 200 亿元），非 ST。
- PB：月末 PB。补数部分 = iFinD 市净率(最新，公告日口径)；补数之后 = 总市值 ÷ 归母净资产
  （每次「更新数据」时由最新行情快照自动写入当月，一个月保留最后一次）。
- ROE：TTM 归母净利 ÷ 最近 5 个季末归母净资产的均值（平滑分红、增发对分母的影响）；
- 双低还要求“近期无大额资本变动”：近 4 季外部权益变动 =(净资产变化 − TTM 归母净利)÷4 季前净资产，
  绝对值超过阈值（默认 20%）且偏离近 3 年常态超过阈值的（增发、特别分红、大额回购等），本期和下一调仓期不算双低；
  每个月末取“按法定披露截止日已披露完毕”的最新报告期。
- 历史分位：该股自有数据以来全部月度值中 ≤ 当前值的比例（至少 N 个月，默认 36）。
- 双低：PB 分位 ≤ 阈值 且 ROE 分位 ≤ 阈值（默认 30%）。
  B：本调仓日 ROE − 上一调仓日 ROE > 门槛（默认 0，即回升即可）；C：双低中的其余股票。

数据表（DuckDB，本模块自建）：
- pbroe_pb  ：月末 PB 与总市值（亿元）；source = ifind（历史补数）/ wind_snap（日常更新）。
- pbroe_fin ：季度归母净利（累计，亿元）与归母净资产（亿元）；历史补数，之后的报告期用 fin_latest。
- pbroe_univ：证券池快照（代码、简称、申万一级/二级、是否 ST）；历史 = iFinD 半年快照，之后 = security 表按月快照。
- pbroe_cyc ：季度资本开支（累计）、固定资产、在建工程（亿元）；仅在启用资本周期规则后补数。

资本周期规则（参数「启用资本周期分组」，默认关；为扩展到全行业预留，消费样本太小暂不启用）：
- 公司扩张率 = (固定资产+在建工程) ÷ 4 季前同口径 − 1；> 阈值（默认 15%）= “仍在扩张”，不算双低（与资本变动剔除同理）。
- 行业资本开支同比 = 同一申万二级行业内、两期都有数据的公司 TTM 资本开支合计之比 − 1（同口径样本，避免成分变化）；
  二级行业有效公司不足 N 家（默认 5）时退回申万一级。
- 出清中 = 未在扩张，且所在行业资本开支连续 K 年（默认 2）同比下降。
- 启用后：B = 双低 + 行业出清中；C = 双低中的其余（未见出清/数据不足）。不启用时 B/C 仍按 ROE 方向划分。
"""
from __future__ import annotations

import calendar
import datetime as dt

import numpy as np
import pandas as pd

from . import db

SCHEMA = """
create table if not exists pbroe_pb (
    code varchar, month_end date, snap_date date, pb double, mv double, source varchar, fetched_at timestamp,
    primary key (code, month_end, source));
create table if not exists pbroe_fin (
    code varchar, period date, np double, eq double, source varchar, fetched_at timestamp,
    primary key (code, period, source));
create table if not exists pbroe_univ (
    snap_date date, code varchar, name varchar, sw_l1 varchar, is_st boolean, source varchar, fetched_at timestamp,
    primary key (snap_date, code, source));
create table if not exists pbroe_cyc (
    code varchar, period date, capex double, fa double, cip double, source varchar, fetched_at timestamp,
    primary key (code, period, source));
-- 每期名单留档：第一次在数据齐全时写入，之后不再改动
create table if not exists pbroe_archive (
    formation date, grp varchar, code varchar, name varchar, sw_l1 varchar, mv double, pb double, pb_pct double,
    roe double, roe_prev double, d_roe double, roe_pct double, ttm_np double, period date, eval_month date,
    archived_at timestamp, primary key (formation, code));
create table if not exists pbroe_archive_log (
    formation date primary key, eval_month date, n_pool integer, n_b integer, n_c integer,
    roe_coverage double, snap_date date, mode varchar, archived_at timestamp);
"""
ARCHIVE_MIN_COV = 0.90      # 样本池中有当期 ROE 的比例 ≥ 该值才建档（防止财报没导齐时把残缺名单存档）
PB_RANK = "case source when 'ifind' then 1 when 'wind_snap' then 2 else 9 end"

GROUP_B = "B 双低+ROE回升"
GROUP_C = "C 双低+ROE仍下滑"
GROUP_B_CYC = "B 双低+行业出清"
GROUP_C_CYC = "C 双低+未见出清"
RULE_ROE = "ROE方向"
RULE_CYC = "资本周期"
STAGE_EXP, STAGE_CLR, STAGE_NO, STAGE_NA = "仍在扩张", "出清中", "未见出清", "数据不足"


def ensure(con):
    """建表；只读连接下表已存在则无需建，不存在则由 has_history() 判为“未启用”。"""
    try:
        con.execute(SCHEMA)
        con.execute("alter table pbroe_archive add column if not exists ext double")
        con.execute("alter table pbroe_archive add column if not exists cap_note varchar")
        con.execute("alter table pbroe_univ add column if not exists sw_l2 varchar")
        for c, t in (("asset_g", "double"), ("ind_name", "varchar"), ("ind_g1", "double"), ("ind_g2", "double"),
                     ("cyc_stage", "varchar")):
            con.execute(f"alter table pbroe_archive add column if not exists {c} {t}")
        con.execute("alter table pbroe_archive_log add column if not exists rule varchar")
    except Exception:
        pass


def _tables_exist(con) -> bool:
    n = con.execute("select count(*) from information_schema.tables where table_name in "
                    "('pbroe_pb','pbroe_fin','pbroe_univ')").fetchone()[0]
    return n == 3


def month_end(d) -> dt.date:
    d = pd.Timestamp(d)
    return dt.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def period_for_month(d) -> pd.Timestamp:
    """月末时点按法定披露截止日已披露完毕的最新报告期（与回测相同：4 月起=一季报，8 月起=中报，10 月起=三季报）。"""
    d = pd.Timestamp(d)
    y, m = d.year, d.month
    if m < 4:
        return pd.Timestamp(y - 1, 9, 30)
    if m < 8:
        return pd.Timestamp(y, 3, 31)
    if m < 10:
        return pd.Timestamp(y, 6, 30)
    return pd.Timestamp(y, 9, 30)


ALL_IND_WORDS = ("全部", "全行业", "全A", "全部A股")


def industries(p) -> list[str] | None:
    """「PB-ROE选股-行业」；填“全部”= 全部申万一级行业，返回 None。"""
    s = str(p.get("rev_industries", "")).replace("，", ",").strip()
    if s in ALL_IND_WORDS:
        return None
    return [x.strip() for x in s.split(",") if x.strip()]


def in_inds(sw: pd.Series, inds) -> pd.Series:
    return sw.notna() if inds is None else sw.isin(inds)


def _yes(v) -> bool:
    return str(v).strip() in ("是", "Y", "y", "1", "True", "true", "开")


def cycle_on(p) -> bool:
    return _yes(p.get("rev_cycle_on", "否"))


def has_history(con) -> bool:
    ensure(con)
    if not _tables_exist(con):
        return False
    return bool(con.execute("select count(*) from pbroe_pb where source='ifind'").fetchone()[0])


# ================================================================ 日常更新：写入当月 PB / 证券池快照
def sync_live(con, p) -> str:
    """把最新一次行情快照折算成当月 PB，写入 pbroe_pb；同时按月保存一次证券池快照。"""
    ensure(con)
    d = con.execute("select max(trade_date) from mkt_snap where item='market_cap'").fetchone()[0]
    if d is None:
        return "无行情快照，跳过"
    from .wind import _latest_report_period
    rp = _latest_report_period(d)
    mv = con.execute("""
        select code, value as mv from (
          select *, row_number() over (partition by code order by
                 case source when 'wind' then 1 when 'ifind' then 2 else 3 end) rn
          from mkt_snap where item='market_cap' and trade_date=?) where rn=1""", [d]).df()
    # 归母净资产：截至 rp 的最新报告期（主库优先，补数表兜底）；减去同一期的其他权益工具，和 iFinD 历史 PB 同一口径
    eq = con.execute("""
        select e.code, e.value - coalesce(o.value, 0) as eq from (
          select code, period, value, row_number() over (partition by code order by period desc) rn
          from fin_latest where item='equity_parent' and period <= ? and value is not null) e
        left join fin_latest o on o.code = e.code and o.period = e.period and o.item = 'other_equity' where e.rn=1""",
                     [rp]).df()
    eq2 = con.execute("""
        select code, eq as eq2 from (
          select code, eq, row_number() over (partition by code order by period desc) rn
          from pbroe_fin where period <= ? and eq is not null) where rn=1""", [rp]).df()
    x = mv.merge(eq, on="code", how="left").merge(eq2, on="code", how="left")
    x["eq"] = x["eq"].where(x["eq"].notna(), x["eq2"])
    x["pb"] = np.where(x["eq"] > 0, x["mv"] / x["eq"], np.nan)
    me = month_end(d)
    now = dt.datetime.now()
    out = pd.DataFrame({"code": x["code"], "month_end": me, "snap_date": d, "pb": x["pb"], "mv": x["mv"],
                        "source": "wind_snap", "fetched_at": now})
    # 同一月份只保留最新一次快照
    with con.transaction():
        con.execute("delete from pbroe_pb where source='wind_snap' and month_end=? and snap_date<=?", [me, d])
        n = db.upsert_df(con, "pbroe_pb", out, ["code", "month_end", "source"])
    sec = con.execute("select code, name, sw_l1, coalesce(is_st, false) as is_st from security "
                      "where coalesce(active, true)").df()
    u = sec.assign(snap_date=d, source="security", fetched_at=now)[
        ["snap_date", "code", "name", "sw_l1", "is_st", "source", "fetched_at"]]
    with con.transaction():
        con.execute("delete from pbroe_univ where source='security' and year(snap_date)=? and month(snap_date)=?",
                    [me.year, me.month])
        db.upsert_df(con, "pbroe_univ", u, ["snap_date", "code", "source"])
    return f"已写入 {me:%Y-%m} 月末 PB {n} 条（快照 {d}，归母净资产取至 {rp}）"


# ================================================================ 计算
def _pct_hist(X: pd.DataFrame, minp: int) -> pd.DataFrame:
    """每只股票：当前值在“自有数据以来全部月度值”中的分位（≤ 当前值的比例），样本不足 minp 记空。"""
    arr = X.to_numpy(dtype=float)
    out = np.full(arr.shape, np.nan)
    for i in range(arr.shape[0]):
        h = arr[: i + 1]
        cur = arr[i]
        n = np.sum(~np.isnan(h), axis=0)
        le = np.nansum(h <= cur, axis=0)
        ok = (n >= minp) & ~np.isnan(cur)
        out[i] = np.where(ok, le / np.maximum(n, 1), np.nan)
    return pd.DataFrame(out, index=X.index, columns=X.columns)


def _panels(con, codes: list[str] | None = None):
    pb = con.execute(f"""
        select code, month_end, case when pb > 0 then pb end as pb, mv from (  -- 负 PB 不进历史分位，市值照用
          select *, row_number() over (partition by code, month_end order by (pb is null), {PB_RANK}, snap_date desc) rn
          from pbroe_pb) where rn = 1""").df()
    if codes is not None:
        pb = pb[pb["code"].isin(codes)]
    PB = pb.pivot(index="month_end", columns="code", values="pb").sort_index()
    MV = pb.pivot(index="month_end", columns="code", values="mv").sort_index()
    PB.index = pd.to_datetime(PB.index)
    MV.index = pd.to_datetime(MV.index)
    cols = PB.columns

    fh = con.execute("select code, period, np, eq from pbroe_fin").df()
    fl = con.execute("""select code, period, item, value from fin_latest
                        where item in ('net_profit_parent','equity_parent')""").df()
    fh = fh[fh["code"].isin(cols)]
    fl = fl[fl["code"].isin(cols)]
    q_index = pd.date_range("2009-03-31", pd.Timestamp.today() + pd.offsets.QuarterEnd(0), freq="QE")

    def piv(df, col):
        if df.empty:
            return pd.DataFrame(index=q_index, columns=cols, dtype=float)
        w = df.pivot_table(index="period", columns="code", values=col, aggfunc="first")
        w.index = pd.to_datetime(w.index)
        return w.reindex(index=q_index, columns=cols).astype(float)

    fl_np = fl[fl["item"] == "net_profit_parent"].rename(columns={"value": "np"})
    fl_eq = fl[fl["item"] == "equity_parent"].rename(columns={"value": "eq"})
    NP = piv(fh, "np").combine_first(piv(fl_np, "np"))     # 补数优先（与回测一致），之后的报告期用主库
    EQ = piv(fh, "eq").combine_first(piv(fl_eq, "eq"))
    # 单季化 → TTM
    SQ = NP.copy()
    prev = NP.shift(1)
    not_q1 = NP.index.month != 3
    SQ.loc[not_q1] = (NP - prev).loc[not_q1]
    TTM = SQ.rolling(4, min_periods=4).sum()
    EQA = EQ.rolling(5, min_periods=2).mean()
    ROEq = (TTM / EQA).where(EQA > 0)
    # 外部权益变动（近 4 季）= (期末归母净资产 − 4 季前 − TTM 归母净利) ÷ 4 季前；
    # 常规分红为负，增发为正，特别分红/大额回购为大的负值。常态 = 前 1/2/3 年同口径值的中位数。
    eq4 = EQ.shift(4)
    EXTq = ((EQ - eq4 - TTM) / eq4).where(eq4 > 0)
    stack = np.stack([EXTq.shift(k).to_numpy(dtype=float) for k in (4, 8, 12)])
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            base = np.nanmedian(stack, axis=0)
    BASEq = pd.DataFrame(base, index=EXTq.index, columns=EXTq.columns)
    per = [period_for_month(m) for m in PB.index]

    def to_month(q):
        x = q.reindex(per)
        x.index = PB.index
        return x
    return PB, MV, to_month(ROEq), to_month(TTM), to_month(EXTq), to_month(BASEq)


def _cyc_panels(con, cols, months: pd.DatetimeIndex):
    """资本周期面板：(公司扩张率·月度, 资本开支TTM·季度, 季度索引)。补数表优先，之后的报告期用主库 fin_latest。"""
    q_index = pd.date_range("2009-03-31", pd.Timestamp.today() + pd.offsets.QuarterEnd(0), freq="QE")
    try:
        fh = con.execute("select code, period, capex, fa, cip from pbroe_cyc").df()
    except Exception:
        fh = pd.DataFrame(columns=["code", "period", "capex", "fa", "cip"])
    fl = con.execute("""select code, period, item, value from fin_latest
                        where item in ('capex','fixed_assets_total','cip')""").df()
    fh = fh[fh["code"].isin(cols)]
    fl = fl[fl["code"].isin(cols)]

    def piv(df, col):
        if df.empty:
            return pd.DataFrame(index=q_index, columns=cols, dtype=float)
        w = df.pivot_table(index="period", columns="code", values=col, aggfunc="first")
        w.index = pd.to_datetime(w.index)
        return w.reindex(index=q_index, columns=cols).astype(float)

    m = {"capex": "capex", "fixed_assets_total": "fa", "cip": "cip"}
    P = {v: piv(fh, v).combine_first(piv(fl[fl["item"] == k].rename(columns={"value": v}), v)) for k, v in m.items()}
    # 资本开支（年初至今累计）→ TTM：年报期 = 全年；其余 = 本期累计 + 上年全年 − 上年同期累计
    CX = P["capex"]
    is_fy = CX.index.month == 12
    fy = CX.copy()
    fy.loc[~is_fy] = np.nan
    fy_prev = fy.shift(1).ffill(limit=3)                                   # 上一个年报
    CAP = CX + fy_prev - CX.shift(4)
    CAP.loc[is_fy] = CX.loc[is_fy]
    # 公司扩张率：固定资产+在建工程（在建工程缺失按 0；固定资产缺失则不算）
    FC = P["fa"] + P["cip"].fillna(0)
    FC = FC.where(P["fa"].notna())
    AG = (FC / FC.shift(4) - 1).where(FC.shift(4) > 0)
    per = [period_for_month(x) for x in months]
    AGm = AG.reindex(per)
    AGm.index = months
    return AGm, CAP, q_index


def _l2_lookup(univ: pd.DataFrame):
    """申万二级：按时点取最近一次有二级行业的快照（日常快照不含二级，沿用最近的补数快照）。"""
    if "sw_l2" not in univ.columns:
        return lambda when: pd.Series(dtype=object)
    L = univ[univ["sw_l2"].notna() & ~univ["sw_l2"].isin(["", "（无）"])].sort_values("snap_date")

    def at(when):
        a = L[L["snap_date"] <= when].groupby("code")["sw_l2"].last()
        b = L[L["snap_date"] > when].groupby("code")["sw_l2"].first()
        return a.combine_first(b)
    return at


def _universe_at(univ: pd.DataFrame, when: pd.Timestamp) -> pd.DataFrame:
    """when 时点的证券池：最近一次（≤when）快照；快照里没有的代码用其后第一次快照补行业（仅历史段）。"""
    a = univ[univ["snap_date"] <= when]
    if a.empty:
        first = univ["snap_date"].min()
        return univ[univ["snap_date"] == first].drop_duplicates("code").set_index("code")
    cur = a[a["snap_date"] == a["snap_date"].max()].drop_duplicates("code").set_index("code")
    later = univ[univ["snap_date"] > when]
    if not later.empty:
        nxt = later[later["snap_date"] == later["snap_date"].min()].drop_duplicates("code").set_index("code")
        add = nxt.loc[nxt.index.difference(cur.index)].copy()
        add["is_st"] = False
        cur = pd.concat([cur, add])
    return cur


def compute(con, p) -> dict:
    """返回 {'ok', 'msg', 'sel'(历次入选长表), 'funnel', 'live'(实时监测), 'last_formation'}。"""
    ensure(con)
    if not has_history(con):
        return {"ok": False, "msg": "尚未补历史数据：在“财务筛选 → PB-ROE双低”点“补历史数据”"}
    inds = industries(p)
    mv_min = float(p["rev_mv_min"])
    th = float(p["rev_pct_max"])
    minp = int(p["rev_min_months"])
    up_min = float(p["rev_roe_up_min"])
    y0 = int(p["rev_start_year"])

    univ = con.execute("select snap_date, code, name, sw_l1, sw_l2, is_st, source from pbroe_univ").df()
    univ["snap_date"] = pd.to_datetime(univ["snap_date"])
    cons_codes = sorted(set(univ.loc[in_inds(univ["sw_l1"], inds), "code"]))
    PB, MV, ROE, TTM, EXT, BASE = _panels(con, cons_codes)
    # 资本周期（启用时作为 B/C 分组依据；未启用但已补数时只作参考列）
    cyc = cycle_on(p)
    exp_thr = float(p.get("rev_cycle_expand", 0.15) or 0.15)
    k_years = max(1, int(p.get("rev_cycle_years", 2) or 2))
    min_firms = max(1, int(p.get("rev_cycle_min_firms", 5) or 5))
    AGm, CAP, q_index = _cyc_panels(con, PB.columns, PB.index)
    try:   # 只有补过资本周期历史数据（pbroe_cyc）才算“有数据”，主库零散的资本开支不触发参考列
        has_cyc = bool(con.execute("select count(*) from pbroe_cyc").fetchone()[0])
    except Exception:
        has_cyc = False
    l2_at = _l2_lookup(univ)
    qpos = {q: i for i, q in enumerate(q_index)}
    cap_thr = float(p.get("rev_cap_chg", 0.20) or 0)
    if cap_thr > 0:
        FLAG = (EXT.abs() > cap_thr) & (((EXT - BASE).abs() > cap_thr) | BASE.isna())
    else:
        FLAG = EXT.notna() & False
    PBp = _pct_hist(PB, minp)
    ROEp = _pct_hist(ROE, minp)
    months = PB.index
    last_m = months.max()
    names = con.execute("select code, name from security").df().set_index("code")["name"]
    snap = con.execute("select month_end, max(snap_date) from pbroe_pb where pb is not null group by 1").fetchall()
    snap = {pd.Timestamp(a): b for a, b in snap}

    # 调仓日：4/8/10 月末；若该月无 PB（当月没更新过），顺延到其后两个月内第一个有数据的月份
    targets = [pd.Timestamp(month_end(dt.date(y, m, 1))) for y in range(y0, last_m.year + 1) for m in (4, 8, 10)]
    targets = [t for t in targets if t <= last_m + pd.Timedelta(days=1)]
    plan = []
    for t in targets:
        cand = months[(months >= t - pd.Timedelta(days=3)) & (months <= t + pd.Timedelta(days=65))]
        if len(cand):
            plan.append((t, cand.min()))

    ind_cache = {}

    def ind_growth(members, q):
        """同口径行业资本开支同比：[近1年, 前1年, …]（共 k_years 个），以及每期有效公司数的最小值。"""
        i = qpos.get(q)
        if i is None or not members:
            return [np.nan] * k_years, 0
        gs, nmin = [], 10 ** 9
        for k in range(k_years):
            a_i, b_i = i - 4 * k, i - 4 * (k + 1)
            if b_i < 0:
                gs.append(np.nan)
                nmin = 0
                continue
            a = CAP.iloc[a_i][members]
            b = CAP.iloc[b_i][members]
            ok = a.notna() & b.notna()
            n = int(ok.sum())
            nmin = min(nmin, n)
            sb = b[ok].sum()
            gs.append(a[ok].sum() / sb - 1 if n and sb > 0 else np.nan)
        return gs, nmin

    def industry_cycle(e, u_all, codes):
        """返回 {code: (行业名, [近1年, 前1年…])}；二级行业公司数不足时退回一级。"""
        q = period_for_month(e)
        l2 = l2_at(e)
        cols = set(CAP.columns)
        mem = u_all[u_all.index.isin(cols)].copy()
        mem["l2"] = mem.index.map(l2)
        out = {}
        for c in codes:
            if c not in mem.index:
                out[c] = ("", [np.nan] * k_years)
                continue
            res = None
            for lvl, key in (("l2", mem.at[c, "l2"]), ("sw_l1", mem.at[c, "sw_l1"])):
                if key is None or (isinstance(key, float) and np.isnan(key)) or key in ("", "（无）"):
                    continue
                ck = (e, lvl, key)
                if ck not in ind_cache:
                    ind_cache[ck] = ind_growth(list(mem.index[mem[lvl] == key]), q)
                gs, n = ind_cache[ck]
                if n >= min_firms:
                    res = (key if lvl == "l2" else f"{key}（一级）", gs)
                    break
            out[c] = res or ("", [np.nan] * k_years)
        return out

    def stage_of(g, gs):
        if pd.notna(g) and g > exp_thr:
            return STAGE_EXP
        if pd.isna(g) or any(pd.isna(x) for x in gs):
            return STAGE_NA
        return STAGE_CLR if all(x < 0 for x in gs) else STAGE_NO

    def evaluate(t, e, prev_e, label):
        u_all = _universe_at(univ, e)
        u = u_all[in_inds(u_all["sw_l1"], inds) & ~u_all["is_st"].fillna(False).astype(bool)]
        codes = [c for c in u.index if c in PB.columns]
        mv = MV.loc[e, codes]
        pbv = PB.loc[e, codes]
        roe = ROE.loc[e, codes]
        cand = (mv >= mv_min) & (pbv > 0)
        cov = float(roe[cand].notna().mean()) if cand.any() else 0.0
        ok = cand & roe.notna()
        U = ok[ok].index
        sd = snap.get(e)
        snap_ok = sd is not None and (pd.Timestamp(sd) >= t - pd.Timedelta(days=4) or e > t)
        pp, rp = PBp.loc[e, U], ROEp.loc[e, U]
        roe_prev = ROE.loc[prev_e, U] if prev_e is not None else pd.Series(np.nan, index=U)
        d_roe = roe.loc[U] - roe_prev
        dl = (pp <= th) & (rp <= th)
        # 资本变动：本期或上一调仓期（ROE 对比基准）落在资本变动窗口内 → PB、ROE 口径失真，不算双低
        f_now = FLAG.loc[e, U].fillna(False).astype(bool)
        f_prev = (FLAG.loc[prev_e, U].fillna(False).astype(bool) if prev_e is not None
                  else pd.Series(False, index=U))
        flagged = f_now | f_prev
        n_cap = int((dl & flagged).sum())
        dl = dl & ~flagged
        # 资本周期阶段（只对双低股票计算）
        dl_codes = list(dl[dl].index)
        use_cyc = cyc or has_cyc
        icyc = industry_cycle(e, u_all, dl_codes) if use_cyc else {}
        stage, ag = {}, {}
        for c in (dl_codes if use_cyc else []):
            g = AGm.at[e, c] if c in AGm.columns else np.nan
            ag[c] = g
            stage[c] = stage_of(g, icyc[c][1]) if c in icyc else STAGE_NA
        st = pd.Series(stage, dtype=object).reindex(U)
        cyc_cov = (float(np.mean([s_ != STAGE_NA for s_ in stage.values()])) if stage else 1.0)
        n_cyc = 0
        if cyc:
            expand = st.eq(STAGE_EXP).fillna(False).astype(bool)
            n_cyc = int((dl & expand).sum())
            dl = dl & ~expand
            is_b = dl & st.eq(STAGE_CLR).fillna(False).astype(bool)
            gb, gc = GROUP_B_CYC, GROUP_C_CYC
        else:
            is_b = dl & (d_roe > up_min)
            gb, gc = GROUP_B, GROUP_C
        is_c = dl & ~is_b
        funnel = {"调仓日": t.date(), "取值月": e.date(), "类型": label, "样本池": len(U),
                  "历史≥N月": int((pp.notna() & rp.notna()).sum()), "PB低分位": int((pp <= th).sum()),
                  "ROE低分位": int((rp <= th).sum()), "资本变动剔除": n_cap, "资本周期剔除": n_cyc,
                  "双低": int(dl.sum()), "B组": int(is_b.sum()), "C组": int(is_c.sum()), "ROE覆盖率": cov,
                  "资本周期覆盖率": cyc_cov if (cyc or has_cyc) else np.nan, "快照日": sd,
                  "可建档": bool(cov >= ARCHIVE_MIN_COV and snap_ok and (not cyc or cyc_cov >= ARCHIVE_MIN_COV))}
        rows = []
        for grp, mask in ((gb, is_b), (gc, is_c)):
            for c in mask[mask].index:
                rows.append({"调仓日": t.date(), "取值月": e.date(), "类型": label, "组别": grp, "code": c,
                             "name": names.get(c, u.at[c, "name"] if c in u.index else ""),
                             "sw_l1": u.at[c, "sw_l1"], "总市值": mv[c], "PB": pbv[c], "PB分位": pp[c],
                             "ROE_TTM": roe[c], "上期ROE": roe_prev.get(c, np.nan), "ROE变化": d_roe.get(c, np.nan),
                             "ROE分位": rp[c], "TTM归母净利": TTM.at[e, c],
                             "报告期": period_for_month(e).date(), "外部权益变动": EXT.at[e, c],
                             "资产扩张率": ag.get(c, np.nan), "行业": icyc.get(c, ("",))[0],
                             "行业资本开支同比": (icyc[c][1][0] if c in icyc else np.nan),
                             "行业资本开支同比_前1年": (icyc[c][1][1] if c in icyc and k_years > 1 else np.nan),
                             "资本周期阶段": stage.get(c, "")})
        return rows, funnel

    sel, fun = [], []
    prev_e = None
    for i, (t, e) in enumerate(plan):
        pe = prev_e if prev_e is not None else (months[months <= e - pd.DateOffset(months=6)].max()
                                                 if (months <= e - pd.DateOffset(months=6)).any() else None)
        r, f = evaluate(t, e, pe, "调仓" if e == t or abs((e - t).days) <= 3 else f"调仓（顺延至{e:%Y-%m}）")
        sel += r
        fun.append(f)
        prev_e = e
    live = pd.DataFrame()
    last_e = plan[-1][1] if plan else None
    live_snap = None
    if last_e is not None and last_m > last_e:
        # 实时监测：与“上一份财报对应的月份”比较 ROE（两次调仓之间 ROE 不变，不能和最近调仓日比）
        cur_per = period_for_month(last_m)
        prior = [m for m in months if m < last_m and period_for_month(m) != cur_per]
        prev_live = max(prior) if prior else last_e
        r, f = evaluate(last_m, last_m, prev_live, "实时监测（非调仓日）")
        live = pd.DataFrame(r)
        fun.append(f)
        live_snap = con.execute("select max(snap_date) from pbroe_pb where month_end=?",
                                [last_m.date()]).fetchone()[0]
    sel = pd.DataFrame(sel)
    if not sel.empty:
        sel = sel.sort_values(["调仓日", "组别", "PB分位"], ascending=[False, True, True])
    return {"ok": True, "msg": "", "sel": sel, "funnel": pd.DataFrame(fun), "live": live,
            "last_formation": plan[-1][0].date() if plan else None, "last_month": last_m.date(),
            "live_snap": live_snap, "rule": RULE_CYC if cyc else RULE_ROE, "has_cyc": has_cyc,
            "params": {"行业": "全部申万一级行业" if inds is None else "、".join(inds), "市值下限(亿)": mv_min,
                       "分位阈值": th, "最少月数": minp, "ROE回升门槛": up_min, "资本变动阈值": cap_thr,
                       "资本周期": cyc, "扩张阈值": exp_thr, "出清年数": k_years, "行业最少公司数": min_firms}}


# ================================================================ 留档与调仓变动
ARCH_COLS = {"调仓日": "formation", "组别": "grp", "code": "code", "name": "name", "sw_l1": "sw_l1", "总市值": "mv",
             "PB": "pb", "PB分位": "pb_pct", "ROE_TTM": "roe", "上期ROE": "roe_prev", "ROE变化": "d_roe",
             "ROE分位": "roe_pct", "TTM归母净利": "ttm_np", "报告期": "period", "取值月": "eval_month",
             "外部权益变动": "ext", "资产扩张率": "asset_g", "行业": "ind_name", "行业资本开支同比": "ind_g1",
             "行业资本开支同比_前1年": "ind_g2", "资本周期阶段": "cyc_stage"}


def archive(con, rv) -> dict:
    """把数据已齐全、尚未建档的调仓期写入档案（每期只写一次，之后不再改动）。返回 {'new': [调仓日…], 'initial': bool}。"""
    if not rv.get("ok"):
        return {"new": [], "initial": False}
    ensure(con)
    done = {r[0] for r in con.execute("select formation from pbroe_archive_log").fetchall()}
    initial = not done
    fun = rv["funnel"]
    fun = fun[fun["类型"].str.startswith("调仓")].sort_values("调仓日")
    sel = rv["sel"]
    now = dt.datetime.now()
    new = []
    for _, f in fun.iterrows():
        t = f["调仓日"]
        if t in done or not f["可建档"]:
            continue
        rows = sel[sel["调仓日"] == t] if len(sel) else sel
        if len(rows):
            a = rows[[c for c in ARCH_COLS if c in rows.columns]].rename(columns=ARCH_COLS).assign(archived_at=now)
            db.upsert_df(con, "pbroe_archive", a, ["formation", "code"])
        log = pd.DataFrame([{"formation": t, "eval_month": f["取值月"], "n_pool": int(f["样本池"]),
                             "n_b": int(f["B组"]), "n_c": int(f["C组"]), "roe_coverage": float(f["ROE覆盖率"]),
                             "snap_date": f["快照日"], "mode": "首次建档（按当时可得数据回溯）" if initial else "实时建档",
                             "archived_at": now, "rule": rv.get("rule", RULE_ROE)}])
        db.upsert_df(con, "pbroe_archive_log", log, ["formation"])
        new.append(t)
    return {"new": new, "initial": initial}


def load_archive(con) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(档案名单, 建档记录)；列名与 compute() 的 sel 一致，另加 建档时间/建档方式。"""
    if not _tables_exist(con) or not con.execute(
            "select count(*) from information_schema.tables where table_name='pbroe_archive_log'").fetchone()[0]:
        return pd.DataFrame(), pd.DataFrame()
    a = con.execute("select * from pbroe_archive").df()
    lg = con.execute("select * from pbroe_archive_log order by formation").df()
    for c in ("formation", "period", "eval_month"):
        if c in a:
            a[c] = pd.to_datetime(a[c]).dt.date
    for c in ("formation", "eval_month", "snap_date"):
        if c in lg:
            lg[c] = pd.to_datetime(lg[c]).dt.date
    a = a.rename(columns={v: k for k, v in ARCH_COLS.items()})
    if "rule" not in lg:
        lg["rule"] = None
    lg["rule"] = lg["rule"].fillna(RULE_ROE)
    a = a.merge(lg[["formation", "mode", "rule"]].rename(columns={"formation": "调仓日", "mode": "建档方式",
                                                                  "rule": "建档规则"}),
                on="调仓日", how="left").rename(columns={"archived_at": "建档时间"})
    a["类型"] = "调仓（已建档）"
    return a, lg


def changes(arch: pd.DataFrame, log: pd.DataFrame, t) -> dict:
    """调仓日 t 相对上一期（档案）的变动。返回 {'status': code→变动, 'removed': DataFrame, 'summary', 'text', 'prev'}。"""
    forms = list(log["formation"]) if len(log) else []
    if t not in forms:
        return {"status": {}, "removed": pd.DataFrame(), "summary": "", "text": "", "prev": None}
    i = forms.index(t)
    prev = forms[i - 1] if i > 0 else None
    cur = arch[arch["调仓日"] == t].set_index("code")
    pv = arch[arch["调仓日"] == prev].set_index("code") if prev else cur.iloc[0:0]
    nm = lambda c, df: f"{df.at[c, 'name']}" if c in df.index else c
    status = {}
    for c in cur.index:
        g = cur.at[c, "组别"]
        if c not in pv.index:
            status[c] = "新进"
        elif str(pv.at[c, "组别"])[0] == str(g)[0]:
            status[c] = "保留"
        else:
            status[c] = f"组间迁移（{pv.at[c, '组别'][0]}→{g[0]}）"
    removed = pv.loc[pv.index.difference(cur.index)].reset_index()
    if len(removed):
        removed["类型"] = "上期入选、本期剔除"
        removed["变动"] = "剔除"
    lines, parts = [], []
    for L in ("B", "C"):
        names_ = list(cur["组别"][cur["组别"].str[0] == L]) + list(pv["组别"][pv["组别"].str[0] == L])
        G = names_[0] if names_ else f"{L}组"
        gc = set(cur.index[cur["组别"].str[0] == L])
        gp = set(pv.index[pv["组别"].str[0] == L])
        add, drop, keep = sorted(gc - gp), sorted(gp - gc), sorted(gc & gp)
        parts.append(f"{G[0]}组{len(gc)}只（新进{len(add)}、剔除{len(drop)}）")
        lines.append(f"- **{G}**：{len(gc)} 只")
        lines.append(f"  - 新进 {len(add)}：{'、'.join(nm(c, cur) for c in add) or '无'}")
        lines.append(f"  - 剔除 {len(drop)}：{'、'.join(nm(c, pv) for c in drop) or '无'}")
        lines.append(f"  - 保留 {len(keep)}：{'、'.join(nm(c, cur) for c in keep) or '无'}")
    mig = [f"{nm(c, cur)}（{v[5:8]}）" for c, v in status.items() if v.startswith("组间迁移")]
    lines.append(f"- 组间迁移：{'、'.join(mig) or '无'}")
    gone = [nm(c, pv) for c in removed["code"]] if len(removed) else []
    summary = "｜".join(parts) + (f"｜退出双低 {len(gone)}" if prev else "")
    head = f"## PB-ROE选股调仓 {t}（对比上期 {prev}）" if prev else f"## PB-ROE选股调仓 {t}（首期）"
    return {"status": status, "removed": removed, "summary": summary, "prev": prev,
            "text": "\n".join([head] + lines + ([f"- 退出双低（不再入选）：{'、'.join(gone)}"] if gone else []))}


def recheck(rv, arch: pd.DataFrame) -> dict:
    """当前数据重算的名单与档案是否一致：调仓日 → '一致' / '重算多出N、缺少M、换组K'。"""
    out = {}
    if not rv.get("ok") or arch.empty:
        return out
    sel = rv["sel"]
    cur_rule = rv.get("rule", RULE_ROE)
    for t, a in arch.groupby("调仓日"):
        ar = a["建档规则"].iloc[0] if "建档规则" in a else RULE_ROE
        if ar != cur_rule:
            out[t] = f"规则不同（档案按{ar}分组，当前为{cur_rule}）"
            continue
        r = sel[sel["调仓日"] == t]
        ga = dict(zip(a["code"], a["组别"].str[0]))
        gr = dict(zip(r["code"], r["组别"].str[0]))
        more = len(set(gr) - set(ga))
        less = len(set(ga) - set(gr))
        sw = sum(1 for c in set(ga) & set(gr) if ga[c] != gr[c])
        out[t] = "一致" if not (more or less or sw) else f"重算多出{more}、缺少{less}、换组{sw}"
    return out
