"""看板取数表的最小合成样例：结构与真实 database01.xlsx 一致（表名、表头位置和文字、数据块位置），
数值是固定种子的随机游走，不含任何 Wind 数据。契约测试和 M1 管道开发都用它。

    python -m workbench.contracts.board_sample out.xlsx

mutate 回调可以在保存前改动工作簿，用来造阻断级样例（改表头、写错误值、删表）。
"""

from __future__ import annotations

import datetime as dt
import random
import sys
from collections.abc import Callable
from pathlib import Path

from workbench.contracts.board_xlsx import (
    KNOWN_EXTRA_SHEETS,
    SHEETS,
    SheetContract,
    col_index,
    col_letters,
    parse_cell,
)

SECTOR_CODES = {
    "通信设备": ("931160.CSI", "B"),
    "科创半导体材料设备": ("950125.CSI", "B"),
    "科创创业50": ("931643.CSI", "B"),
    "科创芯片": ("000685.SH", "C"),  # 真实表整体右移一列
    "中证白酒": ("399997.SZ", "B"),
}
INDUSTRY = [
    ("930781.CSI", "中证影视"),
    ("399997.SZ", "中证白酒"),
    ("000932.SH", "800消费"),
    ("930697.CSI", "家用电器"),
    ("931454.CSI", "港股通消费"),
]


def trading_days(n: int, start: dt.date = dt.date(2015, 1, 5)) -> list[dt.datetime]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(dt.datetime(d.year, d.month, d.day))
        d += dt.timedelta(days=1)
    return out


def _walk(rng: random.Random, n: int, start: float = 100.0) -> list[float]:
    v, out = start, []
    for _ in range(n):
        v *= 1 + rng.gauss(0, 0.01)
        out.append(round(v, 4))
    return out


def _put(ws, ref: str, value) -> None:
    r, c = parse_cell(ref)
    ws.cell(row=r + 1, column=c + 1, value=value)


def _fill_sheet(ws, sc: SheetContract, rng: random.Random) -> None:
    for a in sc.anchors:
        _put(ws, a.cell, a.expect if a.expect is not None else dt.datetime(2026, 12, 18))
    for b in sc.blocks:
        n = b.min_rows + 20
        days = trading_days(n)
        dc = col_index(b.date_col) + 1
        series = {c: _walk(rng, n, 50 + 50 * rng.random()) for c in b.value_cols}
        for i, d in enumerate(days):
            row = b.first_row + i
            ws.cell(row=row, column=dc, value=d)
            for c, vals in series.items():
                ws.cell(row=row, column=col_index(c) + 1, value=vals[i])
    if sc.header_labels:
        _fill_sector(ws, sc, rng)
    if sc.matrix:
        _fill_matrix(ws, rng)
    if sc.name == "白酒行业看板":
        # 表1 盈利预测：12 家公司（B 列板块分组只写在每组第一行）
        for i in range(12):
            r = 4 + i
            if i in (0, 3, 8):
                ws.cell(row=r, column=2, value=["高端酒", "次高端", "地产酒"][(0, 3, 8).index(i)])
            ws.cell(row=r, column=3, value=f"60{i:04d}.SH")
            ws.cell(row=r, column=4, value=f"样例酒企{i + 1}")
            for c in range(5, 13):
                ws.cell(row=r, column=c, value=round(rng.uniform(1, 100), 2))


def _fill_sector(ws, sc: SheetContract, rng: random.Random) -> None:
    code, first = SECTOR_CODES[sc.name]
    c0 = col_index(first) + 1
    ws.cell(row=1, column=c0, value="开始日期")
    ws.cell(row=1, column=c0 + 1, value=dt.datetime(2025, 1, 1))
    ws.cell(row=2, column=c0, value="截止日期")
    ws.cell(row=2, column=c0 + 1, value="当前日期")
    ws.cell(row=3, column=c0, value="证券代码")
    ws.cell(row=3, column=c0 + 1, value=code)
    ws.cell(row=4, column=c0, value="证券简称")
    ws.cell(row=4, column=c0 + 1, value=sc.name)
    hdr_row = 6 if first == "C" else 5
    if first == "C":
        ws.cell(row=5, column=c0, value="日期")
        ws.cell(row=5, column=c0 + 1, value="收盘价")
    hdr = ["Date", "close", "EMA20", f"{sc.name}收盘价对数价格", "ln(ema20)", "均线偏离度"]
    for k, h in enumerate(hdr):
        ws.cell(row=hdr_row, column=c0 + k, value=h)
    n = sc.min_rows + 20
    closes = _walk(rng, n, 1000)
    ema = closes[0]
    for i, d in enumerate(trading_days(n, dt.date(2025, 1, 2))):
        ema = (closes[i] * 2 + ema * 19) / 21
        r = hdr_row + 1 + i
        ws.cell(row=r, column=c0, value=d)
        ws.cell(row=r, column=c0 + 1, value=closes[i])
        ws.cell(row=r, column=c0 + 2, value=round(ema, 4))


def _fill_matrix(ws, rng: random.Random) -> None:
    ws.cell(row=1, column=1, value="index code")
    ws.cell(row=1, column=2, value="index name")
    days = list(reversed(trading_days(6, dt.date(2026, 12, 11))))  # 新日期在左
    for j, d in enumerate(days):
        ws.cell(row=1, column=3 + j, value=d)
    for i, (code, name) in enumerate(INDUSTRY):
        ws.cell(row=2 + i, column=1, value=code)
        ws.cell(row=2 + i, column=2, value=name)
        for j in range(len(days)):
            ws.cell(row=2 + i, column=3 + j, value=round(rng.uniform(800, 1200), 2))


def build_sample(path: Path, mutate: Callable | None = None, seed: int = 20261220) -> Path:
    import openpyxl

    rng = random.Random(seed)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sc in SHEETS:
        _fill_sheet(wb.create_sheet(sc.name), sc, rng)
    for name in KNOWN_EXTRA_SHEETS:
        ws = wb.create_sheet(name)
        ws["A1"], ws["B1"] = "开始日期", dt.datetime(2010, 1, 1)
        ws["A3"], ws["B3"] = "证券代码", "399006.SZ"
    if mutate:
        mutate(wb)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


__all__ = ["build_sample", "col_letters", "trading_days"]

if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "board_sample.xlsx")
    print(f"已写出 {build_sample(out)}")
