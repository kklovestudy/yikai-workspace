"""AI 工具触发更新和查笔记库近期改动：单独开关默认关、只有两类任务、返回不带内容、只有一个写进程。样本全部自造。"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_assistant import ws  # noqa: F401  带工作区和一个小库的夹具
from test_kb import MARGINAL

from workbench import runtime
from workbench.datasets import SNAPSHOTS_DIR, DatasetStore
from workbench.env import load_env, save_env
from workbench.launcher import main, stop
from workbench.modules.assistant import scope, tools, update
from workbench.modules.assistant.scope import AssistantError
from workbench.modules.kb.pipeline import stamp_files
from workbench.server import create_app
from workbench.tasks import TaskBlocked, TaskDef

PORT, TOKEN = 18765, "t"


# ---------------------------------------------------------------- 开关
def test_update_switch_is_separate_and_off_by_default(ws, capsys):  # noqa: F811
    for fn in (update.start_update, update.update_status):
        with pytest.raises(AssistantError, match="没有开放"):
            fn()
    assert main(["assistant", "on"]) == 0  # 开放笔记和公告不顺带打开触发更新
    assert not scope.update_allowed()
    assert main(["assistant", "--update", "on"]) == 0
    assert scope.update_allowed() and scope.allowed() == {"notes", "filings"}
    assert "触发更新：开" in capsys.readouterr().out
    assert main(["assistant", "off"]) == 0  # 全部关闭连它一起关
    assert not scope.update_allowed() and scope.allowed() == set()


# ---------------------------------------------------------------- 触发
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(ws, monkeypatch):  # noqa: F811
    """真的监听本机端口的后端，任务换成假的，不联网。"""
    behave: dict[str, object] = {}
    gate = threading.Event()

    def task(name):
        def run(ctx):
            what = behave.get(name, "new")
            if what == "slow":
                gate.wait(20)
            elif what == "fail":
                raise TaskBlocked("行情与汇率都没有取到，保留上次数据", ["600001.SH：超时"])
            elif what == "crash":
                raise OSError(r"D:\secret\持仓.xlsx 打不开 600001.SH")
            elif what == "nothing":
                ctx.set_summary("没有变化 · 3 家公司")
                return
            sv = ctx.stage(f"demo.{name}")
            (sv.path / "a.txt").write_text("x", encoding="utf-8")
            if what == "doubt":
                ctx.finish(sv, warnings=["600001.SH 对不上"])
            else:
                ctx.finish(sv)
            ctx.set_summary("日线新增 0 行（3 只） · 1 只取数失败、保留旧数据：600001.SH")

        return run

    registry = {t: TaskDef(type=t, label=t, group=t, run=task(t.split(".")[0]))
                for t in ("kb.scan", "mkt.fetch")}
    port = _free_port()
    app = create_app(port=port, token=TOKEN, kb_watch=False, registry=registry)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    deadline = time.monotonic() + 20
    while not runtime.probe_health(port) and time.monotonic() < deadline:
        time.sleep(0.05)
    runtime.write_lock(port, TOKEN)
    scope.set_update(True)
    yield behave, gate
    gate.set()
    srv.should_exit = True
    th.join(20)


def _rows(res: dict) -> dict[str, dict]:
    return {r["target"]: r for r in res["data"]["results"]}


def test_start_update_reports_state_without_content(server):
    behave, _ = server
    behave["kb"] = "nothing"
    r = update.start_update()
    rows = _rows(r)
    assert list(rows) == ["notes", "market"]
    assert rows["notes"]["state"] == "no_new_data" and rows["notes"]["finished_at"]
    assert rows["market"]["state"] == "done"
    assert "个别证券没取到" in rows["market"]["note"] and "日线没有新增" in rows["market"]["note"]
    assert "600001" not in json.dumps(r, ensure_ascii=False)


@pytest.mark.parametrize(("how", "state", "note"), [
    ("fail", "failed", "行情与汇率都没有取到"),
    ("crash", "failed", "任务中心"),
    ("doubt", "awaiting_confirm", "确认"),
])
def test_start_update_failures_are_explained_safely(server, how, state, note):
    behave, _ = server
    behave["mkt"] = how
    r = update.start_update("market")
    row = _rows(r)["market"]
    assert row["state"] == state and note in row["note"]
    text = json.dumps(r, ensure_ascii=False)
    assert "600001" not in text and "secret" not in text


def test_start_update_returns_running_then_status_shows_result(server, monkeypatch):
    behave, gate = server
    behave["mkt"] = "slow"
    monkeypatch.setattr(update, "WAIT", 0.5)
    first = _rows(update.start_update("market"))["market"]
    assert first["state"] == "running" and first["finished_at"] is None
    again = _rows(update.start_update("market"))["market"]  # 不会跑第二份
    assert again["run_id"] == first["run_id"] and again["state"] == "running"
    gate.set()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        s = _rows(update.update_status())["market"]
        if s["state"] != "running":
            break
        time.sleep(0.1)
    assert s["state"] == "done" and s["run_id"] == first["run_id"] and s["last_success_at"]


def test_only_two_targets(server):
    with pytest.raises(AssistantError, match="只能是"):
        update.start_update("fin.update")
    assert {t for t, _ in update.TARGETS.values()} == {"kb.scan", "mkt.fetch"}


def test_status_when_workbench_closed_reads_history_and_starts_nothing(server, monkeypatch):
    update.start_update("notes")
    runtime.clear_lock()
    monkeypatch.setattr(update, "_spawn", lambda: pytest.fail("查状态不该启动工作台"))
    r = update.update_status()
    assert r["data"]["workbench_running"] is False
    rows = _rows(r)
    assert rows["notes"]["state"] == "done" and rows["market"]["state"] == "never"


def _register_vault(tmp_path: Path, port: int) -> None:
    from workbench.state import AppState
    from workbench.workspace import SourceDecl

    sources = {"obsidian:食饮": str(tmp_path / "食饮库")}
    save_env(load_env().model_copy(update={"sources": sources, "port": port}))
    AppState().add_source("obsidian:食饮", SourceDecl(label="食饮", kind="dir"), None)


def test_closed_workbench_is_started_headless_and_scans(ws, tmp_path):  # noqa: F811
    """真的拉起后台进程：扫描完成、锁里有它、再调一次复用同一个进程，最后能正常停掉。"""
    _register_vault(tmp_path, _free_port())
    scope.set_update(True)
    try:
        row = _rows(update.start_update("notes"))["notes"]
        assert row["state"] == "done", row
        first = runtime.read_lock()["pid"]
        assert _rows(update.start_update("notes"))["notes"]["state"] == "no_new_data"
        assert runtime.read_lock()["pid"] == first
        (tmp_path / "食饮库").rename(tmp_path / "删掉了")
        gone = _rows(update.start_update("notes"))["notes"]
        assert gone["state"] == "failed" and "没有可用的 Obsidian 库" in gone["note"]
    finally:
        assert stop() == 0


# ---------------------------------------------------------------- 只有一个写进程
def test_instance_lock_is_exclusive():
    first = runtime.acquire_instance_lock()
    assert first is not None and runtime.acquire_instance_lock() is None
    first.close()
    again = runtime.acquire_instance_lock()
    assert again is not None
    again.close()


# ---------------------------------------------------------------- 后台实例
def _until(cond, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_idle_exit(ws):  # noqa: F811
    quit_ = threading.Event()
    app = create_app(port=PORT, token=TOKEN, kb_watch=False, idle_exit=0.2, request_shutdown=quit_.set)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}"):
        assert _until(quit_.is_set)


def test_opening_the_workbench_replaces_the_headless_one(ws, tmp_path, monkeypatch):  # noqa: F811
    """后台实例可能随 AI 工具一起被结束，打开工作台时不能用它，要换成正常实例，且用回默认端口。"""
    port = _free_port()
    _register_vault(tmp_path, port)
    monkeypatch.setenv("WORKBENCH_NO_BROWSER", "1")
    scope.set_update(True)
    try:
        assert _rows(update.start_update("notes"))["notes"]["run_id"]
        hidden = runtime.read_lock()
        assert hidden["headless"] and hidden["port"] != port
        assert main(["start", "--no-browser"]) == 0
        shown = runtime.read_lock()
        assert shown["pid"] != hidden["pid"] and shown["port"] == port and "headless" not in shown
        assert not runtime.probe_health(hidden["port"])
        update.start_update("notes")  # 之后交给正常实例
        assert runtime.read_lock()["pid"] == shown["pid"]
    finally:
        assert stop() == 0


# ---------------------------------------------------------------- 笔记库近期改动
def _rescan(ws: Path, vault: Path) -> None:  # noqa: F811
    """用任务本身的写法重新扫描一次。"""
    from workbench.modules.kb.pipeline import kb_scan

    class Ctx:
        params: ClassVar[dict] = {}
        workspace = ws
        workspace_id = None
        store = DatasetStore(ws / SNAPSHOTS_DIR)

        def source_names(self, prefix=""):
            return ["obsidian:食饮"]

        def source_path(self, name):
            return vault

        def stage(self, ds):
            self._sv = self.store.begin(ds)
            return self._sv

        def finish(self, sv, **kw):
            self.store.finalize(sv, **kw)
            self.store.publish(sv.dataset_id, sv.version)

        def progress(self, *a): ...
        def log(self, *a): ...
        def set_summary(self, *a): ...
        def check_cancel(self): ...

    kb_scan(Ctx())


def _age(p: Path, days: int) -> None:
    t = time.time() - days * 86400
    os.utime(p, (t, t))


def test_note_updates_since(ws, tmp_path):  # noqa: F811
    scope.set_allowed({"notes"})
    vault = tmp_path / "食饮库"
    d = vault / "甲公司_600001.SH"
    for f in d.iterdir():
        _age(f, 30)
    _rescan(ws, vault)  # 第一次：只认修改时间
    r = tools.list_note_updates()
    assert r["data"]["total"] == 0 and r["data"]["scanned_at"]
    since = r["data"]["scanned_at"]

    time.sleep(1.1)
    (d / "边际变化.md").write_text(MARGINAL + "\n补一句\n", encoding="utf-8")
    new = vault / "乙公司_600002.SH"
    new.mkdir()
    (new / "公司主页.md").write_text("---\ntype: company\ncompany: 乙公司\n---\n", encoding="utf-8")
    _age(new / "公司主页.md", 30)  # 同步过来的文件带着旧时间，靠“这次扫描才看到”认出来
    _rescan(ws, vault)

    rows = {x["company"]: x for x in tools.list_note_updates(since)["data"]["rows"]}
    assert set(rows) == {"甲公司", "乙公司"}
    assert [f["file"] for f in rows["甲公司"]["files"]] == ["边际变化"]
    assert rows["甲公司"]["recent_changes"] and rows["乙公司"]["recent_changes"] == []
    assert tools.list_note_updates(tools.list_note_updates()["data"]["scanned_at"])["data"]["total"] == 0
    assert tools.list_note_updates("2000-01-01")["data"]["total"] == 2
    with pytest.raises(AssistantError, match="since"):
        tools.list_note_updates("昨天")


def test_note_updates_needs_notes_scope_and_a_new_scan(ws):  # noqa: F811
    with pytest.raises(AssistantError, match="没有开放"):
        tools.list_note_updates()
    scope.set_allowed({"notes"})
    with pytest.raises(AssistantError, match="重新扫描"):  # 夹具里的旧格式扫描结果没有文件时间
        tools.list_note_updates()


def test_stamp_files_keeps_unreadable_vault():
    old = [{"vault": "a", "folder": "f", "kind": "公司主页", "size": 1, "mtime_ns": 1, "seen_at": "x"}]
    assert stamp_files([], {"vaults": [{"lib": "a"}]}, old, ["a"], "now") == old


def test_deleted_vault_is_said_out_loud(ws, tmp_path):  # noqa: F811
    scope.set_allowed({"notes"})
    assert tools.list_ratings()["warnings"] == []
    (tmp_path / "食饮库").rename(tmp_path / "移走了")
    r = tools.list_ratings()
    assert r["data"]["total"] == 1 and "找不到" in r["warnings"][0]
    assert str(tmp_path) not in json.dumps(r["warnings"], ensure_ascii=False)
