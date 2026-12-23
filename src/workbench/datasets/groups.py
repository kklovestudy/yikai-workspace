"""数据集按“一次导入 / 一次生成”分组（数据中心）。

用户理解的是“回滚上次财务结果读取”“回滚上次看板生成”，不是单张底层表：同一次运行写出的十几张表必须一起回滚，
否则会出现主表是新的、季报跟踪是旧的这种撕裂。所以回滚以组为单位：

- 找出组内当前版本里最新的一次运行（按 _manifest.json 的 run_id；没有 run_id 的按单表算）；
- 这次运行写出的所有表一起指回各自的上一份；任何一张没有上一份就整组不动，返回原因；
  切到一半失败，已经退回的表切回原版本。和同组任务的互斥由调用方负责（TaskManager.hold_group）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from workbench.datasets.store import DatasetError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Group:
    key: str
    label: str
    action: str  # 回滚按钮上的动作名
    prefixes: tuple[str, ...]
    where: str = "workspace"  # workspace：随工作区复制；local：本机环境目录


GROUPS: tuple[Group, ...] = (
    Group("board", "A股看板", "看板生成", ("board.",)),
    Group("fin", "财务筛选结果", "财务数据更新", ("fin.", "ref.")),
    Group("quant", "量化策略名单", "策略结果读取", ("quant.",)),
    Group("kb", "研究知识库编目", "知识库扫描", ("kb.",)),
    Group("mkt", "行情与汇率", "行情取数", ("mkt.",), "local"),
)


def group_of(dataset_id: str) -> Group:
    for g in GROUPS:
        if dataset_id.startswith(g.prefixes):
            return g
    dom = dataset_id.split(".", 1)[0]
    return Group(dom, dom, "生成", (dom + ".",))


def find(key: str) -> Group:
    for g in GROUPS:
        if g.key == key:
            return g
    raise DatasetError(f"没有这个数据组：{key}")


def last_batch(store, g: Group) -> tuple[str | None, list[str]]:
    """组内最近一次运行的 run_id 和它写出的、当前生效的数据集。"""
    cur = []
    for ds in store.dataset_ids():
        if not ds.startswith(g.prefixes):
            continue
        v = store.current_version(ds)
        m = store.manifest(ds, v) if v else None
        if m:
            cur.append((m.created_at, m.run_id, ds))
    if not cur:
        return None, []
    _, run_id, ds0 = max(cur)
    if not run_id:
        return None, [ds0]
    return run_id, sorted(ds for _, r, ds in cur if r == run_id)


def rollback_group(store, key: str) -> dict:
    g = find(key)
    run_id, ids = last_batch(store, g)
    if not ids:
        raise DatasetError(f"{g.label}还没有生效的数据")
    missing = [ds for ds in ids if not store.info(ds).can_rollback]
    if missing:
        raise DatasetError(f"上次{g.action}写出的 {len(ids)} 张表里有 {len(missing)} 张没有更早的版本"
                           f"（{'、'.join(missing[:4])}），为免数据前后不一致，整组都不回滚")
    before = {ds: store.read_current(ds) for ds in ids}
    done: dict[str, str] = {}
    try:
        for ds in ids:
            done[ds] = store.rollback(ds)
    except Exception as e:
        stuck = []
        for ds in reversed(ids):
            try:
                if store.read_current(ds) != before[ds]:
                    store.restore(ds, before[ds])
            except Exception:  # 继续切回其余的表
                log.exception("%s 没能切回回滚前的版本", ds)
                stuck.append(ds)
        left = (f"但 {'、'.join(stuck)} 没能切回原版本，请在数据中心核对版本" if stuck
                else "整组保持回滚前的版本")
        raise DatasetError(f"回滚{g.label}失败，{left}：{e}") from e
    return {"group": g.key, "run_id": run_id, "rolled_back": done}
