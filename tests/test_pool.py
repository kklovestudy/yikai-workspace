"""统一股票池：工作区 mkt.watchlist 是唯一可编辑的自选清单，加减都改它；给别的程序用的 CSV 从它生成。"""

from __future__ import annotations

import csv

import pandas as pd
import pytest
from test_mkt import H, _wait, app_client  # noqa: F401


def _publish(store, ds, rows):
    sv = store.begin(ds)
    pd.DataFrame(rows).to_parquet(sv.path / "data.parquet", index=False)
    store.finalize(sv, rows=len(rows))
    store.publish(ds, sv.version)


def _seed(c):
    store = c.app_.state.tasks.store()
    _publish(store, "kb.company_profile", [
        {"code": "600600.SH", "company": "甲公司", "company_id": "600600.SH", "coverage_level": "L1"},
        {"code": "000001.SZ", "company": "乙公司", "company_id": "000001.SZ", "coverage_level": "L3"}])
    _publish(store, "ref.security_master", [
        {"code": "600600.SH", "name": "甲", "company_id": "600600.SH", "hk_code": "0168.HK"},
        {"code": "0168.HK", "name": "甲", "company_id": "600600.SH", "hk_code": "0168.HK"},
        {"code": "600519.SH", "name": "丙", "company_id": "600519.SH", "hk_code": ""}])
    return store


def _csv(c):
    p = c.app_.state.wb.current_workspace()[0] / "config" / "pools" / "股票池.csv"
    with open(p, encoding="utf-8-sig", newline="") as f:
        return {r["code"]: r for r in csv.DictReader(f)}


def test_add_and_remove_keep_other_settings(app_client):  # noqa: F811
    c = app_client
    c.put("/api/mkt/settings", json={"watchlist": ["000333.SZ"], "auto": False, "backfill_years": 5}, headers=H)
    r = c.put("/api/pool/watchlist/sh600519", headers=H)
    assert r.status_code == 200 and r.json() == {"code": "600519.SH", "watched": True}
    c.put("/api/pool/watchlist/600519.SH", headers=H)  # 重复加不出两条
    s = c.get("/api/mkt/settings").json()
    assert s["watchlist"] == ["000333.SZ", "600519.SH"] and s["auto"] is False and s["backfill_years"] == 5
    assert c.get("/api/stocks/600519.SH/quote").json()["watched"] is True
    assert c.delete("/api/pool/watchlist/600519.SH", headers=H).json()["watched"] is False
    assert c.get("/api/mkt/settings").json()["watchlist"] == ["000333.SZ"]
    assert c.get("/api/stocks/600519.SH/quote").json()["watched"] is False
    assert c.put("/api/pool/watchlist/abc", headers=H).status_code == 422
    assert c.put("/api/pool/watchlist/600519.SH").status_code == 403  # 没有启动令牌


def test_pool_lists_names_and_levels(app_client):  # noqa: F811
    c = app_client
    _seed(c)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "600600.SH"]}, headers=H)
    rows = {r["code"]: r for r in c.get("/api/pool").json()["rows"]}
    assert set(rows) == {"600519.SH", "600600.SH", "0168.HK"}  # L3 不在取数范围
    assert rows["600600.SH"] == {"code": "600600.SH", "name": "甲", "market": "A", "watchlist": True, "coverage": True,
                                 "coverage_level": "L1"}
    assert rows["0168.HK"]["coverage_level"] == "L1" and rows["0168.HK"]["watchlist"] is False
    assert rows["600519.SH"]["coverage"] is False and rows["600519.SH"]["coverage_level"] == ""


def test_csv_follows_every_change(app_client):  # noqa: F811
    c = app_client
    _seed(c)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH"]}, headers=H)
    assert set(_csv(c)) == {"600519.SH", "600600.SH", "0168.HK"}
    c.delete("/api/pool/watchlist/600519.SH", headers=H)
    assert set(_csv(c)) == {"600600.SH", "0168.HK"}
    # 覆盖公司变了：下一次任务收尾时更新
    store = c.app_.state.tasks.store()
    _publish(store, "kb.company_profile",
             [{"code": "000001.SZ", "company": "乙公司", "company_id": "000001.SZ", "coverage_level": "L1"}])
    _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    got = _csv(c)
    assert set(got) == {"000001.SZ"} and got["000001.SZ"]["name"] == "乙公司"


def test_csv_not_shrunk_when_coverage_unreadable(app_client):  # noqa: F811
    c = app_client
    store = _seed(c)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH"]}, headers=H)
    before = _csv(c)
    (store.current_path("kb.company_profile") / "data.parquet").write_bytes(b"broken")
    r = c.put("/api/pool/watchlist/000333.SZ", headers=H)
    assert r.status_code == 200 and "000333.SZ" in c.get("/api/mkt/settings").json()["watchlist"]
    assert _csv(c) == before  # 覆盖池读不出：不写出一份缺公司的清单
    assert c.get("/api/pool").status_code == 409


@pytest.mark.parametrize("broken", ["history", "pool"])
def test_after_steps_do_not_block_each_other(app_client, monkeypatch, broken):  # noqa: F811
    from workbench.modules.kb import history
    from workbench.modules.mkt import pool

    c, done = app_client, []

    def boom(*a):
        raise OSError("盘满")

    empty = pd.DataFrame()
    monkeypatch.setattr(history, "build", boom if broken == "history" else lambda *a: done.append("history") or empty)
    monkeypatch.setattr(pool, "export", boom if broken == "pool" else lambda *a: done.append("pool"))
    c.put("/api/mkt/settings", json={"watchlist": []}, headers=H)
    done.clear()
    info = _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    assert info["status"] == "succeeded" and done == [{"history": "pool", "pool": "history"}[broken]]
