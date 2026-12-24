"""按领域分流的数据集仓库（PRD 9 双机边界）。

工作区 snapshots/ 随工作区在两台电脑间复制；公网行情 mkt.* 每台电脑收盘后各自取数，属于“本机环境（可重建）”，
放在一起复制必然互相覆盖。所以 mkt.* 放本机环境目录 workspaces/<workspace_id>/snapshots/，其他数据集仍在工作区。

对调用方完全透明：同一套版本、暂存、回滚、数据目录接口，按数据集 ID 的领域转给对应的 DatasetStore。

迁移：本机仓库里还没有某个 mkt.* 数据集、而工作区里有（v1.8 放在工作区）时，第一次用到就把工作区那份的
当前版本复制过来当起点，之后照常增量取数；工作区里的旧目录不再读取，也不自动删除（数据中心提示可以删）。
"""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path
from typing import Any

from workbench.datasets.store import (
    CURRENT,
    DatasetInfo,
    DatasetStore,
    Manifest,
    StagedVersion,
    _switch_body,
)
from workbench.utils.fileio import atomic_write_text

log = logging.getLogger(__name__)

LOCAL_DOMAINS = ("mkt",)


def is_local(dataset_id: str) -> bool:
    return dataset_id.split(".", 1)[0] in LOCAL_DOMAINS


class RoutedStore:
    def __init__(self, shared: DatasetStore, local: DatasetStore) -> None:
        self.shared = shared
        self.local = local
        self.staging_ttl = shared.staging_ttl
        self.root = shared.root
        self._seeded = False
        self._seed_lock = threading.Lock()

    # ---------------------------------------------------------------- 分流
    def _for(self, dataset_id: str) -> DatasetStore:
        if is_local(dataset_id):
            self._seed()
            return self.local
        return self.shared

    def _seed(self) -> None:
        if self._seeded:
            return
        with self._seed_lock:  # 后来的请求等复制完再读，不能把复制到一半当成“没有数据”
            if self._seeded:
                return
            for ds in self.shared.dataset_ids():
                if is_local(ds):
                    self._migrate(ds)
            self._seeded = True

    def _migrate(self, ds: str) -> None:
        """本机仓库里还没有这个数据集时，把工作区那份的当前版本复制过来。

        先复制到临时目录再改名：复制到一半进程没了，下次重来，不会留下半个版本冒充完整的。"""
        local = self.local
        v = self.shared.current_version(ds)
        if not v or local.current_version(ds) or local.versions(ds) or local.staged(ds):
            return
        dst = local.root / ds
        tmp = dst / f".{v}.tmp"
        try:
            dst.mkdir(parents=True, exist_ok=True)
            for p in (tmp, dst / v):  # 上次没复制完的
                if p.exists():
                    shutil.rmtree(p)
            shutil.copytree(self.shared.root / ds / v, tmp)
            tmp.rename(dst / v)
            atomic_write_text(dst / CURRENT, _switch_body(v, None, "migrate"))
            log.info("行情数据集 %s 从工作区迁到本机环境目录（版本 %s）", ds, v)
        except OSError as e:
            log.warning("迁移 %s 到本机环境目录失败，将重新取数：%s", ds, e)

    def legacy_shared(self) -> list[str]:
        """工作区里已不再读取的旧 mkt.* 目录。"""
        return [ds for ds in self.shared.dataset_ids() if is_local(ds)]

    def location(self, dataset_id: str) -> str:
        return "local" if is_local(dataset_id) else "workspace"

    # ---------------------------------------------------------------- 不带数据集 ID 的
    def dataset_ids(self) -> list[str]:
        self._seed()
        a = [d for d in self.shared.dataset_ids() if not is_local(d)]
        b = [d for d in self.local.dataset_ids() if is_local(d)]
        return sorted(a + b)

    def list(self) -> list[DatasetInfo]:
        self._seed()
        return [i for i in self.shared.list() if not is_local(i.id)] + \
            [i for i in self.local.list() if is_local(i.id)]

    def has_current(self, domain: str | None = None) -> bool:
        if domain:
            return self._for(domain + ".x").has_current(domain)
        return self.shared.has_current() or self.local.has_current()

    def sweep(self, startup: bool = False) -> list[str]:
        return self.shared.sweep(startup) + self.local.sweep(startup)

    def expired_staged(self, now=None) -> list[tuple[str, str]]:
        return self.shared.expired_staged(now) + self.local.expired_staged(now)

    # ---------------------------------------------------------------- 带数据集 ID 的
    def finalize(self, sv: StagedVersion, **fields: Any) -> Manifest:
        return self._for(sv.dataset_id).finalize(sv, **fields)

    def __getattr__(self, name: str):
        fn = getattr(DatasetStore, name, None)
        if not callable(fn):
            raise AttributeError(name)  # noqa: TRY004  __getattr__ 约定抛 AttributeError

        def call(dataset_id: str, *a, **kw):
            return getattr(self._for(dataset_id), name)(dataset_id, *a, **kw)

        return call


def store_dir(store, dataset_id: str) -> Path:
    s = store._for(dataset_id) if isinstance(store, RoutedStore) else store
    return s.root / dataset_id
