"""数据集版本目录与指针切换（技术设计 4.2）。

工作区里的布局：

    snapshots/
    └── board.overview/                 # 数据集 ID：领域.名称
        ├── current.json                # {"version": "20261219_184201", "previous": ..., ...}
        ├── 20261219_184201/            # 不可变版本目录，写好后不再修改
        │   ├── series.parquet …
        │   └── _manifest.json
        └── staging/
            └── 20261220_090000/        # 正在写、或校验为警告级等待确认的版本

- 所有产出先写在 staging/<版本>/，写完补 _manifest.json；
- 生效 = 同盘目录改名 staging/<版本> → <版本>（目标不存在，Windows 上也是原子的），
  再写 current.json.tmp 并 os.replace 成 current.json：读方要么读到旧版本，要么读到新版本；
- 警告级：版本留在 staging/ 等用户确认；确认就是执行上面的“生效”，不重跑管道；取消就删掉；
- 回滚：current.json 指回比当前版本早的最近一份（版本目录默认保留最近 3 份）；
- 清理旧版本、残留的 staging 失败时只记日志，下次启动再清（Windows 上目录可能被杀软短暂占用）。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from workbench.utils.fileio import atomic_write_text

log = logging.getLogger(__name__)

CURRENT = "current.json"
MANIFEST = "_manifest.json"
STAGING = "staging"
DATASET_ID = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
VERSION = re.compile(r"^(\d{8}_\d{6})(?:_(\d+))?$")
DEFAULT_KEEP = 3
DEFAULT_STAGING_TTL = timedelta(hours=24)


class DatasetError(Exception):
    pass


class DatasetNotFound(DatasetError):
    pass


class Manifest(BaseModel):
    """版本目录里的 _manifest.json。M0 先放通用字段，字段说明、来源连接等随各管道补。"""

    dataset_id: str
    version: str
    created_at: str
    host: str = ""
    task: str | None = None
    run_id: str | None = None
    rows: int | None = None
    data_date: str | None = None  # 最新数据日期
    quality: str = "ok"  # ok / warning
    warnings: list[str] = Field(default_factory=list)
    summary: str = ""
    files: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class VersionInfo(BaseModel):
    version: str
    created_at: str | None = None
    rows: int | None = None
    data_date: str | None = None
    quality: str | None = None
    summary: str = ""


class StagedInfo(VersionInfo):
    run_id: str | None = None
    task: str | None = None
    warnings: list[str] = Field(default_factory=list)


class DatasetInfo(BaseModel):
    id: str
    current: str | None
    manifest: Manifest | None
    switched_at: str | None = None
    versions: list[VersionInfo]  # 新的在前
    staged: list[StagedInfo]
    can_rollback: bool


def version_key(v: str) -> tuple[str, int]:
    m = VERSION.match(v)
    if not m:
        return ("", 0)
    return (m.group(1), int(m.group(2) or 1))


def is_version(name: str) -> bool:
    return bool(VERSION.match(name))


def check_dataset_id(dataset_id: str) -> str:
    if not DATASET_ID.match(dataset_id):
        raise DatasetError(f"数据集 ID 不合法：{dataset_id}（应为 领域.名称，如 board.overview）")
    return dataset_id


def _now() -> datetime:
    return datetime.now().astimezone()


def _read_json(p: Path) -> dict | None:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _rmtree(p: Path) -> bool:
    try:
        shutil.rmtree(p)
        return True
    except FileNotFoundError:
        return True
    except OSError as e:
        log.warning("删除 %s 失败，下次启动再清理：%s", p, e)
        return False


@dataclass
class StagedVersion:
    """管道写产出用的句柄：往 path 里写文件，写完调用 store.finalize()。"""

    dataset_id: str
    version: str
    path: Path


ChangeHook = Callable[[str, str, str | None], None]  # (动作, 数据集 ID, 版本)


class DatasetStore:
    def __init__(
        self,
        root: Path,
        keep: int = DEFAULT_KEEP,
        staging_ttl: timedelta = DEFAULT_STAGING_TTL,
        on_change: ChangeHook | None = None,
    ) -> None:
        self.root = root
        self.keep = max(2, keep)  # 至少留当前和上一份，回滚才有意义
        self.staging_ttl = staging_ttl
        self.on_change = on_change
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- 读
    def _dir(self, dataset_id: str) -> Path:
        return self.root / check_dataset_id(dataset_id)

    def dataset_ids(self) -> list[str]:
        try:
            return sorted(
                d.name for d in self.root.iterdir() if d.is_dir() and DATASET_ID.match(d.name)
            )
        except OSError:
            return []

    def read_current(self, dataset_id: str) -> dict | None:
        """读 current.json，并确认它指向的版本目录真的在。"""
        d = self._dir(dataset_id)
        cur = _read_json(d / CURRENT)
        if not cur or not isinstance(cur.get("version"), str) or not is_version(cur["version"]):
            return None
        if not (d / cur["version"]).is_dir():
            return None
        return cur

    def current_version(self, dataset_id: str) -> str | None:
        cur = self.read_current(dataset_id)
        return cur["version"] if cur else None

    def current_path(self, dataset_id: str) -> Path | None:
        """读方每次先读 current.json 再打开对应版本，不持有长期句柄。"""
        v = self.current_version(dataset_id)
        return self._dir(dataset_id) / v if v else None

    def has_current(self, domain: str | None = None) -> bool:
        """有没有任何一个（某领域下的）数据集已有生效版本。apps.py 据此判断“只能查看”。"""
        for ds in self.dataset_ids():
            if domain and not ds.startswith(domain + "."):
                continue
            if self.current_version(ds):
                return True
        return False

    def versions(self, dataset_id: str) -> list[str]:
        d = self._dir(dataset_id)
        try:
            names = [p.name for p in d.iterdir() if p.is_dir() and is_version(p.name)]
        except OSError:
            return []
        # 没写完 manifest 的不算完整版本
        names = [n for n in names if (d / n / MANIFEST).is_file()]
        return sorted(names, key=version_key, reverse=True)

    def staged(self, dataset_id: str) -> list[str]:
        d = self._dir(dataset_id) / STAGING
        try:
            names = [p.name for p in d.iterdir() if p.is_dir() and is_version(p.name)]
        except OSError:
            return []
        return sorted(names, key=version_key, reverse=True)

    def manifest(self, dataset_id: str, version: str, staged: bool = False) -> Manifest | None:
        base = self._dir(dataset_id) / (STAGING if staged else "") / version
        data = _read_json(base / MANIFEST)
        if not data:
            return None
        try:
            return Manifest.model_validate(data)
        except ValueError:
            return None

    def info(self, dataset_id: str) -> DatasetInfo:
        d = self._dir(dataset_id)
        if not d.is_dir():
            raise DatasetNotFound(f"没有数据集：{dataset_id}")
        cur = self.read_current(dataset_id)
        cv = cur["version"] if cur else None
        versions = []
        for v in self.versions(dataset_id):
            m = self.manifest(dataset_id, v)
            versions.append(
                VersionInfo(
                    version=v,
                    created_at=m.created_at if m else None,
                    rows=m.rows if m else None,
                    data_date=m.data_date if m else None,
                    quality=m.quality if m else None,
                    summary=m.summary if m else "",
                )
            )
        staged = []
        for v in self.staged(dataset_id):
            m = self.manifest(dataset_id, v, staged=True)
            if not m:
                continue  # 还在写
            staged.append(
                StagedInfo(
                    version=v,
                    created_at=m.created_at,
                    rows=m.rows,
                    data_date=m.data_date,
                    quality=m.quality,
                    summary=m.summary,
                    run_id=m.run_id,
                    task=m.task,
                    warnings=m.warnings,
                )
            )
        return DatasetInfo(
            id=dataset_id,
            current=cv,
            manifest=self.manifest(dataset_id, cv) if cv else None,
            switched_at=cur.get("switched_at") if cur else None,
            versions=versions,
            staged=staged,
            can_rollback=self._previous_of(dataset_id, cv) is not None,
        )

    def list(self) -> list[DatasetInfo]:
        out = []
        for ds in self.dataset_ids():
            try:
                out.append(self.info(ds))
            except DatasetError:
                continue
        return out

    # ---------------------------------------------------------------- 写
    def _new_version_name(self, dataset_id: str) -> str:
        """版本名按时间递增，且一定比已有的（含已清理过的同秒版本、暂存中的）都新：
        回滚和清理都靠版本名排序判断新旧，重复使用旧名字会把新产出当成最旧的一份。"""
        d = self._dir(dataset_id)
        existing = []
        for parent in (d, d / STAGING):
            try:
                existing += [p.name for p in parent.iterdir() if is_version(p.name)]
            except OSError:
                pass
        cur = self.read_current(dataset_id)
        if cur:
            existing.append(cur["version"])
        if cur and cur.get("previous") and is_version(cur["previous"]):
            existing.append(cur["previous"])
        base = _now().strftime("%Y%m%d_%H%M%S")
        top = max((version_key(v) for v in existing), default=("", 0))
        if (base, 1) > top:
            return base
        return f"{top[0]}_{top[1] + 1}"

    def begin(self, dataset_id: str) -> StagedVersion:
        """新建 staging/<版本>/，管道往里写产出。"""
        with self._lock:
            d = self._dir(dataset_id)
            v = self._new_version_name(dataset_id)
            p = d / STAGING / v
            p.mkdir(parents=True)
            return StagedVersion(dataset_id, v, p)

    def finalize(self, sv: StagedVersion, **fields: Any) -> Manifest:
        """写 _manifest.json，表示这个暂存版本已经写完（还没生效）。"""
        files = sorted(
            f.relative_to(sv.path).as_posix()
            for f in sv.path.rglob("*")
            if f.is_file() and f.name != MANIFEST
        )
        m = Manifest(
            dataset_id=sv.dataset_id,
            version=sv.version,
            created_at=_now().isoformat(timespec="seconds"),
            host=socket.gethostname(),
            files=files,
            **fields,
        )
        if m.warnings and m.quality == "ok":
            m.quality = "warning"
        atomic_write_text(sv.path / MANIFEST, m.model_dump_json(indent=2))
        return m

    def publish(self, dataset_id: str, version: str, prune: bool = True) -> None:
        """暂存版本生效：改名进版本目录，再原子切换 current.json，最后清理多余的旧版本。

        一次运行写多张表时先传 prune=False，整批都成功后再逐个 prune()，中途失败才能用 unpublish() 退回。
        """
        with self._lock:
            d = self._dir(dataset_id)
            src = d / STAGING / version
            if not (src / MANIFEST).is_file():
                raise DatasetError(f"{dataset_id} 没有可生效的暂存版本 {version}")
            _rename_with_retry(src, d / version)
            prev = self.current_version(dataset_id)
            try:
                self._switch(dataset_id, version, previous=prev, action="publish")
            except Exception:
                _rename_with_retry(d / version, src)  # 没切换成功就放回暂存，不冒充最新版本
                raise
            if prune:
                self._prune(dataset_id)
        self._emit("published", dataset_id, version)

    def prune(self, dataset_id: str) -> None:
        with self._lock:
            self._prune(dataset_id)

    def unpublish(self, dataset_id: str, version: str, previous: str | None) -> None:
        """撤销刚才的 publish：指针切回 previous（原来没有就删掉指针），版本放回暂存。"""
        with self._lock:
            d = self._dir(dataset_id)
            if self.current_version(dataset_id) == version:
                if previous:
                    self._switch(dataset_id, previous, previous=None, action="unpublish")
                else:
                    (d / CURRENT).unlink(missing_ok=True)
            _rename_with_retry(d / version, d / STAGING / version)
        self._emit("rolled_back", dataset_id, previous)

    def discard(self, dataset_id: str, version: str) -> None:
        """取消暂存版本：删掉，current.json 不动。"""
        with self._lock:
            p = self._dir(dataset_id) / STAGING / version
            if not p.exists():
                return
            _rmtree(p)
        self._emit("discarded", dataset_id, version)

    def rollback(self, dataset_id: str) -> str:
        """current.json 指回比当前版本早的最近一份，返回回滚到的版本。"""
        with self._lock:
            if not self._dir(dataset_id).is_dir():
                raise DatasetNotFound(f"没有数据集：{dataset_id}")
            cur = self.current_version(dataset_id)
            if not cur:
                raise DatasetError(f"{dataset_id} 还没有生效的版本")
            target = self._previous_of(dataset_id, cur)
            if not target:
                raise DatasetError(f"{dataset_id} 没有更早的版本可以回滚")
            self._switch(dataset_id, target, previous=cur, action="rollback")
        self._emit("rolled_back", dataset_id, target)
        return target

    def restore(self, dataset_id: str, pointer: dict) -> None:
        """把 current.json 原样写回：整组回滚中途失败时撤销已经切换的表。"""
        with self._lock:
            body = json.dumps(pointer, ensure_ascii=False) + "\n"
            atomic_write_text(self._dir(dataset_id) / CURRENT, body)
        self._emit("published", dataset_id, pointer.get("version"))

    def _previous_of(self, dataset_id: str, version: str | None) -> str | None:
        if not version:
            return None
        older = [v for v in self.versions(dataset_id) if version_key(v) < version_key(version)]
        return older[0] if older else None

    def _switch(self, dataset_id: str, version: str, previous: str | None, action: str) -> None:
        atomic_write_text(self._dir(dataset_id) / CURRENT, _switch_body(version, previous, action))

    def _prune(self, dataset_id: str) -> None:
        """只留最近 keep 份；当前版本无论新旧都保留（回滚后再生效新版本时可能比较旧）。"""
        cur = self.current_version(dataset_id)
        vs = self.versions(dataset_id)
        keep = set(vs[: self.keep]) | ({cur} if cur else set())
        for v in vs:
            if v not in keep:
                _rmtree(self._dir(dataset_id) / v)

    # ---------------------------------------------------------------- 清理
    def expired_staged(self, now: datetime | None = None) -> list[tuple[str, str]]:
        now = now or _now()
        out = []
        for ds in self.dataset_ids():
            for v in self.staged(ds):
                m = self.manifest(ds, v, staged=True)
                if not m:
                    continue
                try:
                    created = datetime.fromisoformat(m.created_at)
                except ValueError:
                    continue
                if now - created > self.staging_ttl:
                    out.append((ds, v))
        return out

    def sweep(self, startup: bool = False) -> list[str]:
        """清理：超期没确认的暂存版本、多余的旧版本；启动时还清掉没写完 manifest 的暂存目录
        （启动时没有任务在跑，没写完的一定是上次中断留下的）。返回清理掉的路径说明。"""
        removed = []
        for ds, v in self.expired_staged():
            self.discard(ds, v)
            removed.append(f"{ds}/staging/{v}（超过 {self.staging_ttl} 未确认）")
        with self._lock:
            for ds in self.dataset_ids():
                d = self._dir(ds)
                if startup:
                    for v in self.staged(ds):
                        if not (d / STAGING / v / MANIFEST).is_file() and _rmtree(d / STAGING / v):
                            removed.append(f"{ds}/staging/{v}（上次没写完）")
                    for p in d.iterdir() if d.is_dir() else ():
                        if p.is_dir() and is_version(p.name) and not (p / MANIFEST).is_file():
                            if _rmtree(p):
                                removed.append(f"{ds}/{p.name}（不完整）")
                        elif p.name.startswith(f".{CURRENT}.") and p.name.endswith(".tmp"):
                            try:
                                p.unlink()
                            except OSError:
                                pass
                self._prune(ds)
        return removed

    def _emit(self, action: str, dataset_id: str, version: str | None) -> None:
        if self.on_change:
            try:
                self.on_change(action, dataset_id, version)
            except Exception:
                log.exception("数据集变更通知失败")


def _switch_body(version: str, previous: str | None, action: str) -> str:
    body = {
        "version": version,
        "previous": previous,
        "action": action,
        "switched_at": _now().isoformat(timespec="seconds"),
    }
    return json.dumps(body, ensure_ascii=False) + "\n"


def _rename_with_retry(src: Path, dst: Path, attempts: int = 6) -> None:
    """同盘目录改名；Windows 上杀软短暂打开目录里的文件时会 PermissionError，退避重试。"""
    if dst.exists():
        raise DatasetError(f"版本目录已存在：{dst.name}")
    delay = 0.05
    for i in range(attempts):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2
