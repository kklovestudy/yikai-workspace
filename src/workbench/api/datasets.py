"""数据目录：数据集清单、单个数据集详情、回滚上一份（技术设计 8）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from workbench.api.deps import TasksDep
from workbench.datasets import DatasetError, DatasetInfo, DatasetNotFound, DatasetStore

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
    st = _store(tasks)
    try:
        st.rollback(dataset_id)
        return st.info(dataset_id)
    except DatasetNotFound as e:
        raise HTTPException(404, str(e)) from e
    except DatasetError as e:
        raise HTTPException(409, str(e)) from e
