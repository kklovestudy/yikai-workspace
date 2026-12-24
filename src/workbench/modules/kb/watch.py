"""知识库的启动扫描和轻量定时比对（技术设计 6.4 扫描策略第 1、3 步）。

工作台开着时，启动后先比对一次，之后每 10 分钟比对一次：只看第一层公司目录和两类文件的
大小、修改时间（加标的主数据版本），和当前 kb.meta 里记的指纹不同才触发 kb.scan。
watchdog 文件监听留作以后的可选项（库常在同步盘上，监听容易漏事件）。
"""

from __future__ import annotations

import logging
import threading

from workbench.modules.kb.pipeline import (
    TASK_TYPE,
    compute_fingerprint,
    current_meta,
    settings_from,
    vaults_from,
)

log = logging.getLogger(__name__)
INTERVAL = 600.0
FIRST_DELAY = 3.0


def check_once(state, tasks, tried: set[str] | None = None) -> str:
    """比对一次；返回做了什么（给日志和测试看）。

    tried 记着已经触发过的指纹：扫描失败（如库里删空了）时指纹不会进 kb.meta，不记下来会
    每 10 分钟失败一次。文件有变化或换了一天指纹就变，会再试。"""
    if not state.source_usable("obsidian:*"):
        return "no-vault"
    ws = state.current_workspace()
    if not ws:
        return "no-workspace"
    if tasks._active_run(TASK_TYPE):
        return "busy"
    store = tasks.store()
    vaults = vaults_from(state.source_names(), state.source_path)
    fp = compute_fingerprint(vaults, settings_from(ws[0]), store)
    prev = current_meta(store)
    if prev and prev.get("fingerprint") == fp:
        return "unchanged"
    if tried is not None and fp in tried:
        return "waiting"
    tasks.start(TASK_TYPE, {})
    if tried is not None:
        tried.add(fp)
    return "started"


class KbWatcher:
    def __init__(self, state, tasks, interval: float = INTERVAL) -> None:
        self.state, self.tasks, self.interval = state, tasks, interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._tried: set[str] = set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="kb-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        if self._stop.wait(FIRST_DELAY):
            return
        while not self._stop.is_set():
            try:
                what = check_once(self.state, self.tasks, self._tried)
                if what == "started":
                    log.info("研究知识库有变化，已触发扫描")
            except Exception:
                log.exception("研究知识库定时比对失败")
            if self._stop.wait(self.interval):
                return
