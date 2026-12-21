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
def _db(path: Path, period: str) -> Path:
    import duckdb

    path.unlink(missing_ok=True)
    con = duckdb.connect(str(path))
    con.execute("create table fin_latest(code varchar, period date, item varchar, value double)")
    con.execute("insert into fin_latest values ('600001.SH', ?, 'equity_parent', 1)", [period])
    con.close()
    return path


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
