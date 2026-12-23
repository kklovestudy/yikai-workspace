"""财务筛选对账：wb 导出的 Parquet 结果表（经工作台的读取与视图逻辑）对同一次生成的《工作台.xlsx》。

用法（在本机仓库根目录）：
    uv run python scripts/reconcile_fin.py --results <导出/工作台结果> --xlsx <工作台.xlsx> [--out 报告.md]

做了什么（技术设计 6.3“对账”、13 节 M2 验收）：
1. 按契约读结果表（和「读取财务结果」任务同一个函数），再用财务筛选页同一套视图函数得到各子视图名单；
2. openpyxl 只读打开《工作台.xlsx》，逐页取表头（第 3 行）和数据；
3. 每页先比名单（集合比较：多出 / 缺少），再按关键列逐值比较：数值相对误差 ≤0.01% 或绝对误差 ≤0.0001
   算一致，达标标志 ✓ ↔ 1，日期按天，文字完全一致；筹码类占比 xlsx 是百分数，Parquet 是小数（×100 后比较）；
4. 隐藏数据页（_年度、_单季、_筹码序列、_筹码明细）对财务序列、筹码序列、筹码明细逐格比较；
5. 名单顺序单独报告（只作提示，不算不一致）。

真实数据和报告只留在本机，不进仓库。脚本只依赖 pandas、pyarrow、openpyxl，Python 3.10+ 可跑。
"""

from __future__ import annotations

import argparse
import datetime as dt
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd
from openpyxl import load_workbook

from workbench.modules.fin.contract import read_results
from workbench.modules.fin.views import (
    low_view,
    narrative_view,
    pbroe_current,
    quarterly_view,
    real_view,
)

REL_TOL = 1e-4
ABS_TOL = 1e-4
FUND = ["保险", "公募", "ETF", "外资", "南向"]


# ---------------------------------------------------------------- 比较
def _blank(v) -> bool:
    if v is None or v is pd.NA or v is pd.NaT:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    return isinstance(v, str) and v.strip() in ("", "—")


def _date(v):
    if _blank(v):
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    try:
        return pd.Timestamp(v).date()
    except (ValueError, TypeError):
        return v


def same(x, p, kind: str) -> bool:
    """x：xlsx 单元格；p：Parquet 值。"""
    if kind == "flag":
        xv = 1 if x == "✓" or x is True or x == 1 else 0
        pv = 0 if _blank(p) else int(p)
        return xv == pv
    if _blank(x) and _blank(p):
        return True
    if kind == "date":
        return _date(x) == _date(p)
    if kind in ("num", "pct100"):
        if _blank(x) or _blank(p):
            return False
        try:
            a, b = float(x), float(p)
        except (TypeError, ValueError):
            return False
        if kind == "pct100":
            b *= 100
        if math.isnan(a) and math.isnan(b):
            return True
        return abs(a - b) <= ABS_TOL or abs(a - b) <= REL_TOL * max(abs(a), abs(b))
    return str(x).strip() == str(p).strip()


class Report:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.bad = 0
        self.cells = 0

    def section(self, title: str) -> None:
        self.lines += ["", f"## {title}"]

    def ok(self, msg: str) -> None:
        self.lines.append(f"- {msg}")

    def fail(self, msg: str) -> None:
        self.bad += 1
        self.lines.append(f"- ❌ {msg}")


def _sheet(wb, name: str):
    """返回 (表头, 行列表)；表头去掉换行。数据页表头在第 3 行。"""
    if name not in wb.sheetnames:
        return None, []
    rows = list(wb[name].iter_rows(values_only=True))
    if name.startswith("_"):
        hdr = [str(h) if h is not None else "" for h in rows[0]]
        return hdr, [r for r in rows[1:] if r and r[0] is not None]
    hdr = [str(h).replace("\n", "") if h is not None else "" for h in rows[2]]
    return hdr, [r for r in rows[3:] if r and any(v is not None for v in r)]


def compare_list(
    rep: Report,
    wb,
    sheet: str,
    df: pd.DataFrame,
    keys: list[str],
    cols: dict[str, tuple[str, str]],
    key_kinds: dict[str, str] | None = None,
) -> None:
    """cols：xlsx 表头 → (Parquet 列, 比较方式)；keys：组成主键的 xlsx 表头。"""
    rep.section(sheet)
    hdr, rows = _sheet(wb, sheet)
    if hdr is None:
        rep.fail("工作台.xlsx 里没有这一页")
        return
    idx = {h: i for i, h in enumerate(hdr)}
    miss_h = [h for h in list(cols) if h not in idx]
    if miss_h:
        rep.ok(f"xlsx 没有这些列，跳过：{'、'.join(miss_h)}")
    kk = key_kinds or {}

    def kx(r):
        return tuple(
            _date(r[idx[k]])
            if kk.get(k) == "date"
            else ("" if _blank(r[idx[k]]) else str(r[idx[k]]))
            for k in keys
        )

    def kp(rec):
        out = []
        for k in keys:
            v = rec[cols[k][0]]
            out.append(_date(v) if kk.get(k) == "date" else ("" if _blank(v) else str(v)))
        return tuple(out)

    xmap = {}
    xorder = []
    for r in rows:
        k = kx(r)
        xmap[k] = r
        xorder.append(k)
    recs = df.to_dict("records")
    pmap = {}
    porder = []
    for rec in recs:
        k = kp(rec)
        pmap[k] = rec
        porder.append(k)
    more, less = set(pmap) - set(xmap), set(xmap) - set(pmap)
    if len(xmap) != len(rows) or len(pmap) != len(recs):
        rep.ok(
            f"主键有重复：xlsx {len(rows)} 行 {len(xmap)} 个键，Parquet {len(recs)} 行 {len(pmap)} 个键"
        )
    if more or less:
        rep.fail(
            f"名单不一致：Parquet 多出 {len(more)}（{list(more)[:5]}），缺少 {len(less)}（{list(less)[:5]}）"
        )
    else:
        rep.ok(f"名单一致：{len(xmap)} 行")
    n = bad = 0
    shown = 0
    for k in set(xmap) & set(pmap):
        r, rec = xmap[k], pmap[k]
        for h, (c, kind) in cols.items():
            if h not in idx or h in keys:
                continue
            n += 1
            if not same(r[idx[h]], rec.get(c), kind):
                bad += 1
                if shown < 8:
                    rep.fail(f"{k} {h}：xlsx {r[idx[h]]!r}，Parquet {rec.get(c)!r}")
                    shown += 1
    rep.cells += n
    if bad:
        rep.fail(f"逐值比较 {n:,} 个，不一致 {bad:,} 个")
    else:
        rep.ok(f"逐值比较 {n:,} 个，全部一致")
    common = [k for k in xorder if k in pmap]
    pc = [k for k in porder if k in xmap]
    rep.ok("名单顺序一致" if common == pc else "名单顺序不同（提示：并列值的先后，不算不一致）")


def compare_grid(
    rep: Report,
    wb,
    sheet: str,
    values: dict[tuple[str, str], float],
    kind: str = "num",
    zero_fill_ok: bool = False,
) -> None:
    """隐藏数据页：key=代码|项目，列=期间标签；values[(key, 期间标签)] = Parquet 值。"""
    rep.section(f"{sheet}（隐藏数据页）")
    hdr, rows = _sheet(wb, sheet)
    if hdr is None:
        rep.fail("工作台.xlsx 里没有这一页")
        return
    labels = hdr[1:]
    n = bad = filled = 0
    shown = 0
    seen = set()
    for r in rows:
        key = str(r[0])
        for lab, x in zip(labels, r[1:]):
            if isinstance(x, str) and x.startswith("="):
                x = None  # =NA() 公式：无数据
            p = values.get((key, lab))
            seen.add((key, lab))
            if _blank(x) and _blank(p):
                continue
            n += 1
            if zero_fill_ok and x == 0 and _blank(p):
                filled += 1
                continue
            if not same(x, p, kind):
                bad += 1
                if shown < 8:
                    rep.fail(f"{key} {lab}：xlsx {x!r}，Parquet {p!r}")
                    shown += 1
    lab_set = set(labels)
    extra = [k for k, v in values.items() if k[1] in lab_set and k not in seen and not _blank(v)]
    rep.cells += n
    if extra:
        rep.fail(f"Parquet 有 {len(extra)} 个值在 xlsx 里没有：{extra[:5]}")
    msg = f"逐格比较 {n:,} 个" + (f"（其中 {filled:,} 个是 xlsx 按规则填的 0）" if filled else "")
    if bad:
        rep.fail(f"{msg}，不一致 {bad:,} 个")
    else:
        rep.ok(f"{msg}，全部一致")


def qlabel(d) -> str:
    d = pd.Timestamp(d)
    return f"{d.year}Q{d.month // 3}"


# ---------------------------------------------------------------- 主流程
def run(results: Path, xlsx: Path) -> Report:
    rep = Report()
    t0 = time.perf_counter()
    res = read_results(results)
    if res.blocking:
        rep.fail("结果表没通过契约校验：" + "；".join(str(i) for i in res.blocking))
        return rep
    T, meta = res.tables, res.meta
    base = int(meta["基准年"])
    y1, y2, y3 = meta["E1~E3年份"]
    rep.lines += [
        "# 财务筛选对账报告",
        "",
        f"- 结果表：{results}（生成于 {res.generated_at}，行情快照 {res.data_date}）",
        f"- 工作台：{xlsx}",
        f"- 容差：相对 {REL_TOL:.2%} 或绝对 {ABS_TOL}；达标标志 ✓↔1；筹码占比 xlsx 为百分数",
    ]
    wb = load_workbook(xlsx, read_only=True, data_only=True)
    main = T["个股主表"]
    N, F, D, X, P = "num", "flag", "date", "text", "pct100"
    base_cols = {"代码": ("code", X), "名称": ("name", X), "申万一级": ("sw_l1", X)}

    compare_list(
        rep,
        wb,
        "低估筛选",
        low_view(main),
        ["代码"],
        {
            **base_cols,
            "总市值(亿)": ("market_cap", N),
            "PB": ("PB", N),
            "归母净资产(亿)": ("equity_parent", N),
            "净现金(亿)": ("净现金", N),
            "净现金/总市值": ("净现金/总市值", N),
            "货币资金": ("cash", N),
            "交易性金融资产": ("trading_fin_assets", N),
            "长期借款": ("lt_loan", N),
            "应付债券": ("bonds_payable", N),
            "资产负债表日": ("bs_period", D),
            f"预测PE(市值/{y1}E)": ("预测PE", N),
            f"{y1}E(亿)": ("E1", N),
            "预测股息率": ("预测股息率", N),
            f"{base}分红率": ("分红率", N),
            "股息率TTM": ("股息率TTM", N),
            "PB<阈值": ("命中_PB", F),
            "净现金达标": ("命中_净现金", F),
            "股息率达标": ("命中_预测股息率", F),
            "预测PE达标": ("命中_预测PE", F),
            "命中数": ("低估命中数", N),
            "叙事类型": ("叙事类型", X),
            "L/E3(10%)": ("L/E3_mid", N),
            "兑现率中位数": ("兑现率_中位数", N),
        },
    )

    rv, years = real_view(main, T["兑现率明细"])
    compare_list(
        rep,
        wb,
        "兑现型筛选",
        rv,
        ["代码"],
        {
            **base_cols,
            "商业模式": ("商业模式", X),
            "总市值(亿)": ("market_cap", N),
            "动态PE": ("动态PE", N),
            f"{base}AE0": ("E0", N),
            f"{y1}E": ("E1", N),
            f"{y2}E": ("E2", N),
            f"{y3}E": ("E3", N),
            "分歧度": ("分歧度", N),
            "L/E38%": ("L/E3_low", N),
            "L/E310%": ("L/E3_mid", N),
            "L/E312%": ("L/E3_high", N),
            "叙事类型": ("叙事类型", X),
            "兑现率中位数": ("兑现率_中位数", N),
            "兑现率最差": ("兑现率_最差", N),
            "样本年数": ("兑现率_样本年数", N),
            "±10%内占比": ("兑现率_±10%内占比", N),
            "业绩波动率": ("业绩波动率", N),
            "亏损年数": ("亏损年数", N),
            "✓L/E3": ("条件_L/E3", F),
            "✓兑现率": ("条件_兑现率", F),
            "✓波动率": ("条件_波动率", F),
            "满足条件数": ("兑现型_满足条件数", N),
            "兑现型我的规则": ("兑现型_我的规则", F),
            "兑现型模板规则": ("兑现型_模板规则", F),
            "L/E3兑现折扣后": ("L/E3_兑现折扣", N),
            **{f"兑现率{y}": (f"兑现率{y}", N) for y in years},
        },
    )

    compare_list(
        rep,
        wb,
        "叙事反算",
        narrative_view(main),
        ["代码"],
        {
            **base_cols,
            "商业模式": ("商业模式", X),
            "当前市值": ("market_cap", N),
            f"{base}A (E0)": ("E0", N),
            f"{y1}E (E1)": ("E1", N),
            f"{y2}E (E2)": ("E2", N),
            f"{y3}E (E3)": ("E3", N),
            "分歧度": ("分歧度", N),
            "动态PE": ("动态PE", N),
            "隐含L8%": ("L_low", N),
            "L/E38%": ("L/E3_low", N),
            "隐含L10%": ("L_mid", N),
            "L/E010%": ("L/E0", N), "L/E0": ("L/E0", N),
            "L/E310%": ("L/E3_mid", N),
            "过渡期年化增速": ("过渡期年化增速", N),
            "隐含L12%": ("L_high", N),
            "L/E312%": ("L/E3_high", N),
            "求解方式": ("求解", X),
            "叙事类型": ("叙事类型", X),
            "兑现型模板规则": ("兑现型_模板规则", F),
        },
    )

    compare_list(
        rep,
        wb,
        "季报跟踪",
        quarterly_view(T["季报跟踪"], main),
        ["代码"],
        {
            **base_cols,
            "最新报告期": ("period", D),
            "单季营收": ("单季营收", N),
            "单季营收同比": ("单季营收同比", N),
            "单季归母": ("单季归母净利", N),
            "单季归母同比": ("单季归母同比", N),
            "YTD归母": ("YTD归母净利", N),
            "YTD归母同比": ("YTD归母同比", N),
            "当年一致预期": ("当年一致预期", N),
            "完成度": ("完成度", N),
            "去年同期完成度": ("去年同期完成度", N),
            "剩余需完成": ("剩余需完成", N),
            "剩余期隐含同比": ("剩余期隐含同比", N),
            "季节性外推全年": ("季节性外推全年", N),
            "外推/一致预期": ("外推/一致预期", N),
        },
    )

    pb = T["PB-ROE名单"]
    pb_cols = {
        "类型": ("类型", X),
        "组别": ("组别", X),
        "相对上期": ("变动", X),
        **base_cols,
        "总市值(亿)": ("总市值", N),
        "PB": ("PB", N),
        "PB历史分位": ("PB分位", N),
        "ROE(TTM)": ("ROE_TTM", N),
        "上期ROE": ("上期ROE", N),
        "ROE变化": ("ROE变化", N),
        "ROE历史分位": ("ROE分位", N),
        "TTM归母净利(亿)": ("TTM归母净利", N),
        "ROE所用报告期": ("报告期", D),
        "调仓日": ("调仓日", D),
        "取值月": ("取值月", D),
        "资本周期阶段": ("资本周期阶段", X),
        "公司扩张率(固定资产+在建)": ("资产扩张率", N),
        "资本周期所用行业": ("行业", X),
        "行业资本开支同比·近1年": ("行业资本开支同比", N),
        "行业资本开支同比·前1年": ("行业资本开支同比_前1年", N),
    }
    latest = (meta.get("PB-ROE") or {}).get("最近建档调仓日")
    compare_list(
        rep,
        wb,
        "PB-ROE选股",
        pbroe_current(pb, latest),
        ["类型", "调仓日", "代码"],
        pb_cols,
        {"调仓日": D},
    )
    hist = pb[pb["类型"] == "调仓（已建档）"]
    compare_list(
        rep,
        wb,
        "PB-ROE选股历史",
        hist,
        ["调仓日", "代码"],
        {
            **pb_cols,
            "建档日期": ("建档时间", D),
            "建档方式": ("建档方式", X),
            "建档规则": ("建档规则", X),
        },
        {"调仓日": D},
    )
    compare_list(
        rep,
        wb,
        "PB-ROE选股漏斗",
        T["PB-ROE漏斗"],
        ["调仓日", "类型"],
        {
            "调仓日": ("调仓日", D),
            "取值月": ("取值月", D),
            "类型": ("类型", X),
            "样本池": ("样本池", N),
            "历史样本足够": ("历史样本足够", N),
            "PB低分位": ("PB低分位", N),
            "ROE低分位": ("ROE低分位", N),
            "资本变动剔除": ("资本变动剔除", N),
            "资本周期剔除(仍在扩张)": ("资本周期剔除", N),
            "双低": ("双低", N),
            "B组": ("B组", N),
            "C组": ("C组", N),
            "ROE覆盖率": ("ROE覆盖率", N),
            "资本周期覆盖率": ("资本周期覆盖率", N),
            "行情快照日": ("行情快照日", D),
            "建档状态": ("建档状态", X),
            "当前重算与档案对比": ("当前重算与档案对比", X),
        },
        {"调仓日": D},
    )

    real = T["兑现率明细"]
    compare_list(
        rep,
        wb,
        "兑现率明细",
        real.assign(y=real["y"].astype(int)),
        ["代码", "年度"],
        {
            "代码": ("code", X),
            "年度": ("y", X),
            "预期截止日": ("asof_date", D),
            "Q1末一致预期(亿)": ("e_q1", N),
            "全年实际(亿)": ("act", N),
            "兑现率": ("ratio", N),
            "预期来源": ("source", X),
        },
    )

    # 财务序列 ↔ _年度 / _单季
    fs = T["财务序列"]
    ann = fs[fs["频率"] == "年"]
    av = {
        (f"{c}|{it}", str(pd.Timestamp(p).year)): v
        for c, it, p, v in zip(ann["code"], ann["项目"], ann["period"], ann["值"])
    }
    # _年度 表头是整数年份
    hdr, _ = _sheet(wb, "_年度")
    if hdr:
        av = {(k, lab): v for (k, lab), v in av.items()}
    compare_grid(rep, wb, "_年度", av)
    q = fs[fs["频率"] == "季"]
    qv = {
        (f"{c}|{it}", qlabel(p)): v
        for c, it, p, v in zip(q["code"], q["项目"], q["period"], q["值"])
    }
    compare_grid(rep, wb, "_单季", qv)

    if "筹码主表" in T:
        cm = T["筹码主表"]
        compare_list(
            rep,
            wb,
            "筹码结构",
            cm,
            ["代码"],
            {
                **base_cols,
                "类型": ("类型", X),
                "总市值(亿)": ("mcap_yi", N),
                "币种": ("币种", X),
                "主导资金": ("主导资金", X),
                "主导占比%": ("主导占比", P),
                "第二大": ("第二大", X),
                "边际资金": ("边际资金", X),
                "方向": ("边际方向", X),
                "边际变动(pct)": ("边际变动", P),
                "其他明显变动(pct)": ("其他明显变动", X),
                **{f"{c}%": (c, P) for c in FUND},
                **{f"Δ{c}(pct)": ("Δ" + c, P) for c in FUND},
                "国家队%": ("国家队", P),
                "社保养老%": ("社保养老", P),
                "私募%": ("私募", P),
                "控股/产业/个人%": ("控股股东/产业/个人", P),
                "H股其他%": ("H股其他", P),
                "非南向(港股)%": ("非南向", P),
                "A股报告期": ("A股报告期", D),
                "南向季末": ("南向季末", D),
                "港股代码": ("hk_code", X),
            },
        )
        cs = T["筹码序列"]
        sv = {
            (f"{c}|{k}", qlabel(p)): v * 100
            for c, k, p, v in zip(cs["code"], cs["类别"], cs["period"], cs["占比"])
            if not _blank(v)
        }
        compare_grid(rep, wb, "_筹码序列", sv, zero_fill_ok=True)
        ch = T["筹码明细"]
        rep.section("_筹码明细（隐藏数据页）")
        hdr, rows = _sheet(wb, "_筹码明细")
        pm = {
            f"{c}|{int(r)}": rec for c, r, rec in zip(ch["code"], ch["名次"], ch.to_dict("records"))
        }
        n = bad = 0
        cols = [
            ("报告期", "报告期", D),
            ("股东", "股东", X),
            ("资金性质", "资金性质", X),
            ("占总股本%", "占总股本", P),
            ("持股(万股)", "持股(万股)", N),
            ("持股市值(亿)", "持股市值(亿元)", N),
            ("增减持", "增减持", X),
        ]
        idx = {h: i for i, h in enumerate(hdr or [])}
        xs = {str(r[0]): r for r in rows}
        if set(xs) != set(pm):
            rep.fail(
                f"行不一致：Parquet 多出 {len(set(pm) - set(xs))}，缺少 {len(set(xs) - set(pm))}"
            )
        for k in set(xs) & set(pm):
            for h, c, kind in cols:
                n += 1
                if not same(xs[k][idx[h]], pm[k][c], kind):
                    bad += 1
                    if bad <= 8:
                        rep.fail(f"{k} {h}：xlsx {xs[k][idx[h]]!r}，Parquet {pm[k][c]!r}")
        rep.cells += n
        rep.ok(f"{len(xs):,} 行，逐值比较 {n:,} 个" + (f"，不一致 {bad}" if bad else "，全部一致"))
    else:
        rep.section("筹码")
        rep.ok("结果表里没有筹码三张表（wb 筹码结构未建立），跳过")
    wb.close()
    rep.lines.insert(
        5,
        f"- 结论：{'全部一致' if not rep.bad else f'{rep.bad} 处不一致'}；"
        f"比较 {rep.cells:,} 个值，用时 {time.perf_counter() - t0:.1f} 秒",
    )
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--results", required=True, type=Path, help="wb 导出的结果表目录（导出/工作台结果）"
    )
    ap.add_argument("--xlsx", required=True, type=Path, help="同一次生成的 工作台.xlsx")
    ap.add_argument("--out", type=Path, help="报告写到这个 Markdown 文件")
    a = ap.parse_args()
    rep = run(a.results, a.xlsx)
    text = "\n".join(rep.lines) + "\n"
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    print(text)
    return 1 if rep.bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
