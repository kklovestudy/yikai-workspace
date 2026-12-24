"""统一股票池：工作台里只有 workspace.yaml 的 mkt.watchlist 一份可编辑的自选清单，覆盖池从研究知识库读出。

别的程序（自动化系统、研究脚本）需要名单时读 config/pools/股票池.csv：它由这里生成，自选或覆盖公司变化后更新，
不要手改。知识库数据读不出时不写，保留上一份，免得别的程序拿到一份缺公司的名单。
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import threading
from pathlib import Path

import pandas as pd

from workbench.modules.mkt import exright
from workbench.modules.mkt.codes import parse
from workbench.modules.mkt.currency import price_currency
from workbench.modules.mkt.pipeline import DATA_FILE, _mkt_config, read_snapshot, universe
from workbench.modules.mkt.timing import target_date, trading_days
from workbench.modules.mkt.views import MktData
from workbench.utils.fileio import atomic_write_text

FILE = "config/pools/股票池.csv"
COLS = ["code", "name", "market", "watchlist", "coverage", "coverage_level", "group"]  # 别的程序在读：新列只加在最后


_export_lock = threading.Lock()


class PoolError(Exception):
    pass


def _table(store, ds: str) -> pd.DataFrame | None:
    p = store.current_path(ds) if store else None
    if not p:
        return None
    try:
        return read_snapshot(str(p / DATA_FILE))
    except Exception as e:
        raise PoolError(f"{ds} 读不出，股票池不完整：{str(e)[:120]}") from e


def members(store, workspace: Path) -> list[dict]:
    """取数范围里的每只证券：名称、市场、来自自选还是覆盖池、覆盖档位。"""
    comp, master = _table(store, "kb.company_profile"), _table(store, "ref.security_master")
    names: dict[str, str] = {}
    levels: dict[str, str] = {}
    if comp is not None:
        for r in comp.to_dict("records"):
            for k in (r.get("code"), r.get("company_id")):
                if isinstance(k, str) and k:
                    names.setdefault(k, r.get("company") or "")
                    levels.setdefault(k, r.get("coverage_level") or "")
    if master is not None:
        for r in master.to_dict("records"):
            names[r["code"]] = r.get("name") or names.get(r["code"], "")
            if r["code"] not in levels and r.get("company_id") in levels:
                levels[r["code"]] = levels[r["company_id"]]
    groups = _mkt_config(workspace).groups
    return [{"code": c, "name": names.get(c, ""), "market": parse(c).market, "watchlist": "自选" in why,
             "coverage": "覆盖池" in why, "coverage_level": levels.get(c, ""), "group": groups.get(c, "")}
            for c, why in sorted(universe(store, workspace).items())]


def track(store, workspace: Path, group: str, now: dt.datetime | None = None) -> list[dict]:
    """某个自选分组每只的最新收盘、涨跌和估值（首页「核心跟踪」），顺序同自选清单。"""
    data = MktData(store)
    order = {c: i for i, c in enumerate(_mkt_config(workspace).watchlist)}
    mine = sorted((m for m in members(store, workspace) if m["watchlist"] and m["group"] == group),
                  key=lambda m: order.get(m["code"], len(order)))
    out = []
    for m in mine:
        code, bars = m["code"], data.bars(m["code"], 2)
        v = data.valuation(code) or {}
        last = bars[-1][0] if bars else None
        change, note = _change(code, m["market"], [(b[0], b[4]) for b in bars])
        out.append({"code": code, "name": m["name"], "currency": price_currency(code), "date": last,
                    "close": bars[-1][4] if bars else None, "change": change, "change_note": note,
                    "stale": not last or last < target_date(m["market"], now).isoformat(),
                    "pe_ttm": v.get("pe_ttm"), "pb_mrq": v.get("pb_mrq"), "val_date": v.get("date"),
                    "val_primary": v.get("primary")})
    return out


def _change(code: str, market: str, closes: list[tuple[str, float]]) -> tuple[float | None, str]:
    """最近两根日线的涨跌和说明。日线不复权，送转拆股当天的价差不是跌幅，不给数。"""
    if not closes:
        return None, "还没有行情：等下一次取数，或到数据中心点“立即取数”"
    if len(closes) < 2 or closes[-2][1] <= 0:
        return None, "没有前一交易日的收盘，算不出涨跌"
    (d0, c0), (d1, c1) = closes[-2:]
    if exright.find_events(pd.DataFrame({"code": code, "date": [d0, d1], "close": [c0, c1]})):
        return None, f"疑似除权，不计算涨跌：{d1} 收盘价由 {c0:g} 变为 {c1:g}"
    missed = trading_days(market, dt.date.fromisoformat(d0), dt.date.fromisoformat(d1))[1:-1]
    return c1 / c0 - 1, f"和 {d0} 收盘相比，中间 {len(missed)} 个交易日停牌或缺数据" if missed else ""


def export(store, workspace: Path) -> bool:
    """写 股票池.csv；内容没变不写。返回是否写了。"""
    with _export_lock:  # 读名单和写文件要连着做，否则先算好的旧名单可能后写、盖掉新的
        return _export(store, workspace)


def _export(store, workspace: Path) -> bool:
    buf = io.StringIO()
    w = csv.DictWriter(buf, COLS, lineterminator="\n")
    w.writeheader()
    for r in members(store, workspace):
        w.writerow({**r, "watchlist": int(r["watchlist"]), "coverage": int(r["coverage"])})
    text = "\ufeff" + buf.getvalue()  # 带 BOM，Excel 直接打开中文不乱码
    path = workspace / FILE
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    atomic_write_text(path, text)
    return True


def after_task(ctx) -> None:
    if ctx.workspace:
        export(ctx.store, ctx.workspace)
