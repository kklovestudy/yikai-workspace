"""并发竞态（配置、股票池、迁移、数据库自动比对）和几处热路径的重复读取。"""

from __future__ import annotations

import shutil
import threading
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_kb import MARGINAL, PROFILE, _wait, _write, vault  # noqa: F401

from workbench.datasets.routed import RoutedStore
from workbench.datasets.store import MANIFEST, DatasetStore

PORT = 18812
TOKEN = "r" * 32
H = {"X-Workbench-Token": TOKEN}
QUOTE = "mkt.daily_quote"


def _publish(store: DatasetStore, ds: str, df: pd.DataFrame) -> str:
    sv = store.begin(ds)
    df.to_parquet(sv.path / "data.parquet", index=False)
    store.finalize(sv, rows=len(df))
    store.publish(ds, sv.version)
    return sv.version


# ---------------------------------------------------------------- mkt.* 迁移
def _stores(tmp_path: Path) -> tuple[DatasetStore, DatasetStore]:
    shared = DatasetStore(tmp_path / "ws" / "snapshots")
    _publish(shared, QUOTE, pd.DataFrame({"code": ["600519.SH"], "close": [1.0]}))
    return shared, DatasetStore(tmp_path / "env" / "snapshots")


def test_reader_waits_for_migration_to_finish(tmp_path, monkeypatch):
    shared, local = _stores(tmp_path)
    store = RoutedStore(shared, local)
    real, copying, release = shutil.copytree, threading.Event(), threading.Event()

    def slow(*a, **kw):
        copying.set()
        release.wait(2)
        return real(*a, **kw)

    monkeypatch.setattr(shutil, "copytree", slow)
    seen: list = []
    first = threading.Thread(target=store.current_version, args=(QUOTE,))
    second = threading.Thread(target=lambda: seen.append(store.current_version(QUOTE)))
    first.start()
    assert copying.wait(2)
    second.start()
    second.join(0.3)
    release.set()
    first.join(5)
    second.join(5)
    assert seen == [shared.current_version(QUOTE)]  # 不能在复制到一半时读到“没有数据”


def test_interrupted_migration_is_redone(tmp_path, monkeypatch):
    shared, local = _stores(tmp_path)
    real = shutil.copytree

    def half(src, dst, *a, **kw):
        Path(dst).mkdir(parents=True)
        shutil.copy(Path(src) / MANIFEST, Path(dst) / MANIFEST)
        raise KeyboardInterrupt  # 复制到一半进程没了：清单在，数据不全

    monkeypatch.setattr(shutil, "copytree", half)
    with pytest.raises(KeyboardInterrupt):
        RoutedStore(shared, local).current_version(QUOTE)
    assert local.versions(QUOTE) == []  # 半份不能算一个版本
    monkeypatch.setattr(shutil, "copytree", real)
    again = RoutedStore(shared, local)
    assert again.current_version(QUOTE) == shared.current_version(QUOTE)
    assert (again.current_path(QUOTE) / "data.parquet").is_file()
    assert [p.name for p in (local.root / QUOTE).iterdir() if p.name.endswith(".tmp")] == []


# ---------------------------------------------------------------- 配置和股票池
@pytest.fixture
def app(tmp_path, monkeypatch):
    from workbench.server import create_app

    monkeypatch.setenv("WORKBENCH_HOME", str(tmp_path / "home"))
    a = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(a, base_url=f"http://127.0.0.1:{PORT}") as c:
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H)
        c.state = a.state.wb
        c.ws = tmp_path / "ws"
        yield c


@pytest.mark.parametrize("call", [
    lambda c: c.put("/api/workspace", json={"name": "改名"}, headers=H),
    lambda c: c.put("/api/mkt/settings", json={"watchlist": ["600519.SH"]}, headers=H),
])
def test_settings_save_does_not_undo_a_concurrent_change(app, monkeypatch, call):
    """保存设置读到旧配置之后、写回之前，别处新增了一个数据源：不能被盖掉。"""
    from workbench import workspace
    from workbench.workspace import SourceDecl

    real, saving, release = app.state.update_workspace, threading.Event(), threading.Event()

    def slow(cfg):
        if not saving.is_set():
            saving.set()
            release.wait(2)
        real(cfg)

    monkeypatch.setattr(app.state, "update_workspace", slow)
    a = threading.Thread(target=call, args=(app,))
    b = threading.Thread(target=app.state.add_source, args=("obsidian:新库", SourceDecl(label="新库", kind="dir"), None))
    a.start()
    assert saving.wait(2)
    b.start()
    b.join(0.3)
    release.set()
    a.join(5)
    b.join(5)
    assert "obsidian:新库" in workspace.load_workspace(app.ws).sources


def test_pool_export_keeps_the_newest_list(app, monkeypatch):
    from workbench.modules.mkt import pool

    store = app.app.state.tasks.store()
    app.state.edit_watchlist("600519.SH", True)
    real, built, release = pool.members, threading.Event(), threading.Event()

    def slow(*a):
        out = real(*a)
        if threading.current_thread().name == "old":
            built.set()
            release.wait(2)
        return out

    monkeypatch.setattr(pool, "members", slow)
    old = threading.Thread(target=pool.export, args=(store, app.ws), name="old")
    old.start()
    assert built.wait(2)
    app.state.edit_watchlist("000001.SZ", True)
    new = threading.Thread(target=pool.export, args=(store, app.ws), name="new")
    new.start()
    new.join(0.3)
    release.set()
    old.join(5)
    new.join(5)
    assert "000001.SZ" in (app.ws / pool.FILE).read_text(encoding="utf-8-sig")


def test_pool_reads_each_snapshot_once(app, monkeypatch):
    from workbench.modules.mkt import pool

    store = app.app.state.tasks.store()
    _publish(store.shared, "kb.company_profile", pd.DataFrame(
        [{"company": "甲", "code": "600001.SH", "company_id": "600001.SH", "coverage_level": "L1"}]))
    _publish(store.shared, "ref.security_master", pd.DataFrame(
        [{"code": "600001.SH", "name": "甲公司", "company_id": "600001.SH", "hk_code": ""}]))
    reads: list[str] = []
    real = pd.read_parquet
    monkeypatch.setattr(pd, "read_parquet", lambda p, *a, **kw: (reads.append(str(p)), real(p, *a, **kw))[1])
    first = pool.members(store, app.ws)
    assert pool.members(store, app.ws) == first and first[0]["name"] == "甲公司"
    assert len(reads) == len(set(reads)) == 2


# ---------------------------------------------------------------- 数据库自动比对
@pytest.mark.parametrize("task", ["fin.update", "fin.build", "fin.import", "fin.chip", "fin.pbroe", "fin.params"])
def test_db_watch_waits_for_every_task_that_writes_the_database(task, tmp_path):
    from workbench.modules.wb.watch import DbWatcher

    class State:
        def current_workspace(self):
            return (tmp_path, "w")

        def source_usable(self, _):
            return True

    class Tasks:
        def _active_run(self, t):
            return object() if t == task else None

    assert DbWatcher(State(), Tasks()).check_once() == "busy"


# ---------------------------------------------------------------- 知识库接口
@pytest.fixture
def kb_app(app, vault, tmp_path):  # noqa: F811
    _write(vault / "己公司_300001.SZ" / "公司主页.md", PROFILE.replace("600001.SH", "300001.SZ").replace("甲公司", "己公司"))
    _write(vault / "己公司_300001.SZ" / "边际变化.md", MARGINAL)
    app.post("/api/wizard/obsidian", json={"name": "食饮", "path": str(vault)}, headers=H)
    assert _wait(app, app.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=H).json()["id"])["status"] == "succeeded"
    return app


def test_company_page_only_prices_that_company(kb_app, monkeypatch):
    from workbench.modules.mkt import currency

    calls: list = []
    real = currency.upside
    monkeypatch.setattr(currency, "upside", lambda *a: (calls.append(a), real(*a))[1])
    assert len(kb_app.get("/api/kb/company/600001.SH").json()["profiles"]) == 1
    assert len(calls) == 1
    calls.clear()
    assert len(kb_app.get("/api/kb/ratings").json()["rows"]) > 1 and len(calls) > 1


def test_pb_percentiles_share_one_database_instance(kb_app, tmp_path, monkeypatch):
    duckdb = pytest.importorskip("duckdb")
    from workbench.modules.fin import valuation

    db = tmp_path / "finance.duckdb"
    duckdb.connect(str(db)).close()
    monkeypatch.setattr(kb_app.state, "source_path", lambda name: db if name == "finance_db" else None)
    events: list[str] = []
    real = duckdb.connect

    class Con:
        def __init__(self, *a, **kw):
            self.con = real(*a, **kw)
            events.append("open")

        def close(self):
            events.append("close")
            self.con.close()

        def __getattr__(self, name):
            return getattr(self.con, name)

    monkeypatch.setattr(duckdb, "connect", Con)
    monkeypatch.setattr(valuation, "_cache", {})
    assert kb_app.get("/api/kb/ratings/pb").status_code == 200
    # 最先打开的最后关：逐只查询期间库一直开着，不用每只重新载入一遍
    assert events[:2] == ["open", "open"] and events[-2:] == ["close", "close"]
    assert events.count("open") == events.count("close")


