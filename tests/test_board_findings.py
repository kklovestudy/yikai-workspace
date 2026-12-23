"""看板核心结论：越线判断、强弱与新出现、过旧和缺数不下结论、接口返回。"""

import copy
import datetime as dt

import pytest

from workbench.modules.board import pages
from workbench.modules.board.findings import compute

N = 120
DAYS = [(dt.date(2026, 12, 18) - dt.timedelta(days=k)).isoformat() for k in range(N)][::-1]


def _macro(name, labels):
    return {"name": name, "dates": DAYS, "series": [{"label": x, "values": [1.0 + (i % 10) for i in range(N)]} for x in labels]}


def base() -> dict:
    """什么都不越线的一份看板。"""
    flat = [1.0 + (i % 10) for i in range(N)]
    months = [f"{y}-{m:02d}" for y in range(2017, 2027) for m in range(1, 13)][:-1]
    odds = {"grow": "成长", "value": "价值", "dates": DAYS, "spread": [0.0] * N, "rsi": [50.0] * N, "p90": 5.0, "p10": -5.0}
    return {
        "summary": {"asof": DAYS[-1]},
        "anchor": {"dates": DAYS, "close": [100.0] * N, "ma1250": [100.0] * N, "upper": [120.0] * N, "lower": [80.0] * N},
        "rsi_d": {"dates": DAYS, "rsi": [50.0] * N},
        "rsi_w": {"dates": DAYS, "rsi": [50.0] * N},
        "fund": {"dates": DAYS, "rolling3y": [5.0] * N},
        "logbias": {"names": ["甲", "乙", "丙", "丁", "戊"], "dates": [DAYS[-1], DAYS[-2]], "values": [[0.0, 0.0] for _ in range(5)]},
        "sectors": [{"name": "通信设备", "dates": DAYS, "dev": [0.0] * N}],
        "style_odds": {"g1": odds, "g2": copy.deepcopy(odds)},
        "dividend": {"dates": DAYS, "spread": [0.0] * N, "band1d": [-1.0] * N, "band1u": [1.0] * N, "band2d": [-2.0] * N, "band2u": [2.0] * N},
        "liquor": {"pe": {"dates": DAYS, "pe": [20.0] * N}, "maotai": {"dates": DAYS, "ratio": flat, "relpe": list(flat)}},
        "hog": {"dates": months, "cpi": [float(i % 10) for i in range(len(months))], "sow": [float(i % 10) for i in range(len(months))]},
        "macro": [
            _macro("A股风险指数", ["A股ERP"]),
            _macro("A股风格", ["沪深300/全A（价值）", "创业板指/全A（成长）", "中证2000/全A（微盘）"]),
            _macro("剩余流动性与股市房市", ["M2同比−GDP同比", "商品房销售额累计同比"]),
            _macro("中国大类资产价格走势", ["二手房价格同比"]),
            _macro("黄金与美债实际利率", ["美债10Y实际收益率"]),
        ],
    }


def _by_id(f):
    return {c.id: c for c in [*f.triggered, *f.normal, *f.unjudged]}


def _set_last(d, *path, value):
    for p in path:
        d = d[p]
    d[-1] = value


def _quiet() -> dict:
    d = base()
    # 循环样本的末值会落在最高档，改成中间值
    for m in d["macro"]:
        for s in m["series"]:
            s["values"][-1] = 5.0
    for k in ("ratio", "relpe"):
        d["liquor"]["maotai"][k][-1] = 5.0
    for k in ("cpi", "sow"):
        d["hog"][k][-1] = 5.0
    return d


def test_quiet_board_has_no_findings():
    f = compute(_quiet())
    assert [c.id for c in f.triggered] == [] and [c.id for c in f.unjudged] == []


@pytest.mark.parametrize(
    ("path", "value", "id_", "side", "level"),
    [
        (("liquor", "pe", "pe"), 17.99, "liquor_pe", "opportunity", "strong"),
        (("liquor", "pe", "pe"), 25.01, "liquor_pe", "risk", "strong"),
        (("fund", "rolling3y"), -10.1, "fund", "opportunity", "strong"),
        (("fund", "rolling3y"), 30.1, "fund", "risk", "strong"),
        (("rsi_w", "rsi"), 70.0, "rsi_w", "risk", "strong"),
        (("rsi_d", "rsi"), 30.0, "rsi_d", "opportunity", "weak"),
        (("anchor", "close"), 80.0, "anchor", "opportunity", "strong"),
        (("anchor", "close"), 118.0, "anchor", "risk", "weak"),
        (("anchor", "close"), 121.0, "anchor", "risk", "strong"),
        (("dividend", "spread"), -1.5, "dividend", "opportunity", "weak"),
        (("dividend", "spread"), -2.5, "dividend", "opportunity", "strong"),
        (("dividend", "spread"), 2.0, "dividend", "risk", "strong"),
        (("sectors", 0, "dev"), 0.15, "sector_0", "risk", "strong"),
        (("sectors", 0, "dev"), -0.15, "sector_0", "opportunity", "strong"),
        (("macro", 0, "series", 0, "values"), 30.0, "erp", "opportunity", "strong"),
        (("macro", 0, "series", 0, "values"), -30.0, "erp", "risk", "strong"),
        (("macro", 2, "series", 0, "values"), 11.0, "liquidity", "extreme", "weak"),
        (("hog", "sow"), -9.0, "sow", "extreme", "weak"),
    ],
)
def test_line_crossed(path, value, id_, side, level):
    d = _quiet()
    _set_last(d, *path, value=value)
    f = compute(d)
    assert [c.id for c in f.triggered] == [id_]
    c = f.triggered[0]
    assert (c.side, c.level, c.new) == (side, level, True)
    assert c.verdict and c.rule and c.source


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("liquor", "pe", "pe"), 18.0),
        (("liquor", "pe", "pe"), 25.0),
        (("fund", "rolling3y"), 30.0),
        (("rsi_w", "rsi"), 69.99),
        (("anchor", "close"), 117.0),
        (("dividend", "spread"), -1.0),
        (("sectors", 0, "dev"), 0.1499),
    ],
)
def test_not_crossed_at_the_line(path, value):
    d = _quiet()
    _set_last(d, *path, value=value)
    assert compute(d).triggered == []


def test_double_resonance_is_strong_and_streak_counts():
    d = _quiet()
    g = d["style_odds"]["g1"]
    g["spread"][-3:] = [-6.0, -6.0, -7.0]
    c = _by_id(compute(d))["odds_g1"]
    assert (c.side, c.level, c.new, c.streak) == ("opportunity", "weak", False, "持续 3 个交易日")
    # 最新一天 RSI 也跌破 30：从弱升到强，算新出现
    g["rsi"][-1] = 25.0
    c = _by_id(compute(d))["odds_g1"]
    assert (c.level, c.new) == ("strong", True)


def test_industries():
    d = _quiet()
    # 列头最新在前；丙前一日缺数，不能说是新跌破
    d["logbias"]["values"] = [[16.0, 14.0], [-6.0, -7.0], [-8.0, None], [6.0, 4.0], [None, 3.0]]
    f = _by_id(compute(d))
    assert [(n.name, n.new) for n in f["ind_hot"].names] == [("甲", True)]
    assert [(n.name, n.new) for n in f["ind_stop"].names] == [("丙", False), ("乙", False)]
    assert (f["ind_stop"].side, f["ind_stop"].level, f["ind_stop"].new) == ("risk", "weak", False)  # 恰好 40%
    assert [n.name for n in f["ind_main"].names] == ["丁"] and f["ind_main"].side == "opportunity"
    assert "另有 1 个行业当天没有数值" in f["ind_stop"].value
    d["logbias"]["values"][4] = [-5.0, 0.0]
    assert _by_id(compute(d))["ind_stop"].level == "strong"


def test_stale_or_missing_is_not_judged():
    d = _quiet()
    pe = d["liquor"]["pe"]["pe"]
    pe[-20:] = [None] * 20
    pe[-21] = 10.0  # 旧值越线也不能当成今天的结论
    d["fund"]["rolling3y"] = [None] * N
    f = compute(d)
    assert f.triggered == []
    un = {c.id: c.reason for c in f.unjudged}
    assert "早 20 天" in un["liquor_pe"] and un["fund"] == "没有数值"


def test_stale_all_a_is_detected():
    """只有万得全A 没刷新时，它自己不能当成最新。"""
    d = _quiet()
    old = [(dt.date.fromisoformat(x) - dt.timedelta(days=30)).isoformat() for x in DAYS]
    d["anchor"]["dates"] = old
    d["summary"]["asof"] = old[-1]
    d["anchor"]["close"][-1] = 70.0
    f = compute(d)
    assert f.asof == DAYS[-1]
    assert "anchor" in {c.id for c in f.unjudged}


def test_strong_then_new_first():
    d = _quiet()
    d["rsi_d"]["rsi"][-1] = 75.0  # 弱、新
    d["fund"]["rolling3y"][-2:] = [31.0, 31.0]  # 强、不新
    d["liquor"]["pe"]["pe"][-1] = 17.0  # 强、新
    assert [c.id for c in compute(d).triggered] == ["liquor_pe", "fund", "rsi_d"]


def test_partial_week_uses_board_date():
    d = _quiet()
    d["rsi_w"]["dates"] = [*DAYS[:-1], "2026-12-23"]
    c = _by_id(compute(d))["rsi_w"]
    assert c.date == DAYS[-1] and "本周未走完" in c.value


def test_same_result_from_stored_pages(tmp_path):
    from workbench.contracts.board_sample import build_sample
    from workbench.contracts.board_xlsx import load_rows
    from workbench.modules.board.pipeline import build_pages, run_engine

    x = build_sample(tmp_path / "database01.xlsx")
    payload = run_engine(load_rows(x), x.name)
    loaded = {}
    for pid, out in build_pages(payload).items():
        out.write(tmp_path / pid)
        loaded[pid] = pages.read_page(tmp_path / pid)
    f = compute(payload)
    assert compute(pages.to_legacy(loaded)) == f
    # 指标名取自取数表表头，改了名字会全部变成“没有数值”
    macro = {"erp", "liquidity", "house_sales", "house_price", "us_real", "ratio_value", "ratio_growth", "ratio_micro"}
    assert not [c.id for c in f.unjudged if c.id in macro and c.reason == "没有数值"]


def _shift(x, delta):
    """把一份看板里的日期整体平移（月度的 YYYY-MM 不动）。"""
    if isinstance(x, dict):
        return {k: _shift(v, delta) for k, v in x.items()}
    if isinstance(x, list):
        return [_shift(v, delta) for v in x]
    if isinstance(x, str) and len(x) == 10 and x[:4] == "2026":
        return (dt.date.fromisoformat(x) + delta).isoformat()
    return x


def _fund_ending(last: str, asof: str) -> dict:
    """股债收益差只更新到 last，看板其余数据到 asof。"""
    d = _shift(_quiet(), dt.date.fromisoformat(asof) - dt.date.fromisoformat(DAYS[-1]))
    d["fund"]["dates"] = [x for x in d["fund"]["dates"] if x <= last]
    d["fund"]["rolling3y"] = [5.0] * len(d["fund"]["dates"])
    return d


def test_long_holiday_does_not_make_daily_data_stale():
    """春节休市：节后首个交易日，晚一天公布的指标停在节前倒数第二天，不算过旧。"""
    f = compute(_fund_ending("2026-02-12", "2026-02-24"))
    assert "fund" not in {c.id for c in f.unjudged}


def test_daily_data_missing_many_trading_days_is_stale():
    f = compute(_fund_ending("2026-02-02", "2026-02-24"))
    assert "早 22 天" in {c.id: c.reason for c in f.unjudged}["fund"]
