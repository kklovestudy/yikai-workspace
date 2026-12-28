"""判断记录（看板 K19）：每个数据日一行，同一天只留最后一次，用来以后检验当时的判断，不参与计算。

- 长期保存在工作区 `history/board/journal.csv`，不受数据集版本清理和回滚影响，程序从不删行；
- 取数表同目录下如果还有原看板的 data.js，里面已经记下的几条一起带进来（只读）；
- 生成看板时先读旧记录、加上今天这条写进分页；产出生效后再由 capture() 落到 CSV，
  等待确认或取消的那次不会留下记录。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd

from workbench.utils.fileio import atomic_write_text

log = logging.getLogger(__name__)
FOLDER = "history/board"
FILE = "journal.csv"
KEY = "数据日"
INTS = ("估值分", "三因素好", "三因素坏", "趋势主题数")
FLOATS = ("半导体偏离", "美债120日变动", "万得全A")


def _clean(row: dict) -> dict | None:
    """CSV 读回来全是文字；Excel 另存过的话日期可能变成 2026/12/28，这里统一。"""
    try:
        day = pd.Timestamp(str(row[KEY])).date().isoformat()
    except (KeyError, ValueError, TypeError):
        return None
    out = {**row, KEY: day}
    for names, kind in ((INTS, int), (FLOATS, float)):
        for k in names:
            v = out.get(k)
            if v in (None, ""):
                continue
            try:
                out[k] = kind(float(v))
            except (ValueError, TypeError, OverflowError):
                pass
    return out


def merge(*sources: list[dict]) -> list[dict]:
    """按数据日合并，后面的来源覆盖前面的。"""
    keep: dict[str, dict] = {}
    for rows in sources:
        for row in rows:
            r = _clean(row)
            if r:
                keep[r[KEY]] = r
    return [keep[k] for k in sorted(keep)]


def read_history(workspace: Path) -> list[dict]:
    """读不了时抛异常：调用方不能把“读不了”当成“没有记录”再盖掉原文件。"""
    p = workspace / FOLDER / FILE
    if not p.exists():
        return []
    df = pd.read_csv(p, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    if KEY not in df.columns:
        raise ValueError(f"{FOLDER}/{FILE} 里没有“{KEY}”这一列")
    return df.to_dict("records")


def read_dashboard(folder: Path) -> list[dict]:
    """原看板 data.js 里的记录；没有这个文件或读不出就当没有。"""
    try:
        text = (folder / "data.js").read_text(encoding="utf-8")
        start = text.index("window.DASH_DATA=") + len("window.DASH_DATA=")
        rows = json.JSONDecoder().raw_decode(text, start)[0].get("journal", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [r for r in rows if isinstance(r, dict)]


def read_current(store) -> list[dict]:
    """当前看板分页里带着的记录（CSV 某次没写成时靠它补回来）。"""
    path = store.current_path("board.chips") if store else None
    if not path:
        return []
    try:
        doc = json.loads((path / "charts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return doc.get("meta", {}).get("journal", [])


def previous(workspace: Path | None, store, xlsx: Path) -> tuple[list[dict], str | None]:
    """生成看板前读旧记录，返回 (记录, 读不了 CSV 时的提示)。"""
    saved: list[dict] = []
    problem = None
    if workspace:
        try:
            saved = read_history(workspace)
        except (OSError, ValueError) as e:
            problem = f"判断记录 {FOLDER}/{FILE} 读不了，这次不会改它：{e}"
    return merge(read_dashboard(xlsx.parent), read_current(store), saved), problem


def capture(ctx) -> None:
    """任务生效后的收尾步骤（TaskDef.after）：把当前看板带着的记录并进 CSV。"""
    if not ctx.workspace:
        return
    rows = read_current(ctx.store)
    if not rows:
        return
    saved = read_history(ctx.workspace)  # 读不了就在这里失败，不覆盖
    merged = merge(saved, rows)
    folder = ctx.workspace / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder.parent / ".gitignore"
    if not ignore.exists():  # 含授权数据，和 snapshots/ 一样不进工作区的 Git
        ignore.write_text("*\n", encoding="utf-8")
    df = pd.DataFrame(merged).fillna("")
    # 带 BOM，Excel 直接打开中文不乱码
    text = "\ufeff" + df.to_csv(index=False, lineterminator="\n")
    atomic_write_text(folder / FILE, text)
    ctx.log(f"判断记录已保存到 {FOLDER}/{FILE}：共 {len(merged)} 条")


__all__ = ["capture", "merge", "previous", "read_current", "read_dashboard", "read_history"]
