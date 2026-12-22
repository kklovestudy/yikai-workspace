"""《工作台.xlsx》筹码结构三页：筹码结构（全表）｜筹码查询（输入代码，整页联动）｜筹码行业（主导/边际资金分布）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
from openpyxl.chart import LineChart, Reference
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import chip
from .workbook import (DATE, F_HEAD, F_IN, F_SUB, FONT_H, FONT_NOTE, FONT_S, FONT_T, INT, NUM2, TEXT, YI, Sheet, _v)

P2 = '0.00;[Red]-0.00'                       # 百分点（数值本身已是 %）
P2S = '+0.00;[Red]-0.00;0.00'
CAT_COLOR = {"保险": "2E75B6", "公募": "ED7D31", "ETF": "A5A5A5", "外资": "70AD47", "南向": "C00000"}
F_CAT = {k: PatternFill("solid", fgColor=c) for k, c in
         {"保险": "DDEBF7", "公募": "FCE4D6", "ETF": "EDEDED", "外资": "E2EFDA", "南向": "F8CBAD"}.items()}
SHOW_CATS = chip.FUND_CATS + ["国家队", "社保养老", "私募", "其他资管", "员工持股", "控股股东/产业/个人", "H股其他", "非南向"]


def _div():
    return ColorScaleRule(start_type="num", start_value=-2, start_color="F8696B", mid_type="num", mid_value=0,
                          mid_color="FFFFFF", end_type="num", end_value=2, end_color="63BE7B")


def sheets(wb, con, p, r=None) -> dict:
    r = r or chip.summary(con, p)
    if not r.get("ok"):
        sh = Sheet(wb, "筹码结构", "806000")
        sh.ws.append([sh.cell("筹码结构", font=FONT_T)])
        sh.ws.append([sh.cell(r.get("msg", ""), font=FONT_NOTE)])
        return r
    ov = r["overview"].sort_values("mcap_yi", ascending=False)
    r["asof"] = pd.Timestamp(r["asof"]).date()
    pr = r["params"]
    # ------------------------------------------------------------ 筹码结构（全表）
    spec = [("代码", "code", TEXT, 11), ("名称", "name", TEXT, 10), ("类型", "类型", TEXT, 6), ("申万一级", "sw_l1", TEXT, 9),
            ("总市值\n(亿)", "mcap_yi", YI, 9), ("币种", "币种", TEXT, 5),
            ("主导资金", "主导资金", TEXT, 10), ("主导\n占比%", "主导占比", P2, 7), ("第二大", "第二大", TEXT, 11),
            ("边际资金", "边际资金", TEXT, 10), ("方向", "边际方向", TEXT, 6), ("边际变动\n(pct)", "边际变动", P2S, 8),
            ("其他明显变动(pct)", "其他明显变动", TEXT, 22)] + \
           [(f"{c}\n%", c, P2, 7) for c in chip.FUND_CATS] + \
           [(f"Δ{c}\n(pct)", "Δ" + c, P2S, 7) for c in chip.FUND_CATS] + \
           [("国家队\n%", "国家队", P2, 7), ("社保养老\n%", "社保养老", P2, 7), ("私募\n%", "私募", P2, 6),
            ("控股/产业\n/个人%", "控股股东/产业/个人", P2, 8), ("H股其他\n%", "H股其他", P2, 7), ("非南向\n(港股)%", "非南向", P2, 8),
            ("A股\n报告期", "A股报告期", DATE, 11), ("南向\n季末", "南向季末", DATE, 11), ("港股代码", "hk_code", TEXT, 9)]
    note = (f"占比=占总股本%（A+H 合并口径）。A股端=前十大流通股东按名称归类（外资里的陆股通用全量“陆股通持股”替换）；H股端=港交所南向持股。"
            f"主导资金=保险/公募/ETF/外资/南向 中占比最高（<{pr['dom_min']}%记“无明显机构主导”）；"
            f"边际资金=最近一季占比变动绝对值最大（<{pr['mar_min']}pct记“无明显变动”）。纯港股：南向≥{pr['hk_dom']}% 记南向主导，否则“境外/港资（推定）”。"
            "A股报告期列为空或较早＝iFinD 该季前十大明细尚未补齐，按最近可得报告期计算。")
    Sheet(wb, "筹码结构", "806000").table(ov, spec, f"筹码结构：A股≥{p.get('chip_a_mv_min', 200)}亿元、港股通≥{p.get('chip_h_mv_min', 200)}亿港元（截至 {r['asof']}）",
                                       note, cond=[(f"Δ{c}\n(pct)", _div()) for c in chip.FUND_CATS] +
                                       [("边际变动\n(pct)", _div())] +
                                       [(f"{c}\n%", ColorScaleRule(start_type="num", start_value=0, start_color="FFFFFF",
                                                                  end_type="percentile", end_value=95,
                                                                  end_color=CAT_COLOR[c])) for c in chip.FUND_CATS])

    # ------------------------------------------------------------ 筹码行业
    _industry(wb, ov)

    # ------------------------------------------------------------ 筹码查询（隐藏数据 + 联动页）
    _lookup(wb, r, ov)
    return {"ok": True, "n": len(ov), "asof": r["asof"],
            "dom": ov["主导资金"].value_counts().to_dict(),
            "marg": ov.loc[ov["边际资金"].isin(chip.FUND_CATS)].groupby(["边际资金", "边际方向"]).size().to_dict()}


def _industry(wb, ov):
    sh = Sheet(wb, "筹码行业", "806000")
    ws = sh.ws
    ws.append([sh.cell("筹码行业：各行业的主导资金与边际资金", font=FONT_T)])
    ws.append([sh.cell("家数统计（公司口径，A+H 只算一次）。边际资金只统计变动达到阈值的公司。", font=FONT_NOTE)])
    d = ov.copy()
    d["sw_l1"] = d["sw_l1"].fillna("（未分类）")
    dom = pd.crosstab(d["sw_l1"], d["主导资金"])
    m = d[d["边际资金"].isin(chip.FUND_CATS)].copy()
    m["k"] = m["边际资金"] + np.where(m["边际方向"] == "增持", "↑", "↓")
    mar = pd.crosstab(m["sw_l1"], m["k"]) if len(m) else pd.DataFrame(index=dom.index)
    dcols = [c for c in chip.FUND_CATS + ["无明显机构主导", "境外/港资（推定）"] if c in dom.columns]
    mcols = [f"{c}{s}" for c in chip.FUND_CATS for s in "↑↓" if f"{c}{s}" in mar.columns]
    t = dom[dcols].join(mar[mcols], how="left").fillna(0).astype(int)
    t.insert(0, "公司数", d.groupby("sw_l1").size())
    t = t.sort_values("公司数", ascending=False)
    hdr = ["申万一级"] + ["公司数"] + [f"主导:{c}" for c in dcols] + [f"边际:{c}" for c in mcols]
    ws.append([sh.cell(h, font=FONT_H, fill=F_HEAD, align=Alignment(wrap_text=True, horizontal="center")) for h in hdr])
    ws.row_dimensions[3].height = 30
    ws.column_dimensions["A"].width = 14
    for j in range(2, len(hdr) + 1):
        ws.column_dimensions[get_column_letter(j)].width = 9
    tot = ["合计", int(t["公司数"].sum())] + [int(t[c].sum()) for c in dcols + mcols]
    ws.append([sh.cell(x, font=Font(bold=True), fill=F_SUB) for x in tot])
    for ind, row in t.iterrows():
        ws.append([ind] + [int(v) for v in row.values])
    last = 4 + len(t)
    ws.conditional_formatting.add(f"C5:{get_column_letter(len(hdr))}{last}",
                                  ColorScaleRule(start_type="num", start_value=0, start_color="FFFFFF",
                                                 end_type="percentile", end_value=95, end_color="F4B084"))


def _lookup(wb, r, ov):
    st = r["series"].copy()
    qs = sorted(st["period"].unique())[-12:]
    qlab = [f"{pd.Timestamp(q).year}Q{pd.Timestamp(q).month // 3}" for q in qs]
    # 隐藏：_筹码主表
    hm = wb.create_sheet("_筹码主表")
    hm.sheet_state = "hidden"
    cols = ["code", "name", "类型", "sw_l1", "mcap_yi", "币种", "主导资金", "主导占比", "第二大", "边际资金", "边际方向", "边际变动",
            "其他明显变动", "A股报告期", "南向季末", "hk_code"]
    hm.append(cols)
    for row in ov[cols].itertuples(index=False):
        hm.append([("—" if (x is None or x == "" or x is pd.NaT or (isinstance(x, float) and not np.isfinite(x))) else _v(x))
                   for x in row])
    # 隐藏：_筹码代码（代码、简称、港股代码都能查）
    hc = wb.create_sheet("_筹码代码")
    hc.sheet_state = "hidden"
    for c, n, hk in ov[["code", "name", "hk_code"]].itertuples(index=False):
        hc.append([c, c])
        hc.append([n, c])
        if isinstance(hk, str) and hk and hk != c:
            hc.append([hk, c])
    # 隐藏：_筹码序列（key=公司|类别）
    hs = wb.create_sheet("_筹码序列")
    hs.sheet_state = "hidden"
    hs.append(["key"] + qlab)
    st = st[st["period"].isin(qs)]
    pv = st.pivot_table(index=["company", "category"], columns="period", values="pct_total", aggfunc="last")
    _a = st[~st["category"].isin(["南向", "H股其他", "非南向"])]
    have_q = _a.groupby("company")["period"].apply(set).to_dict()      # 该公司哪些季度有 A 股前十大数据
    for (co, ca), vals in pv.iterrows():
        cells = []
        for q in qs:
            v = vals.get(q)
            if v is not None and np.isfinite(v):
                cells.append(float(v))
            else:
                cells.append(0.0 if (ca in chip.FUND_CATS[:4] and q in have_q.get(co, set()) and ca != "南向") else "=NA()")
        hs.append([f"{co}|{ca}"] + cells)
    # 隐藏：_筹码明细（最新一期前十大流通股东；key=公司|名次）
    hd = wb.create_sheet("_筹码明细")
    hd.sheet_state = "hidden"
    hd.append(["key", "报告期", "股东", "资金性质", "占总股本%", "持股(万股)", "持股市值(亿)", "增减持"])
    for x in r["holders"].itertuples(index=False):
        hd.append([f"{x.code}|{int(x.rank)}", _v(x.period), x.holder, x.category, _v(x.pct_total),
                   _v(x.shares / 1e4 if x.shares is not None and np.isfinite(x.shares) else None),
                   _v(x.mv / 1e8 if x.mv is not None and np.isfinite(x.mv) else None), x.status])

    sh = Sheet(wb, "筹码查询", "806000")
    ws = sh.ws
    for col, wd in zip("ABCDEFGHIJKLMNOP", [2, 44, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12]):
        ws.column_dimensions[col].width = wd
    K = "$C$3"
    look = lambda h: f'=IFERROR(INDEX(_筹码主表!$A:$P,MATCH({K},_筹码主表!$A:$A,0),MATCH("{h}",_筹码主表!$1:$1,0)),"")'
    ws.append([None, sh.cell("筹码查询", font=FONT_T)])
    ws.append([None, sh.cell("输入代码或简称 →", font=FONT_S), sh.cell("601088.SH", fill=F_IN, font=Font(bold=True, size=12, color="0000CC")),
               sh.cell("（黄色格可改：A股代码、港股代码如 0700.HK、或简称）", font=FONT_NOTE)])
    ws.append([None, "解析代码", sh.cell('=IFERROR(INDEX(_筹码代码!$B:$B,MATCH($C$2,_筹码代码!$A:$A,0)),"未找到")', font=Font(bold=True)),
               sh.cell(look("name"), font=Font(bold=True, size=12)), sh.cell(look("类型")), sh.cell(look("sw_l1")),
               sh.cell(look("hk_code"))])
    ws.append([])
    ws.append([None, sh.cell("主导与边际", font=FONT_S)])
    blk = [("主导资金", "主导资金", None), ("主导占比%", "主导占比", P2), ("第二大", "第二大", None), ("边际资金", "边际资金", None),
           ("方向", "边际方向", None), ("边际变动(pct)", "边际变动", P2S), ("其他明显变动", "其他明显变动", None),
           ("A股报告期", "A股报告期", DATE), ("南向季末", "南向季末", DATE), ("总市值(亿)", "mcap_yi", YI)]
    ws.append([None, None] + [sh.cell(l, fill=F_SUB, font=Font(bold=True, size=9)) for l, _, _ in blk])
    ws.append([None, None] + [sh.cell(look(c), fmt=f, font=Font(bold=True)) for _, c, f in blk])
    ws.append([])
    # 序列表
    t0 = 9
    ws.append([None, sh.cell("资金性质占比（占总股本 %，季末）", font=FONT_S)])
    hdr_row = t0 + 1
    ws.append([None, sh.cell("资金性质", fill=F_HEAD, font=FONT_H)] + [sh.cell(q, fill=F_HEAD, font=FONT_H) for q in qlab])
    first = hdr_row + 1
    for i, c in enumerate(SHOW_CATS):
        rr = first + i
        row = [None, sh.cell(c, font=Font(bold=True), fill=F_CAT.get(c))]
        for j in range(len(qlab)):
            col = get_column_letter(3 + j)
            row.append(sh.cell(f'=IFERROR(INDEX(_筹码序列!$A:$M,MATCH({K}&"|"&$B{rr},_筹码序列!$A:$A,0),'
                               f'MATCH({col}${hdr_row},_筹码序列!$1:$1,0)),NA())', fmt=P2))
        ws.append(row)
    last = first + len(SHOW_CATS) - 1
    rng = f"C{first}:{get_column_letter(2 + len(qlab))}{last}"
    ws.conditional_formatting.add(rng, FormulaRule(formula=[f"ISERROR(C{first})"], font=Font(color="FFFFFF"), stopIfTrue=True))
    ws.conditional_formatting.add(f"C{first}:{get_column_letter(2 + len(qlab))}{first + len(chip.FUND_CATS) - 1}",
                                  ColorScaleRule(start_type="num", start_value=0, start_color="FFFFFF", end_type="max",
                                                 end_color="9BC2E6"))
    ws.append([])
    # 前十大流通股东
    h0 = last + 2
    ws.append([None, sh.cell("最新前十大流通股东（A股；占总股本 %）", font=FONT_S)])
    dh = ["股东", "名次", "资金性质", "占总股本%", "持股(万股)", "持股市值(亿)", "增减持", "报告期"]
    ws.append([None] + [sh.cell(h, fill=F_HEAD, font=FONT_H) for h in dh])
    for k in range(1, 11):
        f = lambda col: f'=IFERROR(INDEX(_筹码明细!${col}:${col},MATCH({K}&"|"&{k},_筹码明细!$A:$A,0)),"")'
        ws.append([None, sh.cell(f("C")), k, sh.cell(f("D")), sh.cell(f("E"), fmt=P2), sh.cell(f("F"), fmt=YI),
                   sh.cell(f("G"), fmt=YI), sh.cell(f("H")), sh.cell(f("B"), fmt=DATE)])
    # 图表：五类资金
    ch = LineChart()
    ch.title = "资金性质占比（占总股本 %）"
    ch.height, ch.width = 8, 22
    ch.add_data(Reference(ws, min_col=2, max_col=2 + len(qlab), min_row=first, max_row=first + len(chip.FUND_CATS) - 1),
                from_rows=True, titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=3, max_col=2 + len(qlab), min_row=hdr_row))
    for s, c in zip(ch.series, chip.FUND_CATS):
        s.graphicalProperties.line.solidFill = CAT_COLOR[c]
        s.graphicalProperties.line.width = 22000
        s.smooth = False
    ws.add_chart(ch, f"B{h0 + 14}")
