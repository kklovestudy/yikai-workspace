"""首页指标的走势线和跌破止损线明细：只从看板已经算好的序列里截取，不改口径。"""

from test_board_findings import DAYS, base

from workbench.modules.board.signals import TREND_POINTS, trends


def test_trends_keep_latest_value_and_limit_points():
    d = base()
    d["rsi_w"]["rsi"][-1] = 34.1
    d["style_odds"]["g1"]["spread"][-1] = 10.8
    d["macro"][0]["series"][0]["values"][-1] = 57.36
    t = trends(d)
    assert t["erp"][-1] == 57.36
    assert t["rsi_w"][-1] == 34.1
    assert t["growth_value"][-1] == 10.8
    for k in ("erp", "rsi_w", "growth_value", "liquidity"):
        assert 1 < len(t[k]) <= TREND_POINTS, k
        assert None not in t[k], k


def test_trends_skip_missing_values_and_missing_series():
    d = base()
    d["rsi_w"]["rsi"] = [None, 40.0, None, 41.0, None]
    d["style_odds"] = {}
    d["macro"] = []
    t = trends(d)
    assert t["rsi_w"] == [40.0, 41.0]
    assert t["growth_value"] == [] and t["erp"] == [] and t["liquidity"] == []


def test_stops_lists_industries_below_stop_line_worst_first():
    d = base()
    # 第二列日期更旧：明细只看最新一列，和信号里的计数一致
    d["logbias"]["dates"] = [DAYS[-1], DAYS[-2]]
    d["logbias"]["values"] = [[-6.0, 0.0], [-24.2, 0.0], [0.0, -30.0], [None, -9.0], [-5.0, 0.0]]
    assert trends(d)["stops"] == [{"name": "乙", "value": -24.2}, {"name": "甲", "value": -6.0}, {"name": "戊", "value": -5.0}]
