"""行情取数的自动运行（技术设计 6.5、7）：启动时补跑，之后每 10 分钟看一次是否到了新的应取数日。

判断：日线数据集记录的应取数日（manifest.extra.targets）落后于现在的应取数日，就触发 mkt.fetch。
同一个应取数日失败后 30 分钟再试，一天最多试 3 次，避免接口出问题时反复请求。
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
        if (m and all(have.get(k, "") >= v for k, v in want.items())
                and set(uni) <= set(m.extra.get("universe") or {})):
            return "up-to-date"
        if not uni and m:
            return "up-to-date"
        key = f"{want['A']}|{want['HK']}"
        tries = self._tries.setdefault(key, [])
        t = time.monotonic()
        if len(tries) >= MAX_TRIES or (tries and t - tries[-1] < RETRY_AFTER):
            return "waiting"
        tries.append(t)
        self.tasks.start(TASK_TYPE, {})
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
