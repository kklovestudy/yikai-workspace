"""行情源每日小样本交叉核对：同一天、两个来源比收盘价和 PE、PB；个别不符提示，多数不符停下等确认。"""

from __future__ import annotations

import datetime as dt
import re

import pandas as pd
import pytest
from test_mkt import FakeHttp, H, _wait, app_client, fx  # noqa: F401

from workbench.modules.mkt import pipeline, sources, xcheck
from workbench.modules.mkt.codes import parse


def test_sample_rotates_and_covers_everything():
    secs = [parse(f"{600000 + i}.SH") for i in range(20)] + [parse("0700.HK")]
    d = dt.date(2026, 12, 21)
    a = xcheck.sample(secs, d)
    assert len(a) == xcheck.SIZE and a == xcheck.sample(secs, d)  # 同一天重跑抽到同一批
    seen = {s.code for i in range(3) for s in xcheck.sample(secs, d + dt.timedelta(days=i))}
    assert len(seen) == 21
    assert xcheck.sample(secs[:3], d) == secs[:3]


def _snap(code, price=10.0, pe=20.0, pb=2.0, source="tencent", date="2026-12-21"):
    return sources.Snap(code, date, price, None, pe, pb, None, source, source == "eastmoney")


def _cmp(bar=("2026-12-21", 10.0, "eastmoney"), em=None, tx=None):
    c = "600519.SH"
    return {r["field"]: r for r in xcheck.compare(
        c, bar, em or _snap(c, source="eastmoney"), tx or _snap(c), "2026-12-21")}


def test_compare():
    r = _cmp()
    assert set(r) == {"收盘价", "PE-TTM", "PB-MRQ"} and all(x["ok"] for x in r.values())
    assert not _cmp(tx=_snap("600519.SH", price=10.1))["收盘价"]["ok"]
    assert _cmp(tx=_snap("600519.SH", pe=20.9))["PE-TTM"]["ok"]  # 两家财报更新时点不同，5% 以内算一致
    assert not _cmp(tx=_snap("600519.SH", pb=3.0))["PB-MRQ"]["ok"]


def test_compare_only_same_day_and_independent_sources():
    assert _cmp(tx=_snap("600519.SH", date="2026-12-18")) == {}  # 日期不同没法比
    assert "收盘价" not in _cmp(bar=("2026-12-18", 10.0, "eastmoney"))
    # 日线本来就来自腾讯：改和东财实时价比，不和自己比
    r = _cmp(bar=("2026-12-21", 10.5, "tencent"), tx=_snap("600519.SH", price=10.5))
    assert r["收盘价"]["other_source"] == "eastmoney" and not r["收盘价"]["ok"]
    # 亏损股 PE 为负、一方没有 PE：不比
    assert "PE-TTM" not in _cmp(tx=_snap("600519.SH", pe=-3.0)) and "PE-TTM" not in _cmp(tx=_snap("600519.SH", pe=None))


@pytest.mark.parametrize(
    ("bad", "total", "level"), [(0, 8, "ok"), (1, 8, "warn"), (4, 8, "stop"), (3, 3, "stop"), (2, 2, "warn"), (0, 0, "none")])
def test_verdict(bad, total, level):
    rows = [{"code": f"{i}", "field": "收盘价", "main": 10.0, "main_source": "eastmoney", "other": 9.0,
             "other_source": "tencent", "ok": i >= bad} for i in range(total)]
    assert xcheck.verdict(rows)["level"] == level


class XHttp(FakeHttp):
    """四只 A 股；腾讯实时价可以整体乘一个系数，模拟某个来源口径变了。"""

    CODES = ("600001", "600002", "600003", "600004")
    scale = 1.0

    def get(self, url, params=None, headers=None, data=None, encoding=None):
        if "push2his" in url:
            return '{"data":{"klines":["2026-12-18,10,10,10,10,1,1","2026-12-21,10,10,10,10,1,1"]}}'
        if "ulist" in url:
            ts = int(dt.datetime(2026, 12, 21, 7, 0, tzinfo=dt.UTC).timestamp())
            return '{"data":{"diff":[' + ",".join(
                f'{{"f2":10,"f12":"{c}","f13":1,"f18":10,"f20":1e10,"f23":2,"f115":20,"f124":{ts}}}'
                for c in self.CODES) + "]}}"
        if "qt.gtimg" in url and "qt.gtimg" not in self.fail:
            one = re.search(r'v_sh600519="([^"]*)"', fx("tencent_quote.txt")).group(1).split("~")
            one[3], one[39], one[46] = str(10 * self.scale), "20", "2"
            return ";".join(f'v_sh{c}="{"~".join(one)}"' for c in self.CODES)
        return super().get(url, params, headers, data, encoding)


def _run(c, monkeypatch, http):
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    c.put("/api/mkt/settings", json={"watchlist": list(XHttp.CODES)}, headers=H)
    return _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])


def test_fetch_records_check(app_client, monkeypatch):  # noqa: F811
    c = app_client
    info = _run(c, monkeypatch, XHttp())
    assert info["status"] == "succeeded", info
    x = c.get("/api/mkt/status").json()["xcheck"]
    assert x["level"] == "ok" and x["date"] == "2026-12-21" and x["codes"] == 4 and x["bad"] == []
    df = pd.read_parquet(c.app_.state.tasks.store().current_path("mkt.xcheck") / "data.parquet")
    assert len(df) == 12


def test_systematic_mismatch_waits_for_confirmation(app_client, monkeypatch):  # noqa: F811
    c = app_client
    http = XHttp()
    http.scale = 0.9
    info = _run(c, monkeypatch, http)
    assert info["status"] == "awaiting_confirm" and "交叉核对" in info["warnings"][0]
    assert c.app_.state.tasks.store().current_version("mkt.daily_quote") is None  # 没确认前不生效


def test_check_source_down_is_not_silent(app_client, monkeypatch):  # noqa: F811
    c = app_client
    info = _run(c, monkeypatch, XHttp(fail={"qt.gtimg"}))
    assert info["status"] == "succeeded" and "没有做交叉核对" in info["summary"]
    assert c.get("/api/mkt/status").json()["xcheck"] is None


def test_home_shows_mismatch(app_client):  # noqa: F811
    c = app_client
    store = c.app_.state.tasks.store()
    sv = store.begin("mkt.xcheck")
    pd.DataFrame([{"date": "2026-12-21", "code": "600001.SH", "field": "收盘价", "main": 10.0, "main_source": "eastmoney",
                   "other": 9.0, "other_source": "tencent", "diff": -0.1, "ok": False}]).to_parquet(
        sv.path / "data.parquet", index=False)
    store.finalize(sv, rows=1)
    store.publish("mkt.xcheck", sv.version)
    it = {x["key"]: x for x in c.get("/api/home/brief").json()["freshness"]}["mkt_xcheck"]
    assert it["status"] == "stale" and "600001.SH" in it["note"]
