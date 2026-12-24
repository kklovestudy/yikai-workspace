"""财务筛选各子视图与个股一页通的取数（技术设计 8“财务筛选”“个股”）。

子视图的名单范围和默认排序与《工作台.xlsx》对应页签一致（对账脚本直接调用这里的函数）：

| 视图 | 名单范围 | 默认排序 |
| --- | --- | --- |
| low 低估 | 纳入筛选（剔除 ST） | 低估命中数↓，净现金/总市值↓ |
| real 兑现型 | 纳入筛选 | 兑现型_我的规则↓，满足条件数↓，|L/E3−1|↑；另附近 7 年兑现率 |
| narrative 叙事反算 | 求解 非空（含 ST） | 总市值↓ |
| quarterly 季报跟踪 | 全部 | 报告期↓，外推/一致预期↓ |
| pbroe PB-ROE | 历史档案 + 当期页（待建档、实时监测、剔除） | 调仓日↓，组别，PB分位↑ |

个股主表一次全量下发，筹码的主导资金、边际资金两列已联好，过滤排序在前端做。
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, overload

import numpy as np
import pandas as pd

from workbench.modules.fin.contract import (
    DATA_FILE,
    MASTER_DATASET,
    META_DATASET,
    META_FILE,
    TABLES,
)

DS = {name: ds for name, (ds, _, _) in TABLES.items()}
VIEWS = ("low", "real", "narrative", "quarterly", "pbroe", "chip")
REAL_YEARS = 7


class NoData(Exception):
    pass


@lru_cache(maxsize=32)
def _read_parquet(path: str) -> pd.DataFrame:
    # 版本目录不可变：按路径缓存，新版本生效后路径变了自然重新读
    return pd.read_parquet(path)


@lru_cache(maxsize=4)
def _read_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _with_rate(main: pd.DataFrame) -> pd.DataFrame:
    """旧结果没有“适用折现率”那几列：当时一律用 10%（中档），照原样补上，页面不用分两种情况。"""
    if "L/E3" in main:
        return main
    mid = {"L/E3": main["L/E3_mid"], "求解": main["mode_mid"], "L": main.get("L_mid"), "折现率": None, "杜邦类型": None}
    return main.assign(**mid)


class FinData:
    """从工作区数据集的当前版本读取；没有快照时抛 NoData。"""

    def __init__(self, store) -> None:
        self.store = store

    def _path(self, ds: str) -> Path | None:
        if not self.store:
            return None
        p = self.store.current_path(ds)
        return p if p and p.is_dir() else None

    @overload
    def table(self, name: str) -> pd.DataFrame: ...
    @overload
    def table(self, name: str, required: bool) -> pd.DataFrame | None: ...
    def table(self, name: str, required: bool = True) -> pd.DataFrame | None:
        p = self._path(DS[name])
        if not p:
            if required:
                raise NoData(
                    "还没有读取财务结果：到任务中心运行「读取财务结果」，或在财务筛选页点“读取”"
                )
            return None
        t = _read_parquet(str(p / DATA_FILE))
        return _with_rate(t) if name == "个股主表" else t

    def meta(self) -> dict:
        p = self._path(META_DATASET)
        if not p:
            raise NoData(
                "还没有读取财务结果：到任务中心运行「读取财务结果」，或在财务筛选页点“读取”"
            )
        return _read_json(str(p / META_FILE))

    def master(self) -> pd.DataFrame | None:
        p = self._path(MASTER_DATASET)
        return _read_parquet(str(p / DATA_FILE)) if p else None

    def version(self, name: str) -> str | None:
        p = self._path(DS[name])
        return p.name if p else None


# ---------------------------------------------------------------- 视图
def _with_chip(main: pd.DataFrame, chip: pd.DataFrame | None) -> pd.DataFrame:
    if chip is None or not len(chip):
        return main.assign(主导资金=None, 边际资金=None, 边际方向=None)
    c = chip[["code", "主导资金", "边际资金", "边际方向"]].drop_duplicates("code")
    return main.merge(c, on="code", how="left")


def low_view(main: pd.DataFrame) -> pd.DataFrame:
    scr = main[main["纳入筛选"] == 1] if "纳入筛选" in main else main
    return scr.sort_values(
        ["低估命中数", "净现金/总市值"], ascending=[False, False], kind="mergesort"
    )


def real_view(main: pd.DataFrame, real: pd.DataFrame) -> tuple[pd.DataFrame, list[int]]:
    rv = (main[main["纳入筛选"] == 1] if "纳入筛选" in main else main).copy()
    rv["_d"] = (rv["L/E3"] - 1).abs()
    rv = rv.sort_values(
        ["兑现型_我的规则", "兑现型_满足条件数", "_d"],
        ascending=[False, False, True],
        kind="mergesort",
    ).drop(columns="_d")
    ry = real.pivot_table(index="code", columns="y", values="ratio")
    years = [int(c) for c in ry.columns][-REAL_YEARS:]
    for y in years:
        rv[f"兑现率{y}"] = rv["code"].map(ry[y])
    return rv, years


def narrative_view(main: pd.DataFrame) -> pd.DataFrame:
    nv = main[main["求解"].fillna("") != ""]
    return nv.sort_values("market_cap", ascending=False, kind="mergesort")


def quarterly_view(q: pd.DataFrame, main: pd.DataFrame) -> pd.DataFrame:
    t = q.copy()
    info = main.set_index("code")
    t.insert(1, "name", t["code"].map(info["name"]))
    t.insert(2, "sw_l1", t["code"].map(info["sw_l1"]))
    t["_p"] = pd.to_datetime(t["period"])
    t = t.sort_values(["_p", "外推/一致预期"], ascending=[False, False], kind="mergesort").drop(
        columns="_p"
    )
    return t


def pbroe_current(pb: pd.DataFrame, latest: str | None) -> pd.DataFrame:
    """当期页：最近建档调仓日的档案 + 档案以外的行（待建档、上期入选本期剔除、实时监测）。"""
    arch = pb["类型"] == "调仓（已建档）"
    d = pd.to_datetime(pb["调仓日"])
    cur = arch & (d == pd.Timestamp(latest)) if latest else arch & False
    return pb[cur | ~arch]


# ---------------------------------------------------------------- 行业
FUNDS = ("保险", "公募", "ETF", "外资", "南向")
NO_FUND = ("无明显机构主导", "境外/港资（推定）")


def industry_summary(main: pd.DataFrame, haircut: float = 1.0) -> pd.DataFrame:
    """申万一级汇总，和《工作台.xlsx》的“行业汇总”页一致：合计 L/E3 用中档折现率，只算能反推出 L 的公司。

    haircut：一致预期统一折扣。L_mid 是按打折后的 E 反算的，合计 E3 要用同一口径。"""
    x = low_view(main)
    x = x[x["sw_l1"].notna()]
    ok = x["mode_mid"] == "geo"
    e3 = x["E3"] * haircut
    level = x["L_mid"] if "L_mid" in x else x["L/E3_mid"] * e3
    x = x.assign(_e3=e3.where(ok), _l=level.where(ok), _low=(x["低估命中数"] >= 2).astype(int))
    g = x.groupby("sw_l1")
    out = pd.DataFrame({
        "公司数": g.size(),
        "总市值": g["market_cap"].sum(),
        "有预期公司数": g["_e3"].count(),
        "合计E3": g["_e3"].sum(min_count=1),
        "合计L": g["_l"].sum(min_count=1),
        "PB中位数": g["PB"].median(),
        "动态PE中位数": g["动态PE"].median(),
        "兑现率中位数": g["兑现率_中位数"].median(),
        "低估家数": g["_low"].sum(),
        "兑现型家数": g["兑现型_我的规则"].sum(),
    })
    out["合计L/E3"] = out["合计L"] / out["合计E3"].where(out["合计E3"] > 0)
    return out.reset_index().sort_values("总市值", ascending=False, kind="mergesort")


def industry_chip(chip: pd.DataFrame) -> pd.DataFrame:
    """各行业的主导资金、边际资金家数，和《工作台.xlsx》的“筹码行业”页一致（A+H 只算一家）。"""
    d = chip.assign(sw_l1=chip["sw_l1"].replace("", None).fillna("（未分类）"))
    g = d.groupby("sw_l1")
    out = pd.DataFrame({"公司数": g.size()})
    for c in (*FUNDS, *NO_FUND):
        out[f"主导:{c}"] = (d["主导资金"] == c).groupby(d["sw_l1"]).sum()
    for c in FUNDS:
        for way, mark in (("增持", "↑"), ("减持", "↓")):
            out[f"边际:{c}{mark}"] = ((d["边际资金"] == c) & (d["边际方向"] == way)).groupby(d["sw_l1"]).sum()
    return out.reset_index().sort_values("公司数", ascending=False, kind="mergesort")


def industry_payload(data: FinData) -> dict:
    chip = data.table("筹码主表", required=False)
    return {
        "e3_year": (data.meta().get("E1~E3年份") or [None] * 3)[2],
        "summary": frame(industry_summary(data.table("个股主表"), data.meta().get("一致预期折扣") or 1.0)),
        "chip": frame(industry_chip(chip)) if chip is not None and len(chip) else None,
    }


# ---------------------------------------------------------------- JSON
def _cell(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (float, np.floating)):
        return None if not math.isfinite(float(v)) else float(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.date().isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if v is pd.NA or v is pd.NaT:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def frame(df: pd.DataFrame, cols: list[str] | None = None) -> dict:
    """紧凑格式：{"columns": [...], "rows": [[...], ...]}。"""
    if cols is not None:
        df = df[[c for c in cols if c in df.columns]]
    return {
        "columns": [str(c) for c in df.columns],
        "rows": [[_cell(v) for v in row] for row in df.itertuples(index=False, name=None)],
    }


def view_payload(data: FinData, view: str) -> dict:
    if view not in VIEWS:
        raise KeyError(view)
    main = data.table("个股主表")
    chip = data.table("筹码主表", required=False)
    meta = data.meta()
    out: dict[str, Any] = {"view": view}
    if view == "low":
        out.update(frame(_with_chip(low_view(main), chip)))
    elif view == "real":
        rv, years = real_view(main, data.table("兑现率明细"))
        out.update(frame(_with_chip(rv, chip)))
        out["years"] = years
    elif view == "narrative":
        out.update(frame(_with_chip(narrative_view(main), chip)))
    elif view == "quarterly":
        out.update(frame(quarterly_view(data.table("季报跟踪"), main)))
    elif view == "pbroe":
        pb = data.table("PB-ROE名单")
        fun = data.table("PB-ROE漏斗")
        latest = (meta.get("PB-ROE") or {}).get("最近建档调仓日")
        out.update(
            frame(pb.sort_values(["调仓日", "组别", "PB分位"], ascending=[False, True, True]))
        )
        out["latest"] = latest
        out["funnel"] = frame(fun)
    elif view == "chip":
        if chip is None:
            raise NoData("wb 没有输出筹码结构（筹码主表）")
        out.update(frame(chip))
    return out


# ---------------------------------------------------------------- 个股
ANNUAL_ORDER = [
    "营业总收入",
    "归母净利润",
    "扣非归母净利润",
    "经营现金流净额",
    "资本开支",
    "毛利率",
    "经营现金流/归母",
    "资产负债率",
    "ROE(期末)",
    "归母净资产",
    "货币资金",
    "存货",
    "应收账款",
    "合同负债",
    "Q1末一致预期",
    "兑现率",
]
QUARTER_ORDER = ["单季营收", "单季归母净利", "单季经营现金流", "单季毛利率"]
PCT_ITEMS = {"毛利率", "经营现金流/归母", "资产负债率", "ROE(期末)", "兑现率", "单季毛利率"}


def resolve_code(data: FinData, code: str) -> dict:
    """代码 → 标的主数据一行（A+H 用任一代码都能找到）；找不到返回只有 code 的字典。"""
    code = code.strip().upper()
    m = data.master()
    if m is not None and len(m):
        hit = m[m["code"].str.upper() == code]
        if not len(hit) and "." not in code:  # 带了后缀的要对上：000001.SH 是指数，不是 000001.SZ
            hit = m[m["code"].str.split(".").str[0] == code]
        if len(hit):
            return {k: _cell(v) for k, v in hit.iloc[0].to_dict().items()}
    return {
        "code": code,
        "name": "",
        "market": "HK" if code.endswith(".HK") else "A",
        "company_id": code,
    }


def _series_pivot(fs: pd.DataFrame, freq: str, order: list[str], last: int | None) -> dict:
    s = fs[fs["频率"] == freq]
    if not len(s):
        return {"periods": [], "items": []}
    periods = sorted(pd.to_datetime(s["period"]).dt.date.unique())
    if last:
        periods = periods[-last:]
    s = s.assign(_p=pd.to_datetime(s["period"]).dt.date)
    s = s[s["_p"].isin(periods)]
    pv = s.pivot_table(index="项目", columns="_p", values="值", aggfunc="last")
    items = []
    for it in order:
        if it in pv.index:
            items.append(
                {
                    "item": it,
                    "pct": it in PCT_ITEMS,
                    "values": [_cell(pv.at[it, p]) if p in pv.columns else None for p in periods],
                }
            )
    return {"periods": [p.isoformat() for p in periods], "items": items}


def beat_tag(row: dict | None) -> str:
    """季报跟踪的超预期判断：外推与一致预期的差距超过这家公司往年的外推误差才算，历史不足两年的不判断。

    旧方式导入的结果没有“外推误差”列，按 5%。
    """
    x, err = (row or {}).get("外推/一致预期"), (row or {}).get("外推误差", 0.05)
    if x is None or err is None or not math.isfinite(x) or not math.isfinite(err):
        return ""
    return "超预期" if x > 1 + err else "不及预期" if x < 1 - err else "符合预期"


def _annual(row: dict) -> bool:
    """最新一期是不是年报。旧结果没有 q 列时看报告期。"""
    q = row.get("q")
    return q == 4 if q is not None else str(row.get("period") or "")[5:7] == "12"


def screen_hits(main: dict | None, quarterly: dict | None, pb_cur: pd.DataFrame) -> list[dict]:
    """一只股票在各筛选子视图里的命中情况（个股页页头、评级表“筛选命中”列共用）。"""
    hits: list[dict] = []
    if main:
        if (main.get("低估命中数") or 0) >= 2:
            hits.append({"view": "low", "label": "低估", "detail": f"命中 {main['低估命中数']}/4"})
        if main.get("兑现型_我的规则") == 1:
            hits.append({"view": "real", "label": "兑现型", "detail": "我的规则"})
        if main.get("兑现型_模板规则") == 1:
            hits.append({"view": "real", "label": "兑现型", "detail": "模板规则"})
        if main.get("叙事类型"):
            hits.append({"view": "narrative", "label": "叙事反算", "detail": main["叙事类型"]})
    x = (quarterly or {}).get("外推/一致预期")
    if quarterly and x is not None:
        detail = (f"年报已出（实际/一致预期 {x:.0%}）" if _annual(quarterly)
                  else f"{beat_tag(quarterly) or '历史不足，不判断'}（外推/一致预期 {x:.0%}）")
        hits.append({"view": "quarterly", "label": "季报跟踪", "detail": detail})
    for r in pb_cur.itertuples(index=False):
        hits.append({"view": "pbroe", "label": "PB-ROE", "detail": f"{str(r.组别)[:1]} 组 · {r.类型}"})
    return hits


def cross_signals(data: FinData, codes: list[str]) -> dict[str, dict]:
    """评级表用：每个 A 股代码的筛选命中、最新季报判断、PB-ROE 当期 PB 分位。没读财务结果时返回空字典。"""
    try:
        main = data.table("个股主表")
        q = data.table("季报跟踪")
        pb = data.table("PB-ROE名单")
        meta = data.meta()
    except NoData:
        return {}
    want = {c for c in codes if c}
    latest = (meta.get("PB-ROE") or {}).get("最近建档调仓日")
    m = main[main["code"].isin(want)].drop_duplicates("code").set_index("code")
    qq = q[q["code"].isin(want)].copy()
    if len(qq):
        qq["_p"] = pd.to_datetime(qq["period"])
        qq = qq.sort_values("_p").drop_duplicates("code", keep="last").drop(columns="_p")
    qq = qq.set_index("code")
    cur = pbroe_current(pb[pb["code"].isin(want)], latest)
    out: dict[str, dict] = {}
    for c in want:
        r = {k: _cell(v) for k, v in m.loc[c].to_dict().items()} if c in m.index else None
        qr = {k: _cell(v) for k, v in qq.loc[c].to_dict().items()} if c in qq.index else None
        pc = cur[cur["code"] == c]
        if r is None and qr is None and not len(pc):
            continue
        x = (qr or {}).get("外推/一致预期")
        arch = pc[pc["类型"] == "调仓（已建档）"] if len(pc) else pc
        out[c] = {
            "hits": [h for h in screen_hits(r, None, pc)],
            "beat": beat_tag(qr),
            "beat_ratio": x,
            "beat_period": (qr or {}).get("period"),
            "pb": (r or {}).get("PB"),
            "pbroe_pb_pct": _cell(arch["PB分位"].iloc[0]) if len(arch) and "PB分位" in arch else None,
        }
    return out


def stock_payload(data: FinData, code: str) -> dict:
    sec = resolve_code(data, code)
    meta = data.meta()
    main = data.table("个股主表")
    company = sec.get("company_id") or sec["code"]
    a_code = sec.get("a_code") or (sec["code"] if not sec["code"].endswith(".HK") else "")
    row = main[main["code"] == a_code] if a_code else main.iloc[0:0]
    out: dict[str, Any] = {
        "security": sec,
        "meta": {
            "generated_at": meta.get("generated_at"),
            "数据日期": meta.get("数据日期"),
            "基准年": meta.get("基准年"),
            "E1~E3年份": meta.get("E1~E3年份"),
        },
    }
    out["main"] = {k: _cell(v) for k, v in row.iloc[0].to_dict().items()} if len(row) else None
    if out["main"] and not sec.get("name"):
        sec["name"] = out["main"]["name"]
    q = data.table("季报跟踪")
    qr = q[q["code"] == a_code] if a_code else q.iloc[0:0]
    out["quarterly"] = {k: _cell(v) for k, v in qr.iloc[0].to_dict().items()} if len(qr) else None
    pb = data.table("PB-ROE名单")
    latest = (meta.get("PB-ROE") or {}).get("最近建档调仓日")
    mine = pb[pb["code"] == a_code] if a_code else pb.iloc[0:0]
    hits = screen_hits(out["main"], out["quarterly"], pbroe_current(mine, latest))
    out["pbroe"] = frame(mine.sort_values("调仓日", ascending=False))
    out["hits"] = hits
    # 兑现率、财务序列
    real = data.table("兑现率明细")
    out["realisation"] = (
        frame(real[real["code"] == a_code].sort_values("y")) if a_code else frame(real.iloc[0:0])
    )
    fs = data.table("财务序列")
    mine_fs = fs[fs["code"] == a_code] if a_code else fs.iloc[0:0]
    out["annual"] = _series_pivot(mine_fs, "年", ANNUAL_ORDER, None)
    out["quarters"] = _series_pivot(mine_fs, "季", QUARTER_ORDER, 12)
    # 筹码（A+H 按公司 ID，H 股代码同样能找到）
    chip = data.table("筹码主表", required=False)
    out["chip"] = None
    if chip is not None:
        cm = chip[
            (chip["code"] == company)
            | (chip["hk_code"] == sec["code"])
            | (chip["code"] == sec["code"])
        ]
        if len(cm):
            cr = cm.iloc[0]
            cc = cr["code"]
            ser = data.table("筹码序列", required=False)
            hold = data.table("筹码明细", required=False)
            out["chip"] = {
                "main": {k: _cell(v) for k, v in cr.to_dict().items()},
                "series": frame(ser[ser["code"] == cc].sort_values(["类别", "period"]))
                if ser is not None
                else None,
                "holders": frame(hold[hold["code"] == cc].sort_values("名次"))
                if hold is not None
                else None,
            }
    return out
