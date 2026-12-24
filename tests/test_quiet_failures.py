"""三处“出了问题却不吭声”：估值字段整体对不上、备源只回了一部分、交易日历快过期。"""

from __future__ import annotations

import datetime as dt

import pytest
from test_board_build import _register, _run, client, sample  # noqa: F401
from test_gaps import ALL, GapHttp, _days, _seed
from test_gaps import _run as _fetch
from test_mkt import H, _wait, app_client  # noqa: F401
from test_quant import _run as run_quant
from test_quant import client as quant_client  # noqa: F401
from test_quant import write_market

from workbench.modules.mkt import pipeline, sources, timing, xcheck

NOTICE = "A 股交易日历没有 2028 年的节假日表"


# ---------------------------------------------------------------- 交叉核对
def _rows(field: str, bad: int, total: int) -> list[dict]:
    return [{"code": f"{i}", "field": field, "main": 20.0, "main_source": "eastmoney", "other": 2000.0,
             "other_source": "tencent", "ok": i >= bad} for i in range(total)]


@pytest.mark.parametrize(("field", "bad", "total", "level"), [
    ("PE-TTM", 8, 8, "stop"), ("PB-MRQ", 3, 3, "stop"),
    ("PE-TTM", 7, 8, "warn"),  # 财报季两家更新时点不同，个别一致就只提示
    ("PB-MRQ", 2, 2, "warn"),  # 样本太少不下结论
])
def test_valuation_field_wrong_everywhere_stops(field, bad, total, level):
    v = xcheck.verdict(_rows("收盘价", 0, 8) + _rows(field, bad, total))
    assert v["level"] == level


# ---------------------------------------------------------------- 日线缺口
class PartialBackup(sources.Sources):
    """东财连不上，腾讯只回了缺口里的一天。"""

    def bars_eastmoney(self, sec, start, end):
        raise RuntimeError("超时")

    def bars_tencent(self, sec, start, end):
        return [sources.Bar(sec.code, "2026-12-03", 1, 1, 1, 1, 1, 1, "tencent")]


def test_partial_backup_does_not_blacklist_the_other_days(app_client, monkeypatch):  # noqa: F811
    c = app_client
    monkeypatch.setattr(pipeline, "now_cn", lambda: dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ))
    have = ["2026-12-01", "2026-12-02", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", *ALL]
    store = _seed(c, have)
    monkeypatch.setattr(pipeline, "make_sources", lambda: PartialBackup(GapHttp(ALL)))
    info = _wait(c, c.post("/api/tasks/mkt.fetch/run", json={"params": {}}, headers=H).json()["id"])
    assert info["status"] == "succeeded", info
    man = store.info("mkt.daily_quote").manifest
    assert man.extra["no_bar"] == {}
    assert man.extra["gaps"] == {"600519.SH": [["2026-12-04", "2026-12-04"]]} and "中间缺" in info["summary"]
    # 主源恢复后能补回来
    _fetch(c, monkeypatch, GapHttp(["2026-12-03", "2026-12-04", *have]))
    assert "2026-12-04" in _days(store)


# ---------------------------------------------------------------- 日历提醒
def test_board_build_says_calendar_is_running_out(client, sample, monkeypatch):  # noqa: F811
    from workbench.modules.board import pipeline as board

    monkeypatch.setattr(board, "expiry_notice", lambda today: NOTICE)
    _register(client, sample)
    info = _run(client)
    assert info["status"] == "succeeded" and NOTICE in info["summary"], info


def test_quant_says_calendar_is_running_out(quant_client, tmp_path, monkeypatch):  # noqa: F811
    from workbench.modules.quant import pipeline as quant

    monkeypatch.setattr(quant, "expiry_notice", lambda today: NOTICE)
    info = run_quant(quant_client, write_market(tmp_path / "f.duckdb"))
    assert NOTICE in info["summary"], info
