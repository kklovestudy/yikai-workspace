"""HTML 报告：个股“叙事穿透”与产业链叙事。

从财务工作台搬来，计算改用工作台现在的口径（DCF 按实际剩余时间折现、按公司适用的折现率、剩余季度法外推），和原程序不同的地方见现状说明 6.3。

框架沿用你给的两个案例：
- 个股（比亚迪案例）：叙事先行（DCF 反算 L）→ 财报验证（单季/累计/年度）→ 财务质量五维 → 兑现历史 → 预期差与跟踪信号
- 产业链（半导体设备案例）：现价隐含 L 总表 → 合计 L/E3 → 叙事变化与涨跌拆分（盈利预测效应 vs 倍数效应，Shapley）
   → 季报现实 → 隐含终局收入（自洽性检查的起点）

报告里能用数据算出来的部分全部自动生成；需要读公告、研报、产业数据才能写的判断（逐科目解读、产业空间、风险清单），
以“待补充”框列出要回答的问题——可在对话里让 Claude 结合 iFinD/公告补写。
"""
from __future__ import annotations

import datetime as dt
import html
import math

import numpy as np
import pandas as pd

from . import calc, dcf, paths

# ================================================================ 样式
CSS = """
:root{--ink:#1b1e23;--sub:#5d6472;--line:#e3e6ea;--accent:#b3352b;--blue:#2c6ea8;--green:#1e6b3a;--bg:#fbfaf7;--card:#fff;--soft:#f4f1ea}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;color:var(--ink);background:var(--bg);line-height:1.85;font-size:15px}
.page{max-width:1120px;margin:0 auto;padding:0 30px 90px}
h1,h2,h3{font-family:Georgia,"Songti SC","SimSun",serif;line-height:1.45;margin:0}
h1{font-size:32px} h2{font-size:23px;margin:46px 0 6px;padding-top:10px;border-top:2px solid var(--ink)}
h3{font-size:17.5px;margin:30px 0 10px;color:#22262c}
p{margin:10px 0;text-align:justify}
header{padding:50px 0 24px;border-bottom:3px solid var(--ink)}
.eyebrow{font-size:12px;letter-spacing:3px;color:var(--accent);font-weight:700;margin-bottom:12px}
.sub{font-size:15px;color:var(--sub);margin-top:8px}
.meta{display:grid;grid-template-columns:repeat(4,1fr);margin-top:22px;border-top:1px solid var(--line);border-left:1px solid var(--line)}
.meta div{border-right:1px solid var(--line);border-bottom:1px solid var(--line);padding:9px 14px;font-size:13px}
.meta b{display:block;font-size:11.5px;color:var(--sub);font-weight:600;letter-spacing:1px}
.disc{margin-top:16px;padding:11px 16px;background:#f7f4ee;border-left:4px solid var(--accent);font-size:12.5px;color:var(--sub)}
nav{position:sticky;top:0;z-index:9;background:rgba(251,250,247,.95);border-bottom:1px solid var(--line);margin:0 -30px 24px;padding:8px 30px;font-size:12.5px;display:flex;gap:16px;flex-wrap:wrap}
nav a{color:var(--sub);text-decoration:none} nav a:hover{color:var(--accent)}
.kf{background:var(--card);border:1px solid var(--line);border-top:4px solid var(--ink);padding:20px 26px;margin:24px 0 30px}
.kf ol{margin:6px 0 0;padding-left:22px} .kf li{margin:7px 0}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:3px;margin-right:6px;font-weight:700}
.t-pos{background:#e8f2ea;color:#1e6b3a}.t-neg{background:#fbecea;color:#a5322a}.t-neu{background:#eef0f4;color:#4a5361}
table{border-collapse:collapse;width:100%;margin:12px 0 6px;font-size:13.2px;background:var(--card)}
th{background:#22262c;color:#fff;font-weight:600;padding:7px 9px;text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
td{padding:6px 9px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
tr:hover td{background:#faf8f3}
td.neg{color:#a5322a} td.pos{color:#1e6b3a}
.cap{font-size:12.3px;color:var(--sub);margin-bottom:16px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.card{background:var(--card);border:1px solid var(--line);padding:14px 18px}
.todo{background:#fffdf5;border:1px dashed #d4b106;padding:14px 20px;margin:16px 0}
.todo b{color:#8a6d00}
.rate{font-weight:700;padding:1px 8px;border-radius:3px}
.r-优秀{background:#d8efdf;color:#1e6b3a}.r-良好{background:#e8f2ea;color:#2f7d46}.r-中等{background:#eef0f4;color:#4a5361}
.r-偏弱{background:#fbecea;color:#a5322a}.r-危险{background:#a5322a;color:#fff}.r-数据不足{background:#f3f3f3;color:#999}
svg text{font-family:-apple-system,"Microsoft YaHei",sans-serif}
footer{margin-top:50px;font-size:12px;color:var(--sub);border-top:1px solid var(--line);padding-top:14px}
"""

NARR_MEANING = {
    "衰退叙事": "终局利润不到 E3 的 60%：按周期见顶、深度回落定价。",
    "下滑叙事": "E3 之后利润逐年下滑：市场把 E3 当作利润高点。",
    "平台叙事": "终局≈E3：增长到 E3 后横住——“兑现型”资产的主要来源。",
    "温和成长": "E3 之后仍有温和增长（过渡期年化约 3%–10%）。",
    "长坡厚雪": "E3 之后仍有较长增长期，估值久期长。",
    "极限叙事": "终局为 E3 的 4 倍以上：天花板几乎没有容错率，考验交易而非价值判断。",
    "困境反转（当前亏损）": "当前亏损，市值反映的是扭亏后的利润空间。",
    "亏损/特殊（单独建模）": "E3≤0 或市值低于前三年利润现值，统一模型不适用，需单独建模。",
}
BIZ_DECOMP = {
    "科技成长": ("下游资本开支 × 价值量占比 × 份额 × 净利率", "份额、净利率"),
    "新能源与高端制造": ("出货量 × 单位净利", "单位净利（如单 Wh / 单车净利）"),
    "创新药": ("Σ 管线峰值销售 × 成功率 × 净利率", "管线成功率"),
    "品牌消费": ("销量 × 价格 × 净利率", "价格与渠道库存"),
    "周期资源": ("产量 × (长期价格 − 成本)", "隐含长期商品价格"),
    "金融": ("净资产 × 稳态 ROE", "稳态 ROE"),
    "公用事业/类债": ("L ≈ E3", "隐含折现率"),
}


# ================================================================ 工具
def esc(s):
    return html.escape(str(s))


def fmt(v, kind="yi"):
    if v is None or (isinstance(v, float) and not math.isfinite(v)) or (isinstance(v, (np.floating,)) and not np.isfinite(v)):
        return "—"
    v = float(v)
    if kind == "yi":
        return f"{v:,.2f}" if abs(v) < 100 else f"{v:,.1f}"
    if kind == "x":
        return f"{v:.2f}×"
    if kind == "pct":
        return f"{v * 100:.1f}%"
    if kind == "pp":
        return f"{v * 100:+.1f}pp"
    if kind == "n2":
        return f"{v:.2f}"
    return str(v)


def cls(v):
    try:
        return "neg" if float(v) < 0 else ""
    except (TypeError, ValueError):
        return ""


def table(headers, rows, kinds=None):
    kinds = kinds or [None] * len(headers)
    h = "<table><tr>" + "".join(f"<th>{esc(x)}</th>" for x in headers) + "</tr>"
    for r in rows:
        tds = []
        for v, k in zip(r, kinds):
            if k is None:
                tds.append(f"<td>{v if isinstance(v, str) and v.startswith('<') else esc('—' if v is None else v)}</td>")
            else:
                tds.append(f'<td class="{cls(v)}">{fmt(v, k)}</td>')
        h += "<tr>" + "".join(tds) + "</tr>"
    return h + "</table>"


def svg_bars(labels, values, title="", kind="yi", w=1040, h=260, color="#2c6ea8", ref=None, ref_label=""):
    vals = [v if v is not None and np.isfinite(v) else 0 for v in values]
    n = max(1, len(vals))
    vmax, vmin = max(vals + [0]), min(vals + [0])
    if ref is not None:
        vmax = max(vmax, ref)
    span = (vmax - vmin) or 1
    pl, pr, pt, pb = 50, 20, 50, 46
    bw = (w - pl - pr) / n
    y = lambda v: pt + (vmax - v) / span * (h - pt - pb)
    s = [f'<svg viewBox="0 0 {w} {h}" width="100%"><text x="{pl}" y="18" font-size="13" font-weight="700">{esc(title)}</text>',
         f'<line x1="{pl}" x2="{w - pr}" y1="{y(0)}" y2="{y(0)}" stroke="#999"/>']
    for i, (lab, v) in enumerate(zip(labels, vals)):
        x = pl + i * bw + bw * 0.15
        top, bot = (y(v), y(0)) if v >= 0 else (y(0), y(v))
        c = color if v >= 0 else "#b3352b"
        s.append(f'<rect x="{x:.1f}" y="{top:.1f}" width="{bw * 0.7:.1f}" height="{max(bot - top, 0.5):.1f}" fill="{c}"/>')
        s.append(f'<text x="{x + bw * 0.35:.1f}" y="{top - 4:.1f}" font-size="10.5" text-anchor="middle">{fmt(values[i], kind)}</text>')
        s.append(f'<text x="{x + bw * 0.35:.1f}" y="{h - pb + 16}" font-size="11" text-anchor="middle">{esc(lab)}</text>')
    if ref is not None:
        s.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y(ref)}" y2="{y(ref)}" stroke="#b3352b" stroke-dasharray="5,4"/>'
                 f'<text x="{w - pr}" y="20" font-size="12" fill="#b3352b" text-anchor="end">- - {esc(ref_label)}</text>')
    return "".join(s) + "</svg>"


def svg_hbars(labels, values, title="", kind="x", w=1040, ref=None):
    vals = [v if v is not None and np.isfinite(v) else 0 for v in values]
    n = len(vals)
    h = 34 + n * 24
    vmax = max(vals + [ref or 0, 0.0001])
    pl, pr = 150, 70
    s = [f'<svg viewBox="0 0 {w} {h}" width="100%"><text x="0" y="16" font-size="13" font-weight="700">{esc(title)}</text>']
    for i, (lab, v) in enumerate(zip(labels, vals)):
        yy = 28 + i * 24
        L = max(v, 0) / vmax * (w - pl - pr)
        s.append(f'<text x="{pl - 8}" y="{yy + 14}" font-size="12" text-anchor="end">{esc(lab)}</text>'
                 f'<rect x="{pl}" y="{yy + 3}" width="{L:.1f}" height="15" fill="#2c6ea8"/>'
                 f'<text x="{pl + L + 6:.1f}" y="{yy + 15}" font-size="11.5">{fmt(values[i], kind)}</text>')
    if ref is not None:
        x = pl + ref / vmax * (w - pl - pr)
        s.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="24" y2="{h}" stroke="#b3352b" stroke-dasharray="4,3"/>')
    return "".join(s) + "</svg>"


def page(title, eyebrow, sub, meta: dict, nav: list, body: str, disc: str):
    m = "".join(f"<div><b>{esc(k)}</b>{esc(v)}</div>" for k, v in meta.items())
    n = "".join(f'<a href="#{a}">{esc(t)}</a>' for a, t in nav)
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><style>{CSS}</style></head><body><div class="page">
<header><div class="eyebrow">{esc(eyebrow)}</div><h1>{esc(title)}</h1><div class="sub">{esc(sub)}</div>
<div class="meta">{m}</div><div class="disc">{disc}</div></header>
<nav>{n}</nav>{body}
<footer>个人财务数据工作台 · 生成于 {dt.datetime.now():%Y-%m-%d %H:%M} · 数据：DuckDB（Wind 插件 / 首次建库 iFinD）· 方法：邹佩轩 DCF 反算终局。不构成投资建议。</footer>
</div></body></html>"""


def _resolve(con, t):
    t = t.strip()
    r = con.execute("select code, name from security where code=? or name=? limit 1", [t.upper(), t]).fetchone()
    if not r:
        raise SystemExit(f"找不到证券：{t}")
    return r


DISC = ("⚠ 反算以卖方一致预期 E1/E2/E3 为输入，一致预期存在更新滞后；报告同时给出“兑现折扣口径”和“季报校正口径”，"
        "两者均为机械推算，仅供参考，不构成投资建议。")


# ================================================================ 个股报告
def stock_report(con, p, target: str):
    code, name = _resolve(con, target)
    res = calc.master(con, p)
    m, meta = res["master"], res["meta"]
    row = m[m["code"] == code]
    if row.empty:
        raise SystemExit(f"{code} 不在当前主表中")
    r = row.iloc[0]
    base = meta["base"]
    y1, y2, y3 = meta["years"]
    N, t1, g, rate = int(p["N"]), meta["t1"], float(p["g"]), float(r["折现率"])
    hc = float(p["e_haircut"])
    V, E0, E1, E2, E3 = r["market_cap"], r["E0"], r["E1"] * hc, r["E2"] * hc, r["E3"] * hc

    W = V - r["未派年报股息"]

    w = calc.fin_wide(con, since=int(p["backfill_from"]))
    w = w[w["code"] == code].sort_values("period")
    sq = calc.single_quarter(w).sort_values("period")
    ann = w[w["q"] == 4].set_index("year")
    rd = res["real_detail"]
    rd = rd[rd["code"] == code].sort_values("y")
    qt = calc.quarterly_tracking(con, p, w)
    qt = qt[qt["code"] == code]
    qrow = qt.iloc[0] if len(qt) else None

    # ---------- 1. 叙事先行
    sens = []
    for tag, x in p.rates.items():
        L, md = r[f"L_{tag}"], r[f"mode_{tag}"]
        sens.append([f"{x:.0%}" + ("（本公司适用）" if x == rate else ""), L, L / E3 if E3 and E3 > 0 else None,
                     L / E0 if E0 and E0 > 0 else None,
                     (L / E3) ** (1 / N) - 1 if (E3 and E3 > 0 and L and L > 0) else None, md or "—"])
    # 兑现折扣口径
    alt_rows = []
    disc = r["兑现率_中位数"]
    if pd.notna(disc) and r["兑现率_样本年数"] >= int(p["my_min_years"]):
        d = float(np.clip(disc, 0.5, 1.2))
        L, md = dcf.solve_L([W], [E1 * d], [E2 * d], [E3 * d], rate, g, N, t1)
        alt_rows.append([f"兑现折扣口径（E×{d:.2f}）", L[0], L[0] / (E3 * d) if E3 * d > 0 else None,
                         f"E1/E2/E3 = {fmt(E1 * d)} / {fmt(E2 * d)} / {fmt(E3 * d)}"])
    # 季报校正口径
    corr_note = ""
    if qrow is not None and int(qrow["year"]) == y1 and int(qrow["q"]) < 4 and pd.notna(qrow["季节性外推全年"]) \
            and E1 and E1 > 0:
        k = float(qrow["季节性外推全年"]) / E1
        L, md = dcf.solve_L([W], [E1 * k], [E2 * k], [E3 * k], rate, g, N, t1)
        alt_rows.append([f"季报校正口径（E×{k:.2f}）", L[0], L[0] / (E3 * k) if E3 * k > 0 else None,
                         f"按季报外推 {y1} 年 {fmt(E1 * k)} 亿，E2/E3 同比例调整"])
        corr_note = (f"{qrow['period']:%Y-%m-%d} 累计归母 {fmt(qrow['YTD归母净利'])} 亿，完成一致预期 {fmt(qrow['完成度'], 'pct')}"
                     f"（去年同期完成 {fmt(qrow['去年同期完成度'], 'pct')}）。若全年兑现一致预期 {fmt(qrow['当年一致预期'])} 亿，剩余期需完成 "
                     f"{fmt(qrow['剩余需完成'])} 亿，隐含同比 {fmt(qrow['剩余期隐含同比'], 'pct')}；按去年剩余季度利润 × √今年累计同比倍数外推，全年约 "
                     f"{fmt(qrow['季节性外推全年'])} 亿（为一致预期的 {fmt(qrow['外推/一致预期'], 'pct')}）。")
    narr = r["叙事类型"]
    path = None
    if r["求解"] in ("geo", "lin"):
        path = dcf.path(E3, r["L"], r["求解"], N)
    labels = [f"{base}A", f"{y1}E", f"{y2}E", f"{y3}E"] + [str(y3 + i) for i in range(1, N + 1)]
    vals = [E0, E1, E2, E3] + (list(path) if path is not None else [None] * N)
    chart = svg_bars(labels, vals, f"利润路径：实际 → 一致预期 → 市值隐含的过渡路径（r={rate:.0%}）", ref=r["L"],
                     ref_label=f"终局 L = {fmt(r['L'])} 亿")

    # 终局拆解
    biz = r["商业模式"] or "未分类"
    last_rev = ann["revenue"].dropna().iloc[-1] if "revenue" in ann and ann["revenue"].notna().any() else None
    eq = ann["equity_parent"].dropna().iloc[-1] if "equity_parent" in ann and ann["equity_parent"].notna().any() else None
    margins = (ann["net_profit_parent"] / ann["revenue"]).dropna() if "revenue" in ann else pd.Series(dtype=float)
    best_m = margins.tail(6).max() if len(margins) else None
    implied = []
    if eq and r["L"] and eq > 0:
        implied.append(["隐含稳态 ROE（L ÷ 当前归母净资产）", fmt(r["L"] / eq, "pct"), "金融、公用事业、周期类最有参考意义"])
    if last_rev and r["L"] and last_rev > 0:
        implied.append([f"隐含净利率（L ÷ {base} 年营收）", fmt(r["L"] / last_rev, "pct"), "若营收不再增长，需要的净利率"])
    if best_m and best_m > 0 and r["L"]:
        implied.append([f"隐含终局营收（L ÷ 近 6 年最高净利率 {fmt(best_m, 'pct')}）", fmt(r["L"] / best_m) + " 亿",
                        f"相当于 {base} 年营收的 {fmt(r['L'] / best_m / last_rev, 'x') if last_rev else '—'}"])
    decomp = BIZ_DECOMP.get(biz)

    s1 = f"""<h2 id="s1">一、叙事先行：反算股价隐含的终局利润</h2>
<p>以 {meta['mkt_date']} 总市值 <b>{fmt(V)} 亿元</b>、{base} 年归母净利 E0={fmt(E0)} 亿、一致预期 E1/E2/E3={fmt(E1)}/{fmt(E2)}/{fmt(E3)} 亿
（Wind 90 天领先预测，截至 {meta['cons_date']}{'，统一×' + str(hc) if hc != 1 else ''}）为输入{f"（市值先扣还没派的 {base} 年股息 {fmt(V - W)} 亿）" if V > W else ""}，按统一 DCF（E1 折现 {t1:.2f} 年，本公司适用折现率 {rate:.0%}）：
{y3} 年后 {N} 年等比过渡到终局 L，此后永续（g={g:.0%}）。</p>
{table(["折现率", "隐含终局利润 L（亿）", "L/E3", "L/E0", "过渡期年化增速", "求解"], sens, [None, "yi", "x", "x", "pct", None])}
<div class="cap">表 1-1　DCF 敏感性。分歧度（E3 标准差/均值）= {fmt(r['分歧度'], 'pct')}；动态 PE = {fmt(r['动态PE'], 'n2')}。</div>
{table(["校正口径", f"隐含 L（{rate:.0%}）", "L/E3", "说明"], alt_rows, [None, "yi", "x", None]) if alt_rows else ""}
{f'<div class="cap">表 1-2　并列口径。{esc(corr_note)}</div>' if alt_rows else ""}
{chart}
<h3>叙事类型：{esc(narr or '—')}</h3><p>{esc(NARR_MEANING.get(narr, ''))}</p>
<h3>把 L 拆成可检验的经营假设（商业模式：{esc(biz)}）</h3>
{f"<p>终局拆解：<b>{esc(decomp[0])}</b>；需要反解的关键变量：<b>{esc(decomp[1])}</b>。</p>" if decomp else
 "<p>该股尚未在《参数设置.xlsx》→《商业模式》中分类；分类后报告会给出对应的终局拆解公式。</p>"}
{table(["隐含变量", "数值", "解读"], implied) if implied else ""}
<div class="todo"><b>待补充（产业空间对照）</b>：用 {esc(decomp[0] if decomp else '行业空间 × 份额 × 利润率')} 做悲观/中性/乐观三档的
{y3 + N} 年稳态测算，与上表三档 L 对照，判断市场定价落在产业空间的哪个位置。</div>"""

    # ---------- 2. 财报验证
    sq8 = sq.tail(8).copy()
    sq8["lab"] = [f"{d.year}Q{d.month // 3}" for d in sq8["period"]]
    prev = sq.set_index("period")
    rows = []
    for _, x in sq8.iterrows():
        ly = x["period"] - pd.DateOffset(years=1)
        lyv = prev.loc[ly] if ly in prev.index else None
        gm = 1 - x["operating_cost"] / x["revenue"] if x.get("revenue") else None
        rows.append([x["lab"], x.get("revenue"),
                     (x["revenue"] / lyv["revenue"] - 1) if lyv is not None and lyv["revenue"] and lyv["revenue"] > 0 else None,
                     x.get("net_profit_parent"),
                     (x["net_profit_parent"] / lyv["net_profit_parent"] - 1)
                     if lyv is not None and lyv["net_profit_parent"] and lyv["net_profit_parent"] > 0 else None,
                     gm, x.get("operating_cash_flow")])
    t_sq = table(["单季", "营收", "营收同比", "归母净利", "归母同比", "毛利率", "经营现金流"], rows,
                 [None, "yi", "pct", "yi", "pct", "pct", "yi"])
    ch_sq = svg_bars(list(sq8["lab"]), list(sq8["net_profit_parent"]), "单季归母净利润（亿元）", color="#22262c", h=220)

    yrs = [y for y in ann.index if y >= int(p["backfill_from"])]

    def a(col, y):
        return ann[col].get(y) if col in ann else None

    def ratio(n_, d_, y, positive=False):  # positive：分母不为正时留空，两个负数相除没有意义
        nv, dv = a(n_, y), a(d_, y)
        if positive and dv is not None and dv <= 0:
            return None
        return nv / dv if nv is not None and dv not in (None, 0) and pd.notna(nv) and pd.notna(dv) else None

    arows = []
    spec = [("营业总收入", lambda y: a("revenue", y), "yi"), ("归母净利润", lambda y: a("net_profit_parent", y), "yi"),
            ("毛利率", lambda y: None if (cost := ratio("operating_cost", "revenue", y)) is None else 1 - cost, "pct"),
            ("经营现金流/归母", lambda y: ratio("operating_cash_flow", "net_profit_parent", y, True), "x"),
            ("资本开支", lambda y: a("capex", y), "yi"),
            ("自由现金流", lambda y: (a("operating_cash_flow", y) - a("capex", y))
             if pd.notna(a("operating_cash_flow", y)) and pd.notna(a("capex", y)) else None, "yi"),
            ("ROE（期末）", lambda y: ratio("net_profit_parent", "equity_parent", y, True), "pct"),
            ("资产负债率", lambda y: ratio("total_liabilities", "total_assets", y), "pct"),
            ("存货", lambda y: a("inventory", y), "yi"), ("应收账款", lambda y: a("accounts_receivable", y), "yi"),
            ("合同负债", lambda y: a("contract_liabilities", y), "yi")]
    for lab, fn, k in spec:
        arows.append((lab, [fn(y) for y in yrs], k))
    t_ann = "<table><tr><th>项目</th>" + "".join(f"<th>{y}</th>" for y in yrs) + "</tr>" + "".join(
        f"<tr><td>{esc(l)}</td>" + "".join(f'<td class="{cls(v)}">{fmt(v, k)}</td>' for v in vs) + "</tr>"
        for l, vs, k in arows) + "</table>"
    s2 = f"""<h2 id="s2">二、财报验证：单季、累计与年度</h2>
<h3>2.1 最近 8 个单季</h3>{t_sq}<div class="cap">单季值由累计值相减得到（Q2=H1−Q1，Q4=年报−Q3）。</div>{ch_sq}
<h3>2.2 累计进度 vs 全年一致预期</h3><p>{esc(corr_note) if corr_note else '最新报告期为年报或数据不足，不做季节性外推。'}</p>
<h3>2.3 年度趋势</h3>{t_ann}
<div class="todo"><b>待补充（三张表逐科目）</b>：参照比亚迪案例逐项解读——①收入与成本：量价拆分、结构变化；②期间费用：研发费用化率、费用率变化；
③其他收益/投资收益/减值：利润中的“技术成分”；④营运资本：存货、应收、应付、合同负债的变化方向与行业地位；⑤资本开支与筹资：扩张节奏与现金安全垫；
⑥三表勾稽：利润、资产与现金的三角验证。全部科目可在财务数据库里查。</div>"""

    # ---------- 3. 财务质量五维
    q5 = _quality5(ann, yrs)
    s3 = f"""<h2 id="s3">三、财务质量五维评估</h2>
{table(["维度", "关键指标", "数值", "评级", "规则"], [[d, k, v, f'<span class="rate r-{rt}">{rt}</span>', rule] for d, k, v, rt, rule in q5])}
<div class="cap">评级为基于年报数据的机械规则（{yrs[-1] if yrs else ''} 年 vs 上一年），用于提示而非结论；评级标准：优秀/良好/中等/偏弱/危险。</div>"""

    # ---------- 4. 兑现历史
    rr = [[int(x.y), str(x.asof_date)[:10], x.e_q1, x.act, x.ratio] for x in rd.itertuples()]
    ch_r = svg_bars([str(x[0]) for x in rr], [x[4] for x in rr], "兑现率：全年实际 ÷ 当年 Q1 末一致预期", kind="pct", ref=1.0,
                    ref_label="100%", h=220) if rr else ""
    s4 = f"""<h2 id="s4">四、兑现历史：卖方预期靠不靠得住</h2>
<p>近 {p['my_years']} 年兑现率中位数 <b>{fmt(r['兑现率_中位数'], 'pct')}</b>，最差 {fmt(r['兑现率_最差'], 'pct')}，
落在 ±10% 以内的年份占 {fmt(r['兑现率_±10%内占比'], 'pct')}；业绩波动率（归母净利对数增速标准差）{fmt(r['业绩波动率'], 'n2')}，
近 {p['my_vol_years']} 年亏损 {int(r['亏损年数']) if pd.notna(r['亏损年数']) else '—'} 年。
兑现型判断：我的规则 {'✓' if r['兑现型_我的规则'] else '✗'}（L/E3 {'✓' if r['条件_L/E3'] else '✗'}｜兑现率 {'✓' if r['条件_兑现率'] else '✗'}｜波动率 {'✓' if r['条件_波动率'] else '✗'}）；
模板规则 {'✓' if r['兑现型_模板规则'] else '✗'}。</p>
{table(["年度", "预期截止日", "Q1 末一致预期", "全年实际", "兑现率"], rr, [None, None, "yi", "yi", "pct"]) if rr else "<p>无兑现率数据。</p>"}
{ch_r}"""

    # ---------- 5. 预期差与信号
    sig = _signals(r, qrow, ann, yrs, p, N)
    s5 = f"""<h2 id="s5">五、预期差与跟踪信号</h2><div class="kf"><ol>{''.join(f'<li>{x}</li>' for x in sig)}</ol></div>
<div class="todo"><b>待补充（风险清单与关键词热度）</b>：列出 5–8 条可证伪的风险（触发条件 → 影响路径 → 观测指标），
并检索近 3 个月公告、新闻与券商观点，判断叙事是否在变化。</div>"""

    # ---------- 核心结论
    kf = [f'<span class="tag t-neu">叙事</span>现价隐含终局利润 L={fmt(r["L"])} 亿（r={rate:.0%}），L/E3={fmt(r["L/E3"], "x")}，'
          f'L/E0={fmt(r["L/E0"], "x")}，属于<b>{esc(narr)}</b>。',
          f'<span class="tag {"t-pos" if (r["兑现率_中位数"] or 0) >= 0.9 else "t-neg"}">兑现</span>历史兑现率中位数 '
          f'{fmt(r["兑现率_中位数"], "pct")}，兑现折扣后 L/E3={fmt(r["L/E3_兑现折扣"], "x")}。']
    if qrow is not None and pd.notna(qrow.get("外推/一致预期")):
        tg = "t-neg" if qrow["外推/一致预期"] < 1 - _err(qrow) else "t-pos"
        kf.append(f'<span class="tag {tg}">季报</span>{qrow["period"]:%Y-%m-%d} 单季归母同比 {fmt(qrow["单季归母同比"], "pct")}；'
                  f'按季报外推的全年利润为一致预期的 {fmt(qrow["外推/一致预期"], "pct")}。')
    kf.append(f'<span class="tag t-neu">估值</span>PB {fmt(r["PB"], "n2")}，动态 PE {fmt(r["动态PE"], "n2")}，'
              f'预测股息率 {fmt(r["预测股息率"], "pct")}，净现金/市值 {fmt(r["净现金/总市值"], "pct")}。')
    body = f'<div class="kf"><h3 style="margin-top:0">核心结论</h3><ol>{"".join(f"<li>{x}</li>" for x in kf)}</ol></div>' \
           + s1 + s2 + s3 + s4 + s5 + _method(p, t1)
    title = f"{name} 叙事穿透与财报分析"
    lp = w["period"].max()
    html_s = page(title, "STOCK · NARRATIVE × FINANCIALS", f"{code}｜{r['sw_l1']}｜商业模式：{biz}",
                  {"总市值": f"{fmt(V)} 亿元（{meta['mkt_date']}）", "最新报告期": f"{lp:%Y-%m-%d}" if pd.notna(lp) else "—",
                   "一致预期截至": str(meta["cons_date"]), "叙事类型": narr or "—"},
                  [("s1", "叙事先行"), ("s2", "财报验证"), ("s3", "质量五维"), ("s4", "兑现历史"), ("s5", "预期差"), ("m", "方法")],
                  body, DISC)
    out = paths.REPORTS / f"{paths.file_name(name)}_{code}_叙事穿透_{dt.date.today():%Y%m%d}.html"
    out.write_text(html_s, encoding="utf-8")
    return out


def _quality5(ann, yrs):
    if len(yrs) < 2:
        return [["—", "数据不足", "", "数据不足", ""]]
    y, y0 = yrs[-1], yrs[-2]

    def g(c, yy):  # 缺数据统一成 None：NaN 参与比较总是 False，会落到最差的评级
        v = ann[c].get(yy) if c in ann else None
        return None if v is None or pd.isna(v) else v

    def growth(c):
        a, b = g(c, y), g(c, y0)
        return a / b - 1 if a is not None and b else None

    out = []
    # 盈利质量
    gm = lambda yy: 1 - g("operating_cost", yy) / g("revenue", yy) if g("revenue", yy) and g("operating_cost", yy) is not None else None
    dgm = (gm(y) - gm(y0)) if gm(y) is not None and gm(y0) is not None else None
    ded = g("np_deducted", y) / g("net_profit_parent", y) if g("np_deducted", y) is not None and (g("net_profit_parent", y) or 0) > 0 else None
    rt = "数据不足" if dgm is None else ("优秀" if dgm > 0.01 and (ded is None or ded >= 0.9) else "良好" if dgm >= 0 else
                                       "中等" if dgm > -0.02 else "偏弱")
    out.append(["盈利质量", "毛利率变化 / 扣非占比", f"{fmt(dgm, 'pp')} / {fmt(ded, 'pct')}", rt, "毛利率改善且扣非≥90% 为优"])
    # 资产质量
    rv, inv, ar = growth("revenue"), growth("inventory"), growth("accounts_receivable")
    gw = g("goodwill", y) / g("equity_parent", y) if (g("equity_parent", y) or 0) > 0 and g("goodwill", y) is not None else 0
    gaps = [x - rv for x in (inv, ar) if x is not None and rv is not None]
    if rv is None or not gaps:
        rt = "数据不足"
    else:
        worst = max(gaps)
        rt = "危险" if worst > 0.5 or (gw or 0) > 0.5 else "偏弱" if worst > 0.2 or (gw or 0) > 0.3 else \
            "中等" if worst > 0.05 else "良好"
    out.append(["资产质量", "存货/应收增速 − 营收增速；商誉/净资产",
                f"{fmt((inv - rv) if inv is not None and rv is not None else None, 'pp')} / "
                f"{fmt((ar - rv) if ar is not None and rv is not None else None, 'pp')}；{fmt(gw, 'pct')}", rt,
                "经营性资产增速显著快于营收为弱"])
    # 现金流质量
    ocf, np_, cap = g("operating_cash_flow", y), g("net_profit_parent", y), g("capex", y)
    r_ = ocf / np_ if ocf is not None and np_ and np_ > 0 else None
    fcf = ocf - cap if ocf is not None and cap is not None else None
    rt = "数据不足" if r_ is None else ("危险" if ocf < 0 else "优秀" if r_ >= 1.2 and (fcf or 0) > 0 else
                                     "良好" if r_ >= 1 else "中等" if r_ >= 0.7 else "偏弱")
    out.append(["现金流质量", "经营现金流/归母；自由现金流", f"{fmt(r_, 'x')}；{fmt(fcf)} 亿", rt, "OCF/归母≥1.2 且 FCF>0 为优"])
    # 产业链地位
    def pos(yy):
        up = sum(v for v in (g("accounts_payable", yy), g("notes_payable", yy), g("contract_liabilities", yy)) if v is not None and pd.notna(v))
        dn = sum(v for v in (g("accounts_receivable", yy), g("receivables_financing", yy)) if v is not None and pd.notna(v))
        return up / dn if dn else None
    p1, p0 = pos(y), pos(y0)
    rt = "数据不足" if p1 is None else ("优秀" if p1 >= 2 and (p0 is None or p1 >= p0) else "良好" if p1 >= 1.2 else
                                      "中等" if p1 >= 0.8 else "偏弱")
    out.append(["产业链地位", "（应付+票据+合同负债）÷（应收+应收融资）", f"{fmt(p1, 'x')}（上年 {fmt(p0, 'x')}）", rt,
                "占用上下游资金越多地位越强"])
    # 再投资效率
    roe = np_ / g("equity_parent", y) if np_ is not None and (g("equity_parent", y) or 0) > 0 else None
    turn = lambda yy: g("revenue", yy) / g("fixed_assets_total", yy) if g("fixed_assets_total", yy) and g("revenue", yy) is not None else None
    fa, fa0 = turn(y), turn(y0)
    rt = "数据不足" if roe is None else ("优秀" if roe >= 0.15 else "良好" if roe >= 0.10 else "中等" if roe >= 0.06 else
                                       "偏弱" if roe >= 0 else "危险")
    out.append(["再投资效率", "ROE（期末）；固定资产周转", f"{fmt(roe, 'pct')}；{fmt(fa, 'x')}（上年 {fmt(fa0, 'x')}）", rt,
                "ROE≥15% 优，<6% 偏弱"])
    return out


def _err(qrow) -> float:
    """这家公司往年的外推误差；历史不足时按 10%，和原来的提示门槛一致。"""
    v = qrow.get("外推误差")
    return 0.10 if v is None or pd.isna(v) else float(v)


def _signals(r, qrow, ann, yrs, p, N):
    s = []
    if qrow is not None and pd.notna(qrow.get("外推/一致预期")):
        x, err = qrow["外推/一致预期"], _err(qrow)
        if int(qrow["q"]) == 4:
            s.append(f"年报实际归母净利为现有一致预期的 {fmt(x, 'pct')}。")
        elif x < 1 - err:
            s.append(f"按季报外推的全年利润只有一致预期的 {fmt(x, 'pct')}：差距超过往年外推误差 {fmt(err, 'pct')}，一致预期<b>可能下修</b>，若市值不变，L/E3 将被动抬升（叙事“变贵”）。")
        elif x > 1 + err:
            s.append(f"外推全年为一致预期的 {fmt(x, 'pct')}：存在<b>上修空间</b>，同市值下 L/E3 下降（叙事“变便宜”）。")
        else:
            s.append(f"累计进度与一致预期基本匹配（外推/预期 {fmt(x, 'pct')}）。")
    if "net_profit_parent" in ann and len(yrs) >= 6:
        a0, a1 = ann["net_profit_parent"].get(yrs[-6]), ann["net_profit_parent"].get(yrs[-1])
        if a0 and a1 and a0 > 0 and a1 > 0:
            cagr = (a1 / a0) ** (1 / 5) - 1
            s.append(f"市值隐含 E3 之后 {N} 年年化增速 {fmt(r['过渡期年化增速'], 'pct')}，对比过去 5 年归母净利 CAGR {fmt(cagr, 'pct')}。")
    if pd.notna(r["分歧度"]):
        s.append(f"卖方分歧度（E3 σ/均值）{fmt(r['分歧度'], 'pct')}" + ("，分歧较大，叙事尚未收敛。" if r["分歧度"] > 0.15 else "，分歧较小。"))
    if pd.notna(r["L/E3_兑现折扣"]) and pd.notna(r["L/E3"]):
        s.append(f"把一致预期按历史兑现率打折后，L/E3 从 {fmt(r['L/E3'], 'x')} 变为 {fmt(r['L/E3_兑现折扣'], 'x')}。")
    if r["低估命中数"] >= 2:
        s.append(f"低估筛选命中 {int(r['低估命中数'])} 项（PB/净现金/预测股息率/预测PE）。")
    return s or ["暂无可自动识别的信号。"]


def _method(p, t1):
    lo, mid, hi = (f"{x:.0%}" for x in p.rates.values())
    return f"""<h2 id="m">附录：方法与口径</h2>
<p><b>DCF 反算终局（邹佩轩）</b>：市值 = Σ E1..E3 折现 + {p['N']} 年过渡（E3 → L，等比；E3≤0 或市值低于前三年现值时线性）+ L×(1+g)/(r−g) 永续；
E1 按行情日到派息时（年底后 {p['pay_lag']} 年）的实际时间折现（本次 {t1:.2f} 年），g={p['g']}。折现率按盈利稳定性分 {lo}/{mid}/{hi} 三档，银行、非银金融和年报不足的用 {mid}。</p>
<p><b>叙事分档</b>（按公司适用折现率的 L/E3）：衰退 &lt;{p['nt_0']}｜下滑 &lt;{p['nt_1']}｜平台 &lt;{p['nt_2']}｜温和成长 &lt;{p['nt_3']}｜长坡厚雪 &lt;{p['nt_4']}｜极限 ≥{p['nt_4']}。</p>
<p><b>兑现率</b> = 全年实际归母净利 ÷ 当年 3 月末一致预期；<b>业绩波动率</b> = 归母净利对数增速标准差。
<b>季报校正口径</b> = 用“今年累计 + 去年剩余季度利润 × √今年累计同比倍数”外推当年利润，E2/E3 同比例调整后重新反算。</p>"""


# ================================================================ 产业链报告
def chain_report(con, p, target: str, title: str = ""):
    """target：申万一级行业名；或 “组名:代码/简称,…;组名:…”；或逗号分隔的代码/简称。"""
    res = calc.master(con, p)
    m, meta = res["master"], res["meta"]
    groups = {}
    if target in set(m["sw_l1"].dropna()):
        x = m[(m["sw_l1"] == target) & m["纳入筛选"] & (m["求解"] != "")].nlargest(30, "market_cap")
        groups[target] = list(x["code"])
        title = title or f"{target}：当下叙事与产业链自洽性"
    else:
        for part in target.replace("；", ";").split(";"):
            if not part.strip():
                continue
            g, items = (part.split(":", 1) if ":" in part else ("组合", part))
            groups.setdefault(g.strip(), []).extend(
                _resolve(con, t)[0] for t in items.replace("，", ",").split(",") if t.strip())
        title = title or "产业链叙事穿透"
    codes = [c for v in groups.values() for c in v]
    grp = {c: g for g, v in groups.items() for c in v}
    d = m[m["code"].isin(codes)].copy()
    d["组"] = pd.Categorical(d["code"].map(grp), categories=list(groups), ordered=True)
    d = d.sort_values(["组", "market_cap"], ascending=[True, False])
    hc = meta["haircut"]  # L 是按打折后的 E 反算的，表里和合计里的 E 用同一口径
    d["E1"], d["E3"] = d["E1"] * hc, d["E3"] * hc
    base = meta["base"]
    y1, y2, y3 = meta["years"]

    # 1. 总表
    rows = [[x["组"], x["name"], x["market_cap"], x["E0"], x["E1"], x["E3"], x["折现率"], x["L"], x["L/E3"], x["L/E3_low"], x["L/E3_mid"],
             x["L/E3_high"], x["叙事类型"], x["兑现率_中位数"]] for _, x in d.iterrows()]
    t1_ = table(["环节", "公司", "市值", f"{base}A", f"{y1}E", f"{y3}E", "适用折现率", "隐含L", "L/E3", *(f"L/E3 {x:.0%}" for x in p.rates.values()), "叙事", "兑现率"],
                rows, [None, None, "yi", "yi", "yi", "yi", "pct", "yi", "x", "x", "x", "x", None, "pct"])
    ok = d[d["mode_mid"] == "geo"]  # 合计统一用中档折现率，环节之间、和行业汇总才能比
    gsum = ok.groupby("组", observed=True).agg(市值=("market_cap", "sum"), E3=("E3", "sum"), L=("L_mid", "sum"))
    gsum["L/E3"] = gsum["L"] / gsum["E3"]
    gsum["隐含年化"] = gsum["L/E3"] ** (1 / int(p["N"])) - 1
    tot = gsum[["市值", "E3", "L"]].sum()
    gr = [[g, x["市值"], x["E3"], x["L"], x["L/E3"], x["隐含年化"]] for g, x in gsum.iterrows()]
    gr.append(["合计", tot["市值"], tot["E3"], tot["L"], tot["L"] / tot["E3"] if tot["E3"] else None,
               (tot["L"] / tot["E3"]) ** (1 / int(p["N"])) - 1 if tot["E3"] else None])
    t2_ = table(["环节", "市值", f"合计{y3}E", f"合计L({p.rates['mid']:.0%})", "合计L/E3", "隐含过渡期年化"], gr, [None, "yi", "yi", "yi", "x", "pct"])
    ch1 = svg_hbars(list(d["name"]), list(d["L/E3"]), "各公司 L/E3（按各自适用的折现率）", ref=1.0)

    # 2. 叙事变化（需要 ≥2 期 90 天领先预测快照）
    snaps = [r_[0] for r_ in con.execute("select distinct asof_date from cons_snap where source='wind_west90' order by 1").fetchall()]
    s_change = _narrative_change(con, p, d, snaps, meta) if len(snaps) >= 2 else \
        f"<p>目前只有 {len(snaps)} 期“90 天领先预测”快照（{', '.join(str(x) for x in snaps)}）。叙事变化与涨跌拆分需要至少两期：" \
        "在《Wind取数表》→《一致预期》《行情》把 C2 改成历史日期（如 6 月高点日）刷新导入一次即可自动出现本节。</p>"

    # 3. 季报现实
    qt = calc.quarterly_tracking(con, p)
    q = qt[qt["code"].isin(codes)].merge(d[["code", "name", "组"]], on="code")
    qrows = [[x["组"], x["name"], f"{x['period']:%Y-%m-%d}", x["单季营收同比"], x["单季归母同比"], x["完成度"], x["去年同期完成度"],
              x["外推/一致预期"]] for _, x in q.assign(组=pd.Categorical(q["组"], categories=list(groups), ordered=True)).sort_values("组").iterrows()]
    t3_ = table(["环节", "公司", "报告期", "单季营收同比", "单季归母同比", "完成度", "去年同期完成度", "外推/一致预期"], qrows,
                [None, None, None, "pct", "pct", "pct", "pct", "pct"])

    # 4. 隐含终局收入
    w = calc.fin_wide(con, ["revenue", "net_profit_parent"], since=base - 5)
    w = w[(w["q"] == 4) & w["code"].isin(codes)]
    w["m"] = w["net_profit_parent"] / w["revenue"]
    bm = w.groupby("code")["m"].max()
    rev = w[w["year"] == base].set_index("code")["revenue"]
    irows = []
    for _, x in d.iterrows():
        mm = bm.get(x["code"])
        ir = x["L"] / mm if mm and mm > 0 and pd.notna(x["L"]) else None
        irows.append([x["组"], x["name"], rev.get(x["code"]), mm, ir, ir / rev.get(x["code"]) if ir and rev.get(x["code"]) else None])
    t4_ = table(["环节", "公司", f"{base}营收", "近6年最高净利率", "隐含终局营收", "相对当前营收"], irows,
                [None, None, "yi", "pct", "yi", "x"])

    body = f"""<div class="kf"><h3 style="margin-top:0">核心结论（自动）</h3><ol>
<li>样本 {len(d)} 家，合计市值 {fmt(tot['市值'])} 亿；可等比求解的公司按 {p.rates['mid']:.0%} 折现，合计隐含终局利润 {fmt(tot['L'])} 亿，合计 L/E3 =
{fmt(tot['L'] / tot['E3'] if tot['E3'] else None, 'x')}，对应过渡期年化 {fmt(gr[-1][5], 'pct')}。</li>
<li>叙事分布：{esc('，'.join(f'{k} {v} 家' for k, v in d['叙事类型'].value_counts().items() if k))}。</li></ol></div>
<h2 id="c1">一、当下叙事：现价隐含终局利润 L 总表</h2>{t1_}<div class="cap">表 1-1　截至 {meta['mkt_date']} 市值、{meta['cons_date']} 一致预期{'，统一×' + str(hc) if hc != 1 else ''}。</div>
{t2_}<div class="cap">表 1-2　分环节合计（仅等比求解公司，统一按 {p.rates['mid']:.0%} 折现）。</div>{ch1}
<h2 id="c2">二、叙事变化：涨跌拆分为“盈利预测效应 + 叙事倍数效应”</h2>{s_change}
<h2 id="c3">三、季报现实</h2>{t3_}
<h2 id="c4">四、产业链自洽性：隐含终局收入</h2>{t4_}
<div class="cap">隐含终局营收 = L ÷ 近 6 年最高净利率（对净利率乐观的假设）。合计数可与外部空间（如 WFE、装机量、出货量 × 份额）对照。</div>
<div class="todo"><b>待补充</b>：①外部空间对照（行业 TAM × 合理份额）；②纵向：上下游的叙事是否互相矛盾（如设备“永续高增” vs 晶圆厂“周期见顶”）；
③横向：同业/母子公司倍数差异的来源；④券商目标价反算（目标价×总股本作为市值代入同一 DCF）。</div>
{_method(p, meta["t1"])}"""
    html_s = page(title, "INDUSTRY CHAIN · NARRATIVE", f"{len(d)} 家公司｜分组：{'、'.join(groups)}",
                  {"市值截至": str(meta["mkt_date"]), "一致预期截至": str(meta["cons_date"]), "基准年": f"{base}A",
                   "折现率": "/".join(f"{x:.0%}" for x in p.rates.values())},
                  [("c1", "当下叙事"), ("c2", "叙事变化"), ("c3", "季报现实"), ("c4", "自洽性"), ("m", "方法")], body, DISC)
    safe = "".join(ch for ch in title if ch.isalnum() or ch in "_-")[:40]
    out = paths.REPORTS / f"产业链_{safe}_{dt.date.today():%Y%m%d}.html"
    out.write_text(html_s, encoding="utf-8")
    return out


def _narrative_change(con, p, d, snaps, meta):
    """两期快照之间：ln(V1/V0) = 盈利预测效应 + 倍数效应（Shapley：两种顺序平均）。"""
    # 每天更新时最后两期只差一天，看不出叙事变化：和至少四周前最近的一期比，没有就用最早的一期
    s1 = snaps[-1]
    s0 = next((x for x in reversed(snaps) if (s1 - x).days >= 28), snaps[0])
    c0, _ = calc.consensus_at(con, s0)
    c1, _ = calc.consensus_at(con, s1)
    b0 = p.base_year(s0)
    b1 = p.base_year(s1)
    def mk(dd):  # (实际取到市值的交易日, 代码 → 市值)：折现时间和除息按市值那天算
        day = con.execute("select max(trade_date) from mkt_snap where item='market_cap' and trade_date <= ?", [dd]).fetchone()[0]
        caps = con.execute("""select code, value from mkt_snap where item='market_cap' and trade_date = ?
            qualify row_number() over (partition by code order by (source <> 'wind'), fetched_at desc) = 1""",  # 同一天可能有几个来源
                           [day]).df().set_index("code")["value"]
        return day, caps

    (d0, v0), (d1, v1) = mk(s0), mk(s1)
    hc = float(p["e_haircut"])
    ann = con.execute("""select code, year(period) as y, item, value from fin_latest where month(period)=12
        and item in ('net_profit_parent', 'payout_ratio', 'dps_pretax')""").df()

    def unpaid(day, b):  # 和主表同样处理：除息前的市值先扣上年股息
        cols = ["net_profit_parent", "payout_ratio", "dps_pretax"]
        t = ann[ann["y"] == b].pivot_table(index="code", columns="item", values="value").reindex(columns=cols)
        t = t.add_suffix(f"_{b}").join(d.set_index("code")["total_shares"], how="right")
        return calc.unpaid_dividend(t, p, day, b)

    u0, u1 = unpaid(d0, b0), unpaid(d1, b1)
    N, g = int(p["N"]), float(p["g"])
    t0, t1 = calc.first_period(p, d0, b0 + 1), calc.first_period(p, d1, b1 + 1)
    rows = []
    for _, x in d.iterrows():
        c = x["code"]
        try:
            e0 = [c0.set_index("code").loc[c, f"np_mean_{b0 + k}"] * hc for k in (1, 2, 3)]
            e1 = [c1.set_index("code").loc[c, f"np_mean_{b1 + k}"] * hc for k in (1, 2, 3)]
        except KeyError:
            continue
        V0, V1 = v0.get(c), v1.get(c)
        if not all(np.isfinite(e0 + e1)) or not V0 or not V1 or e0[2] <= 0 or e1[2] <= 0:
            continue
        r = x["折现率"]
        L0, m0 = dcf.solve_L([V0 - u0[c]], [e0[0]], [e0[1]], [e0[2]], r, g, N, t0)
        L1, m1 = dcf.solve_L([V1 - u1[c]], [e1[0]], [e1[1]], [e1[2]], r, g, N, t1)
        if m0[0] != "geo" or m1[0] != "geo":
            continue
        lam0, lam1 = L0[0] / e0[2], L1[0] / e1[2]
        val = lambda et, lam: dcf.value_check(None, *et[0], lam * et[0][2], "geo", r, g, N, et[1]) + et[2]
        a0, a1 = (e0, t0, u0[c]), (e1, t1, u1[c])  # 预期和折现时间一起变：基准年切换时两者同时跳
        v00, v10, v01, v11 = val(a0, lam0), val(a1, lam0), val(a0, lam1), val(a1, lam1)
        if min(v00, v10, v01, v11) <= 0:  # 近两年大额亏损时，换一期的倍数反算出的市值可能为负，取不了对数
            continue
        tot = math.log(V1 / V0)
        e_eff = 0.5 * (math.log(v10 / v00) + math.log(v11 / v01))
        rows.append([x["组"], x["name"], V0, V1, V1 / V0 - 1, e0[2], e1[2], lam0, lam1, tot * 100, e_eff * 100, (tot - e_eff) * 100])
    if not rows:
        return f"<p>{s0} 与 {s1} 两期快照下没有可比较的公司（需两期均为等比求解）。</p>"
    return (f"<p>比较 {s0} → {s1} 两期快照（市值取各自截止日或之前最近交易日）。对数点 = ln(V1/V0)×100；"
            "盈利预测效应 = E1~E3 路径变化和时间推移（离兑现更近）带来的市值变化，倍数效应 = L/E3 变化带来的部分（两种顺序取平均）。</p>"
            + table(["环节", "公司", "市值0", "市值1", "涨跌幅", "E3(0)", "E3(1)", "L/E3(0)", "L/E3(1)", "总对数点", "盈利预测效应", "倍数效应"],
                    rows, [None, None, "yi", "yi", "pct", "yi", "yi", "x", "x", "n2", "n2", "n2"]))
