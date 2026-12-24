"""各量化策略共用的节奏和持仓记录。

节奏：只用当期数据；每月底更新一次，只提示变化；每年 4、8、10 月最后一个交易日正式调仓。这三天是一季报（和年报）、
中报、三季报的披露截止日；10 月底到次年 4 月底没有新的定期报告，不调仓。
每个调仓日之后第一次算出的名单就是正式调仓，下一个调仓日之前再算的都是月度提示，持仓不动。

持仓记录：工作区 `history/quant/<策略>/持仓/YYYYMMDD.csv`，只存正式调仓，存下后不改写，换电脑时跟着工作区走。
"""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from workbench.calendar import is_trading_day
from workbench.utils.fileio import atomic_write_text

MONTHS = (4, 8, 10)
RULE = "每年三次：4、8、10 月最后一个交易日；其余月份只提示变化，不调仓"
REBALANCE, MONTHLY = "调仓", "月度提示"
FOLDER = "history/quant"
HELD_COLS = ["code", "name", "weight", "rank"]


def planned(year: int, month: int) -> dt.date:
    """某年某月最后一个交易日。"""
    d = dt.date(year, month, calendar.monthrange(year, month)[1])
    while not is_trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def _days(date: dt.date) -> list[dt.date]:
    return [planned(y, m) for y in (date.year - 1, date.year, date.year + 1) for m in MONTHS]


def due_day(date: dt.date) -> dt.date:
    """到 date 为止，最近一个计划调仓日。"""
    return max(d for d in _days(date) if d <= date)


def next_day(date: dt.date) -> dt.date:
    """date 之后的下一个计划调仓日。"""
    return min(d for d in _days(date) if d > date)


def kind(date: dt.date, last: dt.date | None) -> str:
    """last：上次正式调仓的日期。最近一个计划调仓日之后还没调过，这次就是调仓。"""
    return REBALANCE if last is None or last < due_day(date) else MONTHLY


def empty_held() -> pd.DataFrame:
    return pd.DataFrame(columns=HELD_COLS).set_index("code").astype({"weight": float})


def _check(held: pd.DataFrame, date: dt.date) -> None:
    w = pd.to_numeric(held["weight"], errors="coerce")
    if held.empty or held.index.has_duplicates or not (w > 0).all() or w.sum() > 1.0001:
        raise ValueError(f"持仓记录 {date} 内容不对：没有股票、代码重复，或权重有误")


class Ledger:
    """一个策略的调仓记录。"""

    def __init__(self, workspace: Path, sid: str) -> None:
        self.root = workspace / FOLDER / sid
        self.folder = self.root / "持仓"
        self.extra = self.root / "补充数据"

    def dates(self) -> list[dt.date]:
        return sorted(dt.datetime.strptime(p.stem, "%Y%m%d").date() for p in self.folder.glob("????????.csv"))

    def at(self, date: dt.date) -> pd.DataFrame:
        """某次调仓的持仓，index 为 code。"""
        d = pd.read_csv(self.folder / f"{date:%Y%m%d}.csv", dtype={"code": str, "name": str}, encoding="utf-8-sig")
        d = d[HELD_COLS].set_index("code")
        _check(d, date)
        return d.astype({"weight": float})

    def before(self, date: dt.date) -> tuple[dt.date | None, pd.DataFrame]:
        """date 之前最近一次调仓。没有就是 None 和空表。"""
        old = [d for d in self.dates() if d < date]
        return (old[-1], self.at(old[-1])) if old else (None, empty_held())

    def save(self, date: dt.date, held: pd.DataFrame) -> bool:
        """存一次调仓，已经有的不改写。返回这次是否写了。空的或权重有误的不写：写下就改不了，以后每次都读不出来。"""
        p = self.folder / f"{date:%Y%m%d}.csv"
        if p.exists():
            return False
        _check(held, date)
        self.folder.mkdir(parents=True, exist_ok=True)
        ignore = self.root.parent.parent / ".gitignore"
        if not ignore.exists():  # 和评级快照一样不进工作区的 Git
            atomic_write_text(ignore, "*\n")
        # 带 BOM，Excel 直接打开中文不乱码
        atomic_write_text(p, "\ufeff" + held.reset_index()[HELD_COLS].to_csv(index=False, lineterminator="\n"))
        return True


def changes(held: pd.DataFrame, new: pd.DataFrame, why_out: Callable[[str], str],
            why_in: Callable[[str], str]) -> list[dict[str, str]]:
    """和持仓比有哪些进出。held、new：index 为 code、含 name 列。"""
    out = [{"code": c, "name": str(held.at[c, "name"]), "动作": "调出", "原因": why_out(c)}
           for c in held.index if c not in new.index]
    return out + [{"code": c, "name": str(new.at[c, "name"]), "动作": "调入", "原因": why_in(c)}
                  for c in new.index if c not in held.index]
