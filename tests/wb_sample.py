"""造一个最小的“财务工作台”文件夹：合成的 finance.duckdb 和刷新过的 Wind 取数表。

数字是编的，只为让 core 从入库到写结果表完整跑一遍；在单独的进程里建，因为 core 的路径是模块级常量。
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
STOCKS = [
    ("600519.SH", "样本甲", "食品饮料", 18000.0, 2000.0),
    ("000333.SZ", "样本乙", "家用电器", 5000.0, 2200.0),
    ("601398.SH", "样本丙", "银行", 20000.0, 30000.0),
]


def make_root(root: Path) -> Path:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(SRC), "WB_ROOT": str(root)}
    subprocess.run([sys.executable, __file__], env=env, check=True)
    return root


def refresh(path: Path, day: dt.date, factor: float = 1.0) -> None:
    """模拟在 Excel 里刷新：把行情页的公式换成数值。"""
    import openpyxl

    wb = openpyxl.load_workbook(path)
    for title in ("一致预期", "行情", "财务", "财务-年报", "全A代码表"):
        if title in wb.sheetnames and title != "行情":
            del wb[title]
    ws = wb["行情"]
    ws["C2"] = dt.datetime(day.year, day.month, day.day)
    caps = {c: (n, ind, mv) for c, n, ind, mv, _ in STOCKS}
    keys = [c.value for c in ws[5]]
    for row in ws.iter_rows(min_row=6):
        got = caps.get(str(row[0].value))
        for cell, key in zip(row[1:], keys[1:]):
            cell.value = None
            if got and key == "info:name":
                cell.value = got[0]
            elif got and key == "info:sw_l1":
                cell.value = got[1]
            elif got and key == "mkt:market_cap":
                cell.value = got[2] * factor
            elif got and key == "mkt:amount_nd":
                cell.value = 3_600_000.0
            elif got and key == "mkt:total_shares":
                cell.value = 10.0
    wb.save(path)


def _build() -> None:
    import pandas as pd

    from workbench.modules.wb.core import db, paths, pbroe, wind
    from workbench.modules.wb.core.config import load_params

    paths.ensure_dirs()
    p = load_params()
    con = db.connect()
    pbroe.ensure(con)
    now = dt.datetime(2026, 12, 1)
    con.register("_x", pd.DataFrame(STOCKS, columns=["code", "name", "sw_l1", "mv", "eq"]))
    con.execute("insert into security (code, name, sw_l1, is_st, active) select code, name, sw_l1, false, true from _x")
    con.unregister("_x")
    fin, mkt, cons, pb = [], [], [], []
    for code, _, _, mv, eq in STOCKS:
        for y in range(2014, 2027):
            for q, (m, d) in enumerate(((3, 31), (6, 30), (9, 30), (12, 31)), 1):
                day = dt.date(y, m, d)
                if day > dt.date(2026, 9, 30):
                    continue
                g = 1 + 0.05 * (y - 2014)  # 净资产涨、利润不动，ROE 逐年走低
                for item, v in (("revenue", 200 * g * q), ("operating_cost", 120 * g * q), ("net_profit_parent", 0.04 * eq * q),
                                ("operating_cash_flow", 0.04 * eq * g * q), ("capex", 5.0 * q), ("equity_parent", eq * g),
                                ("total_assets", 2 * eq * g), ("total_liabilities", eq * g), ("cash", 100.0)):
                    fin.append((code, day, item, v, "wind", now))
                mkt.append((code, day, "market_cap", mv * g / 1.6, "wind", now))
        mkt.append((code, dt.date(2026, 12, 4), "market_cap", mv * 1.01, "ifind", now))  # 同一天两个来源
        for item, v in (("market_cap", mv), ("total_shares", 10.0), ("dy_ttm", 2.0)):
            mkt.append((code, dt.date(2026, 12, 4), item, v, "wind", now))
        for asof in (dt.date(2025, 3, 31), dt.date(2026, 3, 31), dt.date(2026, 12, 4)):
            for k in range(4):
                src = "wind_west90" if asof.month == 12 else "wind_legacy"
                cons.append((code, asof, asof.year + k, "np_mean", 0.2 * eq * (1 + 0.05 * k), src, "样本", now))
        for i, me in enumerate(pd.date_range("2015-01-31", "2026-11-30", freq="ME")):  # PB 也逐月走低，才会入选双低
            pb.append((code, me.date(), me.date(), mv / eq * (2 - i / 200), mv, "ifind", now))
    for table, rows in (("fin_fact", fin), ("mkt_snap", mkt), ("cons_snap", cons)):
        cols = [r[0] for r in con.execute(f"describe {table}").fetchall()]
        con.register("_x", pd.DataFrame(rows, columns=cols))
        con.execute(f"insert into {table} select * from _x")
        con.unregister("_x")
    db.upsert_df(con, "pbroe_pb", pd.DataFrame(pb, columns=["code", "month_end", "snap_date", "pb", "mv", "source", "fetched_at"]),
                 ["code", "month_end", "source"])
    wind.make_template(con, None, p)
    con.close()


if __name__ == "__main__":
    _build()
