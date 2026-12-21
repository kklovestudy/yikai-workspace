"""每日评级快照（技术设计 6.9）：扫描、取数、读取财务结果成功后，把当天的评级表另存一份，长期保留。"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_kb import MARGINAL, PROFILE, _write

from workbench.modules.kb import history
from workbench.server import create_app

PORT = 18795
TOKEN = "h" * 32
H = {"X-Workbench-Token": TOKEN}


def _wait(c: TestClient, rid: str) -> dict:
    for _ in range(200):
        info = c.get(f"/api/tasks/runs/{rid}").json()
        if info["status"] not in ("queued", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("任务超时")


@pytest.fixture
def app(tmp_path: Path, monkeypatch):
    vault = tmp_path / "库"
    _write(vault / "甲公司_600001.SH" / "公司主页.md", PROFILE)
    _write(vault / "甲公司_600001.SH" / "边际变化.md", MARGINAL)
    monkeypatch.setattr(history, "today", lambda: dt.date(2026, 12, 21))
    with TestClient(create_app(port=PORT, token=TOKEN, kb_watch=False), base_url=f"http://127.0.0.1:{PORT}") as c:
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H)
        c.post("/api/wizard/obsidian", json={"name": "食饮", "path": str(vault)}, headers=H)
        c.vault = vault
        c.folder = tmp_path / "ws" / "history" / "ratings"
        c.store = c.app.state.tasks.store()
        c.scan = lambda: _wait(c, c.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=H).json()["id"])
        yield c


def _publish(store, ds, df, name="data.parquet", meta=None):
    sv = store.begin(ds)
    if df is not None:
        df.to_parquet(sv.path / name, index=False)
    if meta is not None:
        (sv.path / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    store.finalize(sv)
    store.publish(ds, sv.version)


def _read(p: Path) -> pd.DataFrame:
    return pd.read_csv(p, dtype={"code": str})


def test_scan_saves_daily_snapshot_with_price_and_consensus(app):
    _publish(app.store, "mkt.daily_quote", pd.DataFrame(
        [{"code": "600001.SH", "date": "2026-12-18", "close": 25.0, "source": "eastmoney", "currency": "CNY"}]))
    _publish(app.store, "fin.stock_main", pd.DataFrame(
        [{"code": "600001.SH", "market_cap": 500.0, "PB": 2.0, "动态PE": 15.0, "E1": 30.0, "E2": 35.0, "E3": 40.0}]))
    _publish(app.store, "fin.meta", None, meta={
        "数据日期": {"行情快照日": "2026-12-18", "一致预期日期": "2026-12-17"}, "E1~E3年份": [2026, 2027, 2028]})
    info = app.scan()
    assert info["status"] == "succeeded"
    assert [p.name for p in app.folder.glob("*.csv")] == ["2026-12-21.csv"]
    r = _read(app.folder / "2026-12-21.csv").iloc[0]
    assert (r["date"], r["code"], r["rating"], r["target_mid"]) == ("2026-12-21", "600001.SH", "Hold", 32.5)
    assert r["price"] == 25.0 and r["price_date"] == "2026-12-18" and r["upside"] == pytest.approx(0.3)
    assert (r["E1"], r["E3"], r["E1_year"]) == (30.0, 40.0, 2026)
    assert r["consensus_date"] == "2026-12-17" and r["fin_price_date"] == "2026-12-18"
    # 数据授权内容不进工作区的 Git
    assert (app.folder.parent / ".gitignore").read_text(encoding="utf-8").strip() == "*"


def test_same_day_overwrites_and_next_day_adds(app, monkeypatch):
    app.scan()
    p = app.vault / "甲公司_600001.SH" / "公司主页.md"
    p.write_text(PROFILE.replace("target_price: 30–35", "target_price: 40"), encoding="utf-8")
    app.scan()
    assert list(_read(app.folder / "2026-12-21.csv")["target_mid"]) == [40.0]
    # 第二天库没有变化：照样留一份，前一天的不动
    monkeypatch.setattr(history, "today", lambda: dt.date(2026, 12, 22))
    assert app.scan()["summary"].startswith("没有变化")
    assert sorted(p.name for p in app.folder.glob("*.csv")) == ["2026-12-21.csv", "2026-12-22.csv"]


def test_snapshot_survives_dataset_pruning(app, monkeypatch):
    """数据集只留 3 个版本，快照不受影响。"""
    for d in range(1, 7):
        monkeypatch.setattr(history, "today", lambda d=d: dt.date(2026, 12, d))
        _wait(app, app.post("/api/tasks/kb.scan/run", json={"params": {"full": "1"}}, headers=H).json()["id"])
    assert len(app.store.versions("kb.company_profile")) == 3
    assert len(list(app.folder.glob("*.csv"))) == 6


def test_snapshot_failure_does_not_fail_task(app, monkeypatch):
    def bad(*a, **kw):
        raise OSError("磁盘满")

    monkeypatch.setattr(history, "atomic_write_text", bad)
    info = app.scan()
    assert info["status"] == "succeeded"
    lines = app.get(f"/api/tasks/runs/{info['id']}/log").json()
    assert "磁盘满" in json.dumps(lines, ensure_ascii=False)


def test_no_ratings_no_file(app):
    history.capture(_Ctx(app))
    assert not app.folder.exists()


class _Ctx:
    def __init__(self, app):
        self.store = app.store
        self.workspace = app.folder.parents[1]

    def source_path(self, name):
        return None

    def log(self, text, level="info"):
        pass


@pytest.mark.parametrize("task", ["kb.scan", "mkt.fetch", "fin.import"])
def test_tasks_that_change_ratings_capture(task):
    from workbench.tasks.builtin import REGISTRY

    assert REGISTRY[task].after is history.capture
