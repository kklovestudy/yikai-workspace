"""给个人投研工作台的结果表输出（PRD 附录 B）：每张表一个 Parquet，元信息写纯文本 meta.json。

只读 workbook.build() 里已经算好的 DataFrame，不改任何计算；出错不影响《工作台.xlsx》。
输出目录：财务工作台/导出/工作台结果/

写入顺序：先删掉上次的 meta.json → 逐个写 <表>.parquet.tmp 再改名 → 最后写 meta.json（含每张表的行数）。
工作台读取时以 meta.json 为准：没有 meta.json、或行数对不上，就当作“正在写出”，不读。

共同规则（附录 B）：金额亿元；比例小数（筹码占比原为 %，这里除以 100）；达标标志 1/0；缺值留空。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket

import numpy as np
import pandas as pd

from . import paths

OUT_DIR = paths.EXPORTS / "工作台结果"
SCHEMA_VERSION = 1

# 个股主表列（附录 B.2），另加 纳入筛选、预测PE、is_st 方便工作台复现“低估/兑现型”页
MASTER = ["code", "name", "sw_l1", "商业模式", "market_cap", "PB", "动态PE", "预测PE", "equity_parent",
          "E0", "E1", "E2", "E3", "分歧度", "L_low", "L_mid", "L_high", "L/E3_low", "L/E3_mid", "L/E3_high", "L/E0",
          "杜邦类型", "折现率", "L", "L/E3", "求解",
          "过渡期年化增速", "mode_mid", "叙事类型", "L/E3_兑现折扣", "兑现率_中位数", "兑现率_最差", "兑现率_±10%内占比",
          "兑现率_样本年数", "亏损年数", "业绩波动率", "cash", "trading_fin_assets", "lt_loan", "bonds_payable",
          "bs_period", "净现金", "净现金/总市值", "分红率", "预测股息率", "股息率TTM",
          "命中_PB", "命中_净现金", "命中_预测股息率", "命中_预测PE", "低估命中数",
          "条件_L/E3", "条件_兑现率", "条件_波动率", "兑现型_满足条件数", "兑现型_我的规则", "兑现型_模板规则",
          "纳入筛选", "is_st"]
FLAGS = ["命中_PB", "命中_净现金", "命中_预测股息率", "命中_预测PE", "条件_L/E3", "条件_兑现率", "条件_波动率",
         "兑现型_我的规则", "兑现型_模板规则", "纳入筛选", "is_st"]
QUARTERLY = ["code", "period", "单季营收", "单季归母净利", "单季营收同比", "单季归母同比", "YTD归母净利", "YTD归母同比",
             "当年一致预期", "完成度", "去年同期完成度", "剩余需完成", "剩余期隐含同比", "季节性外推全年", "外推/一致预期", "外推误差"]
REAL = ["code", "y", "asof_date", "e_q1", "act", "ratio", "source"]
PBROE = ["类型", "组别", "变动", "code", "name", "sw_l1", "总市值", "TTM归母净利", "PB", "PB分位", "ROE_TTM", "上期ROE",
         "ROE变化", "ROE分位", "报告期", "调仓日", "取值月", "建档时间", "建档方式", "建档规则",
         "资本周期阶段", "资产扩张率", "行业", "行业资本开支同比", "行业资本开支同比_前1年"]
FUNNEL_RENAME = {"历史≥N月": "历史样本足够", "快照日": "行情快照日", "与档案对比": "当前重算与档案对比"}
CHIP_PCT = ["主导占比", "边际变动", "保险", "公募", "ETF", "外资", "南向", "Δ保险", "Δ公募", "ΔETF", "Δ外资", "Δ南向",
            "国家队", "社保养老", "私募", "其他资管", "员工持股", "控股股东/产业/个人", "H股其他", "非南向"]
CHIP_MAIN = ["code", "name", "类型", "sw_l1", "hk_code", "mcap_yi", "币种", "主导资金", "第二大", "主导占比",
             "边际资金", "边际方向", "边际变动", "其他明显变动"] + CHIP_PCT[2:] + ["A股报告期", "南向季末"]


# ---------------------------------------------------------------- 工具
def _cols(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """按清单取列；缺的列补空列（列始终保留）。"""
    out = pd.DataFrame(index=df.index)
    for c in cols:
        out[c] = df[c] if c in df.columns else None
    return out.reset_index(drop=True)


def _flag(s: pd.Series) -> pd.Series:
    """✓/True → 1，否则 0；整列为空时保持空。"""
    if s.isna().all():
        return s
    return s.map(lambda v: 1 if (v is True or v == 1 or v == "✓" or (isinstance(v, np.bool_) and bool(v))) else 0
                 ).astype("int8")


def _dates(df: pd.DataFrame, cols) -> pd.DataFrame:
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
    return df


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    """inf → 空；object 列里的空字符串保持原样（叙事类型、mode_mid 用空串表示“不参与”）。"""
    num = df.select_dtypes(include="number").columns
    if len(num):
        df[num] = df[num].replace([np.inf, -np.inf], np.nan)
    return df


def _jsonable(v):
    if v is None:
        return None
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return float(v) if np.isfinite(v) else None
    if isinstance(v, (pd.Timestamp, dt.datetime)):
        return None if pd.isna(v) else v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return str(v) if not isinstance(v, (str, int)) else v


def _write(df: pd.DataFrame, name: str, out_dir) -> int:
    f = out_dir / f"{name}.parquet"
    tmp = out_dir / f"{name}.parquet.tmp"
    df.to_parquet(tmp, index=False)
    os.replace(tmp, f)
    return len(df)


# ---------------------------------------------------------------- 各表
def master_table(m: pd.DataFrame) -> pd.DataFrame:
    t = _cols(m.sort_values("market_cap", ascending=False), MASTER)
    for c in FLAGS:
        t[c] = _flag(t[c].fillna(False)) if c != "is_st" else _flag(t[c].fillna(False))
    t["低估命中数"] = t["低估命中数"].astype("Int8")
    t["兑现型_满足条件数"] = t["兑现型_满足条件数"].astype("Int8")
    for c in ("兑现率_样本年数", "亏损年数"):
        t[c] = pd.to_numeric(t[c], errors="coerce").astype("Int16")
    return _clean(_dates(t, ["bs_period"]))


def quarterly_table(qt: pd.DataFrame) -> pd.DataFrame:
    return _clean(_dates(_cols(qt, QUARTERLY), ["period"]))


def real_table(rd: pd.DataFrame) -> pd.DataFrame:
    t = _cols(rd.sort_values(["code", "y"]), REAL)
    t["y"] = t["y"].astype("Int16")
    return _clean(_dates(t, ["asof_date"]))


def pbroe_table(tables: dict) -> pd.DataFrame:
    """历史档案（每期带“相对上期”）＋ 当期页里档案以外的行（待建档、实时监测、上期入选本期剔除）。"""
    hist = tables.get("PB-ROE选股历史")
    cur = tables.get("PB-ROE选股")
    parts = []
    if hist is not None and len(hist):
        parts.append(hist)
    if cur is not None and len(cur):
        parts.append(cur[cur["类型"].astype(str) != "调仓（已建档）"])
    if not parts:
        return pd.DataFrame(columns=PBROE)
    t = _cols(pd.concat(parts, ignore_index=True), PBROE)
    return _clean(_dates(t, ["报告期", "调仓日", "取值月", "建档时间"]))


def funnel_table(tables: dict) -> pd.DataFrame:
    f = tables.get("PB-ROE选股漏斗")
    if f is None or not len(f):
        return pd.DataFrame()
    f = f.rename(columns=FUNNEL_RENAME).reset_index(drop=True)
    if "可建档" in f:
        f["可建档"] = _flag(f["可建档"].fillna(False))
    return _clean(_dates(f, ["调仓日", "取值月", "行情快照日"]))


def fin_series_table(con, p, meta) -> pd.DataFrame:
    """个股档案的 _年度（16 项）和 _单季（4 项）改成长表；取数口径与 workbook._stock_sheet 相同。"""
    from . import calc
    from .workbook import ANNUAL_ROWS, Q_ROWS

    base = meta["base"]
    years = list(range(int(p["backfill_from"]), base + 1))
    w = calc.fin_wide(con, since=years[0])
    a = w[w["q"] == 4].copy()
    a["_gm"] = 1 - a.get("operating_cost") / a.get("revenue")
    a["_ocf_np"] = a.get("operating_cash_flow") / calc.positive(a["net_profit_parent"])
    a["_dar"] = a.get("total_liabilities") / a.get("total_assets")
    a["_roe"] = a.get("net_profit_parent") / calc.positive(a["equity_parent"])
    rd = calc.realisation(con, p)[0]
    rows = []
    a = a[a["year"].isin(years)]
    for label, col in ANNUAL_ROWS:
        if col in ("_cons", "_real"):
            continue
        if col not in a:
            continue
        x = a[["code", "year", col]].rename(columns={col: "值"})
        x["项目"] = label
        rows.append(x)
    for label, col in (("Q1末一致预期", "e_q1"), ("兑现率", "ratio")):
        x = rd[rd["y"].isin(years)][["code", "y", col]].rename(columns={"y": "year", col: "值"})
        x["项目"] = label
        rows.append(x)
    an = pd.concat(rows, ignore_index=True)
    an["频率"] = "年"
    an["period"] = pd.to_datetime(an["year"].astype(int).astype(str) + "-12-31").dt.date
    sq = calc.single_quarter(w)
    sq = sq.merge(w[["code", "period"]], on=["code", "period"])
    sq["_gm"] = 1 - sq.get("operating_cost") / sq.get("revenue")
    qrows = []
    for label, col in Q_ROWS:
        if col not in sq:
            continue
        x = sq[["code", "period", col]].rename(columns={col: "值"})
        x["项目"] = label
        qrows.append(x)
    qq = pd.concat(qrows, ignore_index=True)
    qq["频率"] = "季"
    qq["period"] = pd.to_datetime(qq["period"]).dt.date
    t = pd.concat([an[["code", "频率", "period", "项目", "值"]], qq[["code", "频率", "period", "项目", "值"]]],
                  ignore_index=True)
    t["值"] = pd.to_numeric(t["值"], errors="coerce").replace([np.inf, -np.inf], np.nan)
    t = t.dropna(subset=["值"])
    return t.sort_values(["code", "频率", "项目", "period"]).reset_index(drop=True)


def chip_tables(chip_r: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    ov = chip_r["overview"].sort_values("mcap_yi", ascending=False)
    main = _cols(ov, CHIP_MAIN)
    for c in CHIP_PCT:
        if c in main:
            main[c] = pd.to_numeric(main[c], errors="coerce") / 100
    main = _clean(_dates(main, ["A股报告期", "南向季末"]))
    st = chip_r["series"]
    ser = pd.DataFrame({"code": st["company"], "类别": st["category"], "period": pd.to_datetime(st["period"]).dt.date,
                        "占比": pd.to_numeric(st["pct_total"], errors="coerce") / 100})
    ser = ser.sort_values(["code", "类别", "period"]).reset_index(drop=True)
    h = chip_r["holders"]
    det = pd.DataFrame({
        "code": h["code"], "名次": pd.to_numeric(h["rank"], errors="coerce").astype("Int16"),
        "报告期": pd.to_datetime(h["period"]).dt.date, "股东": h["holder"], "资金性质": h["category"],
        "占总股本": pd.to_numeric(h["pct_total"], errors="coerce") / 100,
        "持股(万股)": pd.to_numeric(h["shares"], errors="coerce") / 1e4,
        "持股市值(亿元)": pd.to_numeric(h["mv"], errors="coerce") / 1e8, "增减持": h["status"]})
    return main, _clean(ser), _clean(det)


# ---------------------------------------------------------------- 入口
def export(con, p, m, rd, qt, meta, fin_period, fin_cov, rev, chip_r, tables, xlsx_path=None, out_dir=None) -> dict:
    """写出全部结果表和 meta.json，返回 {表名: 行数}。调用方负责捕获异常。"""
    out = out_dir or OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    mf = out / "meta.json"
    if mf.exists():
        mf.unlink()                      # 写出期间没有 meta.json，工作台不会读到一半
    counts: dict[str, int] = {}
    notes: list[str] = []
    counts["个股主表"] = _write(master_table(m), "个股主表", out)
    counts["季报跟踪"] = _write(quarterly_table(qt), "季报跟踪", out)
    counts["兑现率明细"] = _write(real_table(rd), "兑现率明细", out)
    counts["PB-ROE名单"] = _write(pbroe_table(tables), "PB-ROE名单", out)
    counts["PB-ROE漏斗"] = _write(funnel_table(tables), "PB-ROE漏斗", out)
    counts["财务序列"] = _write(fin_series_table(con, p, meta), "财务序列", out)
    if chip_r.get("ok"):
        a, b, c = chip_tables(chip_r)
        counts["筹码主表"] = _write(a, "筹码主表", out)
        counts["筹码序列"] = _write(b, "筹码序列", out)
        counts["筹码明细"] = _write(c, "筹码明细", out)
    else:
        notes.append(f"筹码结构未输出：{chip_r.get('msg', '')}")
        for n in ("筹码主表", "筹码序列", "筹码明细"):
            f = out / f"{n}.parquet"
            if f.exists():
                f.unlink()
    y1, y2, y3 = meta["years"]
    pr = rev.get("params", {}) if isinstance(rev, dict) else {}
    doc = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "host": socket.gethostname(),
        "workbook": str(xlsx_path) if xlsx_path else None,
        "数据日期": {
            "行情快照日": meta.get("mkt_date"),
            "一致预期日期": meta.get("cons_date"),
            "财务最新报告期": fin_period,
            "财务最新报告期覆盖家数": fin_cov,
        },
        "基准年": meta["base"],
        "E1~E3年份": [y1, y2, y3],
        "一致预期折扣": meta.get("haircut"),
        "首期折现年数": meta.get("t1"),
        "PB-ROE": {
            "最近建档调仓日": rev.get("latest_arch") if isinstance(rev, dict) else None,
            "最近调仓日": rev.get("last_formation") if isinstance(rev, dict) else None,
            "实时监测快照": (rev.get("live_snap") or rev.get("last_month")) if isinstance(rev, dict) else None,
            "分组规则": rev.get("rule") if isinstance(rev, dict) else None,
            "本期变动": (rev.get("chg") or {}).get("summary") if isinstance(rev, dict) else None,
            "相对上期": (rev.get("chg") or {}).get("prev") if isinstance(rev, dict) else None,
            "参数": pr,
            "调仓月份": [4, 8, 10],
            "错误": None if (not isinstance(rev, dict) or rev.get("ok")) else rev.get("msg"),
        },
        "筹码": {"截至": chip_r.get("asof"), "参数": chip_r.get("params")} if chip_r.get("ok") else None,
        "参数": dict(p),
        "tables": counts,
        "notes": notes,
    }
    tmp = out / "meta.json.tmp"
    tmp.write_text(json.dumps(_jsonable(doc), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, mf)
    return counts
