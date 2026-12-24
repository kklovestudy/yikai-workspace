"""行情取数的自动运行（技术设计 6.5、7）：启动时补跑，之后每 10 分钟看一次是否到了新的应取数日。

判断：日线数据集记录的应取数日（manifest.extra.targets）落后于现在的应取数日，就触发 mkt.fetch。
同一个应取数日失败后 30 分钟再试，一天最多试 3 次，避免接口出问题时反复请求；隔天重新计数。
同一个应取数日已经成功跑过一次（哪怕没有新数据、日线没有新版本）就不再触发，除非取数范围变大，
或者其中有证券取数失败（日线 manifest 的 extra.failed）、汇率中间价没取到（extra.fx_failed），
这时同样按 30 分钟、最多 3 次补取。
工作区 mkt.auto 关掉时不自动运行。新电脑首次运行会回补最近 3 年日线。
"""

from __future__ import annotations

import logging
import threading
import time

from workbench.modules.mkt.pipeline import QUOTE, TASK_TYPE, _mkt_config, universe
from workbench.modules.mkt.timing import now_cn, target_date

log = logging.getLogger(__name__)
INTERVAL = 600.0
FIRST_DELAY = 20.0  # 让知识库启动扫描先跑完，覆盖池才完整
RETRY_AFTER = 1800.0
MAX_TRIES = 3


class MktScheduler:
    def __init__(self, state, tasks, interval: float = INTERVAL) -> None:
        self.state, self.tasks, self.interval = state, tasks, interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._tries: dict[str, list[float]] = {}
        self._done: dict[str, set[str]] = {}  # 应取数日 → 当时成功取过的范围
        self._started: dict[str, tuple[str, set[str]]] = {}  # 应取数日 → (运行 id, 范围)

    def check_once(self, now=None) -> str:
        ws = self.state.current_workspace()
        if not ws:
            return "no-workspace"
        if not _mkt_config(ws[0]).auto:
            return "off"
        if self.tasks._active_run(TASK_TYPE):
            return "busy"
        store = self.tasks.store()
        now = now or now_cn()
        want = {m: target_date(m, now).isoformat() for m in ("A", "HK")}
        m = store.info(QUOTE).manifest if store and store.current_version(QUOTE) else None
        have = (m.extra.get("targets") or {}) if m else {}
        uni = universe(store, ws[0])
        # 上次任务虽然成功、但其中几只没取到：还欠着，不算最新
        owed = set((m.extra.get("failed") or {}) if m else {}) & set(uni)
        fx_owed = bool(m and m.extra.get("fx_failed"))
        behind = bool(owed) or fx_owed
        if (m and not behind and all(have.get(k, "") >= v for k, v in want.items())
                and set(uni) <= set(m.extra.get("universe") or {})):
            return "up-to-date"
        if not uni and m and not fx_owed:
            return "up-to-date"
        key = f"{want['A']}|{want['HK']}"
        # 这个应取数日自己触发过的运行：成功了就算取过（没有新数据时日线不出新版本，
        # manifest 里的 targets 不会前进，不记下来会每 30 分钟空跑一次）
        if key in self._started:
            run_id, scope = self._started[key]
            try:
                st = self.tasks.get(run_id).status
            except Exception:  # noqa: BLE001
                st = "failed"
            if st == "succeeded":
                self._done[key] = scope
                del self._started[key]
            elif st in ("queued", "running", "awaiting_confirm"):
                return "busy"
            else:
                del self._started[key]
        if not behind and key in self._done and set(uni) <= self._done[key]:
            return "up-to-date"
        self._done = {k: v for k, v in self._done.items() if k == key}
        today = f"{key}|{now.date()}"  # 次数按天算：周五没取全，周末接着试
        self._tries = {k: v for k, v in self._tries.items() if k == today}
        tries = self._tries.setdefault(today, [])
        t = time.monotonic()
        if len(tries) >= MAX_TRIES or (tries and t - tries[-1] < RETRY_AFTER):
            return "waiting"
        tries.append(t)
        run = self.tasks.start(TASK_TYPE, {})
        self._started[key] = (run.id, set(uni))
        return "started"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="mkt-schedule", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        if self._stop.wait(FIRST_DELAY):
            return
        while not self._stop.is_set():
            try:
                if self.check_once() == "started":
                    log.info("到了新的应取数日，已触发行情与汇率取数")
            except Exception:
                log.exception("行情取数定时检查失败")
            if self._stop.wait(self.interval):
                return
