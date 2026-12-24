"""最小任务框架（技术设计第 7 节）：手动触发、同组互斥排队、取消标记、警告级等待确认、
JSON Lines 运行历史、SSE 推进度与日志。定时调度和错过补跑等 M1/M2 有日常定时需求再接。

- 同一任务不重复运行：已在排队、运行或等待确认时再触发会被拒绝；
- 同一互斥组内排队，先到先跑；不同组可以并行。每次运行一个线程（任务数量很少，不需要线程池）；
  确认生效和数据中心的回滚也要占组锁，同组有任务在跑时直接拒绝，不排队；
- 等待确认期间同组别的任务照常生效。之后再确认会把数据退回旧的那份，所以拒绝并说明原因（RunInfo.stale），
  暂存版本留着：较新的结果回滚掉之后还能确认；
- 取消：排队中的直接取消；运行中的设标记，管道在步骤之间 ctx.check_cancel() 时退出，删掉未生效的暂存版本；
- 警告级：产出留在 staging/，任务进入“等待确认”；确认就是把暂存版本切成当前版本，不重跑；
  取消或超过 24 小时未确认就删掉。等待确认的运行在重启后从暂存版本的 _manifest.json 恢复；
- 运行历史：每次运行结束追加一行到本机环境目录 logs/tasks-YYYYMM.jsonl，日志行写 logs/runs/<id>.log。
"""

from __future__ import annotations

import json
import logging
import threading
import time
import traceback
import uuid
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from workbench.datasets import SNAPSHOTS_DIR, DatasetStore, Manifest, StagedVersion
from workbench.datasets.routed import RoutedStore
from workbench.datasets.store import version_key
from workbench.events import EventBus

log = logging.getLogger(__name__)

RunStatus = Literal["queued", "running", "awaiting_confirm", "succeeded", "failed", "cancelled"]
ACTIVE: tuple[RunStatus, ...] = ("queued", "running", "awaiting_confirm")
TERMINAL: tuple[RunStatus, ...] = ("succeeded", "failed", "cancelled")
LOG_KEEP = 2000
HISTORY_LIMIT = 100
CONFIRM = "confirm:"  # 组锁持有者的前缀：和任务线程区分开，线程收尾时不会放掉确认占着的锁
COMMIT = "commit:"  # 任务进了提交点（ctx.commit），记在 _holds 里直到线程结束
COMMIT_TIMEOUT = 150.0  # 退出时最多等提交中的任务这么久：替换文件本身可能等 60 秒


class TaskError(Exception):
    pass


class TaskConflict(TaskError):
    pass


class TaskNotFound(TaskError):
    pass


class TaskCancelled(Exception):
    """管道在 check_cancel() 时抛出，由框架接住。"""


class TaskBlocked(Exception):
    """阻断级：不读取、不写产出，返回具体原因（技术设计 6.1）。"""

    def __init__(self, message: str, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.details = details or []


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(t: datetime | None) -> str | None:
    return t.isoformat(timespec="seconds") if t else None


class RunDataset(BaseModel):
    dataset_id: str
    version: str
    published: bool = False


class RunInfo(BaseModel):
    id: str
    task: str
    label: str
    group: str
    status: RunStatus
    trigger: str = "manual"  # manual / recovered
    params: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    progress: float = 0
    message: str = ""
    summary: str = ""
    error: str | None = None
    details: list[str] = Field(default_factory=list)  # 阻断原因清单
    warnings: list[str] = Field(default_factory=list)  # 警告级差异清单
    datasets: list[RunDataset] = Field(default_factory=list)
    cancel_requested: bool = False
    expires_at: str | None = None  # 等待确认的截止时间
    stale: str | None = None  # 等待确认、但更新的数据已经生效：为什么不能确认（查询时现算）


class TaskTypeInfo(BaseModel):
    type: str
    label: str
    group: str
    description: str
    params: dict[str, str]  # 参数名 → 说明（前端据此显示可选开关）
    active_run: str | None  # 正在排队 / 运行 / 等待确认的运行 ID
    disabled_reason: str | None


@dataclass(frozen=True)
class TaskDef:
    type: str
    label: str
    group: str
    run: Callable[[TaskContext], None]
    description: str = ""
    requires: tuple[str, ...] = ()  # 依赖的数据源逻辑名；不可用时置灰，不排队
    params: dict[str, str] = field(default_factory=dict)
    after: Callable[[TaskContext], None] | None = None  # 产出生效后的收尾步骤，失败只记日志
    then: tuple[Callable[[TaskContext], None], ...] = ()  # after 之后的其他收尾步骤，互不影响
    precheck: Callable[[Callable[[str], Path | None]], str | None] | None = None  # 点按钮时先查，返回缺什么；不用排队等到才报


class TaskContext:
    """传给管道的句柄：报进度、写日志、检查取消、写暂存版本。"""

    def __init__(self, mgr: TaskManager, run: _Run, store: DatasetStore | None) -> None:
        self._mgr = mgr
        self._run = run
        self.store = store
        self.params = dict(run.info.params)
        self.workspace: Path | None = run.workspace
        self.staged: list[tuple[StagedVersion, Manifest | None]] = []

    @property
    def workspace_id(self) -> str | None:
        ws = self._mgr._workspace()
        return ws[1] if ws and ws[0] == self.workspace else None

    @property
    def run_id(self) -> str:
        return self._run.info.id

    @property
    def cancelled(self) -> bool:
        return self._run.cancel.is_set()

    def check_cancel(self) -> None:
        if self._run.cancel.is_set():
            raise TaskCancelled()

    def commit(self) -> None:
        """开始改用户的文件之前调用。此前请求过取消就在这里退出；之后取消会被拒绝，退出时等任务做完。"""
        self._mgr._commit(self._run)

    def sleep(self, seconds: float) -> None:
        """可被取消打断的等待。"""
        if self._run.cancel.wait(max(0.0, seconds)):
            raise TaskCancelled()

    def progress(self, pct: float, message: str | None = None) -> None:
        self._mgr._progress(self._run, pct, message)

    def log(self, text: str, level: str = "info") -> None:
        self._mgr._log(self._run, text, level)

    def warn(self, text: str) -> None:
        """记一条警告级差异；有暂存产出时任务会停在“等待确认”。"""
        self._run.info.warnings.append(text)
        self._mgr._log(self._run, text, "warn")

    def set_summary(self, text: str) -> None:
        self._run.info.summary = text

    def source_path(self, name: str) -> Path | None:
        return self._mgr._source_path(name)

    def source_names(self, prefix: str = "") -> list[str]:
        return [n for n in self._mgr._source_names() if n.startswith(prefix)]

    def stage(self, dataset_id: str) -> StagedVersion:
        if not self.store:
            raise TaskError("还没有打开工作区，无法写数据集")
        self.check_cancel()
        sv = self.store.begin(dataset_id)
        self.staged.append((sv, None))
        self._run.info.datasets.append(RunDataset(dataset_id=dataset_id, version=sv.version))
        return sv

    def finish(self, sv: StagedVersion, **fields: Any) -> Manifest:
        """写完一个暂存版本：补 _manifest.json。warnings 会并入任务的差异清单。"""
        assert self.store is not None
        fields.setdefault("task", self._run.info.task)
        fields.setdefault("run_id", self.run_id)
        m = self.store.finalize(sv, **fields)
        self.staged = [(s, m if s is sv else mm) for s, mm in self.staged]
        for w in m.warnings:
            self.warn(f"{sv.dataset_id}：{w}")
        return m


@dataclass(eq=False)
class _Run:
    info: RunInfo
    defn: TaskDef | None
    workspace: Path | None
    logs_dir: Path | None
    store: DatasetStore | None
    cancel: threading.Event = field(default_factory=threading.Event)
    lines: deque = field(default_factory=lambda: deque(maxlen=LOG_KEEP))
    thread: threading.Thread | None = None
    last_progress_emit: float = 0.0


class TaskManager:
    def __init__(
        self,
        bus: EventBus,
        registry: dict[str, TaskDef],
        workspace: Callable[[], tuple[Path, str] | None],
        logs_dir: Callable[[str], Path],
        source_path: Callable[[str], Path | None] = lambda name: None,
        source_ok: Callable[[str], bool] = lambda name: True,
        source_names: Callable[[], list[str]] = list,
    ) -> None:
        self.bus = bus
        self.registry = registry
        self._workspace = workspace  # () -> (工作区路径, workspace_id)
        self._logs_dir = logs_dir  # workspace_id -> 本机环境目录下的 logs/
        self._source_path_fn = source_path
        self._source_ok = source_ok
        self._source_names = source_names
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._runs: dict[str, _Run] = {}
        self._queues: dict[str, deque[str]] = {}
        self._group_busy: dict[str, str] = {}
        # 占着组锁的 HTTP 线程操作（确认生效、回滚）：shutdown() 要等它们做完
        self._holds: set[str] = set()
        self._stores: dict[Path, RoutedStore] = {}
        self._recovered: set[str] = set()
        self._recover_lock = threading.Lock()
        self.draining = False

    # ---------------------------------------------------------------- 工作区与数据集
    def store(self) -> RoutedStore | None:
        """工作区 snapshots/ 与本机环境目录 snapshots/（行情 mkt.*）合成一个仓库，见 datasets/routed.py。"""
        ws = self._workspace()
        if not ws:
            return None
        root = ws[0] / SNAPSHOTS_DIR
        with self._lock:
            st = self._stores.get(root)
            if st is None:
                local = self._logs_dir(ws[1]).parent / SNAPSHOTS_DIR
                st = RoutedStore(DatasetStore(root, on_change=self._dataset_changed),
                                 DatasetStore(local, on_change=self._dataset_changed))
                self._stores[root] = st
        self._ensure_recovered(ws[1], st)
        return st

    def _dataset_changed(self, action: str, dataset_id: str, version: str | None) -> None:
        self.bus.publish(
            "dataset", {"action": action, "dataset_id": dataset_id, "version": version}
        )

    def _source_path(self, name: str) -> Path | None:
        return self._source_path_fn(name)

    def _ensure_recovered(self, workspace_id: str, store: DatasetStore) -> None:
        """每个工作区在本进程里第一次用到时：清理上次中断留下的半成品，恢复等待确认的运行。

        清理会删掉没写完的暂存目录，所以同时进来的请求要等它做完才能往下走，不能看到标记就先开任务。"""
        if workspace_id in self._recovered:
            return
        with self._recover_lock:
            if workspace_id in self._recovered:
                return
            try:
                self._recover(workspace_id, store)
            finally:
                # 出错也只做一次：之后可能已经有任务在跑，再清理会删掉它们的暂存目录
                self._recovered.add(workspace_id)

    def _recover(self, workspace_id: str, store: DatasetStore) -> None:
        try:
            for what in store.sweep(startup=True):
                log.info("启动清理：%s", what)
        except OSError as e:
            log.warning("启动清理失败：%s", e)
        logs = self._logs_dir(workspace_id)
        grouped: dict[str, list[tuple[str, Manifest]]] = {}
        for ds in store.dataset_ids():
            for v in store.staged(ds):
                m = store.manifest(ds, v, staged=True)
                if m and m.run_id:
                    grouped.setdefault(m.run_id, []).append((ds, m))
        with self._lock:
            for run_id, items in grouped.items():
                if run_id in self._runs:
                    continue
                m0 = items[0][1]
                defn = self.registry.get(m0.task or "")
                created = min(m.created_at for _, m in items)
                info = RunInfo(
                    id=run_id,
                    task=m0.task or "unknown",
                    label=defn.label if defn else (m0.task or "未知任务"),
                    group=defn.group if defn else "unknown",
                    status="awaiting_confirm",
                    trigger="recovered",
                    created_at=created,
                    progress=100,
                    message="等待确认（重启前产出的暂存版本）",
                    warnings=[f"{ds}：{w}" for ds, m in items for w in m.warnings],
                    datasets=[RunDataset(dataset_id=ds, version=m.version) for ds, m in items],
                    expires_at=_iso(datetime.fromisoformat(created) + store.staging_ttl),
                )
                ws = self._workspace()
                self._runs[run_id] = _Run(info, defn, ws[0] if ws else None, logs, store)

    # ---------------------------------------------------------------- 查询
    def types(self) -> list[TaskTypeInfo]:
        self.store()  # 确保当前工作区已做过启动恢复
        self._expire()
        out = []
        for t in self.registry.values():
            active = self._active_run(t.type)
            reason = None
            missing = [r for r in t.requires if not self._source_ok(r)]
            if not self._workspace():
                reason = "还没有打开工作区"
            elif missing:
                reason = f"本机没有可用的数据源：{'、'.join(missing)}"
            out.append(
                TaskTypeInfo(
                    type=t.type,
                    label=t.label,
                    group=t.group,
                    description=t.description,
                    params=t.params,
                    active_run=active.info.id if active else None,
                    disabled_reason=reason,
                )
            )
        return out

    def runs(self, limit: int = 50) -> list[RunInfo]:
        """内存里的运行（含等待确认的）+ 本月和上月 JSON Lines 历史，新的在前。"""
        self.store()
        self._expire()
        with self._lock:
            live = {r.info.id: self._snapshot(r) for r in self._runs.values()}
        hist = self._history(limit + len(live))
        merged = dict(live)
        for h in hist:
            merged.setdefault(h.id, h)
        items = sorted(merged.values(), key=lambda r: r.created_at, reverse=True)
        return items[:limit]

    def get(self, run_id: str) -> RunInfo:
        self.store()
        with self._lock:
            r = self._runs.get(run_id)
            if r:
                return self._snapshot(r)
        for h in self._history(HISTORY_LIMIT * 5):
            if h.id == run_id:
                return h
        raise TaskNotFound(f"没有这次运行：{run_id}")

    def _snapshot(self, run: _Run) -> RunInfo:
        info = run.info.model_copy(deep=True)
        if info.status == "awaiting_confirm":
            info.stale = self._stale_reason(run)
        return info

    def _stale_reason(self, run: _Run) -> str | None:
        """暂存结果产出之后，同一张表已经有更新的版本生效时，返回给用户看的原因。
        版本名按生成先后递增（DatasetStore._new_version_name），比版本名就是比新旧。"""
        store = run.store
        if not store:
            return None
        newer = []
        for d in run.info.datasets:
            cur = None if d.published else store.current_version(d.dataset_id)
            if cur and version_key(cur) > version_key(d.version):
                newer.append((d, cur))
        if not newer:
            return None
        d, cur = newer[0]
        m = store.manifest(d.dataset_id, cur)
        defn = self.registry.get(m.task or "") if m else None
        who = f"「{defn.label}」" if defn else "另一次运行"
        when = f"（{datetime.fromisoformat(m.created_at):%m-%d %H:%M} 产出）" if m else ""
        why = (f"这份结果产出之后，{who}的更新数据{when}已经生效，确认这份会把数据退回旧的。"
               "当前数据没有变，这份暂存结果还留着。一般取消它就行，需要的话再重新运行。")
        # 回滚得到比它更早的版本，才给得出“回滚后再确认”这条路
        if all(any(version_key(v) < version_key(x.version) for v in store.versions(x.dataset_id))
               for x, _ in newer):
            why += "确实要用这份，先到数据中心回滚较新的结果，再回来确认。"
        return why

    def log_lines(self, run_id: str) -> list[dict]:
        with self._lock:
            r = self._runs.get(run_id)
            if r and r.lines:
                return list(r.lines)
            logs = r.logs_dir if r else self._current_logs()
        if not logs:
            return []
        f = logs / "runs" / f"{_safe_id(run_id)}.log"
        out = []
        try:
            for line in f.read_text(encoding="utf-8").splitlines()[-LOG_KEEP:]:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        except OSError:
            pass
        return out

    def _history(self, limit: int) -> list[RunInfo]:
        logs = self._current_logs()
        return read_history(logs, limit) if logs else []

    def _current_logs(self) -> Path | None:
        ws = self._workspace()
        return self._logs_dir(ws[1]) if ws else None

    def _active_run(self, task: str) -> _Run | None:
        with self._lock:
            for r in self._runs.values():
                if r.info.task == task and r.info.status in ACTIVE:
                    return r
        return None

    # ---------------------------------------------------------------- 操作
    def start(self, task: str, params: dict[str, Any] | None = None) -> RunInfo:
        defn = self.registry.get(task)
        if not defn:
            raise TaskNotFound(f"没有这个任务：{task}")
        if self.draining:
            raise TaskConflict("工作台正在退出，不再接受新任务")
        ws = self._workspace()
        if not ws:
            raise TaskConflict("还没有打开工作区")
        missing = [r for r in defn.requires if not self._source_ok(r)]
        if missing:
            raise TaskConflict(f"本机没有可用的数据源：{'、'.join(missing)}")
        lack = defn.precheck(self._source_path) if defn.precheck else None
        if lack:
            raise TaskConflict(lack)
        unknown = set(params or {}) - set(defn.params)
        if unknown:
            raise TaskError(f"不认识的参数：{'、'.join(sorted(unknown))}")
        store = self.store()
        self._expire()
        with self._lock:
            # 上面那次检查之后可能刚开始退出；在锁里再查一次，shutdown() 才不会漏掉这次运行
            if self.draining:
                raise TaskConflict("工作台正在退出，不再接受新任务")
            active = self._active_run(task)
            if active:
                what = "等待确认" if active.info.status == "awaiting_confirm" else "排队或运行"
                raise TaskConflict(f"「{defn.label}」上一次运行还在{what}，先处理完再触发")
            info = RunInfo(
                id=_new_run_id(),
                task=task,
                label=defn.label,
                group=defn.group,
                status="queued",
                params=dict(params or {}),
                # 毫秒精度：同一秒里触发的多次运行也能按先后排序
                created_at=_now().isoformat(timespec="milliseconds"),
                message="排队中",
            )
            run = _Run(info, defn, ws[0], self._logs_dir(ws[1]), store)
            self._runs[info.id] = run
            self._queues.setdefault(defn.group, deque()).append(info.id)
            run.thread = threading.Thread(
                target=self._worker, args=(run,), name=f"task-{task}-{info.id}", daemon=True
            )
            # 仍在锁里：shutdown() 看到的运行一定已经启动了线程，可以 join
            self._emit_run(run)
            run.thread.start()
            return info.model_copy(deep=True)

    def cancel(self, run_id: str) -> RunInfo:
        self.store()
        with self._lock:
            run = self._runs.get(run_id)
            if not run:
                raise TaskNotFound(f"没有进行中的运行：{run_id}")
            st = run.info.status
            if st in TERMINAL:
                raise TaskConflict("这次运行已经结束")
            if CONFIRM + run.info.id in self._holds:
                raise TaskConflict("正在生效，不能取消；生效后要撤回请到数据中心回滚")
            if COMMIT + run.info.id in self._holds:
                raise TaskConflict("正在替换文件，不能取消")
            run.cancel.set()
            run.info.cancel_requested = True
            if st == "running":
                run.info.message = "正在取消，等当前步骤结束…"
            elif st == "awaiting_confirm":
                run.info.status = "cancelled"  # 先在锁里改状态，删暂存版本期间就不能再确认或取消
            self._cond.notify_all()
        if st == "awaiting_confirm":
            self._discard_staged(run)
            self._finish(run, "cancelled", message="已取消，暂存版本已删除，当前数据不变")
        else:
            self._emit_run(run)
        return self.get(run_id)

    def confirm(self, run_id: str) -> RunInfo:
        self.store()
        with self._lock:
            run = self._runs.get(run_id)
            if not run:
                raise TaskNotFound(f"没有进行中的运行：{run_id}")
            if run.info.status != "awaiting_confirm":
                raise TaskConflict("这次运行不在等待确认状态")
            self._hold(run.info.group, CONFIRM + run.info.id, "确认")
            # 占住组锁之后再比新旧，比完到生效之间才不会又有别的任务写进来
            stale = self._stale_reason(run)
            if stale:
                self._release(run.info.group, CONFIRM + run.info.id)
                raise TaskConflict(stale)
            run.info.status = "running"  # 防止重复确认
            run.info.message = "正在生效…"
        try:
            self._confirm(run)
        finally:
            self._release(run.info.group, CONFIRM + run.info.id)
        return self.get(run_id)

    def _confirm(self, run: _Run) -> None:
        try:
            self._publish_staged(run)
        except Exception as e:
            with self._lock:
                run.info.status = "awaiting_confirm"
                run.info.message = "生效失败，可以重试或取消"
            self._log(run, f"确认后生效失败：{e}", "error")
            self._emit_run(run)
            raise TaskError(f"生效失败：{e}") from e
        self._log(run, "已确认，暂存版本生效（未重跑）")
        self._after(run)
        self._finish(run, "succeeded", message="已确认生效")

    @contextmanager
    def hold_group(self, group: str, action: str) -> Iterator[None]:
        """在任务线程之外改某一组数据（回滚）时占住组锁：同组有任务在跑就拒绝，占着时同组任务排队。"""
        owner = f"hold-{uuid.uuid4().hex}"
        with self._lock:
            self._hold(group, owner, action)
        try:
            yield
        finally:
            self._release(group, owner)

    def _commit(self, run: _Run) -> None:
        with self._lock:
            if run.cancel.is_set():
                raise TaskCancelled()
            self._holds.add(COMMIT + run.info.id)

    def _hold(self, group: str, owner: str, action: str) -> None:
        """调用时要拿着 self._lock。"""
        if self.draining:
            raise TaskConflict(f"工作台正在退出，不能再{action}")
        busy = self._group_busy.get(group)
        if busy:
            # 任务线程先把状态改成已结束或等待确认、随后才放锁，这一小段里它已经不写数据了
            other = self._runs.get(busy.removeprefix(CONFIRM))
            if busy in self._holds or (other and other.info.status in ("queued", "running")):
                what = f"「{other.info.label}」正在运行" if other else "另一项回滚正在进行"
                raise TaskConflict(f"{what}，等它结束后再{action}")
        self._group_busy[group] = owner
        self._holds.add(owner)

    def _release(self, group: str, owner: str) -> None:
        with self._cond:
            self._group_busy.pop(group, None)
            self._holds.discard(owner)
            self._cond.notify_all()

    def shutdown(self, timeout: float = 30.0) -> bool:
        """停机：不再接新任务，取消排队和运行中的任务，等线程退出（等待确认的保留，下次启动恢复）。
        正在进行的确认和回滚、过了提交点的任务不打断，等它们做完。"""
        with self._lock:
            self.draining = True
            runs = [
                r
                for r in self._runs.values()
                if r.info.status in ("queued", "running") and CONFIRM + r.info.id not in self._holds
            ]
            committed = [r for r in runs if COMMIT + r.info.id in self._holds]
            for r in runs:
                if r not in committed:
                    r.cancel.set()
                    r.info.cancel_requested = True
            self._cond.notify_all()
        deadline = time.monotonic() + (max(timeout, COMMIT_TIMEOUT) if committed else timeout)
        with self._cond:
            while self._holds and time.monotonic() < deadline:
                self._cond.wait(deadline - time.monotonic())
            ok = not self._holds
        for r in runs:
            if r.thread:
                r.thread.join(max(0.0, deadline - time.monotonic()))
                ok = ok and not r.thread.is_alive()
        return ok

    def busy(self) -> bool:
        """有任务在排队或运行，或者正在确认、回滚。等待确认的不算：重启后能恢复。"""
        with self._lock:
            return bool(self._holds) or any(r.info.status in ("queued", "running") for r in self._runs.values())

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """测试与停机用：等所有排队和运行中的任务结束。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if not any(r.info.status in ("queued", "running") for r in self._runs.values()):
                    return True
            time.sleep(0.02)
        return False

    # ---------------------------------------------------------------- 执行
    def _worker(self, run: _Run) -> None:
        group = run.info.group
        with self._cond:
            while True:
                if run.cancel.is_set():
                    q = self._queues.get(group)
                    if q and run.info.id in q:
                        q.remove(run.info.id)
                    self._cond.notify_all()
                    break
                q = self._queues[group]
                if group not in self._group_busy and q and q[0] == run.info.id:
                    q.popleft()
                    self._group_busy[group] = run.info.id
                    break
                self._cond.wait(0.5)
        # 拿到组锁之后的任何出口都要放掉它
        try:
            if run.cancel.is_set():
                self._finish(run, "cancelled", message="排队时已取消")
                return
            self._execute(run)
        finally:
            with self._cond:
                self._holds.discard(COMMIT + run.info.id)
                # 排队时就取消的没拿到锁；确认或回滚也可能已经接手。只放自己名下的
                if self._group_busy.get(group) == run.info.id:
                    del self._group_busy[group]
                self._cond.notify_all()

    def _execute(self, run: _Run) -> None:
        with self._lock:
            run.info.status = "running"
            run.info.started_at = _iso(_now())
            run.info.message = "运行中"
        self._emit_run(run)
        self._log(
            run,
            f"开始：{run.info.label}" + (f"，参数 {run.info.params}" if run.info.params else ""),
        )
        ctx = TaskContext(self, run, run.store)
        assert run.defn is not None
        try:
            run.defn.run(ctx)
            ctx.check_cancel()
            # 管道忘了 finish 的暂存版本补上 manifest，免得留下半成品
            for sv, m in ctx.staged:
                if m is None:
                    ctx.finish(sv)
        except TaskCancelled:
            self._discard_staged(run)
            self._log(run, "已取消，未生效的暂存版本已删除", "warn")
            self._finish(run, "cancelled", message="已取消，当前数据不变")
            return
        except TaskBlocked as e:
            self._discard_staged(run)
            run.info.details = e.details
            self._log(run, f"阻断：{e}", "error")
            for d in e.details:
                self._log(run, f"  · {d}", "error")
            self._finish(run, "failed", message=str(e), error=str(e))
            return
        except Exception as e:  # noqa: BLE001
            self._discard_staged(run)
            self._log(run, f"失败：{e}", "error")
            for line in traceback.format_exc().rstrip().splitlines()[-8:]:
                self._log(run, line, "debug")
            self._finish(run, "failed", message=f"失败：{e}", error=str(e))
            return
        if run.info.datasets and run.info.warnings:
            ttl = run.store.staging_ttl if run.store else timedelta(hours=24)
            with self._lock:
                run.info.status = "awaiting_confirm"
                run.info.progress = 100
                run.info.message = f"有 {len(run.info.warnings)} 条警告，等待确认"
                run.info.expires_at = _iso(_now() + ttl)
            self._log(run, "校验为警告级：产出已暂存，当前数据未切换，确认后直接生效", "warn")
            self._emit_run(run)
            return
        try:
            self._publish_staged(run)
        except Exception as e:  # noqa: BLE001
            self._discard_staged(run)
            self._log(run, f"生效失败：{e}", "error")
            self._finish(run, "failed", message=f"生效失败：{e}", error=str(e))
            return
        self._after(run)
        self._finish(run, "succeeded", message="完成")

    def _after(self, run: _Run) -> None:
        if not run.defn:
            return
        for step in (run.defn.after, *run.defn.then):
            if not step:
                continue
            try:
                step(TaskContext(self, run, run.store))
            except Exception as e:
                log.exception("%s 收尾步骤失败", run.info.task)
                self._log(run, f"收尾步骤失败，不影响本次结果：{e}", "warn")

    def _publish_staged(self, run: _Run) -> None:
        """一次运行写出的表整批生效：任何一张失败，已经切换的都退回原版本，不留新旧混用的数据。"""
        store = run.store
        if not store:
            return
        done: list[tuple[RunDataset, str | None]] = []
        try:
            for d in run.info.datasets:
                if d.published:
                    continue
                prev = store.current_version(d.dataset_id)
                store.publish(d.dataset_id, d.version, prune=False)
                d.published = True
                done.append((d, prev))
        except Exception:
            for d, prev in reversed(done):
                try:
                    store.unpublish(d.dataset_id, d.version, prev)
                    d.published = False
                except Exception as e:  # noqa: BLE001  继续退回其余的表
                    self._log(run, f"{d.dataset_id} 没能退回原版本，请到数据中心回滚：{e}", "error")
            raise
        for d, _ in done:
            self._log(run, f"{d.dataset_id} 生效：{d.version}")
            try:
                store.prune(d.dataset_id)
            except OSError as e:
                self._log(run, f"{d.dataset_id} 清理旧版本失败，下次再清理：{e}", "warn")

    def _discard_staged(self, run: _Run) -> None:
        for d in run.info.datasets:
            if not d.published and run.store:
                run.store.discard(d.dataset_id, d.version)

    def _expire(self) -> None:
        now = _now()
        with self._lock:
            expired = [
                r
                for r in self._runs.values()
                if r.info.status == "awaiting_confirm"
                and r.info.expires_at
                and datetime.fromisoformat(r.info.expires_at) < now
            ]
            for r in expired:
                r.info.status = "cancelled"  # 和取消一样，先抢占状态再删文件
        for r in expired:
            self._discard_staged(r)
            self._log(r, "超过确认期限，暂存版本已删除", "warn")
            self._finish(r, "cancelled", message="超过确认期限未确认，暂存版本已删除")

    def _finish(self, run: _Run, status: RunStatus, message: str, error: str | None = None) -> None:
        with self._lock:
            run.info.status = status
            run.info.finished_at = _iso(_now())
            run.info.message = message
            run.info.error = error
            run.info.expires_at = None
            if status == "succeeded":
                run.info.progress = 100
            record = run.info.model_dump_json()
        self._append_history(run, record)
        self._emit_run(run)
        self._prune_memory()

    def _append_history(self, run: _Run, record: str) -> None:
        if not run.logs_dir:
            return
        f = run.logs_dir / f"tasks-{_now():%Y%m}.jsonl"
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            with open(f, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(record + "\n")
        except OSError as e:
            log.warning("写任务历史失败：%s", e)

    def _prune_memory(self) -> None:
        """内存里只留最近的已结束运行，更早的从 JSON Lines 读。"""
        with self._lock:
            done = sorted(
                (r for r in self._runs.values() if r.info.status in TERMINAL),
                key=lambda r: r.info.created_at,
            )
            for r in done[:-HISTORY_LIMIT]:
                self._runs.pop(r.info.id, None)

    # ---------------------------------------------------------------- 进度与日志
    def _progress(self, run: _Run, pct: float, message: str | None) -> None:
        with self._lock:
            run.info.progress = max(0.0, min(100.0, float(pct)))
            if message:
                run.info.message = message
        now = time.monotonic()
        if message or pct >= 100 or now - run.last_progress_emit > 0.2:
            run.last_progress_emit = now
            self._emit_run(run)

    def _log(self, run: _Run, text: str, level: str = "info") -> None:
        line = {"ts": _iso(_now()), "level": level, "text": text}
        with self._lock:
            run.lines.append(line)
        if run.logs_dir:
            f = run.logs_dir / "runs" / f"{_safe_id(run.info.id)}.log"
            try:
                f.parent.mkdir(parents=True, exist_ok=True)
                with open(f, "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(line, ensure_ascii=False) + "\n")
            except OSError:
                pass
        self.bus.publish("log", {"run_id": run.info.id, **line})

    def _emit_run(self, run: _Run) -> None:
        with self._lock:
            data = run.info.model_dump()
        self.bus.publish("run", data)


def read_history(logs: Path, limit: int) -> list[RunInfo]:
    """本月和上月的运行历史，新的在前。只读文件，工作台没在运行时也能查。"""
    out: list[RunInfo] = []
    for f in sorted(logs.glob("tasks-*.jsonl"), reverse=True)[:2]:
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                out.append(RunInfo.model_validate_json(line))
            except ValueError:
                continue
            if len(out) >= limit:
                return out
    return out


def _new_run_id() -> str:
    return f"{_now():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"


def _safe_id(run_id: str) -> str:
    return "".join(ch for ch in run_id if ch.isalnum() or ch in "-_")[:64] or "run"


__all__ = [
    "RunInfo",
    "TaskBlocked",
    "TaskCancelled",
    "TaskConflict",
    "TaskContext",
    "TaskDef",
    "TaskError",
    "TaskManager",
    "TaskNotFound",
    "TaskTypeInfo",
]
