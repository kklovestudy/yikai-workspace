"""数据集：不可变版本目录 + current.json 指针（技术设计 4.2）。"""

from workbench.datasets.store import (
    DatasetError,
    DatasetInfo,
    DatasetNotFound,
    DatasetStore,
    Manifest,
    StagedVersion,
)

SNAPSHOTS_DIR = "snapshots"

__all__ = [
    "SNAPSHOTS_DIR",
    "DatasetError",
    "DatasetInfo",
    "DatasetNotFound",
    "DatasetStore",
    "Manifest",
    "StagedVersion",
]
