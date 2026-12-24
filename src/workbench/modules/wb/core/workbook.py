"""生成《工作台.xlsx》（工作台根目录）——给人看的主界面。

页签：首页｜低估筛选｜兑现型筛选｜叙事反算｜季报跟踪｜个股档案｜行业汇总｜兑现率明细｜数据字典
个股档案用公式联动隐藏数据页：在黄色格输入代码或简称，整页自动切换。
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import calc, paths, pbroe
from .config import ITEMS

NAVY = "1F3864"
F_HEAD = PatternFill("solid", fgColor=NAVY)
F_SUB = PatternFill("solid", fgColor="D9E1F2")
F_IN = PatternFill("solid", fgColor="FFF2CC")
F_OK = PatternFill("solid", fgColor="E2EFDA")
FONT_H = Font(bold=True, color="FFFFFF")
FONT_T = Font(bold=True, size=16, color=NAVY)
FONT_S = Font(bold=True, size=11, color=NAVY)
FONT_NOTE = Font(italic=True, size=9, color="7F7F7F")
THIN = Side(style="thin", color="D9D9D9")

# 数字格式
YI = '#,##0.0;[Red]-#,##0.0'           # 亿元
X2 = '0.00"x";[Red]-0.00"x"'           # 倍数
PCT = '0.0%;[Red]-0.0%'
NUM2 = '0.00;[Red]-0.00'
DATE = 'yyyy-mm-dd'
INT = '0'
TEXT = '@'


def _v(x):
    if x is None:
        return None
    if isinstance(x, (np.bool_, bool)):
        return "✓" if bool(x) else ""
    if isinstance(x, (np.floating, float)):
        return None if not np.isfinite(x) else float(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, np.datetime64):
        if np.isnat(x):
            return None
        x = pd.Timestamp(x)
    if isinstance(x, pd.Timestamp):
        return None if pd.isna(x) else x.date()
    if x is pd.NaT:
        return None
    if isinstance(x, float) and not np.isfinite(x):
        return None
    return x


class Sheet:
    """写一张带格式的表（write-only 模式）。"""

    def __init__(self, wb, title, tab_color=None):
        self.ws = wb.create_sheet(title)
        if tab_color:
            self.ws.sheet_properties.tabColor = tab_color

    def cell(self, v, font=None, fill=None, fmt=None, align=None):
        c = WriteOnlyCell(self.ws, value=_v(v))
        if font:
            c.font = font
        if fill:
            c.fill = fill
        if fmt:
            c.number_format = fmt
        if align:
            c.alignment = align
        return c

    def table(self, df: pd.DataFrame, spec, title, note="", widths=None, cond=None):
        """spec: [(表头, 列名, 格式, 宽度)]"""
        ws = self.ws
        _TABLES[ws.title] = df
        ncol = len(spec)
        ws.freeze_panes = "C4"
        for j, (_, _, _, w) in enumerate(spec, 1):
            ws.column_dimensions[get_column_letter(j)].width = w
        ws.append([self.cell(title, font=FONT_T)])
        ws.append([self.cell(note, font=FONT_NOTE)])
        hdr = [self.cell(h, font=FONT_H, fill=F_HEAD,
                         align=Alignment(wrap_text=True, vertical="center", horizontal="center")) for h, *_ in spec]
        ws.append(hdr)
        ws.row_dimensions[3].height = 36
        cols = [df[c] if (c in df.columns) else pd.Series([None] * len(df), index=df.index) for _, c, _, _ in spec]
        fmts = [f for _, _, f, _ in spec]
        arrays = [c.to_numpy() for c in cols]
        for i in range(len(df)):
            ws.append([self.cell(a[i], fmt=f) for a, f in zip(arrays, fmts)])
        last = 3 + len(df)
        ws.auto_filter.ref = f"A3:{get_column_letter(ncol)}{max(last, 4)}"
        for colname, rule in (cond or []):
            j = next(k for k, s in enumerate(spec, 1) if s[0] == colname)
            L = get_column_letter(j)
            ws.conditional_formatting.add(f"{L}4:{L}{last}", rule)
        return last


def _scale3(lo="F8696B", mid="FFEB84", hi="63BE7B"):
    return ColorScaleRule(start_type="percentile", start_value=5, start_color=lo, mid_type="percentile",
                          mid_value=50, mid_color=mid, end_type="percentile", end_value=95, end_color=hi)


# 每张表格页写入时的 DataFrame（页名 → df），供 parquet_export 原样输出；不影响 Excel
_TABLES: dict = {}

TICK = CellIsRule(operator="equal", formula=['"✓"'], fill=F_OK, font=Font(bold=True, color="375623"))


# ================================================================ 主入口
def build(con, p, out=None) -> dict:
    out = out or paths.WORKBENCH
    _TABLES.clear()
    res = calc.master(con, p)
    m, meta = res["master"], res["meta"]
    rd = res["real_detail"]
    y1, y2, y3 = meta["years"]
    base = meta["base"]
    fin_period = con.execute("""select max(period) from fin_latest where item='net_profit_parent'
                                and period <= current_date""").fetchone()[0]
    fin_cov = con.execute("select count(distinct code) from fin_latest where item='net_profit_parent' and period=?",
                          [fin_period]).fetchone()[0]
    qt = calc.quarterly_tracking(con, p)
    ind = calc.industry_summary(m, meta["haircut"])
    try:
        rev = pbroe.compute(con, p)
    except Exception as e:  # PB-ROE选股出错不影响工作台其他页
        rev = {"ok": False, "msg": f"计算出错：{e}"}
    _reversal_archive(con, rev)
    rv_t = rev.get("latest_arch")
    rv_last = rev["arch"][rev["arch"]["调仓日"] == rv_t] if rv_t else pd.DataFrame()
    rv_nb = int((rv_last["组别"].str[0] == "B").sum()) if len(rv_last) else 0
    rv_nc = int((rv_last["组别"].str[0] == "C").sum()) if len(rv_last) else 0
    _al = rev.get("alog", pd.DataFrame())
    rv_cyc = (len(_al) and "rule" in _al and _al["rule"].iloc[-1] == pbroe.RULE_CYC)   # 按最近一期档案的规则描述
    rv_scope = "全行业" if str(rev.get("params", {}).get("行业", "")).startswith("全部") else "消费"

    m = m.sort_values("market_cap", ascending=False)
    scr = m[m["纳入筛选"]].copy()
    try:
        from . import chip
        chip_r = chip.summary(con, p)
    except Exception as e:  # 筹码结构出错不影响工作台其他页
        chip_r = {"ok": False, "msg": f"计算出错：{e}"}
    if chip_r.get("ok"):
        _ov = chip_r["overview"]
        _dom = _ov["主导资金"].value_counts()
        _mg = _ov[_ov["边际资金"].isin(["保险", "公募", "ETF", "外资", "南向"])]
        _mg = (_mg["边际资金"] + _mg["边际方向"].map({"增持": "↑", "减持": "↓"})).value_counts()
        chip_line = ("主导：" + " ".join(f"{k}{int(v)}" for k, v in _dom.items()),
                     "边际：" + " ".join(f"{k}{int(v)}" for k, v in _mg.head(6).items()))
    else:
        chip_line = (chip_r.get("msg", ""), "")

    wb = Workbook(write_only=True)
    names = m.set_index("code")["name"]

    # -------------------------------------------------------------- 首页
    sh = Sheet(wb, "首页", NAVY)
    ws = sh.ws
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 26
    ws.column_dimensions["C"].width = 22
    ws.column_dimensions["D"].width = 70
    rows = [
        [None, sh.cell("个人财务数据工作台", font=FONT_T)],
        [None, sh.cell(f"生成时间 {dt.datetime.now():%Y-%m-%d %H:%M}　｜　DuckDB 底座 · Wind 插件更新 · 叙事经济学（邹佩轩 DCF 反算终局）",
                       font=FONT_NOTE)],
        [],
        [None, sh.cell("数据截至", font=FONT_S)],
        [None, "行情（总市值/股息率）", meta["mkt_date"], "来自最近一次导入的《行情》快照"],
        [None, "一致预期（Wind 90天领先）", meta["cons_date"], f"E0={base}A，E1/E2/E3={y1}/{y2}/{y3}E；统一折扣 ×{meta['haircut']}"],
        [None, "最新财报期", fin_period, f"已披露 {fin_cov} 家"],
        [None, "证券数", len(m), f"其中纳入筛选（剔除ST）{int(m['纳入筛选'].sum())} 只"],
        [],
        [None, sh.cell("今日概览", font=FONT_S)],
        [None, "低估命中≥2 项", int((scr["低估命中数"] >= 2).sum()), "PB<1 / 净现金占市值 / 预测股息率 / 预测PE 四项中至少两项"],
        [None, "兑现型（我的规则）", int(scr["兑现型_我的规则"].sum()), "L/E3 在区间内 + 历史兑现率达标 + 业绩波动率低"],
        [None, "兑现型（模板规则）", int(scr["兑现型_模板规则"].sum()), "邹佩轩模板原规则：PE 8-20、L/E3 0.8-1.3、E1≥0.95E0、分歧度≤15%"],
        [None, "叙事分布", " ｜ ".join(f"{k} {v}" for k, v in scr["叙事类型"].value_counts().items() if k), ""],
        [None, f"PB-ROE选股（{rv_scope}）", f"B组 {rv_nb}｜C组 {rv_nc}" if rv_t else "未启用",
         (f"最近建档调仓日 {rv_t}：PB、ROE 双低分位；"
          + ("B=行业出清中，C=未见出清（已剔除仍在扩张）" if rv_cyc else "B=ROE回升，C=ROE仍下滑")
          + (f"（{rev['last_formation']} 一期数据未齐，暂未建档）" if rev.get("ok") and rev["last_formation"] != rv_t else ""))
         if rv_t else rev.get("msg", "")],
        [None, f"筹码结构（{len(chip_r['overview']) if chip_r.get('ok') else 0} 家）", chip_line[0],
         chip_line[1] + (f"　｜截至 {chip_r['asof']}；在网页的筹码结构页更新" if chip_r.get("ok") else "")],
        [None, "PB-ROE选股 本期变动", rev.get("chg", {}).get("summary", "") if rv_t else "",
         f"相对上期 {rev.get('chg', {}).get('prev')}；名单见「PB-ROE选股」页“相对上期”列，完整对比在更新日志" if rv_t else ""],
        [],
        [None, sh.cell("页签导航", font=FONT_S)],
    ]
    nav = [("低估筛选", "PB、净现金/总市值、预测股息率、预测PE；四项命中数排序"),
           ("兑现型筛选", "兑现率（Q1末预期 vs 全年实际）、业绩波动率、L/E3；两套规则并列"),
           ("PB-ROE选股", "消费大市值：PB、ROE 双低分位 → B、C 组（分组规则见页内说明），最近一期与实时监测"),
           ("PB-ROE选股历史", "2014 年以来每次调仓（4/8/10 月末）的 B、C 组完整名单"),
           ("PB-ROE选股漏斗", "每次调仓的逐步筛选家数"),
           ("叙事反算", "全A市值反推终局利润 L（8%/10%/12%），叙事类型"),
           ("季报跟踪", "最新报告期单季同比、对全年一致预期的完成度与季节性外推"),
           ("个股档案", "输入代码/简称 → 估值、叙事、8年年报、12个单季、兑现率历史、图表"),
           ("行业汇总", "申万一级：合计 L/E3、估值中位数、筛选命中家数"),
           ("兑现率明细", "每只股票每年的 Q1 末一致预期、实际值与兑现率"),
           ("筹码结构", "A股≥200亿、港股通≥200亿港元：保险/公募/ETF/外资/南向占比，主导资金与边际资金"),
           ("筹码查询", "输入代码/简称 → 近 12 季资金性质占比、最新前十大流通股东、走势图"),
           ("筹码行业", "申万一级：主导资金、边际资金（增持/减持）家数"),
           ("数据字典", "每一列的定义、公式与数据来源")]
    for a in rows:
        ws.append(a)
    for nm, desc in nav:
        c = sh.cell(nm, font=Font(color="0563C1", underline="single"))
        c.hyperlink = f"#'{nm}'!A1"
        ws.append([None, c, None, desc])
    ws.append([])
    ws.append([None, sh.cell("日常更新三步", font=FONT_S)])
    for t in ["① 打开《Wind取数表.xlsx》，在 Wind 插件里刷新，出数后保存关闭",
              "② 在投研工作台“财务筛选”点“更新财务数据”：入库并重新生成本文件",
              "③ 想改折现率、筛选阈值：“财务筛选 → 参数”，保存后自动重新计算，不需要重新取数"]:
        ws.append([None, t])

    # -------------------------------------------------------------- 低估筛选
    lv = scr.sort_values(["低估命中数", "净现金/总市值"], ascending=[False, False])
    spec = [("代码", "code", TEXT, 11), ("名称", "name", TEXT, 10), ("申万一级", "sw_l1", TEXT, 10),
            ("总市值\n(亿)", "market_cap", YI, 10), ("PB", "PB", NUM2, 7), ("归母净资产\n(亿)", "equity_parent", YI, 10),
            ("净现金\n(亿)", "净现金", YI, 10), ("净现金/\n总市值", "净现金/总市值", PCT, 9),
            ("货币资金", "cash", YI, 9), ("交易性\n金融资产", "trading_fin_assets", YI, 9),
            ("长期借款", "lt_loan", YI, 9), ("应付债券", "bonds_payable", YI, 9), ("资产负债\n表日", "bs_period", DATE, 11),
            (f"预测PE\n(市值/{y1}E)", "预测PE", NUM2, 9), (f"{y1}E\n(亿)", "E1", YI, 9),
            ("预测\n股息率", "预测股息率", PCT, 8), (f"{base}\n分红率", "分红率", PCT, 8), ("股息率\nTTM", "股息率TTM", PCT, 8),
            ("PB<阈值", "命中_PB", TEXT, 7), ("净现金\n达标", "命中_净现金", TEXT, 7), ("股息率\n达标", "命中_预测股息率", TEXT, 7),
            ("预测PE\n达标", "命中_预测PE", TEXT, 7), ("命中数", "低估命中数", INT, 7),
            ("叙事类型", "叙事类型", TEXT, 12), ("适用\n折现率", "折现率", PCT, 8), ("L/E3", "L/E3", X2, 8), ("兑现率\n中位数", "兑现率_中位数", PCT, 8)]
    note = (f"阈值：PB<{p['pb_max']}｜净现金/总市值≥{p['netcash_min']:.0%}｜预测股息率≥{p['fdy_min']:.0%}｜预测PE在{p['fpe_min']}~{p['fpe_max']}倍之间"
            f"　净现金=货币资金+交易性金融资产−短期借款−一年内到期的非流动负债−长期借款−应付债券（金融行业不算）；预测股息率=E1×分红率÷总市值，分红率=近12个月派息÷{base}年归母净利，最高100%。")
    Sheet(wb, "低估筛选", "C00000").table(lv, spec, "低估标的筛选", note, cond=[
        ("PB<阈值", TICK), ("净现金\n达标", TICK), ("股息率\n达标", TICK), ("预测PE\n达标", TICK),
        ("命中数", ColorScaleRule(start_type="num", start_value=0, start_color="FFFFFF", end_type="num", end_value=4,
                                end_color="63BE7B"))])

    # -------------------------------------------------------------- 兑现型
    rv = scr.copy()
    rv["_d"] = (rv["L/E3"] - 1).abs()
    rv = rv.sort_values(["兑现型_我的规则", "兑现型_满足条件数", "_d"], ascending=[False, False, True])
    ry = rd.pivot_table(index="code", columns="y", values="ratio")
    yrs = [int(c) for c in ry.columns][-7:]
    for y in yrs:
        rv[f"兑现率{y}"] = rv["code"].map(ry[y])
    spec = [("代码", "code", TEXT, 11), ("名称", "name", TEXT, 10), ("申万一级", "sw_l1", TEXT, 10),
            ("商业模式", "商业模式", TEXT, 12), ("总市值\n(亿)", "market_cap", YI, 10), ("动态PE", "动态PE", NUM2, 8),
            (f"{base}A\nE0", "E0", YI, 9), (f"{y1}E", "E1", YI, 9), (f"{y2}E", "E2", YI, 9), (f"{y3}E", "E3", YI, 9),
            ("分歧度", "分歧度", PCT, 8), ("杜邦类型", "杜邦类型", TEXT, 9), ("适用\n折现率", "折现率", PCT, 8), ("L/E3", "L/E3", X2, 8), ("L/E3\n8%", "L/E3_low", X2, 8), ("L/E3\n10%", "L/E3_mid", X2, 8),
            ("L/E3\n12%", "L/E3_high", X2, 8), ("叙事类型", "叙事类型", TEXT, 12),
            ("兑现率\n中位数", "兑现率_中位数", PCT, 8), ("兑现率\n最差", "兑现率_最差", PCT, 8),
            ("样本\n年数", "兑现率_样本年数", INT, 6), ("±10%内\n占比", "兑现率_±10%内占比", PCT, 8),
            ("业绩\n波动率", "业绩波动率", NUM2, 8), ("亏损\n年数", "亏损年数", INT, 6),
            ("✓L/E3", "条件_L/E3", TEXT, 7), ("✓兑现率", "条件_兑现率", TEXT, 7), ("✓波动率", "条件_波动率", TEXT, 7),
            ("满足\n条件数", "兑现型_满足条件数", INT, 7), ("兑现型\n我的规则", "兑现型_我的规则", TEXT, 8),
            ("兑现型\n模板规则", "兑现型_模板规则", TEXT, 8), ("L/E3\n兑现折扣后", "L/E3_兑现折扣", X2, 9)] + \
           [(f"兑现率\n{y}", f"兑现率{y}", PCT, 8) for y in yrs]
    note = (f"我的规则：L/E3（按适用折现率）∈[{p['my_le3_min']},{p['my_le3_max']}]，近{p['my_years']}年兑现率中位数≥{p['my_real_med_min']:.0%}"
            f"且最差≥{p['my_real_worst_min']:.0%}（至少{p['my_min_years']}年样本），业绩波动率≤{p['my_vol_max']}。"
            "兑现率=全年实际归母净利÷当年3月末一致预期。“L/E3兑现折扣后”=把E1~E3乘以该股历史兑现率中位数后再反算。")
    Sheet(wb, "兑现型筛选", "548235").table(rv, spec, "“兑现型”资产筛选", note, cond=[
        ("✓L/E3", TICK), ("✓兑现率", TICK), ("✓波动率", TICK), ("兑现型\n我的规则", TICK), ("兑现型\n模板规则", TICK),
        ("兑现率\n中位数", _scale3()), ("业绩\n波动率", _scale3("63BE7B", "FFEB84", "F8696B"))])

    # -------------------------------------------------------------- PB-ROE选股（PB-ROE 双低）
    _reversal_sheets(wb, rev)

    # -------------------------------------------------------------- 叙事反算
    nv = m[m["mode_mid"] != ""].copy()
    spec = [("代码", "code", TEXT, 11), ("名称", "name", TEXT, 10), ("申万一级", "sw_l1", TEXT, 10),
            ("商业模式", "商业模式", TEXT, 12), ("当前市值", "market_cap", YI, 10), (f"{base}A (E0)", "E0", YI, 9),
            (f"{y1}E (E1)", "E1", YI, 9), (f"{y2}E (E2)", "E2", YI, 9), (f"{y3}E (E3)", "E3", YI, 9),
            ("分歧度", "分歧度", PCT, 8), ("动态PE", "动态PE", NUM2, 8),
            ("隐含L\n8%", "L_low", YI, 9), ("L/E3\n8%", "L/E3_low", X2, 8),
            ("隐含L\n10%", "L_mid", YI, 9), ("适用\n折现率", "折现率", PCT, 8), ("L/E3", "L/E3", X2, 8), ("L/E0", "L/E0", X2, 8), ("L/E3\n10%", "L/E3_mid", X2, 8),
            ("过渡期\n年化增速", "过渡期年化增速", PCT, 8), ("隐含L\n12%", "L_high", YI, 9), ("L/E3\n12%", "L/E3_high", X2, 8),
            ("求解方式", "求解", TEXT, 7), ("叙事类型", "叙事类型", TEXT, 14), ("兑现型\n模板规则", "兑现型_模板规则", TEXT, 8)]
    note = (f"市值反推终局利润 L：E1~E3={y1}-{y3}E 一致预期 → {p['N']} 年等比过渡 → 永续（g={p['g']}）。"
            "geo=等比过渡（正常），lin=线性过渡（E3≤0 或市值低于前三年现值，模板同规则，标为亏损/特殊）。")
    Sheet(wb, "叙事反算", "7030A0").table(nv, spec, "全A叙事反算：股价隐含的终局利润", note,
                                      cond=[("L/E3\n10%", _scale3("63BE7B", "FFEB84", "F8696B"))])

    # -------------------------------------------------------------- 季报跟踪
    q = qt.copy()
    q["name"] = q["code"].map(names)
    q["sw_l1"] = q["code"].map(m.set_index("code")["sw_l1"])
    q = q.sort_values(["period", "外推/一致预期"], ascending=[False, False])
    spec = [("代码", "code", TEXT, 11), ("名称", "name", TEXT, 10), ("申万一级", "sw_l1", TEXT, 10),
            ("最新\n报告期", "period", DATE, 11), ("单季营收", "单季营收", YI, 9), ("单季营收\n同比", "单季营收同比", PCT, 8),
            ("单季归母", "单季归母净利", YI, 9), ("单季归母\n同比", "单季归母同比", PCT, 8),
            ("YTD归母", "YTD归母净利", YI, 9), ("YTD归母\n同比", "YTD归母同比", PCT, 8),
            ("当年一致\n预期", "当年一致预期", YI, 9), ("完成度", "完成度", PCT, 8), ("去年同期\n完成度", "去年同期完成度", PCT, 8),
            ("剩余需\n完成", "剩余需完成", YI, 9), ("剩余期\n隐含同比", "剩余期隐含同比", PCT, 9),
            ("季节性外推\n全年", "季节性外推全年", YI, 10), ("外推/\n一致预期", "外推/一致预期", PCT, 9),
            ("往年\n外推误差", "外推误差", PCT, 9)]
    note = ("完成度=YTD归母÷当年一致预期；季节性外推全年=YTD+去年剩余季度利润×√YTD同比倍数；外推/一致预期比 1 低出往年外推误差，说明按往年节奏全年难兑现预期"
            "（比亚迪案例中的“Q4需做到X亿、同比+Y%”即“剩余需完成/剩余期隐含同比”）。")
    Sheet(wb, "季报跟踪", "ED7D31").table(q, spec, "季报跟踪：最新报告期 vs 全年一致预期", note,
                                      cond=[("外推/\n一致预期", _scale3()), ("单季归母\n同比", _scale3())])

    # -------------------------------------------------------------- 个股档案（公式联动）
    _stock_sheet(wb, m, meta, con, p)

    # -------------------------------------------------------------- 筹码结构 / 筹码查询 / 筹码行业
    try:
        from . import chip_book
        chip_book.sheets(wb, con, p, chip_r)
    except Exception as e:
        _e = Sheet(wb, "筹码结构", "806000")
        _e.ws.append([_e.cell(f"筹码结构生成出错：{e}", font=FONT_NOTE)])

    # -------------------------------------------------------------- 行业汇总
    spec = [("申万一级", "sw_l1", TEXT, 12), ("公司数", "公司数", INT, 7), ("总市值(亿)", "总市值", YI, 11),
            ("有预期\n公司数", "有预期公司数", INT, 8), (f"合计{y3}E", "合计E3", YI, 10), ("合计L\n(10%)", "合计L(10%)", YI, 10),
            ("合计\nL/E3", "合计L/E3", X2, 8), ("PB\n中位数", "PB中位数", NUM2, 8), ("动态PE\n中位数", "动态PE中位数", NUM2, 8),
            ("兑现率\n中位数", "兑现率中位数", PCT, 8), ("低估命中\n≥2家数", "低估命中≥2家数", INT, 9),
            ("兑现型\n家数", "兑现型(我的规则)家数", INT, 8)]
    Sheet(wb, "行业汇总", "2F5597").table(ind, spec, "行业汇总（申万一级）",
                                      "合计 L/E3 只统计等比求解（geo）的公司：产业链/行业整体在定价多大的终局。"
                                      + (f"合计 E3 已乘一致预期统一折扣 {meta['haircut']}。" if meta["haircut"] != 1 else ""),
                                      cond=[("合计\nL/E3", _scale3("63BE7B", "FFEB84", "F8696B"))])

    # -------------------------------------------------------------- 兑现率明细
    d = rd.copy()
    d["name"] = d["code"].map(names)
    d = d.sort_values(["code", "y"])
    spec = [("代码", "code", TEXT, 11), ("名称", "name", TEXT, 10), ("年度", "y", INT, 7),
            ("预期截止日", "asof_date", DATE, 11), ("Q1末一致预期\n(亿)", "e_q1", YI, 12), ("全年实际\n(亿)", "act", YI, 10),
            ("兑现率", "ratio", PCT, 8), ("预期来源", "source", TEXT, 12)]
    Sheet(wb, "兑现率明细", "A5A5A5").table(d, spec, "兑现率明细", "预期来源：wind_legacy=旧库季末快照；wind_west90=Wind 90天领先预测快照。")

    # -------------------------------------------------------------- 数据字典
    _dictionary(wb, p, meta)

    wb.save(out)
    # 给个人投研工作台的 Parquet 结果表（导出/工作台结果/）；出错只记在返回值里，不影响工作台.xlsx
    try:
        from . import parquet_export
        pq = parquet_export.export(con, p, m, rd, qt, meta, fin_period, fin_cov, rev, chip_r, dict(_TABLES), out)
    except Exception as e:
        pq = {"error": f"{type(e).__name__}: {e}"}
    _TABLES.clear()
    return {"parquet": pq, "rows": len(m), "meta": meta, "low": int((scr["低估命中数"] >= 2).sum()),
            "real": int(scr["兑现型_我的规则"].sum()), "tpl": int(scr["兑现型_模板规则"].sum()), "master": m,
            "rev": (rv_t, rv_nb, rv_nc) if rv_t else None,
            "rev_new": rev.get("arch_new", {}).get("new", []), "rev_initial": rev.get("arch_new", {}).get("initial", False),
            "rev_text": rev.get("chg", {}).get("text", ""), "rev_summary": rev.get("chg", {}).get("summary", "")}



# ================================================================ PB-ROE选股
REV_SPEC = [("类型", "类型", TEXT, 14), ("组别", "组别", TEXT, 16), ("相对上期", "变动", TEXT, 14),
            ("代码", "code", TEXT, 11), ("名称", "name", TEXT, 10),
            ("申万一级", "sw_l1", TEXT, 10), ("总市值\n(亿)", "总市值", YI, 10), ("PB", "PB", NUM2, 7),
            ("PB\n历史分位", "PB分位", PCT, 9), ("ROE\n(TTM)", "ROE_TTM", PCT, 8), ("上期\nROE", "上期ROE", PCT, 8),
            ("ROE\n变化", "ROE变化", PCT, 8), ("ROE\n历史分位", "ROE分位", PCT, 9),
            ("TTM归母\n净利(亿)", "TTM归母净利", YI, 10), ("ROE所用\n报告期", "报告期", DATE, 11),
            ("调仓日", "调仓日", DATE, 11), ("取值月", "取值月", DATE, 11)]
REV_CYC_SPEC = [("资本周期\n阶段", "资本周期阶段", TEXT, 10), ("公司扩张率\n(固定资产+在建)", "资产扩张率", PCT, 12),
                ("资本周期\n所用行业", "行业", TEXT, 14), ("行业资本开支\n同比·近1年", "行业资本开支同比", PCT, 12),
                ("行业资本开支\n同比·前1年", "行业资本开支同比_前1年", PCT, 12)]
REV_HIST_SPEC = REV_SPEC + [("建档日期", "建档时间", DATE, 11), ("建档方式", "建档方式", TEXT, 26)]


def _rev_specs(rv):
    """启用资本周期或已补资本周期数据时，在名单后面加资本周期列。"""
    show = rv.get("rule") == pbroe.RULE_CYC or rv.get("has_cyc")
    spec = REV_SPEC + (REV_CYC_SPEC if show else [])
    hist = spec + [("建档日期", "建档时间", DATE, 11), ("建档方式", "建档方式", TEXT, 26), ("建档规则", "建档规则", TEXT, 10)]
    return spec, hist, show


def _reversal_archive(con, rev):
    """建档 + 读档案 + 计算最近一期变动，结果挂在 rev 上。任何异常都不影响工作台。"""
    rev.update({"arch": pd.DataFrame(), "alog": pd.DataFrame(), "arch_new": {"new": [], "initial": False},
                "recheck": {}, "chg": {}, "latest_arch": None})
    try:
        if rev.get("ok"):
            rev["arch_new"] = pbroe.archive(con, rev)
        arch, alog = pbroe.load_archive(con)
        rev["arch"], rev["alog"] = arch, alog
        if len(alog):
            t = alog["formation"].iloc[-1]
            rev["latest_arch"] = t
            rev["chg"] = pbroe.changes(arch, alog, t)
        rev["recheck"] = pbroe.recheck(rev, arch)
    except Exception as e:
        rev["arch_err"] = str(e)


def _reversal_sheets(wb, rv):
    arch, alog = rv.get("arch", pd.DataFrame()), rv.get("alog", pd.DataFrame())
    if not rv.get("ok") and arch.empty:
        sh = Sheet(wb, "PB-ROE选股", "BF8F00")
        sh.ws.append([sh.cell("PB-ROE选股（消费大市值 · PB-ROE 双低）", font=FONT_T)])
        sh.ws.append([sh.cell(rv.get("msg", ""), font=FONT_S)])
        return
    pr = rv.get("params", {})
    spec, hist_spec, show_cyc = _rev_specs(rv)
    scope = "全行业大市值" if str(pr.get("行业", "")).startswith("全部") else "消费大市值"
    if pr.get("资本周期"):
        bc = (f"资本周期：剔除“仍在扩张”（固定资产+在建工程同比>{pr.get('扩张阈值', 0):.0%}）｜B：双低且所在申万二级行业 TTM 资本开支"
              f"（同口径样本）连续{pr.get('出清年数')}年同比下降（出清中）；C：双低中其余（未见出清/数据不足）")
    else:
        bc = (f"B：双低中ROE较上次调仓提升>{pr.get('ROE回升门槛', 0):.2%}；C：双低中其余"
              + ("（资本周期列仅供参考，未参与分组）" if show_cyc else ""))
    rule = (f"样本池：申万一级∈{pr.get('行业')}，调仓日总市值≥{pr.get('市值下限(亿)', 0):g}亿，非ST｜双低：PB、ROE 都处于自身历史"
            f"{pr.get('分位阈值', 0):.0%}分位以下（至少{pr.get('最少月数')}个月样本），且近期无大额资本变动（近4季外部权益变动绝对值>"
            f"{pr.get('资本变动阈值', 0):.0%}并偏离近3年常态的，本期及下一期不算双低）｜" + bc +
            "｜ROE=TTM归母净利÷近5个季末归母净资产均值｜调仓：每年4/8/10月末。")
    arch_note = (f"留档：每期在数据齐全（样本池 ROE 覆盖率≥{pbroe.ARCHIVE_MIN_COV:.0%}、行情快照不早于调仓日）时第一次算出即存档，之后不再改动；"
                 "2026-12-07 之前各期为首次建档时按当时可得数据回溯。")
    bt = ("回测参考（2014-04~2026-11，等权，相对样本池）：B组年化超额约−3.7%，C组约+7.8%；ROE回升信号能降低价值陷阱率，"
          "但没有带来超额收益。详见《消费PB-ROE对比_底稿》。")
    t = rv.get("latest_arch")
    parts = []
    if t:
        cur = arch[arch["调仓日"] == t].copy()
        st = rv["chg"].get("status", {})
        cur["变动"] = cur["code"].map(st)
        parts.append(cur.sort_values(["组别", "PB分位"]))
        rem = rv["chg"].get("removed", pd.DataFrame())
        if len(rem):
            parts.append(rem)
    pending = rv.get("ok") and rv.get("last_formation") and rv["last_formation"] != t
    if pending:
        sel = rv["sel"]
        pend = sel[sel["调仓日"] == rv["last_formation"]].copy()
        pend["类型"] = "调仓（数据未齐，暂未建档）"
        parts.insert(0, pend)
    live = rv.get("live", pd.DataFrame())
    if rv.get("ok") and len(live):
        live = live.copy()
        ga = dict(zip(parts[0]["code"], parts[0]["组别"])) if parts else {}
        live["变动"] = [f"本期已入选（{ga[c][0]}组）" if c in ga else "新出现" for c in live["code"]]
        parts.append(live)
    cur_all = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=[c for _, c, _, _ in spec])
    title = f"PB-ROE选股（{scope} · PB-ROE 双低）：最近调仓日 {t}" + (f"｜{rv['last_formation']} 待建档" if pending else "")
    live_note = (f"　“实时监测”= 用 {rv.get('live_snap') or rv.get('last_month')} 的行情快照按同一规则重算（ROE 与上一份财报比较），仅供跟踪，非正式调仓。"
                 if rv.get("ok") and len(rv.get("live", [])) else "")
    Sheet(wb, "PB-ROE选股", "BF8F00").table(
        cur_all, spec, title,
        f"本期变动：{rv.get('chg', {}).get('summary', '')}（相对上期 {rv.get('chg', {}).get('prev')}）　" + rule + "　" + arch_note
        + "　" + bt + live_note,
        cond=[("PB\n历史分位", _scale3("63BE7B", "FFEB84", "F8696B")), ("ROE\n变化", _scale3())])
    # 历史：档案（冻结）+ 每期相对上期的变动
    hist = arch.copy()
    if len(hist):
        stmap = {}
        for f in alog["formation"]:
            for c, v in pbroe.changes(arch, alog, f)["status"].items():
                stmap[(f, c)] = v
        hist["变动"] = [stmap.get((f, c), "") for f, c in zip(hist["调仓日"], hist["code"])]
        hist = hist.sort_values(["调仓日", "组别", "PB分位"], ascending=[False, True, True])
    Sheet(wb, "PB-ROE选股历史", "BF8F00").table(
        hist, hist_spec, "PB-ROE选股历史：每次调仓的 B、C 组名单（档案，不随数据修订改变）",
        arch_note + "　可按“调仓日”“组别”“相对上期”筛选。" + rule)
    fs = [("调仓日", "调仓日", DATE, 11), ("取值月", "取值月", DATE, 11), ("类型", "类型", TEXT, 14),
          ("样本池", "样本池", INT, 8), ("历史样本\n足够", "历史≥N月", INT, 9), ("PB\n低分位", "PB低分位", INT, 8),
          ("ROE\n低分位", "ROE低分位", INT, 8), ("资本变动\n剔除", "资本变动剔除", INT, 8)]
    if pr.get("资本周期"):
        fs.append(("资本周期剔除\n(仍在扩张)", "资本周期剔除", INT, 11))
    fs += [("双低", "双低", INT, 7), ("B组", "B组", INT, 7), ("C组", "C组", INT, 7),
          ("ROE\n覆盖率", "ROE覆盖率", PCT, 8)]
    if show_cyc:
        fs.append(("资本周期\n覆盖率", "资本周期覆盖率", PCT, 9))
    fs += [("行情\n快照日", "快照日", DATE, 11),
          ("建档状态", "建档状态", TEXT, 22), ("当前重算\n与档案对比", "与档案对比", TEXT, 22)]
    f = rv.get("funnel", pd.DataFrame()).copy()
    if len(f):
        done = set(alog["formation"]) if len(alog) else set()
        f["建档状态"] = [("已建档" if d in done else ("待建档：数据未齐" if str(ty).startswith("调仓") else "—"))
                     for d, ty in zip(f["调仓日"], f["类型"])]
        f["与档案对比"] = f["调仓日"].map(rv.get("recheck", {})).fillna("")
        f = f.sort_values("调仓日", ascending=False)
    Sheet(wb, "PB-ROE选股漏斗", "BF8F00").table(
        f, fs, "PB-ROE选股漏斗：每次调仓逐步筛选后的家数",
        "样本池 → 历史样本足够 → PB低分位 / ROE低分位 → 剔除近期大额资本变动"
        + (" → 剔除仍在扩张 → 双低 → 按行业是否出清分成 B、C。" if pr.get("资本周期") else " → 双低 → 按ROE方向分成 B、C。")
        + "“当前重算与档案对比”≠一致，说明之后数据有修订，档案保留当时的结果。")

# ================================================================ 个股档案
ANNUAL_ROWS = [("营业总收入", "revenue"), ("归母净利润", "net_profit_parent"), ("扣非归母净利润", "np_deducted"),
               ("经营现金流净额", "operating_cash_flow"), ("资本开支", "capex"), ("毛利率", "_gm"),
               ("经营现金流/归母", "_ocf_np"), ("资产负债率", "_dar"), ("ROE(期末)", "_roe"),
               ("归母净资产", "equity_parent"), ("货币资金", "cash"), ("存货", "inventory"),
               ("应收账款", "accounts_receivable"), ("合同负债", "contract_liabilities"),
               ("Q1末一致预期", "_cons"), ("兑现率", "_real")]
PCT_ROWS = {"毛利率", "经营现金流/归母", "资产负债率", "ROE(期末)", "兑现率"}
Q_ROWS = [("单季营收", "revenue"), ("单季归母净利", "net_profit_parent"), ("单季经营现金流", "operating_cash_flow"),
          ("单季毛利率", "_gm")]
MASTER_COLS = ["code", "name", "sw_l1", "商业模式", "market_cap", "PB", "动态PE", "E0", "E1", "E2", "E3", "分歧度",
               "L_low", "L_mid", "L_high", "L/E3_low", "L/E3_mid", "L/E3_high", "L/E0", "过渡期年化增速", "叙事类型",
               "兑现率_中位数", "兑现率_最差", "兑现率_样本年数", "业绩波动率", "亏损年数", "净现金", "净现金/总市值",
               "预测股息率", "股息率TTM", "兑现型_我的规则", "兑现型_模板规则", "L/E3_兑现折扣", "低估命中数", "mode_mid"]


def _stock_sheet(wb, m, meta, con, p):
    base = meta["base"]
    y1, y2, y3 = meta["years"]
    years = list(range(int(p["backfill_from"]), base + 1))
    # ---- 隐藏数据：_主表
    hm = wb.create_sheet("_主表")
    hm.sheet_state = "hidden"
    hm.append(MASTER_COLS)
    mm = m[[c for c in MASTER_COLS if c in m.columns]].copy()
    for c in ("兑现型_我的规则", "兑现型_模板规则"):
        mm[c] = np.where(mm[c].astype(bool), "✓", "✗")
    for row in mm.itertuples(index=False):
        hm.append([_v(x) for x in row])
    # ---- 隐藏数据：_年度（键=代码|行名）
    w = calc.fin_wide(con, since=years[0])
    a = w[w["q"] == 4].copy()
    a["_gm"] = 1 - a.get("operating_cost") / a.get("revenue")
    a["_ocf_np"] = a.get("operating_cash_flow") / calc.positive(a["net_profit_parent"])
    a["_dar"] = a.get("total_liabilities") / a.get("total_assets")
    a["_roe"] = a.get("net_profit_parent") / calc.positive(a["equity_parent"])
    _, rd = None, calc.realisation(con, p)[0]
    rdi = rd.set_index(["code", "y"])
    ha = wb.create_sheet("_年度")
    ha.sheet_state = "hidden"
    ha.append(["key"] + years)
    for code, g in a.groupby("code"):
        g = g.set_index("year")
        for label, col in ANNUAL_ROWS:
            if col == "_cons":
                vals = [rdi["e_q1"].get((code, y)) for y in years]
            elif col == "_real":
                vals = [rdi["ratio"].get((code, y)) for y in years]
            else:
                if col not in g:
                    continue
                vals = [g[col].get(y) for y in years]
            if all(v is None or (isinstance(v, float) and not np.isfinite(v)) for v in vals):
                continue
            ha.append([f"{code}|{label}"] + [_v(v) for v in vals])
    # ---- 隐藏数据：_单季（最近 12 个季度）
    sq = calc.single_quarter(w)
    sq = sq.merge(w[["code", "period"]], on=["code", "period"])
    sq["_gm"] = 1 - sq.get("operating_cost") / sq.get("revenue")
    qs = sorted(sq["period"].unique())[-12:]
    qlabels = [f"{pd.Timestamp(x).year}Q{pd.Timestamp(x).month // 3}" for x in qs]
    hq = wb.create_sheet("_单季")
    hq.sheet_state = "hidden"
    hq.append(["key"] + qlabels)
    sq = sq[sq["period"].isin(qs)]
    for code, g in sq.groupby("code"):
        g = g.set_index("period")
        for label, col in Q_ROWS:
            if col not in g:
                continue
            hq.append([f"{code}|{label}"] + [_v(g[col].get(x)) for x in qs])
    # ---- 隐藏：_代码（下拉 & 简称查找）
    hc = wb.create_sheet("_代码")
    hc.sheet_state = "hidden"
    for c, n in m[["code", "name"]].itertuples(index=False):
        hc.append([c, n])

    # ---- 可见页
    sh = Sheet(wb, "个股档案", "00B0F0")
    ws = sh.ws
    for col, wd in zip("ABCDEFGHIJKLMNOPQ", [2, 20, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12]):
        ws.column_dimensions[col].width = wd
    K = "$C$3"
    look = lambda h: f'=IFERROR(INDEX(_主表!$A:$AZ,MATCH({K},_主表!$A:$A,0),MATCH("{h}",_主表!$1:$1,0)),"")'
    ws.append([None, sh.cell("个股档案", font=FONT_T)])
    ws.append([None, sh.cell("输入代码或简称 →", font=FONT_S), sh.cell("002594.SZ", fill=F_IN, font=Font(bold=True, size=12, color="0000CC")),
               sh.cell("（黄色格可改，例如 600519.SH 或 贵州茅台）", font=FONT_NOTE)])
    ws.append([None, "解析代码", sh.cell('=IFERROR(INDEX(_代码!$A:$A,MATCH($C$2,_代码!$A:$A,0)),IFERROR(INDEX(_代码!$A:$A,MATCH($C$2,_代码!$B:$B,0)),"未找到"))',
                                    font=Font(bold=True)),
               sh.cell(look("name"), font=Font(bold=True, size=12)), sh.cell(look("sw_l1")), sh.cell(look("商业模式"))])
    ws.append([])
    # 估值与叙事块
    blocks = [
        [("总市值(亿)", "market_cap", YI), ("PB", "PB", NUM2), ("动态PE", "动态PE", NUM2), ("预测股息率", "预测股息率", PCT),
         ("股息率TTM", "股息率TTM", PCT), ("净现金/市值", "净现金/总市值", PCT)],
        [(f"E0 {base}A", "E0", YI), (f"E1 {y1}E", "E1", YI), (f"E2 {y2}E", "E2", YI), (f"E3 {y3}E", "E3", YI),
         ("分歧度", "分歧度", PCT), ("叙事类型", "叙事类型", None)],
        [("隐含L 8%", "L_low", YI), ("隐含L 10%", "L_mid", YI), ("隐含L 12%", "L_high", YI), ("L/E3 8%", "L/E3_low", X2),
         ("L/E3 10%", "L/E3_mid", X2), ("L/E3 12%", "L/E3_high", X2)],
        [("L/E0", "L/E0", X2), ("过渡期年化增速", "过渡期年化增速", PCT), ("L/E3 兑现折扣后", "L/E3_兑现折扣", X2),
         ("兑现率中位数", "兑现率_中位数", PCT), ("兑现率最差", "兑现率_最差", PCT), ("业绩波动率", "业绩波动率", NUM2)],
        [("兑现型(我的规则)", "兑现型_我的规则", None), ("兑现型(模板规则)", "兑现型_模板规则", None),
         ("低估命中数", "低估命中数", INT), ("亏损年数", "亏损年数", INT), ("兑现率样本年数", "兑现率_样本年数", INT),
         ("求解方式", "mode_mid", None)],
    ]
    ws.append([None, sh.cell("估值 · 叙事 · 兑现", font=FONT_S)])
    for blk in blocks:
        hdr, val = [None, None], [None, None]
        for lab, col, fmt in blk:
            hdr.append(sh.cell(lab, fill=F_SUB, font=Font(bold=True, size=9)))
            val.append(sh.cell(look(col), fmt=fmt, font=Font(bold=True)))
        ws.append(hdr)
        ws.append(val)
    ws.append([])
    # 年度表
    r0 = 5 + 2 * len(blocks) + 2           # 年度表标题所在行
    ws.append([None, sh.cell("年度财务（亿元；比率为%）", font=FONT_S)])
    ws.append([None, sh.cell("项目", fill=F_HEAD, font=FONT_H)] + [sh.cell(y, fill=F_HEAD, font=FONT_H) for y in years])
    yr_hdr_row = r0 + 1
    first_annual = yr_hdr_row + 1
    for label, _ in ANNUAL_ROWS:
        row = [None, sh.cell(label, font=Font(bold=True))]
        for j, y in enumerate(years):
            col = get_column_letter(3 + j)
            rr = first_annual + [x for x, _y in ANNUAL_ROWS].index(label)
            f = (f'=IFERROR(INDEX(_年度!$A:$Z,MATCH({K}&"|"&$B{rr},'
                 f'_年度!$A:$A,0),MATCH({col}${yr_hdr_row},_年度!$1:$1,0)),"")')
            row.append(sh.cell(f, fmt=PCT if label in PCT_ROWS else YI))
        ws.append(row)
    last_annual = first_annual + len(ANNUAL_ROWS) - 1
    ws.append([])
    # 单季表
    q_title_row = last_annual + 2
    ws.append([None, sh.cell("最近 12 个单季（亿元）", font=FONT_S)])
    q_hdr_row = q_title_row + 1
    ws.append([None, sh.cell("项目", fill=F_HEAD, font=FONT_H)] +
              [sh.cell(f'=INDEX(_单季!$1:$1,1,{j + 2})', fill=F_HEAD, font=FONT_H) for j in range(12)])
    for i, (label, _) in enumerate(Q_ROWS):
        rr = q_hdr_row + 1 + i
        row = [None, sh.cell(label, font=Font(bold=True))]
        for j in range(12):
            col = get_column_letter(3 + j)
            f = (f'=IFERROR(INDEX(_单季!$A:$M,MATCH({K}&"|"&$B{rr},_单季!$A:$A,0),'
                 f'MATCH({col}${q_hdr_row},_单季!$1:$1,0)),"")')
            row.append(sh.cell(f, fmt=PCT if "毛利率" in label else YI))
        ws.append(row)
    # 图表
    n_y = len(years)
    ch = LineChart()
    ch.title = "营收与归母净利（年度，亿元）"
    ch.height, ch.width = 7, 16
    data = Reference(ws, min_col=2, max_col=2 + n_y, min_row=first_annual, max_row=first_annual + 1)
    ch.add_data(data, from_rows=True, titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=3, max_col=2 + n_y, min_row=yr_hdr_row))
    ws.add_chart(ch, f"B{q_hdr_row + len(Q_ROWS) + 3}")
    bc = BarChart()
    bc.title = "兑现率（全年实际 ÷ Q1末一致预期）"
    bc.height, bc.width = 7, 16
    ri = first_annual + [l for l, _ in ANNUAL_ROWS].index("兑现率")
    bc.add_data(Reference(ws, min_col=2, max_col=2 + n_y, min_row=ri, max_row=ri), from_rows=True, titles_from_data=True)
    bc.set_categories(Reference(ws, min_col=3, max_col=2 + n_y, min_row=yr_hdr_row))
    ws.add_chart(bc, f"J{q_hdr_row + len(Q_ROWS) + 3}")
    lc = LineChart()
    lc.title = "单季归母净利（亿元）"
    lc.height, lc.width = 7, 16
    lc.add_data(Reference(ws, min_col=2, max_col=14, min_row=q_hdr_row + 2, max_row=q_hdr_row + 2), from_rows=True,
                titles_from_data=True)
    lc.set_categories(Reference(ws, min_col=3, max_col=14, min_row=q_hdr_row))
    ws.add_chart(lc, f"B{q_hdr_row + len(Q_ROWS) + 18}")


# ================================================================ 数据字典
def _dictionary(wb, p, meta):
    sh = Sheet(wb, "数据字典", "808080")
    ws = sh.ws
    for c, w in zip("ABCD", [22, 60, 40, 30]):
        ws.column_dimensions[c].width = w
    ws.append([sh.cell("数据字典", font=FONT_T)])
    ws.append([sh.cell("指标", fill=F_HEAD, font=FONT_H), sh.cell("定义 / 公式", fill=F_HEAD, font=FONT_H),
               sh.cell("数据来源", fill=F_HEAD, font=FONT_H), sh.cell("备注", fill=F_HEAD, font=FONT_H)])
    rows = [
        ("总市值", "最近一次《行情》快照的总市值（亿元）", "Wind mkt_cap_ard（首次建库为 iFinD）", ""),
        ("PB", "总市值 ÷（最新报告期归母所有者权益 − 其他权益工具）", "计算", "自行计算，保证不同来源口径一致"),
        ("净现金", "货币资金 + 交易性金融资产 − 短期借款 − 一年内到期的非流动负债 − 长期借款 − 应付债券", "最新报告期资产负债表", "银行、非银金融不计算；交易性金融资产缺失按 0"),
        ("预测PE / 动态PE", "总市值 ÷ E1（E1>0）", "计算", "与邹佩轩模板 Y 列一致"),
        ("预测股息率", "E1 × 分红率 ÷ 总市值", "计算", "分红率 = 股息率TTM×总市值÷E0，含中期分红，最高 100%；没有股息率时用年报现金分红比例"),
        ("E0", "基准年归母净利润（年报实际值）", "财务库", "基准年：5 月起=上一年，1-4 月=前年（可在参数里固定）"),
        ("E1/E2/E3", "基准年+1/+2/+3 年归母净利润一致预期", "Wind 领先预测 90 天", "可在参数里统一打折（如 ×0.8）"),
        ("分歧度", "E3 预测标准差 ÷ |E3 均值|", "Wind west_stdnetprofit1", ""),
        ("隐含L", "使 DCF 现值 = 当前市值 的终局（稳态）利润", "计算", "复刻邹佩轩模板；二分法精确求解"),
        ("适用折现率", "近 5 年 ROE 每年 ≥10%、波动 ≤0.25、负债率 ≤70%、滚动三年经营现金流 ≥ 归母净利的 70%，都达标用 8%；有过亏损或波动 >0.6 用 12%；其余和金融用 10%", "年报", "门槛可在参数里改；波动 = ROE 标准差 ÷ 中位数"),
        ("杜邦类型", "净利率、资产周转率、权益乘数中，在非金融公司里百分位最高的一项", "年报", "近 5 年中位数；只作标签，不影响折现率"),
        ("首期折现年数", "行情日到 E1 当年年底的实际年数 + 年底到派息的 0.5 年", "计算", "5 月到 6 月底，市值先扣还没派的上年股息；参数“按实际剩余时间折现”填“否”时用固定的 t1"),
        ("L/E3、L/E0", "终局利润相对 E3 / E0 的倍数", "计算", "<1 = 市场认为 E3 之后利润下滑"),
        ("叙事类型", "按适用折现率下 L/E3 分档：衰退<0.6｜下滑<0.9｜平台<1.2｜温和成长<2｜长坡厚雪<4｜极限≥4",
         "计算", "E0 或 E1≤0 = 困境反转；线性求解 = 亏损/特殊"),
        ("兑现率", "全年实际归母净利润 ÷ 当年 3 月末（3/1–4/30 内最接近 3/31）的一致预期", "Wind 一致预期快照 + 年报", "每年 3 月底务必刷新一次《一致预期》"),
        ("业绩波动率", "最近 N 年归母净利润 ln(Et/Et-1) 的标准差", "年报", "任一年亏损则不计算并记亏损年数"),
        ("L/E3 兑现折扣后", "E1~E3 × 个股兑现率中位数（限 0.5–1.2）后重新反算的 L/E3", "计算", "相当于个股化的“E×80%”"),
        ("完成度", "YTD 归母净利 ÷ 当年一致预期", "计算", ""),
        ("季节性外推全年", "YTD + 去年剩余季度利润 × √(YTD ÷ 去年同期YTD)", "计算", "去年同期完成度不在 15%~100% 时，剩余季度利润用近三年中位数；剩余季度往年亏损的按 0"),
        ("往年外推误差", "前三年同一报告期 |外推 ÷ 实际 − 1| 的中位数", "计算", "至少两年样本，不低于 5%；偏离预期超过它才算超预期或不及预期；年报期不判断"),
        ("PB-ROE选股：PB", "月末 PB；历史=iFinD 市净率(最新,公告日口径)，之后=总市值÷归母净资产", "iFinD 补数 + 每次更新的行情快照", "同一月份保留最后一次快照"),
        ("PB-ROE选股：ROE", "TTM 归母净利 ÷ 近 5 个季末归母净资产均值；按法定披露截止日取最新报告期", "补数表 + 财务库", "平均净资产可平滑分红、增发造成的假拐头"),
        ("PB-ROE选股：历史分位", "当前值在该股自有数据以来全部月度值中的位置（≤当前值的比例）", "计算", "少于设定月数不参与"),
        ("PB-ROE选股：B/C组", "双低（PB、ROE 分位都≤阈值）中，ROE 较上次调仓提升>门槛 = B，否则 = C", "计算", "调仓日为每年 4/8/10 月末"),
        ("PB-ROE选股：资本变动过滤", "近4季外部权益变动=(期末归母净资产−4季前−TTM归母净利)÷4季前；绝对值>阈值且偏离近3年常态>阈值 → 本期及下一调仓期不算双低", "计算",
         "增发、特别分红、大额回购会让 PB 立即变化而 5 季平均 ROE 滞后，PB、ROE 及其“回升/下滑”被机械扭曲"),
        ("PB-ROE选股：资本周期（默认关）", "公司扩张率=(固定资产+在建工程)÷4季前−1；行业资本开支同比=申万二级内两期都有数据的公司 TTM 资本开支合计之比−1；"
         "扩张率>阈值=仍在扩张（不算双低），行业连续N年下降=出清中", "iFinD 补数 + 财务库（capex / 固定资产合计 / 在建工程合计）",
         "参数「启用资本周期分组」=是 后，B=双低+出清中、C=其余双低；为扩展到全行业预留，消费样本太小暂不启用"),
        ("PB-ROE选股：留档", "每期在数据齐全时第一次算出即写入档案，之后不再改动", "数据库 pbroe_archive", "数据齐全=样本池 ROE 覆盖率≥90% 且行情快照不早于调仓日"),
        ("PB-ROE选股：相对上期", "新进 / 保留 / 组间迁移（C→B 或 B→C）；上期入选本期不再入选的列为“剔除”", "档案对比", "同时写入当次更新日志"),
        ("筹码：样本", "A股：最近交易日总市值≥阈值；港股：港交所南向名单中总市值≥阈值（港元）；A+H 按公司中文全称合并为一家（以 A 代码为准）",
         "iFinD 智能选股 / ths_market_value_hks / ths_corp_cn_name", "参数分组「筹码结构」"),
        ("筹码：占比口径", "一律为“占总股本 %”；A股前十大流通股东的持股比例本身即占总股本；南向=南向持股股数÷总股本（A+H）或÷已发行股份（纯港股）",
         "iFinD + 港交所披露易", "A+H 公司的 H 股部分不再重复计入 A 股前十大里的 HKSCC NOMINEES"),
        ("筹码：资金性质", "按股东名称归类：保险（含国寿/新华“鸿鹄志远”、太保致远等险资长期投资试点私募；持股≥20%的保险股东视为控股股东）、"
         "ETF（交易型开放式及指数基金）、公募（证券投资基金，ETF联接归公募）、外资（陆股通、QFII/RQFII、海外机构与主权基金）、"
         "国家队（证金、汇金、国新、诚通）、社保养老、私募、其他资管、员工持股、控股股东/产业/个人", "名称规则（程序 chip.py）", "规则可能误判个别名称，见「筹码查询」逐个核对"),
        ("筹码：外资", "前十大中除陆股通外的外资 + 陆股通全量（iFinD 陆股通持股占流通A股 × 流通A股 ÷ 总股本）", "iFinD", "陆股通 2024-08 起改为季度披露"),
        ("筹码：南向", "港交所“沪港通及深港通持股纪录”中的南向持股（中国结算代南向投资者持有），含险资、公募、ETF、个人，无法再拆分", "港交所披露易",
         "只保留近 12 个月：每季度至少在网页的筹码结构页更新一次"),
        ("筹码：主导资金", "保险/公募/ETF/外资/南向 中占总股本最高的一类；低于参数阈值记“无明显机构主导”；纯港股只看南向", "计算", "参数「主导资金最低占比」「纯港股南向主导阈值」"),
        ("筹码：边际资金", "最近一个季度（与上一季末相比）占比变动绝对值最大的一类，附方向；低于阈值记“无明显变动”", "计算",
         "A股端用前十大流通股东口径，季报与年报口径一致；各类别按自己的最新季度比较"),
    ]
    for r in rows:
        ws.append(list(r))
    ws.append([])
    ws.append([sh.cell("本次使用的参数", font=FONT_S)])
    for k, v in p.items():
        ws.append([k, _v(v)])
