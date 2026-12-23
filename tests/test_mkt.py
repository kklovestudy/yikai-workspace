"""行情与汇率（技术设计 6.5、6.7）：代码互转逐条、解析器用主力机实测原文、换源、补跑、币种换算、接口。"""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from workbench.modules.mkt import codes, corp, currency, sources, timing
from workbench.modules.mkt.codes import CodeError, normalize, parse

FX = Path(__file__).parent / "fixtures" / "mkt"


def fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 代码互转（逐条）
@pytest.mark.parametrize(
    ("raw", "wind"),
    [
        ("600519.SH", "600519.SH"), ("sh600519", "600519.SH"), ("600519", "600519.SH"),
        ("000858", "000858.SZ"), ("sz000858", "000858.SZ"), ("300750", "300750.SZ"),
        ("920001", "920001.BJ"), ("430047", "430047.BJ"), ("bj920001", "920001.BJ"),
        ("2319.HK", "2319.HK"), ("02319.HK", "2319.HK"), ("02319", "2319.HK"), ("hk02319", "2319.HK"),
        ("rt_hk02319", "2319.HK"), ("700", "0700.HK"), ("00700", "0700.HK"), ("0700.HK", "0700.HK"),
        ("80700", "80700.HK"), ("116.00700", "0700.HK"), ("1.600519", "600519.SH"), ("0.000858", "000858.SZ"),
        (" 600887.sh ", "600887.SH"),
    ],
)
def test_normalize(raw, wind):
    assert normalize(raw) == wind


@pytest.mark.parametrize("bad", ["", "abc", "00000", "1234567", "600519.SS", "hk123456"])
def test_normalize_bad(bad):
    with pytest.raises(CodeError):
        normalize(bad)


@pytest.mark.parametrize(
    ("code", "tencent", "sina", "em", "ccy"),
    [
        ("600519.SH", "sh600519", "sh600519", "1.600519", "CNY"),
        ("000858.SZ", "sz000858", "sz000858", "0.000858", "CNY"),
        ("920001.BJ", "bj920001", "bj920001", "0.920001", "CNY"),
        ("2319.HK", "hk02319", "rt_hk02319", "116.02319", "HKD"),
        ("0700.HK", "hk00700", "rt_hk00700", "116.00700", "HKD"),
        ("80700.HK", "hk80700", "rt_hk80700", "116.80700", "CNY"),  # 人民币柜台
    ],
)
def test_public_forms(code, tencent, sina, em, ccy):
    s = parse(code)
    assert (s.tencent, s.sina, s.eastmoney, s.currency) == (tencent, sina, em, ccy)


def test_dual_counters():
    assert codes.DUAL_COUNTERS["0700.HK"] == "80700.HK"
    assert codes.is_rmb_counter("80700.HK") and not codes.is_rmb_counter("0700.HK")
    assert all(codes.is_rmb_counter(v) for v in codes.DUAL_COUNTERS.values())


# ---------------------------------------------------------------- 交易日历与时点
def test_target_date():
    t = lambda s: dt.datetime.fromisoformat(s).replace(tzinfo=timing.TZ)
    assert timing.target_date("A", t("2026-12-21 14:59")) == dt.date(2026, 12, 18)  # 周一盘中 → 上周五
    assert timing.target_date("A", t("2026-12-21 15:06")) == dt.date(2026, 12, 21)
    assert timing.target_date("HK", t("2026-12-21 16:00")) == dt.date(2026, 12, 18)
    assert timing.target_date("HK", t("2026-12-21 16:20")) == dt.date(2026, 12, 21)
    assert timing.target_date("HK", t("2026-12-26 10:00")) == dt.date(2026, 12, 24)  # 圣诞 25 日休市
    assert timing.target_date("A", t("2026-12-25 16:00")) == dt.date(2026, 12, 25)  # A 股圣诞照常
    assert timing.target_date("A", t("2026-10-08 10:00")) == dt.date(2026, 9, 30)  # 国庆
    assert timing.target_date("HK", t("2026-10-02 17:00")) == dt.date(2026, 10, 2)  # 港股 10/2 开市


# ---------------------------------------------------------------- 解析器（实测原文）
def test_parse_eastmoney_kline():
    bars = sources.parse_em_kline(fx("em_kline.json"), parse("600519.SH"))
    assert [b.date for b in bars] == ["2026-12-17", "2026-12-18", "2026-12-21"]
    b = bars[1]
    assert (b.open, b.close, b.high, b.low) == (1490.0, 1516.44, 1522.0, 1486.6)
    assert b.volume == 3347000 and b.amount == 5044425977.0  # 手 → 股
    hk = sources.parse_em_kline(fx("em_kline_hk.json"), parse("0700.HK"))
    assert hk[-1].close == 341.0 and hk[-1].volume == 19393266  # 港股本来就是股


def test_parse_tencent_kline_with_dividend_tail():
    bars = sources.parse_tencent_kline(fx("tencent_kline_a.json"), parse("600519.SH"))
    assert [b.close for b in bars] == [1514.02, 1512.0, 1516.44]  # 末尾分红字典不影响
    assert bars[-1].volume == 3347000
    hk = sources.parse_tencent_kline(fx("tencent_kline_hk.json"), parse("0700.HK"))
    assert hk[-1].date == "2026-12-18" and hk[-1].source == "tencent"


def test_parse_sina_kline():
    bars = sources.parse_sina_kline(fx("sina_kline.json"), parse("600519.SH"))
    assert bars[-1].close == 1516.44 and bars[-1].volume == 3347004


def test_parse_snapshots():
    em = {s.code: s for s in sources.parse_em_ulist(fx("em_ulist.json"))}
    assert set(em) == {"600519.SH", "000858.SZ", "0700.HK"}
    m = em["600519.SH"]
    assert (m.pe_ttm, m.pb_mrq, m.primary, m.date) == (22.9, 7.86, True, "2026-12-21")
    assert m.mcap == pytest.approx(18811.23, abs=0.01)
    tq = {s.code: s for s in sources.parse_tencent_quote(fx("tencent_quote.txt"))}
    assert tq["600519.SH"].pe_ttm == 22.9 and tq["600519.SH"].pb_mrq == 7.86 and not tq["600519.SH"].primary
    # 港股字段排布不同：57 = PE-TTM、58 = PB（39 是静态 PE 12.75）
    assert tq["0700.HK"].date == "2026-12-21"
    assert (tq["0700.HK"].pe_ttm, tq["0700.HK"].pb_mrq) == (11.55, 2.25)


def test_parse_fx():
    mid = sources.parse_chinamoney(fx("chinamoney_ccpr.json"))
    hk = [p for p in mid if p.pair == "HKD/CNY"]
    assert hk[0].date == "2026-12-21" and hk[0].rate == 0.8563 and hk[0].kind == "中间价"
    spot = {p.pair: p for p in sources.parse_sina_fx(fx("sina_hq.txt"))}
    assert spot["USD/CNY"].rate == pytest.approx(6.7063) and spot["HKD/CNY"].date == "2026-12-21"


# ---------------------------------------------------------------- 币种规则
def test_currency_rules():
    assert currency.upside(110, "CNY", 100, "CNY") == (pytest.approx(0.1), "")
    assert currency.upside(30, "HKD", 25, "CNY")[0] is None
    assert currency.upside(None, "CNY", 10, "CNY")[1] == "没有目标价"
    assert currency.upside(10, "CNY", None, "CNY")[0] is None
    assert currency.upside(33, "CNY", 30, "CNY", True)[1] == "区间目标价按中值"
    r = currency.hk_pe(40.0, 2.0, "CNY", 0.8563, "2026-12-21")
    assert r["eps_hkd"] == pytest.approx(2.0 / 0.8563)
    assert r["pe"] == pytest.approx(40 / (2.0 / 0.8563))
    assert "÷ 0.8563" in r["process"]
    assert currency.hk_pe(40.0, 2.0, "CNY", None, None)["pe"] is None
    assert currency.hk_pe(40.0, -1.0, "CNY", 0.85, "d")["pe"] is None
    assert currency.convert(100, "HKD", "CNY", {"HKD/CNY": 0.9}) == pytest.approx(90)
    assert currency.convert(90, "CNY", "HKD", {"HKD/CNY": 0.9}) == pytest.approx(100)
    assert "A 股（600600.SH）" in currency.anchor_note("600600.SH", "0168.HK")
    assert currency.anchor_note("600600.SH", "600600.SH") == ""
    assert currency.price_currency("80700.HK") == "CNY"


# ---------------------------------------------------------------- 换源
class FakeHttp:
    """按 URL 关键字返回实测原文；fail 里的关键字抛错，用来模拟某个来源挂掉。"""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []

    def get(self, url, params=None, headers=None, data=None, encoding=None):
        self.calls.append(url)
        for k in self.fail:
            if k in url:
                raise sources.SourceError(f"{k} 挂了")
        p = params or {}
        if "push2his" in url:
            return fx("em_kline_hk.json") if p.get("secid", "").startswith("116.") else fx("em_kline.json")
        if "fqkline" in url:
            return fx("tencent_kline_hk.json") if "hk" in p.get("param", "") else fx("tencent_kline_a.json")
        if "getKLineData" in url:
            return fx("sina_kline.json")
        if "ulist" in url:
            return fx("em_ulist.json")
        if "qt.gtimg" in url:
            return fx("tencent_quote.txt")
        if "datacenter" in url:
            return fx("em_empty.json")
        if "chinamoney" in url:
            return fx("chinamoney_ccpr.json")
        if "sinajs" in url:
            return fx("sina_hq.txt")
        raise AssertionError(url)


def test_bars_failover_and_trim():
    s = sources.Sources(FakeHttp(fail={"push2his"}))
    bars, errs = s.bars(parse("600519.SH"), dt.date(2026, 12, 17), dt.date(2026, 12, 18))
    assert [b.source for b in bars] == ["tencent", "tencent"] and errs and "eastmoney" in errs[0]
    s = sources.Sources(FakeHttp())
    bars, _ = s.bars(parse("600519.SH"), dt.date(2026, 12, 17), dt.date(2026, 12, 18))
    assert [b.date for b in bars] == ["2026-12-17", "2026-12-18"]  # 12-21 盘中那根被裁掉
    s = sources.Sources(FakeHttp(fail={"push2his", "fqkline"}))
    bars, errs = s.bars(parse("0700.HK"), dt.date(2026, 12, 17), dt.date(2026, 12, 18))
    assert bars == [] and len(errs) == 2  # 新浪日线不支持港股，不算一次失败


# ---------------------------------------------------------------- 任务与接口
PORT = 18797
TOKEN = "m" * 32
H = {"X-Workbench-Token": TOKEN}


def _wait(c: TestClient, rid: str) -> dict:
    for _ in range(400):
        info = c.get(f"/api/tasks/runs/{rid}").json()
        if info["status"] not in ("queued", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("任务超时")


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    from workbench.modules.mkt import pipeline
    from workbench.server import create_app

    http = FakeHttp()
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    # 固定“现在”：2026-12-21 周一 17:00，A 股、港股应取数日都是 12-21
    monkeypatch.setattr(pipeline, "now_cn", lambda: dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"},
               headers=H)
        c.http = http
        c.app_ = app
        yield c


def test_fetch_task_backfill_and_incremental(app_client):
    c = app_client
    r = c.put("/api/mkt/settings", json={"watchlist": ["sh600519", "00700", "600519"]}, headers=H)
    assert r.status_code == 200 and r.json()["watchlist"] == ["600519.SH", "0700.HK"]
    assert c.put("/api/mkt/settings", json={"watchlist": ["abc"]}, headers=H).status_code == 422
    info = _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    assert info["status"] == "succeeded", info
    st = c.get("/api/mkt/status").json()
    rows = {r["code"]: r for r in st["rows"]}
    assert rows["600519.SH"]["date"] == "2026-12-21" and rows["600519.SH"]["close"] == 1504.8
    assert rows["0700.HK"]["date"] == "2026-12-18"  # 样本里港股最新只到 12-18
    assert rows["600519.SH"]["pe_ttm"] == 22.9 and rows["600519.SH"]["val_primary"] is True
    assert st["fx"]["HKD/CNY"]["rate"] == 0.8563 and st["fx"]["HKD/CNY"]["kind"] == "中间价"
    # 第一次是回补：东方财富请求的起点是 3 年前
    first = [u for u in c.http.calls if "push2his" in u]
    assert len(first) == 2
    # 再跑一次：A 股已最新不再请求；港股缺 12-21，再试一次但没有新日期（按休市记），不报错
    c.http.calls.clear()
    info2 = _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    assert info2["status"] == "succeeded", info2
    assert sum("push2his" in u for u in c.http.calls) == 1
    assert "没有新日期" in info2["summary"]


def test_fetch_fallbacks_marked(app_client):
    c = app_client
    c.http.fail = {"ulist", "chinamoney"}
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH"]}, headers=H)
    info = _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    assert info["status"] == "succeeded", info
    q = c.get("/api/stocks/600519.SH/quote").json()
    assert q["valuation"]["primary"] is False and "换源" in q["valuation"]["note"]
    assert q["fx"]["HKD/CNY"]["kind"] == "即期"
    assert q["last"]["close"] == 1504.8 and q["last"]["change"] == pytest.approx(1504.8 / 1516.44 - 1)


def test_fetch_all_fail_keeps_old(app_client):
    c = app_client
    c.http.fail = {"push2his", "fqkline", "getKLineData", "ulist", "qt.gtimg", "chinamoney", "sinajs"}
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH"]}, headers=H)
    info = _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    assert info["status"] == "failed" and "保留上次数据" in info["message"]


def test_pull_and_hk_conversion(app_client, tmp_path):
    """A+H：港股页用 wb 个股主表的 E1 和总市值算人民币 EPS，再按 HKD/CNY 换成港元算 PE。"""
    c = app_client
    store = c.app_.state.tasks.store()
    # 造标的主数据和个股主表：A 股 600519.SH 与假定的 H 股 0700.HK 同属一家公司
    m = pd.DataFrame([
        {"code": "600519.SH", "name": "甲", "market": "A", "sw_l1": "食品饮料", "company_id": "600519.SH",
         "a_code": "600519.SH", "hk_code": "0700.HK", "py": "j", "py_full": "jia"},
        {"code": "0700.HK", "name": "甲", "market": "HK", "sw_l1": "食品饮料", "company_id": "600519.SH",
         "a_code": "600519.SH", "hk_code": "0700.HK", "py": "j", "py_full": "jia"},
    ])
    sv = store.begin("ref.security_master")
    m.to_parquet(sv.path / "data.parquet", index=False)
    store.finalize(sv, rows=2)
    store.publish("ref.security_master", sv.version)

    info = _wait(c, c.post("/api/stocks/0700.HK/pull", headers=H).json()["id"])
    assert info["status"] == "succeeded", info
    info = _wait(c, c.post("/api/stocks/600519.SH/pull", headers=H).json()["id"])
    q = c.get("/api/stocks/0700.HK/quote").json()
    assert q["currency"] == "HKD" and q["last"]["close"] == 341.0
    # 没有 wb 个股主表时给出原因，不报错
    assert q["hk"]["ok"] is False and q["hk"]["reason"]
    from workbench.modules.mkt.views import MktData, hk_block

    data = MktData(store)
    blk = hk_block(data, {"code": "0700.HK", "a_code": "600519.SH"},
                   {"E1": 900.0, "market_cap": 19000.0}, {"数据日期": {"行情快照日": "2026-12-18"},
                                                          "E1~E3年份": [2026, 2027, 2028]},
                   {"date": "2026-12-18", "close": 341.0}, {"HKD/CNY": 0.8563},
                   {"HKD/CNY": {"rate": 0.8563, "date": "2026-12-21"}})
    shares = 19000.0 / 1516.44
    eps = 900.0 / shares
    assert blk["ok"] and blk["eps_cny"] == pytest.approx(eps)
    assert blk["pe_e1"] == pytest.approx(341.0 / (eps / 0.8563))
    assert "1516.44" in blk["process"] and "0.8563" in blk["process"]
    assert blk["ah"]["premium"] == pytest.approx(1504.8 / (341.0 * 0.8563) - 1)


def test_scheduler_check_once(app_client):
    from workbench.modules.mkt.schedule import MktScheduler

    c = app_client
    sch = MktScheduler(c.app_.state.wb, c.app_.state.tasks)
    now = dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ)
    assert sch.check_once(now) == "started"  # 没有任何行情：补跑（只取汇率）
    run = c.app_.state.tasks._active_run("mkt.fetch")
    if run:
        _wait(c, run.info.id)
    assert sch.check_once(now) in ("waiting", "up-to-date")


# ---------------------------------------------------------------- 审计回归
class _FakeData:
    """hk_block 只用到 close_on / latest_closes。"""

    def __init__(self, closes: dict[str, list[tuple[str, float]]], acts=None, checked=None) -> None:
        self.closes, self.acts = closes, acts or {}
        self.checked = dict.fromkeys(["600519.SH", "0700.HK"], "2026-12-31") if checked is None else checked

    def close_on(self, code, date):
        xs = [x for x in self.closes.get(code, []) if x[0] <= date]
        return (xs[-1][1], xs[-1][0]) if xs else (None, None)

    def latest_closes(self):
        return {c: {"price": xs[-1][1], "date": xs[-1][0]} for c, xs in self.closes.items() if xs}

    def actions(self, code):
        return self.acts.get(code, [])

    def adjust(self, code, since, until):
        return corp.adjust(code, self.actions(code), self.closes.get(code, []), since, until)

    def limits_from(self, code):
        c = self.closes.get(code, [])
        return c[:5][-1][0] if c else ""

    def corp_checked(self):
        return self.checked


META = {"数据日期": {"行情快照日": "2026-12-18"}, "E1~E3年份": [2026, 2027, 2028]}
FXI = {"HKD/CNY": {"rate": 0.8563, "date": "2026-12-18"}}


def _hk(code, main, last, closes=None, fx=None, meta=META):
    from workbench.modules.mkt.views import hk_block

    data = _FakeData(closes if closes is not None else {"600519.SH": [("2026-12-18", 1516.44)]})
    rates = {"HKD/CNY": 0.8563} if fx is None else fx
    return hk_block(data, {"code": code, "a_code": "600519.SH"}, main, meta, last, rates,
                    {k: FXI[k] for k in rates})


def test_hk_block_rmb_counter_no_fx():
    """8xxxx.HK 人民币柜台：股价已是人民币，PE 和 A/H 溢价都不乘汇率。"""
    b = _hk("80700.HK", {"E1": 900.0, "market_cap": 19000.0}, {"date": "2026-12-18", "close": 300.0})
    eps = 900.0 / (19000.0 / 1516.44)
    assert b["price_ccy"] == "CNY" and b["ok"]
    assert b["pe_e1"] == pytest.approx(300.0 / eps)
    assert b["ah"]["premium"] == pytest.approx(1516.44 / 300.0 - 1)
    assert "0.8563" not in b["process"]


def test_hk_block_negative_eps_keeps_reason_and_premium():
    b = _hk("0700.HK", {"E1": -50.0, "market_cap": 19000.0}, {"date": "2026-12-18", "close": 341.0})
    assert b["ok"] is False and "非正" in b["reason"]
    assert b["eps_cny"] < 0 and b["ah"]["premium"] == pytest.approx(1516.44 / (341.0 * 0.8563) - 1)


def test_hk_block_zero_price_no_crash():
    b = _hk("0700.HK", {"E1": 900.0, "market_cap": 19000.0}, {"date": "2026-12-18", "close": 0.0})
    assert b["ok"] is False and "不合法" in b["reason"]


def test_hk_block_date_mismatch_warns():
    # 快照日 A 股停牌：总股本按此前收盘倒推，要提示；A、H 最新收盘日不同也要提示
    closes = {"600519.SH": [("2026-12-17", 1500.0)]}
    b = _hk("0700.HK", {"E1": 900.0, "market_cap": 19000.0}, {"date": "2026-12-18", "close": 341.0}, closes)
    assert b["ok"]
    assert any("2026-12-17" in w and "总股本" in w for w in b["warnings"])
    assert any("港股收盘日" in w for w in b["warnings"])


def test_hk_block_no_fx_still_reports():
    b = _hk("0700.HK", {"E1": 900.0, "market_cap": 19000.0}, {"date": "2026-12-18", "close": 341.0}, fx={})
    assert b["ok"] is False and "汇率" in b["reason"] and "ah" not in b


def test_fx_on_prefers_newer_spot_over_stale_mid():
    from workbench.modules.mkt.views import MktData

    f = pd.DataFrame([
        {"pair": "HKD/CNY", "date": "2026-12-17", "rate": 0.8550, "kind": "中间价", "source": "chinamoney"},
        {"pair": "HKD/CNY", "date": "2026-12-18", "rate": 0.8561, "kind": "即期", "source": "sina"},
        {"pair": "USD/CNY", "date": "2026-12-18", "rate": 6.7083, "kind": "中间价", "source": "chinamoney"},
        {"pair": "USD/CNY", "date": "2026-12-18", "rate": 6.7063, "kind": "即期", "source": "sina"},
    ])

    class D(MktData):
        def table(self, ds):
            return f

    d = D(None)
    hk = d.fx_on("HKD/CNY", "2026-12-18")
    assert (hk["rate"], hk["kind"]) == (0.8561, "即期")
    assert d.fx_on("HKD/CNY", "2026-12-17")["kind"] == "中间价"
    assert d.fx_on("USD/CNY", "2026-12-18")["kind"] == "中间价"  # 同一天中间价优先


def test_em_ulist_suspended_does_not_break_batch():
    import json

    doc = json.loads(fx("em_ulist.json"))
    doc["data"]["diff"].append({"f2": "-", "f12": "600000", "f13": 1, "f18": 9.1, "f20": "-", "f23": "-",
                                "f115": "-", "f124": "-"})
    got = {s.code: s for s in sources.parse_em_ulist(json.dumps(doc))}
    assert "600519.SH" in got and got["600000.SH"].date == "" and got["600000.SH"].price is None


def test_scheduler_no_rerun_after_success_without_new_data(app_client, monkeypatch):
    from workbench.modules.mkt import schedule

    c = app_client
    sch = schedule.MktScheduler(c.app_.state.wb, c.app_.state.tasks)
    monkeypatch.setattr(schedule, "RETRY_AFTER", 0.0)
    now = dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ)
    starts = 0
    for _ in range(4):
        r = sch.check_once(now)
        starts += r == "started"
        run = c.app_.state.tasks._active_run("mkt.fetch")
        if run:
            _wait(c, run.info.id)
    assert starts == 1, "同一个应取数日成功一次后不应再空跑"


# ---------------------------------------------------------------- 部分失败补取、主源优先、除权识别
class OneFails(FakeHttp):
    """只有腾讯控股（港股）的日线取不到，其他正常。"""

    broken = True

    def get(self, url, params=None, headers=None, data=None, encoding=None):
        p = params or {}
        if self.broken and ("00700" in p.get("secid", "") or "hk00700" in p.get("param", "")):
            raise sources.SourceError("连接超时")
        return super().get(url, params, headers, data, encoding)


def _tick(c, sch, now):
    r = sch.check_once(now)
    run = c.app_.state.tasks._active_run("mkt.fetch")
    if run:
        _wait(c, run.info.id)
    return r


def test_scheduler_refetches_failed_codes(app_client, monkeypatch):
    from workbench.modules.mkt import pipeline, schedule

    c = app_client
    http = OneFails()
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    monkeypatch.setattr(schedule, "RETRY_AFTER", 0.0)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "0700.HK"]}, headers=H)
    sch = schedule.MktScheduler(c.app_.state.wb, c.app_.state.tasks)
    now = dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ)
    assert _tick(c, sch, now) == "started"
    failed = lambda: c.app_.state.tasks.store().info("mkt.daily_quote").manifest.extra["failed"]
    assert list(failed()) == ["0700.HK"]
    http.broken = False
    assert _tick(c, sch, now) == "started"  # 任务虽然成功，失败的那只还要补
    assert failed() == {}
    assert _tick(c, sch, now) == "up-to-date"
    # 重启后同样不再空跑
    assert _tick(c, schedule.MktScheduler(c.app_.state.wb, c.app_.state.tasks), now) == "up-to-date"


def test_scheduler_stops_after_max_tries_and_ignores_removed_codes(app_client, monkeypatch):
    from workbench.modules.mkt import pipeline, schedule

    c = app_client
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(OneFails()))
    monkeypatch.setattr(schedule, "RETRY_AFTER", 0.0)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "0700.HK"]}, headers=H)
    sch = schedule.MktScheduler(c.app_.state.wb, c.app_.state.tasks)
    now = dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ)
    got = [_tick(c, sch, now) for _ in range(5)]
    assert got == ["started"] * 3 + ["waiting"] * 2
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH"]}, headers=H)
    assert _tick(c, sch, now) == "up-to-date"  # 移出范围的不再追


def test_failed_mark_cleared_when_retry_has_no_new_bar(app_client, monkeypatch):
    """补取成功但没有新日期（停牌）时，也要把失败标记清掉。"""
    from workbench.modules.mkt import pipeline

    c = app_client
    http = OneFails()
    http.broken = False
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(http))
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "0700.HK"]}, headers=H)
    run = lambda: _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    man = lambda: c.app_.state.tasks.store().info("mkt.daily_quote").manifest
    run()
    http.broken = True
    run()
    assert list(man().extra["failed"]) == ["0700.HK"]
    http.broken = False
    run()
    assert man().extra["failed"] == {} and man().rows == 5


def test_pull_keeps_failed_marks_of_other_codes(app_client, monkeypatch):
    from workbench.modules.mkt import pipeline

    c = app_client
    monkeypatch.setattr(pipeline, "make_sources", lambda: sources.Sources(OneFails()))
    c.put("/api/mkt/settings", json={"watchlist": ["0700.HK"]}, headers=H)
    c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "0700.HK"]}, headers=H)
    _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    _wait(c, c.post("/api/stocks/000333.SZ/pull", headers=H).json()["id"])
    m = c.app_.state.tasks.store().info("mkt.daily_quote").manifest
    assert "0700.HK" in m.extra["failed"]


def _val(**kw):
    base = {"code": "600519.SH", "date": "2026-12-21", "price": 100.0, "pe_ttm": 20.0, "primary": True,
            "intraday": False, "source": "eastmoney", "fetched_at": "2026-12-21 16:00:00"}
    return base | kw


@pytest.mark.parametrize(
    ("old", "new", "pe"),
    [
        (_val(), _val(primary=False, pe_ttm=19.0), 20.0),  # 主源已有，备用源不覆盖
        (_val(primary=False, pe_ttm=19.0), _val(), 20.0),  # 主源后到，覆盖备用源
        (_val(), _val(pe_ttm=21.0), 21.0),  # 同为主源，后取的为准
        (_val(intraday=True), _val(primary=False, pe_ttm=19.0), 19.0),  # 收盘后的备用源胜过盘中主源
    ],
)
def test_valuation_merge_prefers_primary(old, new, pe):
    from workbench.modules.mkt.pipeline import VAL_COLS, _merge_valuation

    o = pd.DataFrame([old]).reindex(columns=VAL_COLS)
    v = _merge_valuation(o, [new])
    assert len(v) == 1 and v.iloc[0]["pe_ttm"] == pe and list(v.columns) == VAL_COLS


def _q(code, closes):
    return [{"code": code, "date": f"2026-12-{i + 1:02d}", "close": x} for i, x in enumerate(closes)]


def test_exright_detection():
    from workbench.modules.mkt.exright import find_events, since

    q = pd.DataFrame(
        _q("600001.SH", [100, 50, 51])  # 10 转 10
        + _q("600002.SH", [100, 90, 81])  # 连续跌停
        + _q("300001.SZ", [100, 80.0])  # 创业板跌停 20%
        + _q("300002.SZ", [100, 76.9])  # 创业板 10 送 3
        + _q("920001.BJ", [100, 70.0])  # 北交所跌停 30%
        + _q("0700.HK", [100, 60.0])  # 港股没有涨跌停，大跌不算
        + _q("0001.HK", [100, 20.0])  # 1 拆 5
        + _q("0002.HK", [1, 10.0])  # 10 合 1
    )
    ev = find_events(q)
    assert set(ev) == {"600001.SH", "300002.SZ", "0001.HK", "0002.HK"}
    assert ev["600001.SH"] == [{"date": "2026-12-02", "prev_close": 100.0, "close": 50.0}]
    assert since(ev, "600001.SH", "2026-12-01")["date"] == "2026-12-02"
    assert since(ev, "600001.SH", "2026-12-02") is None  # 除权当天或之后给的目标价，已是新口径
    assert since(ev, "600001.SH", "") is None and since(ev, "600002.SH", "2026-01-01") is None
    assert find_events(None) == {} and find_events(q.iloc[:0]) == {}
