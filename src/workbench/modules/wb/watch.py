"""手上换了新的 finance.duckdb 时，自动生成网页数据，不用再点按钮。

启动后比对一次，之后每 10 分钟一次：数据库的指纹和当前网页数据所用的不同才运行 fin.build。
同一份数据库只自动试一次，失败或等待确认时不反复跑；刚复制完不到一分钟的先不碰，可能还没复制完。
"""

from __future__ import annotations

import logging
import threading
import time

from workbench.modules.fin import dbguard
from workbench.modules.fin.contract import META_DATASET
from workbench.modules.wb.pipeline import BUILD, UPDATE

log = logging.getLogger(__name__)
INTERVAL = 600.0
FIRST_DELAY = 5.0
SETTLE = 60.0
# 这些任务会换数据库或自己生成网页数据，它们没结束（含等待确认）时不另起一次
WRITERS = (UPDATE, BUILD, "fin.import", "fin.chip", "fin.pbroe", "fin.params")


def used_fingerprint(store) -> str | None:
    if not store or not store.current_version(META_DATASET):
        return None
    m = store.info(META_DATASET).manifest
    return ((m.extra if m else {}).get("source") or {}).get("fingerprint")


class DbWatcher:
    def __init__(self, state, tasks, interval: float = INTERVAL) -> None:
        self.state, self.tasks, self.interval = state, tasks, interval
        self._tried: str | None = None
        self._stop = threading.Event()

    def check_once(self) -> str:
        ws = self.state.current_workspace()
        if not ws or not self.state.source_usable("finance_db"):
            return "no-db"
        if any(self.tasks._active_run(t) for t in WRITERS):
            return "busy"
        db = self.state.source_path("finance_db")
        if time.time() - db.stat().st_mtime < SETTLE:
            return "settling"
        guard = dbguard.check(ws[0], db)
        if guard["status"] != "ok":
            return guard["status"]
        fp = guard["current"]["fingerprint"]
        if fp in (self._tried, used_fingerprint(self.tasks.store())):
            return "unchanged"
        self._tried = fp
        self.tasks.start(BUILD, {})
        return "started"

    def start(self) -> None:
        threading.Thread(target=self._loop, name="fin-db-watch", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        wait = FIRST_DELAY
        while not self._stop.wait(wait):
            try:
                if self.check_once() == "started":
                    log.info("财务数据库有变化，已开始生成网页数据")
            except Exception:
                log.exception("财务数据库定时比对失败")
            wait = self.interval
