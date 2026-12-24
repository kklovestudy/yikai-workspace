"""数据目录：数据集清单、单个数据集详情、回滚上一份（技术设计 8）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from workbench.api import schemas as s
from workbench.api.deps import TasksDep
from workbench.datasets import DatasetError, DatasetInfo, DatasetNotFound, DatasetStore
from workbench.tasks import TaskConflict

router = APIRouter(prefix="/api/datasets")


def _store(tasks) -> DatasetStore:
    st = tasks.store()
    if not st:
        raise HTTPException(409, "还没有打开工作区，请先完成首次启动向导")
    return st


@router.get("", response_model=list[DatasetInfo])
def list_datasets(tasks: TasksDep) -> list[DatasetInfo]:
    st = tasks.store()
    return st.list() if st else []


@router.get("/groups", responses=s.doc(s.DataGroups))
def list_groups(tasks: TasksDep) -> dict:
    """数据中心按组展示：每组最近一次运行、组内各表、整组能否回滚；另列工作区里已不再读取的旧行情目录。"""
    from workbench.datasets import groups as G
    from workbench.datasets.routed import RoutedStore

    st = tasks.store()
    if not st:
        return {"groups": [], "legacy": []}
    infos = st.list()
    by: dict[str, dict] = {}
    for i in infos:
        g = G.group_of(i.id)
        e = by.setdefault(g.key, {"key": g.key, "label": g.label, "action": g.action, "where": g.where,
                                  "datasets": []})
        e["datasets"].append(i.model_dump())
    out = []
    for e in by.values():
        g = G.group_of(e["datasets"][0]["id"])
        run_id, ids = G.last_batch(st, g)
        e["last_run"] = run_id
        e["last_ids"] = ids
        e["can_rollback"] = bool(ids) and all(next(d for d in e["datasets"] if d["id"] == x)["can_rollback"]
                                              for x in ids)
        out.append(e)
    order = {g.key: n for n, g in enumerate(G.GROUPS)}
    out.sort(key=lambda e: order.get(e["key"], 99))
    legacy = st.legacy_shared() if isinstance(st, RoutedStore) else []
    return {"groups": out, "legacy": legacy}


@router.post("/groups/{key}/rollback", responses=s.doc(s.GroupRolledBack))
def rollback_group(key: str, tasks: TasksDep) -> dict:
    from workbench.datasets import groups as G

    st = _store(tasks)
    try:
        with tasks.hold_group(G.find(key).key, "回滚"):
            return G.rollback_group(st, key)
    except (DatasetError, TaskConflict) as e:
        raise HTTPException(409, str(e)) from e


@router.get("/{dataset_id}/sample", responses=s.doc(s.DatasetSample))
def sample(dataset_id: str, tasks: TasksDep, n: int = 20) -> dict:
    """数据目录的样例预览：当前版本里的第一个 Parquet 文件（优先 data.parquet）的前 n 行和列清单。"""
    from workbench.modules.fin.views import frame

    st = _store(tasks)
    try:
        p = st.current_path(dataset_id)
    except DatasetError as e:
        raise HTTPException(400, str(e)) from e
    if not p or not p.is_dir():
        raise HTTPException(404, "这个数据集还没有生效的版本")
    files = sorted(x.name for x in p.iterdir() if x.is_file() and x.name != "_manifest.json")
    pq = sorted(p.glob("*.parquet"), key=lambda x: (x.name != "data.parquet", x.name))
    if not pq:
        return {"files": files, "file": None, "columns": [], "rows": [], "total": None}
    import pyarrow.parquet as pqm

    n = max(1, min(n, 200))
    with pqm.ParquetFile(pq[0]) as f:
        total = f.metadata.num_rows
        df = next(f.iter_batches(batch_size=n)).to_pandas() if total else f.schema_arrow.empty_table().to_pandas()
    return {"files": files, "file": pq[0].name, "total": total, "dtypes": {str(k): str(v) for k, v in
                                                                        df.dtypes.items()}, **frame(df.head(n))}


@router.get("/{dataset_id}", response_model=DatasetInfo)
def get_dataset(dataset_id: str, tasks: TasksDep) -> DatasetInfo:
    try:
        return _store(tasks).info(dataset_id)
    except DatasetNotFound as e:
        raise HTTPException(404, str(e)) from e
    except DatasetError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/{dataset_id}/rollback", response_model=DatasetInfo)
def rollback(dataset_id: str, tasks: TasksDep) -> DatasetInfo:
    from workbench.datasets.groups import group_of

    st = _store(tasks)
    try:
        with tasks.hold_group(group_of(dataset_id).key, "回滚"):
            st.rollback(dataset_id)
        return st.info(dataset_id)
    except DatasetNotFound as e:
        raise HTTPException(404, str(e)) from e
    except (DatasetError, TaskConflict) as e:
        raise HTTPException(409, str(e)) from e
