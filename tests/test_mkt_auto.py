"""每天自动更新行情和汇率：汇率取不到要补取，停更和失败原因要在首页看得见。"""

import datetime as dt

from test_mkt import FakeHttp, H, OneFails, _tick, _wait, app_client  # noqa: F401
from test_xcheck import XHttp

from workbench import freshness as fr
from workbench.modules.mkt import pipeline, schedule, sources, timing

FRI = dt.datetime(2026, 12, 18, 17, 0, tzinfo=timing.TZ)
MON = dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ)


def _scheduler(c, monkeypatch, http):
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    monkeypatch.setattr(schedule, "RETRY_AFTER", 0.0)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "0700.HK"]}, headers=H)
    return schedule.MktScheduler(c.app_.state.wb, c.app_.state.tasks)


def _extra(c):
    return c.app_.state.tasks.store().info("mkt.daily_quote").manifest.extra


def _at(monkeypatch, when):
    monkeypatch.setattr(fr, "now_cn", lambda: when)


def _item(c, key):
    return {x["key"]: x for x in c.get("/api/home/brief").json()["freshness"]}[key]


def test_scheduler_refetches_fx_when_mid_rate_failed(app_client, monkeypatch):  # noqa: F811
    http = FakeHttp(fail={"chinamoney", "sinajs"})
    sch = _scheduler(app_client, monkeypatch, http)
    assert _tick(app_client, sch, MON) == "started"
    assert "中间价取数失败" in _extra(app_client)["fx_failed"]
    http.fail = set()
    assert _tick(app_client, sch, MON) == "started"  # 行情齐了，汇率还欠着
    assert not _extra(app_client)["fx_failed"]
    assert _tick(app_client, sch, MON) == "up-to-date"


def test_pull_without_fx_keeps_fx_mark(app_client, monkeypatch):  # noqa: F811
    c = app_client
    sch = _scheduler(c, monkeypatch, FakeHttp(fail={"chinamoney", "sinajs"}))
    assert _tick(c, sch, MON) == "started"
    run = c.post("/api/tasks/mkt.fetch/run", json={"params": {"codes": "600519.SH", "fx": "0"}},
                 headers=H).json()
    assert _wait(c, run["id"])["status"] == "succeeded"
    assert "中间价取数失败" in _extra(c)["fx_failed"]


def test_scheduler_tries_again_the_next_day(app_client, monkeypatch):  # noqa: F811
    """周五三次都没取全，周末不能一直干等到下周一收盘。"""
    sch = _scheduler(app_client, monkeypatch, OneFails())
    got = [_tick(app_client, sch, FRI) for _ in range(4)]
    assert got == ["started"] * 3 + ["waiting"]
    assert _tick(app_client, sch, FRI + dt.timedelta(days=1)) == "started"


def test_home_shows_stale_fx(app_client, monkeypatch):  # noqa: F811
    c = app_client
    _tick(c, _scheduler(c, monkeypatch, FakeHttp()), MON)
    _at(monkeypatch, MON)
    assert _item(c, "mkt_fx")["status"] == "ok"
    _at(monkeypatch, MON + dt.timedelta(days=1))
    fx = _item(c, "mkt_fx")
    assert fx["status"] == "stale" and fx["latest"] == "2026-12-21" and fx["expected"] == "2026-12-22"
    assert fx["level"] == "warn"


def test_home_says_why_after_failed_fetch(app_client, monkeypatch):  # noqa: F811
    c = app_client
    http = FakeHttp()
    sch = _scheduler(c, monkeypatch, http)
    _tick(c, sch, MON)
    http.fail = {"push2his", "fqkline", "getKLineData", "ulist", "qt.gtimg", "chinamoney", "sinajs",
                 "datacenter"}
    monkeypatch.setattr(pipeline, "now_cn", lambda: MON + dt.timedelta(days=1))
    _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    _at(monkeypatch, MON + dt.timedelta(days=1))
    for key in ("mkt_A", "mkt_HK", "mkt_fx"):
        assert "最近一次取数没成功" in _item(c, key)["note"], key


def test_home_says_fetch_is_waiting_for_confirmation(app_client, monkeypatch):  # noqa: F811
    c = app_client
    http = XHttp()
    http.scale = 0.9
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(FakeHttp()))
    c.put("/api/mkt/settings", json={"watchlist": list(XHttp.CODES)}, headers=H)

    def run():
        rid = c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"]
        _wait(c, rid)

    run()
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    run()  # 第二次和另一家对不上，停下等确认
    _at(monkeypatch, MON + dt.timedelta(days=1))
    assert "到任务中心确认" in _item(c, "mkt_A")["note"]