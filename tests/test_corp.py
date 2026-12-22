"""除权事件与目标价折算：接口样本用 2026-12-22 在主力机上实测的公开原文，价格也是当天核对过的公开收盘价。"""

from __future__ import annotations

import json

import pandas as pd
import pytest
from test_mkt import H, _wait, app_client, fx  # noqa: F401

from workbench.modules.mkt import corp, sources
from workbench.modules.mkt.codes import parse


# ---------------------------------------------------------------- 解析
def test_parse_a_bonus():
    got = sources.parse_em_bonus(fx("em_bonus.json"))
    assert len(got) == 3  # 没有除权日的预案不算
    b = next(x for x in got if x.ex_date == "2025-07-29")
    assert (b.code, b.share_ratio, b.cash) == ("002594.SZ", 2.0, pytest.approx(3.974))
    m = next(x for x in got if x.code == "600519.SH")
    assert (m.share_ratio, m.cash, m.kind) == (0.0, 25.6, "分红送转")


def test_parse_a_allotment_uses_actual_subscription():
    (a,) = sources.parse_em_allot(fx("em_allot.json"))
    assert (a.code, a.ex_date, a.kind, a.rights_price) == ("300176.SZ", "2026-08-21", "配股", 3.36)
    assert a.share_ratio == pytest.approx(144173119 / 387280800)  # 除权按实际认购，不按 10 配 4
    assert "10配4" in a.text


def test_parse_hk():
    got = {(x.code, x.ex_date): x for x in sources.parse_em_hk_div(fx("em_hk_div.json"))}
    assert got["1211.HK", "2025-06-10"].share_ratio == 2.0  # 除权日是 6 月，不是派送日 7 月
    assert got["0700.HK", "2026-05-15"].share_ratio == 0.0
    assert len(got) == 3


@pytest.mark.parametrize(
    ("text", "ratio"),
    [
        ("每10股转20股", 2.0),
        ("每股派港币0.33元,每10股派送1股", 0.1),
        ("每股派人民币0.3元(相当于港币0.346472元),每2股派送3股", 1.5),
        ("每1股派送2股", 2.0),
        ("每股派港币0.35元(可选择以股代息),每10股派送1股", 0.1),
        # 分派别家公司的股份、信托单位、认股权证：自己的股数不变，和现金分红一样处理
        ("每172股分派1股Maynilad股份", 0.0),
        ("每持有1000股股份获分派越秀房地产投资信托基金122个基金单位", 0.0),
        ("每持有15股鹰君股份获分派1股LHI合订单位", 0.0),
        ("每持有4股股份获发1股港澳文旅股份", 0.0),
        ("每5股派送1份红利认股权证", 0.0),
        # 读不懂的写法不猜
        ("每1股拆细为5股", None),
        ("每10股合并为1股", None),
        ("送红股,比例另行公布", None),
    ],
)
def test_hk_share_ratio(text, ratio):
    got = sources.hk_share_ratio(text)
    assert got is None if ratio is None else got == pytest.approx(ratio)


# ---------------------------------------------------------------- 取数
class CorpHttp:
    def __init__(self, fail=(), pages=None):
        self.fail, self.calls, self.pages = set(fail), [], pages or {}

    def get(self, url, params=None, headers=None, data=None, encoding=None):
        rn = (params or {})["reportName"]
        self.calls.append((rn, params["filter"], params["pageNumber"]))
        if rn in self.fail:
            raise sources.SourceError("挂了")
        if rn in self.pages:
            return self.pages[rn][int(params["pageNumber"]) - 1]
        return fx({"RPT_SHAREBONUS_DET": "em_bonus.json", "RPT_IPO_ALLOTMENT": "em_empty.json",
                   "RPT_HKF10_MAIN_DIVBASIC": "em_hk_div.json"}[rn])


def test_corp_actions_fetch_and_partial_failure():
    secs = [parse(c) for c in ("600519.SH", "002594.SZ", "1211.HK")]
    http = CorpHttp()
    got, failed = sources.Sources(http).corp_actions(secs)
    assert not failed and {a.code for a in got} == {"600519.SH", "002594.SZ", "1211.HK"}  # 没要的 0700 不带进来
    assert any('"01211.HK"' in f for _, f, _ in http.calls)
    # 配股表失败：A 股这批整体算没核对到，港股照常
    got, failed = sources.Sources(CorpHttp(fail={"RPT_IPO_ALLOTMENT"})).corp_actions(secs)
    assert set(failed) == {"600519.SH", "002594.SZ"} and {a.code for a in got} == {"1211.HK"}


def test_corp_actions_reads_all_pages_and_rejects_errors():
    doc = json.loads(fx("em_bonus.json"))
    p1, p2 = json.loads(json.dumps(doc)), json.loads(json.dumps(doc))
    p1["result"].update(pages=2, data=doc["result"]["data"][:1])
    p2["result"].update(pages=2, data=doc["result"]["data"][1:])
    secs = [parse("600519.SH"), parse("002594.SZ")]
    pages = {"RPT_SHAREBONUS_DET": [json.dumps(p1), json.dumps(p2)]}
    got, failed = sources.Sources(CorpHttp(pages=pages)).corp_actions(secs)
    assert len(got) == 3 and not failed
    bad = json.dumps({"result": None, "success": False, "message": "报表配置不存在", "code": 9501})
    _, failed = sources.Sources(CorpHttp(pages={"RPT_SHAREBONUS_DET": [bad]})).corp_actions(secs)
    assert "报表配置不存在" in failed["600519.SH"]


# ---------------------------------------------------------------- 折算
def _act(code, ex, ratio, cash=0.0, kind="分红送转", rp=None, text="方案"):
    return {"code": code, "ex_date": ex, "kind": kind, "share_ratio": ratio, "cash": cash, "rights_price": rp,
            "text": text, "source": "eastmoney"}


BYD = _act("002594.SZ", "2025-07-29", 2.0, 3.974, text="10送8股转12股派39.74元")
BYD_PX = [("2025-07-25", 337.93), ("2025-07-28", 337.0), ("2025-07-29", 111.42), ("2025-07-30", 108.7)]


def test_adjust_bonus():
    a = corp.adjust("002594.SZ", [BYD], BYD_PX, "2025-05-01", "2025-07-30")
    assert a.factor == pytest.approx(3.0) and not a.blocked
    assert "2025-07-29" in a.note and "10送8股转12股" in a.note
    # 除权当天或之后给的目标价已是新口径；现价日期还在除权前也不折
    assert corp.adjust("002594.SZ", [BYD], BYD_PX, "2025-07-29", "2025-07-30").factor == 1.0
    assert corp.adjust("002594.SZ", [BYD], BYD_PX, "2025-05-01", "2025-07-28").factor == 1.0


def test_adjust_small_bonus_inside_price_limit():
    """10 送 1 只跌 9%，光看日线识别不出来。"""
    px = [("2026-06-01", 11.0), ("2026-06-02", 10.0)]
    a = corp.adjust("600001.SH", [_act("600001.SH", "2026-06-02", 0.1)], px, "2026-05-01", "2026-06-02")
    assert a.factor == pytest.approx(1.1) and not a.blocked


def test_adjust_rights_issue_uses_prev_close():
    act = _act("300176.SZ", "2026-08-21", 144173119 / 387280800, kind="配股", rp=3.36, text="10配4股，配股价3.36元")
    px = [("2026-08-12", 5.23), ("2026-08-21", 4.68)]
    a = corp.adjust("300176.SZ", [act], px, "2026-08-01", "2026-08-21")
    r = 144173119 / 387280800
    assert a.factor == pytest.approx(5.23 / ((5.23 + r * 3.36) / (1 + r))) and not a.blocked
    a = corp.adjust("300176.SZ", [act], px[1:], "2026-08-01", "2026-08-21")
    assert a.blocked and "除权前收盘" in a.blocked


def test_adjust_cash_dividend_only_noted():
    act = _act("600519.SH", "2026-12-18", 0.0, 25.6, text="10派256.00元")
    a = corp.adjust("600519.SH", [act], [("2026-12-17", 1512.0), ("2026-12-18", 1516.44)], "2026-12-01", "2026-12-21")
    assert a.factor == 1.0 and not a.blocked and a.cash == pytest.approx(25.6)


def test_adjust_blocks_when_unsure():
    px = [("2026-06-01", 10.0), ("2026-06-02", 5.0), ("2026-06-03", 5.1)]
    # 日线腰斩而除权表里没有
    a = corp.adjust("600001.SH", [], px, "2026-05-01", "2026-06-03")
    assert a.blocked.startswith("疑似除权") and "2026-06-02" in a.blocked
    # 除权表说 10 转 10，日线却没有跌：两边对不上
    flat = [("2026-06-01", 10.0), ("2026-06-02", 10.1)]
    a = corp.adjust("600001.SH", [_act("600001.SH", "2026-06-02", 1.0)], flat, "2026-05-01", "2026-06-02")
    assert "对不上" in a.blocked
    # 方案读不懂
    a = corp.adjust("0001.HK", [_act("0001.HK", "2026-06-02", None, text="每1股拆细为5股")], flat,
                    "2026-05-01", "2026-06-02")
    assert "每1股拆细为5股" in a.blocked
    # 能解释的那次照样折算，但另一次解释不了，整体仍停算
    px2 = [("2026-06-01", 10.0), ("2026-06-02", 5.0), ("2026-06-03", 2.0)]
    a = corp.adjust("600001.SH", [_act("600001.SH", "2026-06-02", 1.0)], px2, "2026-05-01", "2026-06-03")
    assert a.blocked and "2026-06-03" in a.blocked


def test_adjust_large_cash_dividend_explains_drop():
    """特别分红让股价跌过涨跌停线：不是送转，不停算也不折算。"""
    px = [("2026-06-01", 10.0), ("2026-06-02", 7.0)]
    a = corp.adjust("600001.SH", [_act("600001.SH", "2026-06-02", 0.0, 3.0)], px, "2026-05-01", "2026-06-02")
    assert not a.blocked and a.factor == 1.0


def test_adjust_same_day_rows_and_multiple_events():
    acts = [_act("600001.SH", "2026-06-02", 1.0), _act("600001.SH", "2026-06-02", 0.0, 1.0, text="特别分红"),
            _act("600001.SH", "2026-07-02", 0.5)]
    px = [("2026-06-01", 21.0), ("2026-06-02", 10.0), ("2026-07-01", 9.0), ("2026-07-02", 6.0)]
    a = corp.adjust("600001.SH", acts, px, "2026-05-01", "2026-07-02")
    assert a.factor == pytest.approx(3.0) and not a.blocked and len(a.events) == 2


def test_adjust_without_rating_date():
    """目标价没有日期：近一年有过送转就不能确定口径，停算；没有就照常。"""
    a = corp.adjust("002594.SZ", [BYD], BYD_PX, "", "2025-07-30")
    assert a.blocked and "评级日期" in a.blocked
    old = {**BYD, "ex_date": "2023-07-29"}
    assert not corp.adjust("002594.SZ", [old], BYD_PX[2:], "", "2025-07-30").blocked


# ---------------------------------------------------------------- 任务、评级表、页头
class FullHttp:
    def __init__(self, base, corp_http):
        self.base, self.corp = base, corp_http

    @property
    def calls(self):
        return self.base.calls

    def get(self, url, params=None, **kw):
        if "datacenter" in url:
            return self.corp.get(url, params, **kw)
        return self.base.get(url, params, **kw)


def _fetch(c, monkeypatch, http):
    from workbench.modules.mkt import pipeline

    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    return _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])


def test_fetch_stores_actions_and_keeps_old_on_failure(app_client, monkeypatch):  # noqa: F811
    c = app_client
    store = c.app_.state.tasks.store()
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "002594.SZ", "0700.HK"]}, headers=H)
    info = _fetch(c, monkeypatch, FullHttp(c.http, CorpHttp()))
    assert info["status"] == "succeeded", info
    read = lambda: pd.read_parquet(store.current_path("mkt.corp_action") / "data.parquet")
    man = lambda: store.info("mkt.corp_action").manifest.extra
    n = len(read())
    assert n == 4 and man()["checked"] == dict.fromkeys(("600519.SH", "002594.SZ", "0700.HK"), "2026-12-21")
    # 接口失败：旧事件不丢，摘要里写明，核对日期不前进
    info = _fetch(c, monkeypatch, FullHttp(c.http, CorpHttp(fail={"RPT_SHAREBONUS_DET"})))
    assert info["status"] == "succeeded" and "除权" in info["summary"]
    assert len(read()) == n and set(man()["failed"]) == {"600519.SH", "002594.SZ"}
    # 移出范围的证券保留历史事件
    c.put("/api/mkt/settings", json={"watchlist": ["0700.HK"]}, headers=H)
    _fetch(c, monkeypatch, FullHttp(c.http, CorpHttp()))
    assert len(read()) == n


def _publish(store, ds, df, **extra):
    sv = store.begin(ds)
    df.to_parquet(sv.path / "data.parquet", index=False)
    store.finalize(sv, rows=len(df), extra=extra)
    store.publish(ds, sv.version)


def _quote(store, code, rows):
    _publish(store, "mkt.daily_quote", pd.DataFrame(
        [{"code": code, "date": d, "open": x, "high": x, "low": x, "close": x, "volume": 1.0, "amount": None,
          "currency": "CNY", "source": "eastmoney", "fetched_at": ""} for d, x in rows]))


def test_ratings_fold_target(tmp_path):
    from fastapi.testclient import TestClient
    from test_kb import MARGINAL, PROFILE, _write

    from workbench.server import create_app

    vault = tmp_path / "库"
    _write(vault / "甲公司_600001.SH" / "公司主页.md", PROFILE)
    _write(vault / "甲公司_600001.SH" / "边际变化.md", MARGINAL)
    port, tok = 18794, "c" * 32
    hd = {"X-Workbench-Token": tok}
    with TestClient(create_app(port=port, token=tok, kb_watch=False), base_url=f"http://127.0.0.1:{port}") as c:
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=hd)
        c.post("/api/wizard/obsidian", json={"name": "食饮", "path": str(vault)}, headers=hd)
        _wait(c, c.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=hd).json()["id"])
        store = c.app.state.tasks.store()
        _quote(store, "600001.SH", [("2026-12-17", 26.0), ("2026-12-18", 13.0)])
        acts = pd.DataFrame([_act("600001.SH", "2026-12-18", 1.0, text="10转10股")])
        _publish(store, "mkt.corp_action", acts, checked={"600001.SH": "2026-12-18"})
        (r,) = c.get("/api/kb/ratings").json()["rows"]
        assert r["target_mid"] == 32.5  # 笔记原值不动
        assert r["target_adj"] == pytest.approx(16.25) and r["target_factor"] == pytest.approx(2.0)
        assert r["upside"] == pytest.approx(16.25 / 13 - 1)
        assert "10转10股" in r["upside_note"] and "中值" in r["upside_note"]
        p = c.get("/api/kb/company/600001.SH").json()["profiles"][0]
        assert p["target_adj"] == pytest.approx(16.25) and p["target_blocked"] is False
        q = c.get("/api/stocks/600001.SH/quote").json()
        assert q["ex_rights"] == []  # 已经查明的除权不再标成“疑似”
        assert q["corp_actions"] == [{"date": "2026-12-18", "text": "10转10股", "factor": 2.0}]
        # 除权表很久没核对过：照算，但写明核对到哪天
        _publish(store, "mkt.corp_action", acts, checked={"600001.SH": "2026-12-10"})
        (r,) = c.get("/api/kb/ratings").json()["rows"]
        assert "2026-12-10" in r["upside_note"]


def test_a_live_uses_actions_when_market_cap_missing(tmp_path):
    from workbench.datasets.store import DatasetStore
    from workbench.modules.mkt.views import MktData, a_live

    store = DatasetStore(tmp_path / "s")
    _quote(store, "600001.SH", [("2026-12-17", 26.0), ("2026-12-18", 13.0)])
    main = {"market_cap": 1000.0, "PB": 4.0, "动态PE": 20.0, "预测股息率": 0.03}
    sec, meta = {"code": "600001.SH", "a_code": "600001.SH"}, {"数据日期": {"行情快照日": "2026-12-17"}}
    assert a_live(MktData(store), sec, main, meta)["fallback"] is True
    _publish(store, "mkt.corp_action", pd.DataFrame([_act("600001.SH", "2026-12-18", 1.0, text="10转10股")]))
    lv = a_live(MktData(store), sec, main, meta)
    assert lv["fallback"] is False and lv["market_cap"] == pytest.approx(1000) and lv["PB"] == pytest.approx(4)
