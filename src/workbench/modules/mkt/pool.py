"""统一股票池：工作台里只有 workspace.yaml 的 mkt.watchlist 一份可编辑的自选清单，覆盖池从研究知识库读出。

别的程序（自动化系统、研究脚本）需要名单时读 config/pools/股票池.csv：它由这里生成，自选或覆盖公司变化后更新，
不要手改。知识库数据读不出时不写，保留上一份，免得别的程序拿到一份缺公司的名单。
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pandas as pd

from workbench.modules.mkt.codes import parse
from workbench.modules.mkt.pipeline import DATA_FILE, _mkt_config, universe
from workbench.utils.fileio import atomic_write_text

FILE = "config/pools/股票池.csv"
COLS = ["code", "name", "market", "watchlist", "coverage", "coverage_level", "group"]  # 别的程序在读：新列只加在最后


class PoolError(Exception):
    pass


def _table(store, ds: str) -> pd.DataFrame | None:
    p = store.current_path(ds) if store else None
    if not p:
        return None
    try:
        return pd.read_parquet(p / DATA_FILE)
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


def export(store, workspace: Path) -> bool:
    """写 股票池.csv；内容没变不写。返回是否写了。"""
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
