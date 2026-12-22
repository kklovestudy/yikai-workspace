"""每日评级快照（技术设计 6.9）：把当天的评级表另存一份 CSV，长期保留，给以后做评级复盘用。

- 位置：工作区 `history/ratings/<日期>.csv`，每天一个文件，Excel 可以直接打开；
- 时机：扫描研究知识库、行情取数、读取财务结果成功生效后各存一次，同一天后存的覆盖先存的，
  所以收盘取数后留下的是当天收盘价。工作台当天没开就没有当天的文件，也补不回来；
- 数据集只保留最近 3 个版本，这里不受版本清理和回滚影响，程序从不删除；
- 价格、空间就是评级表当时显示的值（除权折算不了时不算空间）。target_mid 是笔记原值，
  target_adj 是折算到当天价格口径的目标价。一致预期和估值取当时生效的财务结果，
  不一定是当天的，日期见 consensus_date、fin_price_date。
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading

import pandas as pd

from workbench.modules.kb.pipeline import DATA_FILE, META_FILE
from workbench.modules.kb.views import KbData, NoKb, ratings
from workbench.utils.fileio import atomic_write_text

log = logging.getLogger(__name__)
FOLDER = "history/ratings"
RATING_COLS = [
    "vault", "folder", "company", "code", "company_id", "industry", "coverage_level", "rating", "rating_raw",
    "target_raw", "target_low", "target_high", "target_mid", "currency", "rating_date", "last_updated",
    "price", "price_currency", "price_date", "price_source", "upside", "upside_note",
    "latest_change_date", "latest_change_direction", "target_adj", "target_factor",
]
# 个股主表的列 → 快照里的列名。E1～E3 是一致预期归母净利润（亿元），对应年份另存 E1_year
FIN_COLS = {"market_cap": "market_cap", "PB": "pb", "动态PE": "forward_pe", "E1": "E1", "E2": "E2", "E3": "E3"}
_lock = threading.Lock()  # 扫描和取数在不同互斥组，可能同时收尾


def today() -> dt.date:
    return dt.date.today()


def _fin(store) -> tuple[pd.DataFrame | None, dict]:
    p, m = store.current_path("fin.stock_main"), store.current_path("fin.meta")
    if not p:
        return None, {}
    main = pd.read_parquet(p / DATA_FILE).drop_duplicates("code").set_index("code")
    meta = json.loads((m / META_FILE).read_text(encoding="utf-8")) if m else {}
    return main, meta


def build(store, db_path) -> pd.DataFrame:
    """当前评级表 + 财务结果里的一致预期和估值，一家公司（每个库）一行。"""
    data = KbData(store)
    rows = pd.DataFrame(ratings(data, db_path)["rows"])
    if rows.empty:
        return rows
    # 目标价区间的上下限不在评级表视图里，从公司档案补
    comp = data.table("kb.company_profile")[["vault", "folder", "target_low", "target_high"]]
    rows = rows.drop(columns=["target_low", "target_high"], errors="ignore").merge(
        comp, on=["vault", "folder"], how="left")
    out = rows.reindex(columns=RATING_COLS)
    main, meta = _fin(store)
    # A+H 公司的评级可能挂在港股代码上，公司 ID 就是它的 A 股代码
    key = rows["company_id"].where(rows["company_id"].notna(), rows["code"])
    for src, dst in FIN_COLS.items():
        out[dst] = key.map(main[src]) if main is not None and src in main else None
    dates = meta.get("数据日期") or {}
    out["E1_year"] = next(iter(meta.get("E1~E3年份") or []), None)
    out["consensus_date"] = dates.get("一致预期日期")
    out["fin_price_date"] = dates.get("行情快照日")
    return out


def capture(ctx) -> None:
    """任务生效后的收尾步骤（TaskDef.after）。还没有评级表时什么也不做。"""
    if not ctx.workspace:
        return
    with _lock:
        try:
            df = build(ctx.store, ctx.source_path("finance_db"))
        except NoKb:
            return
        if df.empty:
            return
        d = today().isoformat()
        df.insert(0, "date", d)
        df["captured_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        folder = ctx.workspace / FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        ignore = folder.parent / ".gitignore"
        if not ignore.exists():  # 含授权数据，和 snapshots/ 一样不进工作区的 Git
            ignore.write_text("*\n", encoding="utf-8")
        # 带 BOM，Excel 直接打开中文不乱码
        atomic_write_text(folder / f"{d}.csv", "\ufeff" + df.to_csv(index=False, lineterminator="\n"))
    ctx.log(f"已留存 {d} 的评级快照：{len(df)} 家公司")
