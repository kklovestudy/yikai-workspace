"""日线中间缺口补取：按交易日历找出缺的日子，补上；确认来源也没有的（停牌）不反复请求。"""

from __future__ import annotations

import datetime as dt

import pandas as pd
from test_mkt import H, FakeHttp, _wait, app_client  # noqa: F401

from workbench.modules.mkt import gaps, pipeline, sources, timing


def test_find_gaps_by_calendar():
    # 2026-10-01～10-07 国庆休市；9/30、10/8 是交易日
    days = ["2026-09-28", "2026-09-29", "2026-10-08", "2026-10-09", "2026-10-13"]
    assert gaps.find("600519.SH", days, []) == [("2026-09-30", "2026-09-30"), ("2026-10-12", "2026-10-12")]
    assert gaps.find("600519.SH", days, [["2026-09-30", "2026-09-30"]]) == [("2026-10-12", "2026-10-12")]
    # 连续缺的合成一段，中间隔着周末和节假日也算连续
    assert gaps.find("600519.SH", ["2026-09-29", "2026-10-12"], []) == [("2026-09-30", "2026-10-09")]
    assert gaps.find("600519.SH", ["2026-09-29"], []) == [] and gaps.find("600519.SH", [], []) == []


def test_find_gaps_skips_years_without_calendar():
    """日历表没覆盖的年份分不清节假日，不判断缺口。"""
    assert gaps.find("600519.SH", ["2019-01-02", "2019-03-01"], []) == []


class GapHttp(FakeHttp):
    """东财日线按请求区间返回 have 里的日子；其他日线来源一律没有数据。"""

    def __init__(self, have, fail=()):
        super().__init__(fail)
        self.have, self.asked = have, []

    def get(self, url, params=None, headers=None, data=None, encoding=None):
        if "push2his" in url and "push2his" not in self.fail:
            iso = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:]}"
            a, b = iso(params["beg"]), iso(params["end"])
            self.asked.append((a, b))
            rows = [f'"{d},10,{10 + i},12,9,100,1000"' for i, d in enumerate(self.have) if a <= d <= b]
            return '{"data":{"klines":[' + ",".join(rows) + "]}}"
        if ("fqkline" in url or "getKLineData" in url) and not self.fail:
            return "null" if "getKLineData" in url else '{"data":{}}'
        return super().get(url, params, headers, data, encoding)


ALL = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"]


def _seed(c, days):
    store = c.app_.state.tasks.store()
    df = pd.DataFrame([{"code": "600519.SH", "date": d, "close": 1.0, "currency": "CNY", "source": "eastmoney"}
                       for d in days]).reindex(columns=pipeline.QUOTE_COLS)
    sv = store.begin("mkt.daily_quote")
    df.to_parquet(sv.path / "data.parquet", index=False)
    store.finalize(sv, rows=len(df))
    store.publish("mkt.daily_quote", sv.version)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH"]}, headers=H)
    return store


def _run(c, monkeypatch, http):
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    info = _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    assert info["status"] == "succeeded", info
    return info


def _days(store):
    return pd.read_parquet(store.current_path("mkt.daily_quote") / "data.parquet")["date"].tolist()


def test_fetch_fills_gap(app_client, monkeypatch):  # noqa: F811
    c = app_client
    store = _seed(c, ["2026-12-14", "2026-12-17", "2026-12-18"])
    http = GapHttp(ALL)
    info = _run(c, monkeypatch, http)
    assert _days(store) == ALL and "补回" in info["summary"]
    assert http.asked == [("2026-12-19", "2026-12-21"), ("2026-12-15", "2026-12-16")]


def test_suspension_is_asked_once(app_client, monkeypatch):  # noqa: F811
    c = app_client
    monkeypatch.setattr(pipeline, "now_cn", lambda: dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ))
    have = ["2026-12-01", "2026-12-02", "2026-12-07", *ALL[:2], *ALL[3:]]
    store = _seed(c, ["2026-12-01", "2026-12-02", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10",
                      "2026-12-11", *ALL[:2], *ALL[3:]])
    http = GapHttp(have)
    _run(c, monkeypatch, http)
    assert http.asked == [("2026-12-03", "2026-12-04"), ("2026-12-16", "2026-12-16")]
    man = store.info("mkt.daily_quote").manifest
    # 较早的确认是停牌，记下来；最近几天的可能只是来源还没更新，下次再问
    assert man.extra["no_bar"] == {"600519.SH": [["2026-12-03", "2026-12-04"]]}
    http.asked.clear()
    _run(c, monkeypatch, http)
    assert http.asked == [("2026-12-16", "2026-12-16")]


def test_gap_failure_is_visible_and_retried(app_client, monkeypatch):  # noqa: F811
    c = app_client
    store = _seed(c, ["2026-12-14", "2026-12-17", "2026-12-18", "2026-12-21"])
    info = _run(c, monkeypatch, GapHttp(ALL, fail={"push2his", "fqkline", "getKLineData"}))
    assert "中间缺" in info["summary"]
    st = c.get("/api/mkt/status").json()["datasets"]["mkt.daily_quote"]
    assert st["gaps"] == {"600519.SH": [["2026-12-15", "2026-12-16"]]} and st["failed"] == {}
    _run(c, monkeypatch, GapHttp(ALL))
    assert _days(store) == ALL
    assert c.get("/api/mkt/status").json()["datasets"]["mkt.daily_quote"]["gaps"] == {}
