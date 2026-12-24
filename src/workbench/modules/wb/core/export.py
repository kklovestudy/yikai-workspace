"""导出：把数据库里的数据按“人习惯的样子”导成 Excel（中文表头、宽表、一张表一个主题）。"""
from __future__ import annotations

import datetime as dt
import re

import pandas as pd
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import calc, paths
from .config import ITEMS, MKT_ITEMS, load_params

CN = {i.key: f"{i.cn}({i.unit})" for i in ITEMS}
CN.update({k: f"{cn}({u})" for k, cn, u, *_ in MKT_ITEMS})


# 同一天可能有几个来源，直接透视会取平均，所以先每项只留一个，优先 Wind
ONE = "qualify row_number() over (partition by code, trade_date, item order by (source <> 'wind'), fetched_at desc) = 1"


def _day(target: str) -> str:
    if target and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", target):
        raise SystemExit("日期请写成 2026-09-30 这样")
    return target


def _resolve(con, target: str) -> str:
    t = target.strip()
    r = con.execute("select code from security where code=? or name=? limit 1", [t.upper(), t]).fetchone()
    if not r:
        raise SystemExit(f"找不到证券：{target}")
    return r[0]


def _write(sheets: dict, name: str):
    out = paths.EXPORTS / f"{paths.file_name(name)}_{dt.datetime.now():%Y%m%d_%H%M}.xlsx"
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        for title, df in sheets.items():
            df.to_excel(xw, sheet_name=title[:31], index=False)
            ws = xw.sheets[title[:31]]
            for j, c in enumerate(df.columns, 1):
                ws.column_dimensions[get_column_letter(j)].width = max(10, min(28, len(str(c)) * 2))
                cell = ws.cell(1, j)
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F3864")
            ws.freeze_panes = "B2"
            ws.auto_filter.ref = ws.dimensions
    return out


def run(con, what: str, target: str = "", start: str = "2018-01-01"):
    if what == "个股":
        code = _resolve(con, target)
        name = con.execute("select name from security where code=?", [code]).fetchone()[0]
        f = con.execute("select period, item, value, source from fin_latest where code=? and period>=? order by period",
                        [code, start]).df()
        w = f.pivot_table(index="item", columns="period", values="value").rename(index=CN)
        w.columns = [pd.Timestamp(c).strftime("%Y-%m-%d") for c in w.columns]
        w = w.reset_index().rename(columns={"item": "科目"})
        fw = calc.fin_wide(con, since=int(start[:4]))
        sq = calc.single_quarter(fw[fw["code"] == code])
        sq = sq.drop(columns=["code", "year", "q"]).set_index("period").T.rename(index=CN)
        sq.columns = [f"{c.year}Q{c.month // 3}" for c in sq.columns]
        sq = sq.reset_index().rename(columns={"index": "单季科目"})
        cons = con.execute("""select asof_date 预期截止日, fiscal_year 预测年度, item 指标, value 值, source 来源
                              from cons_snap where code=? order by asof_date, fiscal_year""", [code]).df()
        mk = con.execute("""select trade_date 日期, item 指标, value 值, source 来源 from mkt_snap where code=? """ + ONE + """
                            order by trade_date""", [code]).df()
        mk = mk.pivot_table(index="日期", columns="指标", values="值").rename(columns=CN).reset_index()
        return _write({"报告期累计值": w, "单季值": sq, "一致预期快照": cons, "行情快照": mk}, f"{code}_{name}")
    if what == "财务截面":
        period = _day(target) or con.execute("select max(period) from fin_latest where item='net_profit_parent'").fetchone()[0]
        f = con.execute("""select f.code, s.name, s.sw_l1, f.item, f.value from fin_latest f
                           left join security s using(code) where f.period=?""", [period]).df()
        w = f.pivot_table(index=["code", "name", "sw_l1"], columns="item", values="value").rename(columns=CN).reset_index()
        w = w.rename(columns={"code": "代码", "name": "名称", "sw_l1": "申万一级"})
        if w.empty:
            raise SystemExit(f"库里没有 {period} 的财务数据")
        return _write({f"报告期{period}": w}, f"财务截面_{period}")
    if what == "一致预期":
        q = """select c.code 代码, s.name 名称, asof_date 预期截止日, fiscal_year 预测年度,
                      max(case when item='np_mean' then value end) "一致预期归母净利(亿元)",
                      max(case when item='np_std' then value end) "预测标准差(亿元)", source 来源
               from cons_snap c left join security s using(code) where asof_date>=? {flt}
               group by all order by 代码, 预期截止日, 预测年度"""
        if target:
            code = _resolve(con, target)
            df = con.execute(q.format(flt="and c.code=?"), [start, code]).df()
        else:
            df = con.execute(q.format(flt=""), [start]).df()
        return _write({"一致预期快照": df}, f"一致预期_{target or '全市场'}")
    if what == "行情":
        d = _day(target) or con.execute("select max(trade_date) from mkt_snap").fetchone()[0]
        df = con.execute("""select m.code, s.name, m.item, m.value from
                            (select * from mkt_snap where trade_date=? """ + ONE + """) m
                            left join security s using(code)""", [d]).df()
        if df.empty:
            raise SystemExit(f"库里没有 {d} 的行情")
        w = df.pivot_table(index=["code", "name"], columns="item", values="value").rename(columns=CN).reset_index()
        return _write({f"行情{d}": w.rename(columns={"code": "代码", "name": "名称"})}, f"行情_{d}")
    if what == "全部指标":
        m = calc.master(con, load_params())["master"]
        m = m.drop(columns=[c for c in m.columns if c.startswith(("np_mean_", "np_std_", "mode_"))])
        return _write({"全部指标": m}, "全部指标")
    if what == "筹码结构":
        from . import chip
        r = chip.summary(con, load_params())
        if not r.get("ok"):
            raise SystemExit(r.get("msg"))
        st = r["series"].copy()
        st["period"] = pd.to_datetime(st["period"]).dt.date
        wide = st.pivot_table(index=["company", "period"], columns="category", values="pct_total").reset_index()
        names = r["overview"].set_index("code")["name"]
        wide.insert(1, "名称", wide["company"].map(names))
        h = con.execute("""select code 代码, period 报告期, rank 名次, holder 股东, category 资金性质, pct_total "占总股本%",
                                  shares 持股数, mv 持股市值, status 增减持 from chip_holder order by 代码, 报告期, 名次""").df()
        sb = con.execute("""select hk_code 港股代码, trade_date 日期, shares 南向持股数, pct_issued "占已发行股份%" from chip_south
                            order by 港股代码, 日期""").df()
        return _write({"主导与边际": r["overview"], "季度结构(占总股本%)": wide.rename(columns={"company": "代码", "period": "季末"}),
                       "前十大流通股东": h, "南向持股": sb}, "筹码结构")
    if what in (paths.TEMPLATE_DAILY.stem, paths.TEMPLATE_FIN.stem):  # 空表，刷新后才有数；文件名固定，拿来就能登记
        from . import wind
        return wind.make_template(con, None, load_params(), out=paths.EXPORTS / f"{what}.xlsx")
    raise SystemExit(f"未知导出类型 {what}")
