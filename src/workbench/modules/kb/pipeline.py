"""知识库编目任务 kb.scan（技术设计 6.4）：扫描已登记的 Obsidian 库 → 写 kb.* 数据集。

- 产出：kb.company_profile（公司档案，评级表是它加上现价的视图）、kb.marginal_change、
  kb.catalysts、kb.pending（待补清单）、kb.meta（扫描摘要，含轻量指纹）。
- 指纹和当前 kb.meta 相同、又不是全量重扫时不写新版本，任务摘要写“没有变化”，避免每次启动
  都多一份快照。
- 解析缓存放本机环境目录（可重建，不复制），全量重扫忽略缓存。
- 只读库，不改库里的任何文件。
"""

from __future__ import annotations

import json
from pathlib import Path

from workbench.modules.kb.catalog import (
    CatalogResult,
    KbSettings,
    Vault,
    fingerprint,
    scan,
)
from workbench.utils.fileio import atomic_write_text

TASK_TYPE = "kb.scan"
DATA_FILE = "data.parquet"
META_FILE = "meta.json"
DATASETS = {
    "kb.company_profile": "公司档案（一页纸）",
    "kb.marginal_change": "边际变化",
    "kb.catalysts": "催化剂",
    "kb.pending": "待补清单",
    "kb.meta": "知识库扫描摘要",
}
CACHE_FILE = "kb_parse_cache.json"


def vaults_from(source_names: list[str], source_path) -> list[Vault]:
    out = []
    for n in source_names:
        if not n.startswith("obsidian:"):
            continue
        p = source_path(n)
        if p:
            out.append(Vault(n.split(":", 1)[1], Path(p)))
    return out


def settings_from(workspace: Path | None) -> KbSettings:
    if not workspace:
        return KbSettings()
    from workbench.workspace import load_workspace

    try:
        kb = load_workspace(workspace).kb
    except Exception:  # noqa: BLE001  工作区配置读不出时用默认设置，不挡编目
        return KbSettings()
    return KbSettings(exclude=list(kb.exclude), stale_days=kb.stale_days, pending_levels=list(kb.pending_levels))


def current_meta(store) -> dict | None:
    p = store.current_path("kb.meta") if store else None
    if not p:
        return None
    try:
        return json.loads((p / META_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _cache_path(workspace_id: str | None) -> Path | None:
    if not workspace_id:
        return None
    from workbench.workspace import runtime_dir

    return runtime_dir(workspace_id) / "cache" / CACHE_FILE


def _load_cache(p: Path | None) -> dict:
    if not p or not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _master(store):
    from workbench.modules.fin.contract import MASTER_DATASET

    p = store.current_path(MASTER_DATASET) if store else None
    if not p:
        return None
    import pandas as pd

    return pd.read_parquet(p / DATA_FILE)


def compute_fingerprint(vaults: list[Vault], settings: KbSettings, store) -> str:
    """库文件元信息指纹 + 标的主数据版本（主数据更新后公司 ID 关联可能变化，也要重扫）。"""
    from workbench.modules.fin.contract import MASTER_DATASET

    mv = store.current_version(MASTER_DATASET) if store else None
    return f"{fingerprint(vaults, settings)}:{mv or '-'}"


def kb_scan(ctx) -> None:
    """任务中心「扫描研究知识库」。参数 full=1 时全量重扫（忽略解析缓存和指纹）。"""
    from workbench.tasks import TaskBlocked

    full = str(ctx.params.get("full", "")).lower() in ("1", "true", "yes", "on")
    vaults = vaults_from(ctx.source_names("obsidian:"), ctx.source_path)
    if not vaults:
        raise TaskBlocked("本机没有登记 Obsidian 库：到数据中心或首次启动向导里添加库的根目录")
    settings = settings_from(ctx.workspace)
    store = ctx.store
    ctx.progress(5, "比对库文件的大小和修改时间")
    fp = compute_fingerprint(vaults, settings, store)
    prev = current_meta(store)
    if not full and prev and prev.get("fingerprint") == fp:
        ctx.set_summary(f"没有变化 · {prev.get('companies', 0)} 家公司 · 上次扫描 {prev.get('scanned_at', '')}")
        ctx.progress(100, "没有变化")
        return
    cpath = _cache_path(ctx.workspace_id)
    cache = {} if full else _load_cache(cpath)
    ctx.progress(15, f"扫描 {len(vaults)} 个库：" + "、".join(v.lib for v in vaults))
    res: CatalogResult = scan(
        vaults, settings, _master(store), cache=cache, log=ctx.log, check_cancel=ctx.check_cancel
    )
    for v in res.summary["vaults"]:
        if v["error"]:
            ctx.log(f"[{v['lib']}] {v['error']}", "warn")
            continue
        ctx.log(
            f"[{v['lib']}] 公司目录 {v['folders']} 个：一页纸 {v['profiles']}、边际变化 {v['marginals']}、"
            f"未建主页（L2/L3）{len(v['no_profile'])}"
            + (f"；已跳过 {len(v['skipped'])} 个不符合“公司名_代码”的目录：{'、'.join(v['skipped'][:8])}" if v["skipped"] else "")
        )
    ctx.log(f"解析 {res.parsed} 个文件，沿用缓存 {res.reused} 个")
    if all(v["error"] for v in res.summary["vaults"]):
        raise TaskBlocked("登记的 Obsidian 库都打不开，编目没有更新", [f"{v['lib']}：{v['error']}" for v in res.summary["vaults"]])
    ctx.check_cancel()

    source = {"logical_names": [f"obsidian:{v.lib}" for v in vaults], "roots": [str(v.root) for v in vaults]}
    date = res.summary["today"]
    tables = {
        "kb.company_profile": res.companies,
        "kb.marginal_change": res.changes,
        "kb.catalysts": res.catalysts,
        "kb.pending": res.pending,
    }
    for k, (ds, df) in enumerate(tables.items()):
        sv = ctx.stage(ds)
        df.to_parquet(sv.path / DATA_FILE, index=False)
        ctx.finish(sv, rows=len(df), data_date=date, summary=f"{DATASETS[ds]}：{len(df)} 行",
                   extra={"label": DATASETS[ds], "source": source})
        ctx.progress(40 + 12 * (k + 1), f"写入 {ds}")
    meta = {**res.summary, "fingerprint": fp}
    sv = ctx.stage("kb.meta")
    atomic_write_text(sv.path / META_FILE, json.dumps(meta, ensure_ascii=False, indent=2))
    ctx.finish(sv, rows=len(vaults), data_date=date, summary="知识库扫描摘要",
               extra={"label": DATASETS["kb.meta"], "source": source})
    if cpath:
        try:
            atomic_write_text(cpath, json.dumps(res.cache, ensure_ascii=False))
        except OSError as e:
            ctx.log(f"解析缓存没写成（下次会重新解析）：{e}", "warn")
    s = res.summary
    ctx.set_summary(
        f"{s['companies']} 家公司 · 边际变化 {s['changes']} 条 · 催化剂 {s['catalysts']} 条（待核查 {s['overdue']}）"
        f" · 待补 {s['pending_companies']} 家 {s['pending_items']} 项"
    )
    ctx.progress(100, "完成")
