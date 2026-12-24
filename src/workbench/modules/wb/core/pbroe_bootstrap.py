"""PB-ROE选股的历史补数（iFinD 数据接口）。补完之后日常更新只走 Wind 取数表。

鉴权见 ifind_bootstrap.Client（用户环境变量 ifind_api_refresh_token，或 IFIND_TOKEN_FILE）。
可断点续跑：已补过的快照/月份/报告期会跳过，只补缺的代码；改了「PB-ROE选股-行业」后再跑一次即可补齐新行业。

补数内容（只覆盖「PB-ROE选股-行业」里的股票，约 1000 只）：
1. 证券池快照：2010 年起每年 5/31、11/30 的全部A股（含后来退市的）+ 当时的申万一级行业、是否 ST
2. 月末 PB（市净率(最新)，公告日口径）与总市值：2010-01 起每个月最后一个交易日
3. 季度归母净利润（累计）与归母净资产：2009Q1 起每个报告期
iFinD 基本面额度消耗约 90 万单元格（每周额度 500 万）。

参数「启用资本周期分组」= 是 时，再补（消费约 1000 只，约 25 万单元格；全行业约 5000 只，约 120 万）：
4. 各证券池快照的申万二级行业
5. 季度资本开支（购建固定资产等支付的现金，累计）、固定资产合计、在建工程合计：2009Q1 起每个报告期
"""
from __future__ import annotations

import datetime as dt
import time

import pandas as pd

from . import db, pbroe

ALL_A_BLOCK = "001005010"


def _got(w: pd.DataFrame, need: list[str], *cols: str) -> pd.DataFrame:
    """整批都没有数值时停下：存成空值的话，以后会当成已经补过。"""
    if len(need) >= 20 and not any(pd.to_numeric(w.get(c), errors="coerce").notna().any() for c in cols if c in w):
        raise RuntimeError(f"iFinD 没有返回数值（{len(need)} 只）")
    return w


def _month_end_trade_dates(cl, start_year: int, today: dt.date) -> list[dt.date]:
    d = cl.post("get_trade_dates", {
        "marketcode": "212001", "startdate": f"{start_year}-01-01", "enddate": today.strftime("%Y-%m-%d"),
        "functionpara": {"mode": "1", "dateType": "0", "period": "M", "periodnum": "-1", "dateFormat": "0"}})
    out = [dt.date.fromisoformat(x) for x in (d.get("tables") or {}).get("time") or []]
    # 当月未结束的不补（当月由日常更新写入）
    return sorted(x for x in out if (x.year, x.month) != (today.year, today.month))


def _report_periods(start_year: int, today: dt.date) -> list[dt.date]:
    from .wind import _latest_report_period
    last = _latest_report_period(today)
    out = []
    for y in range(start_year, today.year + 1):
        for m, d in ((3, 31), (6, 30), (9, 30), (12, 31)):
            p = dt.date(y, m, d)
            if p <= last:
                out.append(p)
    return out


def run(con, p, progress=print, deadline: float | None = None, start_year: int = 2010) -> dict:
    from .ifind_bootstrap import Client
    cl = Client()
    pbroe.ensure(con)
    today = dt.date.today()
    inds = pbroe.industries(p)
    stats = {"证券池快照": 0, "月末PB": 0, "报告期": 0, "未完成": False}
    if pbroe.cycle_on(p):
        stats.update({"二级行业快照": 0, "资本周期报告期": 0})

    def timeup():
        if deadline and time.time() > deadline:
            stats["未完成"] = True
            return True
        return False

    # ---------------------------------------------------------- 1 证券池快照
    snaps = [dt.date(y, m, d) for y in range(start_year, today.year + 1) for m, d in ((5, 31), (11, 30))
             if dt.date(y, m, d) < today]
    done = {r[0] for r in con.execute("select distinct snap_date from pbroe_univ where source='ifind'").fetchall()}
    for s in snaps:
        if s in done:
            continue
        if timeup():
            return stats
        progress(f"  · 证券池快照 {s}")
        d = cl.post("data_pool", {"reportname": "p03291",
                                  "functionpara": {"date": s.strftime("%Y%m%d"), "blockname": ALL_A_BLOCK,
                                                   "iv_type": "allcontract"},
                                  "outputpara": "p03291_f002,p03291_f004"})
        t = d["tables"][0]["table"]
        u = pd.DataFrame({"code": t["p03291_f002"], "name": t["p03291_f004"]})
        u = u[~u["code"].str.endswith(".BJ")].drop_duplicates("code")
        ind = cl.basic(u["code"].tolist(), [{"indicator": "ths_the_sw_industry_stock", "indiparams": ["1", s.isoformat()]}])
        u = u.merge(ind.rename(columns={"ths_the_sw_industry_stock": "sw_l1"}), on="code", how="left")
        u["is_st"] = u["name"].str.contains("ST", na=False)
        u = u.assign(snap_date=s, source="ifind", fetched_at=dt.datetime.now())[
            ["snap_date", "code", "name", "sw_l1", "is_st", "source", "fetched_at"]]
        db.upsert_df(con, "pbroe_univ", u, ["snap_date", "code", "source"])
        stats["证券池快照"] += 1

    univ = con.execute("select snap_date, code, sw_l1 from pbroe_univ where source='ifind'").df()
    univ["snap_date"] = pd.to_datetime(univ["snap_date"])
    cons = set(univ.loc[pbroe.in_inds(univ["sw_l1"], inds), "code"])
    asofs = sorted(univ["snap_date"].unique())
    by_asof = {a: set(univ.loc[univ["snap_date"] == a, "code"]) & cons for a in asofs}

    def active_codes(d: dt.date) -> list[str]:
        ts = pd.Timestamp(d)
        before = [a for a in asofs if a <= ts]
        after = [a for a in asofs if a > ts]
        s = set()
        if before:
            s |= by_asof[before[-1]]
        if after:
            s |= by_asof[after[0]]
        return sorted(s)

    # ---------------------------------------------------------- 2 月末 PB、总市值
    for d in _month_end_trade_dates(cl, start_year, today):
        me = pbroe.month_end(d)
        codes = active_codes(d)
        have = {r[0] for r in con.execute("select code from pbroe_pb where source='ifind' and month_end=?",
                                          [me]).fetchall()}
        need = [c for c in codes if c not in have]
        if not need:
            continue
        if timeup():
            return stats
        progress(f"  · 月末 PB {d}（{len(need)} 只）")
        ds = d.strftime("%Y-%m-%d")
        w = cl.basic(need, [{"indicator": "ths_pb_latest_stock", "indiparams": [ds, "101"]},
                            {"indicator": "ths_market_value_stock", "indiparams": [ds]}])
        _got(w, need, "ths_pb_latest_stock", "ths_market_value_stock")
        out = pd.DataFrame({"code": w["code"], "month_end": me, "snap_date": d,
                            "pb": pd.to_numeric(w.get("ths_pb_latest_stock"), errors="coerce"),
                            "mv": pd.to_numeric(w.get("ths_market_value_stock"), errors="coerce") / 1e8,
                            "source": "ifind", "fetched_at": dt.datetime.now()})
        db.upsert_df(con, "pbroe_pb", out, ["code", "month_end", "source"])
        stats["月末PB"] += 1

    # ---------------------------------------------------------- 3 季度归母净利、归母净资产
    all_codes = sorted(cons)
    for per in _report_periods(start_year - 1, today):
        have = {r[0] for r in con.execute("select code from pbroe_fin where source='ifind' and period=?",
                                          [per]).fetchall()}
        need = [c for c in all_codes if c not in have]
        if not need:
            continue
        if timeup():
            return stats
        progress(f"  · 报告期 {per}（{len(need)} 只）")
        ps = per.strftime("%Y%m%d")
        w = cl.basic(need, [{"indicator": "ths_np_atoopc_stock", "indiparams": [ps]},
                            {"indicator": "ths_total_equity_atoopc_stock", "indiparams": [ps, "1"]}])
        _got(w, need, "ths_np_atoopc_stock", "ths_total_equity_atoopc_stock")
        out = pd.DataFrame({"code": w["code"], "period": per,
                            "np": pd.to_numeric(w.get("ths_np_atoopc_stock"), errors="coerce") / 1e8,
                            "eq": pd.to_numeric(w.get("ths_total_equity_atoopc_stock"), errors="coerce") / 1e8,
                            "source": "ifind", "fetched_at": dt.datetime.now()})
        db.upsert_df(con, "pbroe_fin", out, ["code", "period", "source"])
        stats["报告期"] += 1
    # ---------------------------------------------------------- 4、5 资本周期（仅启用时）
    if pbroe.cycle_on(p):
        for s in sorted(univ["snap_date"].dt.date.unique()):
            need = [r[0] for r in con.execute(
                "select code from pbroe_univ where source='ifind' and snap_date=? and (sw_l2 is null or sw_l2='')",
                [s]).fetchall() if r[0] in cons]
            if not need:
                continue
            if timeup():
                return stats
            progress(f"  · 申万二级 {s}（{len(need)} 只）")
            w = cl.basic(need, [{"indicator": "ths_the_sw_industry_stock", "indiparams": ["2", s.isoformat()]}])
            m = pd.DataFrame({"code": w["code"], "sw_l2": w.get("ths_the_sw_industry_stock")})
            m["sw_l2"] = m["sw_l2"].fillna("").astype(str).str.strip().replace("-", "")
            if not (m["sw_l2"] != "").any():  # 整批都空多半是没取到：记成“（无）”就再也不取了
                if len(need) >= 20:
                    raise RuntimeError(f"iFinD 没有返回申万二级行业（{len(need)} 只）")
                continue
            m["sw_l2"] = m["sw_l2"].replace("", "（无）")
            con.register("_l2", m)
            con.execute("update pbroe_univ set sw_l2 = _l2.sw_l2 from _l2 "
                        "where pbroe_univ.code = _l2.code and pbroe_univ.snap_date = ? and pbroe_univ.source='ifind'", [s])
            con.unregister("_l2")
            stats["二级行业快照"] += 1
        for per in _report_periods(start_year - 1, today):
            have = {r[0] for r in con.execute("select code from pbroe_cyc where source='ifind' and period=?",
                                              [per]).fetchall()}
            need = [c for c in all_codes if c not in have]
            if not need:
                continue
            if timeup():
                return stats
            progress(f"  · 资本周期 报告期 {per}（{len(need)} 只）")
            ps = per.strftime("%Y%m%d")
            w = cl.basic(need, [{"indicator": "ths_cash_paid_for_assets_stock", "indiparams": [ps, "1"]},
                                {"indicator": "ths_fixed_asset_sum_stock", "indiparams": [ps, "1"]},
                                {"indicator": "ths_construction_in_process_sum_stock", "indiparams": [ps, "1"]}])
            _got(w, need, "ths_cash_paid_for_assets_stock", "ths_fixed_asset_sum_stock")
            num = lambda k: pd.to_numeric(w.get(k), errors="coerce") / 1e8
            out = pd.DataFrame({"code": w["code"], "period": per, "capex": num("ths_cash_paid_for_assets_stock"),
                                "fa": num("ths_fixed_asset_sum_stock"), "cip": num("ths_construction_in_process_sum_stock"),
                                "source": "ifind", "fetched_at": dt.datetime.now()})
            db.upsert_df(con, "pbroe_cyc", out, ["code", "period", "source"])
            stats["资本周期报告期"] += 1
    db.log(con, "PB-ROE补数-iFinD", f"快照{stats['证券池快照']}/月{stats['月末PB']}/期{stats['报告期']}",
           0, message=f"用量 {cl.cells_used}")
    stats["用量"] = cl.cells_used
    return stats
