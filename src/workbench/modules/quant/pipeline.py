"""读取策略结果：找到各策略的 strategy.json → 按约定校验 → 每个策略写一个 quant.<id> 数据集。

任何一个文件有问题就整批不读，旧数据不动。工作台不重算名单，也不改策略文件夹里的任何文件。
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from workbench.modules.fin.contract import DATA_FILE
from workbench.modules.quant.contract import (
    INFO_FILE,
    OUT_DIR,
    OUT_FILE,
    PREFIX,
    compare,
    find_files,
    read_strategy,
)
from workbench.modules.quant.views import current_info, strategy_ids
from workbench.utils.fileio import atomic_write_text

TASK_TYPE = "quant.import"
SOURCE = "quant_strategies"


def quant_import(ctx) -> None:
    """任务中心「读取策略结果」。"""
    from workbench.tasks import TaskBlocked

    folder: Path | None = ctx.source_path(SOURCE)
    if not folder or not folder.is_dir():
        raise TaskBlocked("本机没有登记量化策略目录，或目录不存在")
    ctx.progress(5, f"查找 {folder}")
    files = find_files(folder)
    if not files:
        raise TaskBlocked(f"{folder} 下没有找到策略结果，应在 <策略文件夹>/{OUT_DIR}/{OUT_FILE}，先运行策略生成名单")
    found = [read_strategy(p) for p in files]
    issues = [f"{s.path.parent.parent.name}：{i}" for s in found for i in s.issues]
    ids = [s.info["id"] for s in found if s.info]
    issues += [f"策略 id“{i}”出现在多个文件夹里" for i in sorted({i for i in ids if ids.count(i) > 1})]
    if issues:
        raise TaskBlocked(f"策略结果有 {len(issues)} 处问题，没有读取，当前数据不变", issues)
    ctx.check_cancel()

    for sid in strategy_ids(ctx.store):
        if sid not in ids:
            old = current_info(ctx.store, sid)
            ctx.log(f"这次没有找到“{old['name'] if old else sid}”的结果文件，页面继续显示上次读取的名单", "warn")

    for k, s in enumerate(found, 1):
        info, ds = s.info, PREFIX + s.info["id"]
        sv = ctx.stage(ds)
        columns = ["code", *(c["key"] for c in info["columns"] if c["key"] != "code")]
        pd.DataFrame(s.rows, columns=columns).to_parquet(sv.path / DATA_FILE, index=False)
        atomic_write_text(sv.path / INFO_FILE, json.dumps(info, ensure_ascii=False, indent=2))
        ctx.finish(
            sv,
            rows=len(s.rows),
            data_date=info["data_date"],
            summary=f"{info['name']}：入选 {s.selected} 只，候补 {len(s.rows) - s.selected} 只",
            warnings=compare(s, current_info(ctx.store, info["id"])),
            extra={
                "label": info["name"],
                "source": {"logical_name": SOURCE, "file": str(s.path), "generated_at": info["generated_at"]},
                "columns": columns,
            },
        )
        ctx.progress(10 + 85 * k / len(found), f"写入 {ds}")
        ctx.check_cancel()
    ctx.set_summary("；".join(f"{s.info['name']} 行情 {s.info['data_date']}，入选 {s.selected} 只" for s in found))
    ctx.progress(100, "完成")
