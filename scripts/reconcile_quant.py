"""量化策略对账：用真实的财务数据库算一遍，和策略文件夹里原来的 strategy.json 逐只、逐列比较。

用法（只在有真实数据的电脑上跑，结果只打印，不进仓库）：
    uv run python scripts/reconcile_quant.py <finance.duckdb> <基本面量化策略目录>
PB-ROE 在 2026 年 12 月加了四种增长模式，和旧程序的排名不再相同，差异是预期的；自由现金流仍应为 0 处。
调仓记录和补充数据搬到临时目录里算，不碰工作区，也不改策略文件夹。
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

from workbench.modules.quant import cadence, source
from workbench.modules.quant.contract import validate
from workbench.modules.quant.pipeline import OLD_FOLDERS, STRATEGIES, adopt, run_one

HEAD = ("data_date", "kind", "report_period", "previous_rebalance", "next_rebalance")


def diff(old: dict, new: dict) -> list[str]:
    out = [f"{k}：{old[k]} → {new[k]}" for k in HEAD if old[k] != new[k]]
    a, b = ({r["code"]: r for r in x["rows"]} for x in (old, new))
    if list(a) != list(b):
        out.append(f"股票或顺序不同：少 {sorted(set(a) - set(b))}，多 {sorted(set(b) - set(a))}")
    keys = [c["key"] for c in new["columns"]]
    for code in a.keys() & b.keys():
        for k in keys:
            x, y = a[code].get(k), b[code].get(k)
            same = abs(x - y) <= 2e-6 * max(1, abs(x)) if isinstance(x, float) and isinstance(y, float) else x == y
            if not same:
                out.append(f"{code} {k}：{x} → {y}")
    for k in ("changes", "stability"):
        if old[k] != new[k]:
            out.append(f"{k} 不同：{[x for x in new[k] if x not in old[k]]}，原来 {[x for x in old[k] if x not in new[k]]}")
    steps = [[x["count"] for x in d["funnel"]] for d in (old, new)]
    if steps[0] != steps[1]:
        out.append(f"漏斗不同：{steps[0]} → {steps[1]}")
    return out


def main(db: str, root: str) -> int:
    bad = 0
    with tempfile.TemporaryDirectory() as td, source.connect(Path(db)) as con:
        for mod in STRATEGIES:
            old = json.loads((Path(root) / OLD_FOLDERS[mod.ID] / "导出" / "strategy.json").read_text(encoding="utf-8"))
            ledger = cadence.Ledger(Path(td), mod.ID)
            adopt(Path(root), ledger, mod.ID)
            new, warns = run_one(mod, con, ledger, dt.datetime.now().astimezone())
            found = [f"约定：{x}" for x in validate(new).issues] + diff(old, new)
            n = sum(r["状态"] == "入选" for r in new["rows"])
            print(f"{mod.NAME} {new['data_date']}：入选 {n} 只，共 {len(new['rows'])} 行，差异 {len(found)} 处；警告 {warns}")
            print(*(f"  {x}" for x in found[:30]), sep="\n")
            bad += len(found)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
