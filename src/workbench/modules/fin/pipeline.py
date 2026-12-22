"""财务结果读取管道（技术设计 6.3）：探测 → 按契约整份读取 → 校验 → 写 fin.* 暂存版本 →
校验通过即生效（警告级等待确认）→ 合并标的主数据 ref.security_master。

结果可以来自 wb 导出的目录（fin.import），也可以由 modules/wb 从数据库算出（fin.update、fin.build），
落成数据集的步骤是同一套（ingest）；名单与《工作台.xlsx》同期对账见
scripts/reconcile_fin.py。
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

from workbench.modules.fin.contract import (
    DATA_FILE,
    DATASET_LABELS,
    MASTER_DATASET,
    META_DATASET,
    META_FILE,
    TABLES,
    Results,
    quality_warnings,
    read_results,
)
from workbench.modules.fin.master import build_master
from workbench.utils.fileio import atomic_write_text

TASK_TYPE = "fin.import"


def _prev(store, dataset_id: str):
    if not store or not store.current_version(dataset_id):
        return None
    return store.info(dataset_id).manifest


def _prev_meta(store) -> dict | None:
    if not store:
        return None
    p = store.current_path(META_DATASET)
    if not p:
        return None
    try:
        return json.loads((p / META_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fin_import(ctx) -> None:
    """任务中心「读取财务结果」。"""
    from workbench.tasks import TaskBlocked

    folder: Path | None = ctx.source_path("wb_results")
    if not folder or not folder.is_dir():
        raise TaskBlocked("本机没有登记财务工作台结果表目录，或目录不存在")
    ctx.progress(5, f"读取 {folder}")
    t0 = time.perf_counter()
    res = read_results(folder)
    for i in res.issues:
        if i.level == "info":
            ctx.log(str(i), "warn")
    if res.blocking:
        raise TaskBlocked(
            f"结果表有 {len(res.blocking)} 处问题，没有读取，当前数据不变",
            [str(i) for i in res.blocking],
        )
    ctx.log(
        f"读取 {len(res.tables)} 张表，用时 {time.perf_counter() - t0:.2f} 秒；"
        f"结果表生成于 {res.generated_at}，行情快照 {res.data_date}"
    )
    ctx.check_cancel()

    source = {
        "logical_name": "wb_results",
        "folder": str(folder),
        "generated_at": res.generated_at,
        "host": res.meta.get("host"),
    }
    ingest(ctx, res, source, quality_warnings(res, *prev_state(ctx.store)))


def prev_state(store) -> tuple[dict | None, int | None]:
    """当前网页数据的元信息和个股数，给 quality_warnings 对比用。"""
    main = _prev(store, "fin.stock_main")
    return _prev_meta(store), main.rows if main else None


def ingest(ctx, res: Results, source: dict, warnings: list[str]) -> None:
    """把一份通过契约的结果写成 fin.* 和标的主数据的暂存版本。"""
    meta = res.meta
    dates = meta.get("数据日期") or {}

    total = len(res.tables) + 2
    for k, (name, df) in enumerate(res.tables.items()):
        ds = TABLES[name][0]
        sv = ctx.stage(ds)
        df.to_parquet(sv.path / DATA_FILE, index=False)
        ctx.finish(
            sv,
            rows=len(df),
            data_date=dates.get("行情快照日"),
            summary=f"{DATASET_LABELS[ds]}：{len(df):,} 行",
            warnings=warnings if ds == "fin.stock_main" else [],
            extra={
                "label": DATASET_LABELS[ds],
                "table": name,
                "source": source,
                "columns": [str(c) for c in df.columns],
            },
        )
        ctx.progress(10 + 75 * (k + 1) / total, f"写入 {ds}")
        ctx.check_cancel()

    sv = ctx.stage(META_DATASET)
    atomic_write_text(sv.path / META_FILE, json.dumps(meta, ensure_ascii=False, indent=2))
    ctx.finish(
        sv,
        rows=len(meta.get("参数") or {}),
        data_date=dates.get("行情快照日"),
        summary="财务结果元信息（数据日期、参数）",
        extra={"label": DATASET_LABELS[META_DATASET], "source": source},
    )

    m = build_master(res.tables["个股主表"], res.tables.get("筹码主表"))
    sv = ctx.stage(MASTER_DATASET)
    m.to_parquet(sv.path / DATA_FILE, index=False)
    ctx.finish(
        sv,
        rows=len(m),
        data_date=dt.date.today().isoformat(),
        summary=f"标的主数据：A 股 {int((m['market'] == 'A').sum())}、港股 {int((m['market'] == 'HK').sum())}",
        extra={"label": "标的主数据", "source": source},
    )

    pb = meta.get("PB-ROE") or {}
    ctx.set_summary(
        f"{len(res.tables)} 张结果表已读取 · 行情 {dates.get('行情快照日')} · "
        f"财报 {dates.get('财务最新报告期')} · PB-ROE 调仓日 {pb.get('最近建档调仓日')}"
        + (f" · {len(warnings)} 条警告待确认" if warnings else "")
    )
    ctx.progress(100, "完成")
