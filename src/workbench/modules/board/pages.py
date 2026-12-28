"""engine.py 的产出 ↔ 4 个看板分页数据集（技术设计 6.2）。

每个分页的版本目录里放三类文件：
- series.parquet：时间序列长表（series_id、freq、i、date、value），日 / 周 / 月频混在一张表里，
  靠 freq 列区分；i 是序列内的位置，date 保留 engine.py 输出的字符串（日频 YYYY-MM-DD，
  猪周期月频 YYYY-MM），空值保留为空（NaN），以便原样还原对齐数组；
- tables.json：非时序的二维表（白酒盈利预测、行业指数清单），按表 ID 存列定义和行；
- charts.json：图表元数据（标题、说明、口径与读图、默认时间窗、用到的序列）和还原用的标量
  （风格赔率的 P90/P10、刻舟求剑锚点、宏观表的序列清单等），总览页另带关键信号。

split_payload() 把 engine.build() 的整份结果拆成 4 页；to_legacy() 反过来把 4 页还原成
engine.py 的数据结构，对账脚本和测试用它逐序列比较，前端也按同样的规则还原后画图。
"""

from __future__ import annotations

import itertools
import json
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from workbench.modules.board import catalog
from workbench.modules.board.engine import MACRO_SHEETS
from workbench.utils.fileio import atomic_write_text

SERIES_FILE = "series.parquet"
TABLES_FILE = "tables.json"
CHARTS_FILE = "charts.json"

PAGE_IDS = ("board.overview", "board.rotation", "board.style", "board.topic")
# “筹码与周期”分页（八段、投资体系、风格判定、判断记录）：取数表里有「筹码面」时才生成，内容整块放在 charts.json 的 meta 里
CHIPS_PAGE = "board.chips"
ALL_PAGE_IDS = (*PAGE_IDS, CHIPS_PAGE)
CHIPS_KEYS = ("chips", "overseas", "regime", "system", "journal")
# 宏观 EDB 表归属的分页（与旧看板 A股看板.html 的分页一致，也与契约 board_xlsx.py 一致）
MACRO_PAGE = {
    "A股风险指数": "board.overview",
    "剩余流动性与股市房市": "board.overview",
    "A股风格": "board.style",
    "中国大类资产价格走势": "board.style",
    "黄金与美债实际利率": "board.style",
}
ODDS_SCALARS = (
    "title",
    "grow",
    "grow_code",
    "value",
    "value_code",
    "n",
    "start",
    "end",
    "p90",
    "p10",
    "last_pct",
)
FORECAST_COLUMNS = (
    ("group", "板块"),
    ("code", "代码"),
    ("name", "公司"),
    ("mcap", "总市值(亿元)"),
    ("np26", "净利 26E"),
    ("np27", "净利 27E"),
    ("pe", "PE(27E)"),
    ("ssp", "稳态利润"),
    ("sspe", "稳态PE"),
    ("div", "分红 26E"),
    ("dy", "股息率 26E"),
)


def guess_freq(dates: list[str], values: list | None = None) -> str:
    """按相邻非空点的中位间隔判断频率：D / W / M / Q。月频字符串（YYYY-MM）直接记 M。"""
    if dates and len(dates[0]) == 7:
        return "M"
    pts = [d for d, v in zip(dates, values or [0] * len(dates), strict=False) if v is not None]
    if len(pts) < 3:
        return "D"
    days = sorted(date.fromisoformat(x[:10]).toordinal() for x in pts)
    gaps = sorted(b - a for a, b in itertools.pairwise(days) if b > a)
    if not gaps:
        return "D"
    g = gaps[len(gaps) // 2]
    return "D" if g <= 3 else "W" if g <= 10 else "M" if g <= 45 else "Q"


@dataclass
class PageOutput:
    page: str
    series: list[tuple[str, str, list[str], list]] = field(default_factory=list)
    tables: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    signals: dict[str, Any] | None = None

    def add(self, sid: str, dates: list[str], values: list, freq: str | None = None) -> None:
        if len(dates) != len(values):
            raise ValueError(f"{sid}：日期 {len(dates)} 个、数值 {len(values)} 个，对不上")
        self.series.append((sid, freq or guess_freq(dates, values), list(dates), list(values)))

    @property
    def rows(self) -> int:
        return sum(len(s[2]) for s in self.series)

    def frame(self) -> pd.DataFrame:
        recs = []
        for sid, freq, dates, values in self.series:
            for i, (d, v) in enumerate(zip(dates, values, strict=True)):
                recs.append((sid, freq, i, d, math.nan if v is None else float(v)))
        df = pd.DataFrame(recs, columns=["series_id", "freq", "i", "date", "value"])
        df["i"] = df["i"].astype("int32")
        return df

    def charts_doc(self) -> dict:
        doc = {
            "page": self.page,
            "label": catalog.PAGE_LABELS[self.page],
            "panels": catalog.panels(self.page),
            "meta": self.meta,
        }
        if self.signals is not None:
            doc["signals"] = self.signals
        return doc

    def write(self, folder: Path) -> list[str]:
        folder.mkdir(parents=True, exist_ok=True)
        self.frame().to_parquet(folder / SERIES_FILE, index=False)
        atomic_write_text(folder / TABLES_FILE, _dumps(self.tables))
        atomic_write_text(folder / CHARTS_FILE, _dumps(self.charts_doc()))
        return [SERIES_FILE, TABLES_FILE, CHARTS_FILE]


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# ---------------------------------------------------------------- 拆分
def _macro_entries(out: PageOutput, sheet: dict) -> dict:
    entry = {"name": sheet["name"], "series": []}
    for k, s in enumerate(sheet["series"]):
        sid = f"macro.{sheet['name']}.{k}"
        if "values" in s:
            out.add(sid, sheet["dates"], s["values"])
            mode = "values"
        else:
            out.add(sid, [p[0] for p in s["points"]], [p[1] for p in s["points"]])
            mode = "points"
        entry["series"].append({"id": sid, "label": s["label"], "mode": mode})
    return entry


def split_payload(payload: dict, signals: dict | None = None) -> dict[str, PageOutput]:
    pages = {p: PageOutput(p) for p in PAGE_IDS}
    ov, rot, sty, top = (pages[p] for p in PAGE_IDS)

    # ---- 总览与大势
    a = payload["anchor"]
    for k in ("close", "ma1250", "upper", "lower"):
        ov.add(f"anchor.{k}", a["dates"], a[k], "D")
    ov.add("rsi_d.rsi", payload["rsi_d"]["dates"], payload["rsi_d"]["rsi"], "D")
    ov.add("rsi_w.rsi", payload["rsi_w"]["dates"], payload["rsi_w"]["rsi"], "W")
    for k in ("close", "rolling3y"):
        ov.add(f"fund.{k}", payload["fund"]["dates"], payload["fund"][k], "D")
    ov.meta["_meta"] = payload["_meta"]
    ov.meta["summary"] = payload["summary"]
    ov.signals = signals

    # ---- 宏观 EDB 表按分页归属
    for sheet in payload["macro"]:
        page = pages[MACRO_PAGE[sheet["name"]]]
        page.meta.setdefault("macro", []).append(_macro_entries(page, sheet))

    # ---- 行业轮动
    lb = payload["logbias"]
    for i, row in enumerate(lb["values"]):
        rot.add(f"logbias.{i}", lb["dates"], row, "D")
    rot.tables["logbias_index"] = {
        "columns": [{"id": "code", "label": "指数代码"}, {"id": "name", "label": "行业名称"}],
        "rows": [[c, n] for c, n in zip(lb["codes"], lb["names"], strict=True)],
    }
    rot.meta["sectors"] = []
    for i, s in enumerate(payload["sectors"]):
        for k in ("lnP", "lnE", "dev"):
            rot.add(f"sector.{i}.{k}", s["dates"], s[k], "D")
        rot.meta["sectors"].append({"name": s["name"], "code": s["code"]})

    # ---- 风格与大类
    odds = {}
    for key, g in payload["style_odds"].items():
        for k in ("spread", "ma", "rsi", "rsi_ma", "hot", "dip"):
            sty.add(f"style_odds.{key}.{k}", g["dates"], g[k], "D")
        odds[key] = {k: g[k] for k in ODDS_SCALARS}
    sty.meta["style_odds"] = odds
    dv = payload["dividend"]
    for k in ("index", "spread", "mean", "band1u", "band1d", "band2u", "band2d"):
        sty.add(f"dividend.{k}", dv["dates"], dv[k])
    sty.meta["dividend"] = {"name": dv["name"]}

    # ---- 行业专题
    lq = payload["liquor"]
    top.add("liquor.pe.close", lq["pe"]["dates"], lq["pe"]["close"], "D")
    top.add("liquor.pe.pe", lq["pe"]["dates"], lq["pe"]["pe"], "D")
    top.add("liquor.maotai.ratio", lq["maotai"]["dates"], lq["maotai"]["ratio"], "D")
    top.add("liquor.maotai.relpe", lq["maotai"]["dates"], lq["maotai"]["relpe"], "D")
    b = lq["boat"]
    top.add("liquor.boat.left", b["left_dates"], b["left_vals"], "D")
    if b["right_dates"] != lq["pe"]["dates"] or b["right_vals"] != lq["pe"]["close"]:
        raise ValueError("刻舟求剑的本轮序列应与图1 收盘价一致（engine.py 口径），实际不一致")
    top.meta["boat"] = {"anchor_old": b["anchor_old"], "anchor_new": b["anchor_new"]}
    top.tables["liquor_forecast"] = {
        "columns": [{"id": k, "label": lb_} for k, lb_ in FORECAST_COLUMNS],
        "rows": [[r.get(k) for k, _ in FORECAST_COLUMNS] for r in lq["forecast"]],
    }
    h = payload["hog"]
    top.add("hog.cpi", h["dates"], h["cpi"], "M")
    top.add("hog.sow", h["dates"], h["sow"], "M")
    top.meta["hog"] = {k: h[k] for k in ("lead_months", "last_cpi", "last_sow")}
    if "chips" in payload:
        extra = pages[CHIPS_PAGE] = PageOutput(CHIPS_PAGE)
        extra.meta.update({k: payload[k] for k in CHIPS_KEYS if k in payload})
    return pages


# ---------------------------------------------------------------- 读取与还原
def read_page(folder: Path) -> dict:
    """读一个分页版本目录：{series: {id: {freq, dates, values}}, tables, charts}。"""
    df = pd.read_parquet(folder / SERIES_FILE)
    series: dict[str, dict] = {}
    for sid, g in df.groupby("series_id", sort=False):
        g = g.sort_values("i")
        series[str(sid)] = {
            "freq": str(g["freq"].iloc[0]),
            "dates": g["date"].astype(str).tolist(),
            "values": [None if math.isnan(v) else v for v in g["value"].tolist()],
        }
    tables = json.loads((folder / TABLES_FILE).read_text(encoding="utf-8"))
    charts = json.loads((folder / CHARTS_FILE).read_text(encoding="utf-8"))
    return {"series": series, "tables": tables, "charts": charts}


def _vals(page: dict, sid: str) -> list:
    return page["series"][sid]["values"]


def _dates(page: dict, sid: str) -> list:
    return page["series"][sid]["dates"]


def _macro_sheet(page: dict, entry: dict) -> dict:
    ser = entry["series"]
    dense = [s for s in ser if s["mode"] == "values"]
    if dense:
        dates = _dates(page, dense[0]["id"])
    else:
        dates = sorted({d for s in ser for d in _dates(page, s["id"])})
    out = []
    for s in ser:
        if s["mode"] == "values":
            out.append({"label": s["label"], "values": _vals(page, s["id"])})
        else:
            pts = zip(_dates(page, s["id"]), _vals(page, s["id"]), strict=True)
            out.append({"label": s["label"], "points": [[d, v] for d, v in pts]})
    return {"name": entry["name"], "dates": dates, "series": out}


def to_legacy(pages: dict[str, dict]) -> dict:
    """把各分页（read_page 的结果）还原成 engine.build() 的结构（不含 _meta）；筹码分页可以没有。"""
    ov, rot, sty, top = (pages[p] for p in PAGE_IDS)
    d: dict[str, Any] = {}
    om = ov["charts"]["meta"]
    d["anchor"] = {"dates": _dates(ov, "anchor.close")}
    for k in ("close", "ma1250", "upper", "lower"):
        d["anchor"][k] = _vals(ov, f"anchor.{k}")
    d["rsi_d"] = {"dates": _dates(ov, "rsi_d.rsi"), "rsi": _vals(ov, "rsi_d.rsi")}
    d["rsi_w"] = {"dates": _dates(ov, "rsi_w.rsi"), "rsi": _vals(ov, "rsi_w.rsi")}
    d["fund"] = {
        "dates": _dates(ov, "fund.close"),
        "close": _vals(ov, "fund.close"),
        "rolling3y": _vals(ov, "fund.rolling3y"),
    }
    d["summary"] = om["summary"]

    idx = rot["tables"]["logbias_index"]["rows"]
    d["logbias"] = {
        "codes": [r[0] for r in idx],
        "names": [r[1] for r in idx],
        "dates": _dates(rot, "logbias.0") if idx else [],
        "values": [_vals(rot, f"logbias.{i}") for i in range(len(idx))],
    }
    d["sectors"] = [
        {
            "name": s["name"],
            "code": s["code"],
            "dates": _dates(rot, f"sector.{i}.lnP"),
            "lnP": _vals(rot, f"sector.{i}.lnP"),
            "lnE": _vals(rot, f"sector.{i}.lnE"),
            "dev": _vals(rot, f"sector.{i}.dev"),
        }
        for i, s in enumerate(rot["charts"]["meta"]["sectors"])
    ]

    macro = {}
    for p in (ov, sty):
        for entry in p["charts"]["meta"].get("macro", []):
            macro[entry["name"]] = _macro_sheet(p, entry)
    d["macro"] = [macro[n] for n in MACRO_SHEETS if n in macro]

    sm = sty["charts"]["meta"]
    dv = {"name": sm["dividend"]["name"], "dates": _dates(sty, "dividend.index")}
    for k in ("index", "spread", "mean", "band1u", "band1d", "band2u", "band2d"):
        dv[k] = _vals(sty, f"dividend.{k}")
    d["dividend"] = dv

    tm = top["charts"]["meta"]
    fc = top["tables"]["liquor_forecast"]
    keys = [c["id"] for c in fc["columns"]]
    d["liquor"] = {
        "forecast": [dict(zip(keys, r, strict=True)) for r in fc["rows"]],
        "pe": {
            "dates": _dates(top, "liquor.pe.pe"),
            "close": _vals(top, "liquor.pe.close"),
            "pe": _vals(top, "liquor.pe.pe"),
        },
        "maotai": {
            "dates": _dates(top, "liquor.maotai.ratio"),
            "ratio": _vals(top, "liquor.maotai.ratio"),
            "relpe": _vals(top, "liquor.maotai.relpe"),
        },
        "boat": {
            "left_dates": _dates(top, "liquor.boat.left"),
            "left_vals": _vals(top, "liquor.boat.left"),
            "right_dates": _dates(top, "liquor.pe.close"),
            "right_vals": _vals(top, "liquor.pe.close"),
            "anchor_old": tm["boat"]["anchor_old"],
            "anchor_new": tm["boat"]["anchor_new"],
        },
    }
    d["hog"] = {
        "dates": _dates(top, "hog.cpi"),
        "cpi": _vals(top, "hog.cpi"),
        "sow": _vals(top, "hog.sow"),
        **tm["hog"],
    }
    d["style_odds"] = {}
    for key, sc in sm["style_odds"].items():
        g = {
            "title": sc["title"],
            "grow": sc["grow"],
            "grow_code": sc["grow_code"],
            "value": sc["value"],
            "value_code": sc["value_code"],
            "dates": _dates(sty, f"style_odds.{key}.spread"),
        }
        g.update({"n": sc["n"], "start": sc["start"], "end": sc["end"]})
        for k in ("spread", "ma", "rsi", "rsi_ma"):
            g[k] = _vals(sty, f"style_odds.{key}.{k}")
        g.update({"p90": sc["p90"], "p10": sc["p10"]})
        for k in ("hot", "dip"):
            g[k] = _vals(sty, f"style_odds.{key}.{k}")
        g["last_pct"] = sc["last_pct"]
        d["style_odds"][key] = g
    if CHIPS_PAGE in pages:
        d.update(pages[CHIPS_PAGE]["charts"]["meta"])
    return d
