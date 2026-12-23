"""A/H 两地除权日不同时的溢价和港股 PE，以及行情解析、除权折算的几处防错。样本全部自造。"""

from __future__ import annotations

import json

import pytest
from test_mkt import META, _FakeData

from workbench.modules.mkt import corp, sources
from workbench.modules.mkt.codes import parse
from workbench.modules.mkt.views import hk_block

A, H = "600519.SH", "0700.HK"
FX = {"HKD/CNY": 0.9}


def _ev(code, ex, cash=None, ratio=0.0, text=None, kind="分红送转", rp=None):
    if text is None:
        text = f"每股派人民币{cash}元" if code.endswith(".HK") else "方案"
    return {"code": code, "ex_date": ex, "kind": kind, "share_ratio": ratio,
            "cash": None if code.endswith(".HK") else cash, "rights_price": rp, "text": text, "source": "eastmoney"}


def _block(a_bars, h_close, h_date, a_acts=(), h_acts=(), main=None, meta=META, checked=None, fx_date=None):
    data = _FakeData({A: a_bars}, {A: list(a_acts), H: list(h_acts)}, checked)
    return hk_block(data, {"code": H, "a_code": A}, main or {"E1": 900.0, "market_cap": 19000.0}, meta,
                    {"date": h_date, "close": h_close}, FX, {"HKD/CNY": {"rate": 0.9, "date": fx_date or h_date}})


BARS = [("2026-11-30", 100.0), ("2026-12-18", 100.0), ("2026-12-21", 100.0)]


def test_h_went_ex_first_strips_dividend_from_a_even_before_a_announces():
    b = _block(BARS, 72.0, "2026-12-21", h_acts=[_ev(H, "2026-12-10", 5.0)])
    assert b["ah"]["premium"] == pytest.approx(95 / (72 * 0.9) - 1)
    assert any("除权日不同" in w and f"{100 / 64.8 - 1:.1%}" in w for w in b["warnings"])
    assert "5" in b["ah"]["process"]


def test_both_ex_or_neither_is_unchanged():
    raw = pytest.approx(100 / 64.8 - 1)
    both = _block(BARS, 72.0, "2026-12-21", [_ev(A, "2026-12-18", 5.0)], [_ev(H, "2026-12-10", 5.0)])
    assert both["ah"]["premium"] == raw and not both["warnings"]
    neither = _block(BARS, 72.0, "2026-12-21", h_acts=[_ev(H, "2026-12-29", 5.0)])
    assert neither["ah"]["premium"] == raw


def test_a_went_ex_first_strips_dividend_from_h():
    b = _block(BARS, 72.0, "2026-12-21", [_ev(A, "2026-12-15", 5.0)], [_ev(H, "2026-12-29", 5.0)])
    assert b["ah"]["premium"] == pytest.approx(100 / (64.8 - 5) - 1)


def test_hkd_only_and_split_rows_pair_up():
    # H 只写港币（按汇率折成人民币后与 A 差 2%）；末期和特别股息分两行，A 是合计
    h = [_ev(H, "2026-12-10", text="每股派港币3元"), _ev(H, "2026-12-10", text="每股派人民币2.3元")]
    b = _block(BARS, 72.0, "2026-12-21", [_ev(A, "2026-12-18", 5.1)], h)
    assert b["ah"]["premium"] == pytest.approx(100 / 64.8 - 1) and not b["warnings"]


def test_old_h_only_dividend_is_ignored():
    b = _block([("2026-06-01", 100.0), *BARS], 72.0, "2026-12-21", h_acts=[_ev(H, "2026-08-03", 5.0)])
    assert b["ah"]["premium"] == pytest.approx(100 / 64.8 - 1)


def test_bonus_window_rescales_premium_and_pe():
    h = [_ev(H, "2026-12-10", ratio=1.0, text="每10股派送10股")]
    meta = {"数据日期": {"行情快照日": "2026-11-30"}, "E1~E3年份": [2026, 2027, 2028]}
    b = _block(BARS, 36.0, "2026-12-21", h_acts=h, meta=meta)
    assert b["ah"]["premium"] == pytest.approx(50 / (36 * 0.9) - 1)
    assert b["shares"] == pytest.approx(19000 / 100 * 2)
    assert b["pe_e1"] == pytest.approx(36.0 / (900 / 380 / 0.9))


def test_unreadable_or_unexplained_change_blocks():
    b = _block(BARS, 36.0, "2026-12-21", h_acts=[_ev(H, "2026-12-10", ratio=None, text="每1股拆细为2股")])
    assert "ah" not in b and b["ok"] is False and "除权" in b["reason"]
    old = [(f"2026-11-{d:02d}", 100.0) for d in range(2, 7)]
    b = _block([*old, ("2026-12-18", 100.0), ("2026-12-21", 50.0)], 72.0, "2026-12-21")
    assert "ah" not in b and any("除权" in w for w in b["warnings"])


def test_newly_listed_a_share_drop_is_not_an_ex_right():
    b = _block([("2026-12-17", 100.0), ("2026-12-18", 80.0), ("2026-12-21", 70.0)], 72.0, "2026-12-21")
    assert b["ah"]["premium"] == pytest.approx(70 / 64.8 - 1)


def test_warns_on_stale_fx_and_unchecked_corp_data():
    b = _block(BARS, 72.0, "2026-12-21", checked={A: "2026-12-01"}, fx_date="2026-11-20")
    assert any("汇率" in w for w in b["warnings"])
    assert any(A in w and "除权数据" in w for w in b["warnings"])
    assert any(H in w for w in b["warnings"])


def test_hk_bonus_worded_as_distribution_is_not_swallowed():
    assert sources.hk_share_ratio("每10股分派红股1股") is None
    assert sources.hk_share_ratio("每5股派送1份红利认股权证") == 0.0
    assert sources.hk_share_ratio("每持有4股股份获发1股港澳文旅股份") == 0.0


def test_rights_adjust_needs_a_fresh_close():
    act = _ev(A, "2026-12-18", 0.0, 0.3, kind="配股", rp=5.0)
    lag = corp.adjust(A, [act], [("2026-11-02", 10.0)], "2026-10-01", "2026-12-21")
    assert lag.blocked
    stale = corp.adjust(A, [act], [("2026-11-02", 10.0), ("2026-12-18", 9.0)], "2026-10-01", "2026-12-21")
    assert stale.blocked
    ok = corp.adjust(A, [act], [("2026-12-08", 10.0), ("2026-12-18", 8.85)], "2026-10-01", "2026-12-21")
    assert not ok.blocked and ok.factor > 1


def test_tencent_never_returns_adjusted_bars_and_rejects_bad_values():
    sec = parse("600519.SH")
    doc = {"data": {sec.tencent: {"qfqday": [["2026-12-21", "1", "2", "3", "1", "5"]]}}}
    with pytest.raises(sources.SourceError):
        sources.parse_tencent_kline(json.dumps(doc), sec)
    rows = [["2026-12-18", "1", "0", "3", "1", "5"], ["2026-12-21", "1", "inf", "3", "1", "5"]]
    assert sources.parse_tencent_kline(json.dumps({"data": {sec.tencent: {"day": rows}}}), sec) == []
    fields = ["0"] * 60
    fields[3], fields[30] = "-1", "停牌------"
    (snap,) = sources.parse_tencent_quote(f'v_sh600519="{"~".join(fields)}";')
    assert snap.date == "" and snap.price is None
    assert sources.parse_sina_kline(json.dumps([{"day": "2026-12-21", "close": "-1"}]), sec) == []
    assert sources.parse_em_kline(json.dumps({"data": {"klines": ["2026-12-21,1,0,1,1,1,1"]}}), sec) == []


def test_share_ratio_ignores_valuation_before_ex_date():
    from workbench.modules.mkt.views import _share_ratio

    class Data(_FakeData):
        def valuation_on(self, code, date):
            v0 = {"date": "2026-12-09", "price": 20.0, "mcap": 200.0}  # 除权前
            v1 = {"date": "2026-12-21", "price": 10.0, "mcap": 200.0}
            return v1 if date >= v1["date"] else v0

    data = Data({A: [("2026-12-09", 20.0), ("2026-12-10", 10.0)]}, {A: [_ev(A, "2026-12-10", 0.0, 1.0)]})
    assert _share_ratio(data, A, "2026-12-18", {"date": "2026-12-21", "price": 10.0}) == (None, "")
