"""首页驾驶舱、过期判定、评级偏离、防旧财务库、行情本机仓库、数据组回滚、文档多公司。"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from workbench import freshness as fr
from workbench.datasets import DatasetStore
from workbench.datasets.groups import rollback_group
from workbench.datasets.routed import RoutedStore
from workbench.datasets.store import DatasetError
from workbench.modules.mkt.currency import implied_rating, rating_signal

TZ = fr.TZ


def _t(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s).replace(tzinfo=TZ)


@pytest.mark.parametrize(
    ("now", "market", "expect"),
    [
        ("2026-12-18 15:29", "A", "2026-12-17"),  # 周五收盘后 15:30 前：还按周四
        ("2026-12-18 15:30", "A", "2026-12-18"),
        ("2026-12-19 10:00", "A", "2026-12-18"),  # 周六不报
        ("2026-12-21 09:00", "A", "2026-12-18"),  # 周一上午不报
        ("2026-12-18 16:39", "HK", "2026-12-17"),
        ("2026-12-18 16:40", "HK", "2026-12-18"),
        ("2026-10-08 10:00", "A", "2026-09-30"),  # 国庆长假后第一天收盘前
    ],
)
def test_expected_daily(now, market, expect):
    assert fr.expected_daily(market, _t(now)).isoformat() == expect


def test_check_daily_status():
    now = _t("2026-12-21 16:00")
    assert fr.check_daily("2026-12-21", "A", now)["status"] == "ok"
    s = fr.check_daily("2026-12-18", "A", now)
    assert s["status"] == "stale" and "2026-12-21" in s["note"]
    assert fr.check_daily(None, "A", now)["status"] == "missing"


@pytest.mark.parametrize(
    ("today", "expect"),
    [
        ("2026-04-30", "2025-09-30"),  # 截止日当天不算过期
        ("2026-05-01", "2026-03-31"),
        ("2026-08-31", "2026-03-31"),
        ("2026-09-01", "2026-06-30"),
        ("2026-11-01", "2026-09-30"),
        ("2027-01-15", "2026-09-30"),
    ],
)
def test_expected_period(today, expect):
    assert fr.expected_period(dt.date.fromisoformat(today)).isoformat() == expect


def test_rebalance():
    assert fr.expected_rebalance(dt.date(2026, 10, 31)) == (2026, 8)
    assert fr.expected_rebalance(dt.date(2026, 11, 1)) == (2026, 10)
    assert fr.expected_rebalance(dt.date(2027, 3, 1)) == (2026, 10)
    assert fr.check_rebalance("2026-10-30", dt.date(2026, 12, 21))["status"] == "ok"
    assert fr.check_rebalance("2026-08-31", dt.date(2026, 12, 21))["status"] == "stale"


def test_rating_signal():
    assert implied_rating(0.15) == "Buy" and implied_rating(0.149) == "Hold"
    assert implied_rating(-0.10) == "Hold" and implied_rating(-0.101) == "Sell"
    s = rating_signal("Buy", 0.08)
    assert s["implied"] == "Hold" and "Buy" in s["deviation"] and not s["near_target"]
    assert rating_signal("Buy", 0.03)["near_target"] is True
    assert rating_signal("Buy", -0.02)["near_target"] is True
    assert "上调" in rating_signal("Hold", 0.30)["deviation"]
    assert "下调" in rating_signal("Hold", -0.2)["deviation"]
    assert rating_signal("Buy", 0.25)["deviation"] == ""
    assert rating_signal("", 0.25)["deviation"] == ""
    assert rating_signal("Buy", None) == {"implied": "", "deviation": "", "near_target": False}


# ---------------------------------------------------------------- 防旧财务库
def _db(path: Path, period: str, mkt: str | None = None, cons: str | None = None) -> Path:
    import duckdb

    path.unlink(missing_ok=True)
    con = duckdb.connect(str(path))
    con.execute("create table fin_latest(code varchar, period date, item varchar, value double)")
    con.execute("insert into fin_latest values ('600001.SH', ?, 'equity_parent', 1)", [period])
    for table, col, day in (("mkt_snap", "trade_date", mkt), ("cons_snap", "asof_date", cons)):
        if day:
            con.execute(f"create table {table}(code varchar, {col} date)")
            con.execute(f"insert into {table} values ('600001.SH', ?)", [day])
    con.close()
    return path


def test_dbguard_same_period(tmp_path: Path):
    """11 月到次年 3 月报告期不变，靠行情日和一致预期日期认出旧库。"""
    from workbench.modules.fin import dbguard

    ws = tmp_path / "ws"
    ws.mkdir()
    q3 = "2026-09-30"
    new = _db(tmp_path / "new.duckdb", q3, "2027-03-31", "2027-03-31")
    # 旧版本留下的记录只有报告期：不误报，并补记另外两个日期
    dbguard._save(ws, {k: v for k, v in dbguard._record(dbguard.observe(new)).items() if k not in ("latest_mkt", "latest_cons")})
    assert dbguard.check(ws, new)["status"] == "ok"
    assert dbguard.load_state(ws)["finance_db"]["latest_mkt"] == "2027-03-31"
    r = dbguard.check(ws, _db(tmp_path / "old.duckdb", q3, "2026-11-20", "2026-11-20"))
    assert r["status"] == "older" and "行情日 2026-11-20" in r["message"] and "2027-03-31" in r["message"]
    r = dbguard.check(ws, _db(tmp_path / "cons.duckdb", q3, "2027-04-01", "2026-12-22"))
    assert r["status"] == "older" and "一致预期日期 2026-12-22" in r["message"]
    assert dbguard.load_state(ws)["finance_db"]["latest_mkt"] == "2027-03-31"  # 提醒时记录不动
    assert dbguard.check(ws, _db(tmp_path / "next.duckdb", q3, "2027-04-02", "2027-04-02"))["status"] == "ok"


def test_dbguard(tmp_path: Path):
    from workbench.modules.fin import dbguard

    ws = tmp_path / "ws"
    ws.mkdir()
    assert dbguard.check(ws, None)["status"] == "none"
    db = _db(tmp_path / "a.duckdb", "2026-09-30")
    r = dbguard.check(ws, db)
    assert r["status"] == "ok" and r["recorded"]["latest_period"] == "2026-09-30"
    # 换成旧库：提醒，记录不动
    db_old = _db(tmp_path / "b.duckdb", "2026-06-30")
    r = dbguard.check(ws, db_old)
    assert r["status"] == "older" and "2026-06-30" in r["message"]
    assert dbguard.load_state(ws)["finance_db"]["latest_period"] == "2026-09-30"
    # 用户确认以手上这份为准
    dbguard.accept(ws, db_old)
    assert dbguard.check(ws, db_old)["status"] == "ok"


# ---------------------------------------------------------------- 行情放本机
def _publish(st, ds: str, run_id: str, rows: int = 1) -> str:
    sv = st.begin(ds)
    (sv.path / "data.parquet").write_bytes(b"x")
    st.finalize(sv, rows=rows, run_id=run_id, task="t")
    st.publish(ds, sv.version)
    return sv.version


def test_routed_store_local_mkt_and_migration(tmp_path: Path):
    shared = DatasetStore(tmp_path / "ws" / "snapshots")
    v = _publish(shared, "mkt.daily_quote", "r0")  # v1.8 时放在工作区
    _publish(shared, "fin.stock_main", "r0")
    st = RoutedStore(shared, DatasetStore(tmp_path / "env" / "snapshots"))
    assert st.current_version("mkt.daily_quote") == v  # 第一次用到时迁到本机
    assert (tmp_path / "env" / "snapshots" / "mkt.daily_quote" / v).is_dir()
    assert st.legacy_shared() == ["mkt.daily_quote"]
    v2 = _publish(st, "mkt.daily_quote", "r1")
    assert (tmp_path / "env" / "snapshots" / "mkt.daily_quote" / v2).is_dir()
    assert not (tmp_path / "ws" / "snapshots" / "mkt.daily_quote" / v2).exists()
    assert st.dataset_ids() == ["fin.stock_main", "mkt.daily_quote"]
    assert {i.id for i in st.list()} == {"fin.stock_main", "mkt.daily_quote"}
    assert st.has_current("mkt") and st.has_current("fin")


def test_group_rollback_all_or_nothing(tmp_path: Path):
    st = DatasetStore(tmp_path / "snap")
    for ds in ("fin.stock_main", "fin.quarterly", "ref.security_master"):
        _publish(st, ds, "run1")
    _publish(st, "fin.stock_main", "run2")
    _publish(st, "fin.quarterly", "run2")
    _publish(st, "ref.security_master", "run2")
    r = rollback_group(st, "fin")
    assert set(r["rolled_back"]) == {"fin.stock_main", "fin.quarterly", "ref.security_master"}
    for ds in r["rolled_back"]:
        assert st.manifest(ds, st.current_version(ds)).run_id == "run1"
    # 新表只有一份：整组不动
    st2 = DatasetStore(tmp_path / "snap2")
    _publish(st2, "fin.stock_main", "a")
    _publish(st2, "fin.stock_main", "b")
    _publish(st2, "fin.quarterly", "b")
    with pytest.raises(DatasetError, match="整组都不回滚"):
        rollback_group(st2, "fin")
    assert st2.manifest("fin.stock_main", st2.current_version("fin.stock_main")).run_id == "b"


# ---------------------------------------------------------------- 文档多公司
def test_doc_multi_company(tmp_path: Path):
    from workbench.modules.docs import library as lib

    m = lib.DocMeta(title="x", type="行业报告", companies=[{"code": "600887.sh", "name": "伊利股份"},
                                                         {"code": "2319.HK", "name": "蒙牛乳业"},
                                                         {"code": "600887.SH", "name": "重复"}])
    assert [c.code for c in m.companies] == ["600887.SH", "2319.HK"]
    assert m.company_code == "600887.SH" and m.company_name == "伊利股份"
    old = lib.DocMeta(title="x", type="公司点评", company_code="600887.SH", company_name="伊利股份")
    assert [c.code for c in old.companies] == ["600887.SH"]
    with pytest.raises(ValueError):
        lib.DocMeta(title="x", type="公司点评")
    docs = [{"id": "1", "companies": [{"code": "600887.SH", "name": "伊利股份"}, {"code": "2319.HK", "name": "蒙牛乳业"}]},
            {"id": "2", "company_code": "2319.HK", "company_name": "蒙牛乳业"},
            {"id": "3", "company_code": "", "company_name": "蒙牛乳业"}]
    assert [d["id"] for d in lib.for_company(docs, {"2319.HK"}, {"蒙牛乳业"})] == ["1", "2", "3"]
    assert [d["id"] for d in lib.for_company(docs, {"600887.SH"}, set())] == ["1"]
    master = [{"code": "600887.SH", "name": "伊利股份", "sw_l1": "食品饮料", "company_id": "600887.SH"},
              {"code": "2319.HK", "name": "蒙牛乳业", "sw_l1": "食品饮料", "company_id": "2319.HK"},
              {"code": "600597.SH", "name": "光明乳业", "sw_l1": "食品饮料", "company_id": "600597.SH"}]
    g = lib.guess("20261201_乳制品行业深度_伊利股份 蒙牛乳业 光明乳业对比.pdf", master)
    assert {c["code"] for c in g["companies"]} == {"600887.SH", "2319.HK", "600597.SH"}
    assert g["companies"][0]["code"] == g["company_code"]


# ---------------------------------------------------------------- 送转 / 拆股后的估值联动
class _LiveData:
    """a_live 用到的 MktData 接口：latest_closes / close_on / closes / valuation_on / adjust（没有除权事件）。"""

    def __init__(self, closes, vals=()):
        self._c = sorted(closes)
        self._v = sorted(vals, key=lambda v: v["date"])

    def latest_closes(self):
        d, p = self._c[-1]
        return {"600001.SH": {"price": p, "date": d}}

    def close_on(self, code, date):
        xs = [x for x in self._c if x[0] <= date]
        return (xs[-1][1], xs[-1][0]) if xs else (None, None)

    def closes(self, code, since):
        return [x for x in self._c if x[0] >= since]

    def adjust(self, code, since, until):
        from workbench.modules.mkt import corp

        return corp.adjust(code, [], self._c, since, until)

    def valuation_on(self, code, date):
        xs = [v for v in self._v if v["date"] <= date]
        return xs[-1] if xs else None


MAIN = {"market_cap": 1000.0, "PB": 4.0, "动态PE": 20.0, "预测股息率": 0.03}
SNAP = {"数据日期": {"行情快照日": "2026-12-18"}}
SEC = {"code": "600001.SH"}


def test_live_10for10_uses_share_change():
    """10 转 10 后股价 100 → 52：总市值应是 1000 × 1.04，而不是腰斩到 520；PB、股息率同理。"""
    from workbench.modules.mkt.views import a_live

    data = _LiveData([("2026-12-18", 100.0), ("2026-12-21", 52.0)],
                     [{"date": "2026-12-18", "price": 100.0, "mcap": 1000.0},
                      {"date": "2026-12-21", "price": 52.0, "mcap": 1040.0}])
    lv = a_live(data, SEC, MAIN, SNAP)
    assert lv["share_ratio"] == pytest.approx(2.0)
    assert lv["market_cap"] == pytest.approx(1040.0)
    assert lv["PB"] == pytest.approx(4.16)
    assert lv["动态PE"] == pytest.approx(20.8)
    assert lv["预测股息率"] == pytest.approx(0.03 / 1.04)
    assert not lv["fallback"] and lv["ex_rights"][0]["date"] == "2026-12-21"
    assert any("总股本变化" in n for n in lv["notes"])


def test_live_ex_rights_without_mcap_falls_back_to_snapshot():
    from workbench.modules.mkt.views import a_live

    data = _LiveData([("2026-12-18", 100.0), ("2026-12-21", 52.0)])
    lv = a_live(data, SEC, MAIN, SNAP)
    assert lv["fallback"] and lv["ratio"] is None
    assert (lv["market_cap"], lv["PB"], lv["预测股息率"]) == (1000.0, 4.0, 0.03)
    assert "疑似送转" in lv["notes"][-1]


def test_live_normal_move_scales_by_price():
    from workbench.modules.mkt.views import a_live

    # 无东财估值：假设股本不变
    lv = a_live(_LiveData([("2026-12-18", 100.0), ("2026-12-21", 105.0)]), SEC, MAIN, SNAP)
    assert lv["market_cap"] == pytest.approx(1050.0) and lv["share_ratio"] is None
    # 有东财估值、股本没变
    data = _LiveData([("2026-12-18", 100.0), ("2026-12-21", 105.0)],
                     [{"date": "2026-12-17", "price": 99.0, "mcap": 990.0},
                      {"date": "2026-12-21", "price": 105.0, "mcap": 1050.0}])
    lv = a_live(data, SEC, MAIN, SNAP)
    assert lv["share_ratio"] == pytest.approx(1.0) and lv["PB"] == pytest.approx(4.2)
    assert "总股本未变" in lv["process"]


def test_limit_breaks_by_board():
    from workbench.modules.mkt.views import limit_breaks, price_limit

    assert price_limit("600001.SH") == 0.10 and price_limit("688001.SH") == 0.20
    assert price_limit("300001.SZ") == 0.20 and price_limit("830001.BJ") == 0.30
    assert price_limit("0700.HK") is None
    bars = [("2026-12-17", 100.0), ("2026-12-18", 85.0)]
    assert limit_breaks("600001.SH", bars)[0]["date"] == "2026-12-18"
    assert limit_breaks("688001.SH", bars) == []  # 科创板跌 15% 在涨跌停内
    assert limit_breaks("600001.SH", [("a", 100.0), ("b", 90.0)]) == []  # 跌停不算
    assert limit_breaks("0700.HK", [("a", 100.0), ("b", 50.0)]) == []


def test_home_lagging_and_broad_catalysts():
    import pandas as pd

    from workbench.modules.home import _lagging, _span_days

    last_by = pd.Series({"600001.SH": "2026-12-18", "600002.SH": "2026-12-21", "0700.HK": "2026-12-10"})
    failed = {"600001.SH": "超时", "600002.SH": "超时", "0700.HK": "超时", "600003.SH": "无数据"}
    assert _lagging(failed, last_by, "A", "2026-12-21") == {"600001.SH": "2026-12-18", "600003.SH": None}
    assert _lagging(failed, last_by, "HK", "2026-12-21") == {"0700.HK": "2026-12-10"}
    assert _span_days("2026-07-01", "2026-12-31") > 14
    assert _span_days("2026-12-22", "2026-12-22") == 0
