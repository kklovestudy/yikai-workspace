"""M2 财务筛选：结果表契约、读取任务与接口、子视图名单和排序、个股页、标的主数据搜索、PB 历史分位、对账比较规则。"""

import datetime as dt
import importlib.util
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fin_sample import write_duckdb, write_results

from workbench.modules.fin import valuation, views
from workbench.modules.fin.contract import read_results
from workbench.modules.fin.master import build_master, search
from workbench.server import create_app

PORT = 18798
TOKEN = "test-token"
H = {"X-Workbench-Token": TOKEN}
D = dt.date


# ---------------------------------------------------------------- 契约
def test_contract_ok(tmp_path):
    res = read_results(write_results(tmp_path / "r"))
    assert not res.blocking
    assert set(res.tables) >= {
        "个股主表",
        "季报跟踪",
        "兑现率明细",
        "PB-ROE名单",
        "PB-ROE漏斗",
        "财务序列",
        "筹码主表",
    }
    assert res.data_date == "2026-12-04"


def test_contract_blocks(tmp_path):
    r = write_results(tmp_path / "r")
    (r / "meta.json").unlink()
    assert "没有 meta.json" in str(read_results(r).blocking[0])

    r = write_results(tmp_path / "r2")
    meta = json.loads((r / "meta.json").read_text(encoding="utf-8"))
    meta["tables"]["个股主表"] += 1
    (r / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    assert any("行数" in str(i) for i in read_results(r).blocking)

    import pandas as pd

    r = write_results(tmp_path / "r3")
    df = pd.read_parquet(r / "季报跟踪.parquet").drop(columns=["完成度"])
    df.to_parquet(r / "季报跟踪.parquet", index=False)
    assert any("缺少列：完成度" in str(i) for i in read_results(r).blocking)


def test_contract_chip_optional(tmp_path):
    res = read_results(write_results(tmp_path / "r", chip=False))
    assert not res.blocking
    assert any(i.level == "info" and i.table == "筹码主表" for i in res.issues)


# ---------------------------------------------------------------- 标的主数据
def test_master_and_search(tmp_path):
    res = read_results(write_results(tmp_path / "r"))
    m = build_master(res.tables["个股主表"], res.tables["筹码主表"])
    rows = {r["code"]: r for r in m.to_dict("records")}
    assert (
        rows["1398.HK"]["company_id"] == "601398.SH" and rows["601398.SH"]["hk_code"] == "1398.HK"
    )
    assert rows["0700.HK"]["market"] == "HK" and rows["0700.HK"]["company_id"] == "0700.HK"
    assert rows["600519.SH"]["py"] == "gzmt"
    assert search(m, "gzmt")[0]["code"] == "600519.SH"
    assert search(m, "600519")[0]["code"] == "600519.SH"
    assert search(m, "工商")[0]["name"] == "工商银行"
    assert search(m, "0700")[0]["code"] == "0700.HK"
    assert search(m, "") == []


def test_master_new_stock_without_name(tmp_path):
    """新股刚加进代码表时没有简称和行业，不能让整次读取失败。"""
    main = read_results(write_results(tmp_path / "r")).tables["个股主表"].copy()
    main.loc[0, ["name", "sw_l1"]] = float("nan")
    m = build_master(main, None)
    row = m[m["code"] == main.loc[0, "code"]].iloc[0]
    assert (row["name"], row["sw_l1"], row["py"]) == ("", "", "")


# ---------------------------------------------------------------- 任务与接口
@pytest.fixture
def client(tmp_path, monkeypatch):
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(d))
    app = create_app(port=PORT, token=TOKEN)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        r = c.post(
            "/api/wizard/workspace",
            json={"mode": "create", "path": str(tmp_path / "ws"), "name": "测试"},
            headers=H,
        )
        assert r.status_code == 200, r.text
        yield c


def _run(client, timeout=60):
    r = client.post("/api/tasks/fin.import/run", json={"params": {}}, headers=H)
    assert r.status_code == 202, r.text
    rid = r.json()["id"]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        info = client.get(f"/api/tasks/runs/{rid}").json()
        if info["status"] in ("succeeded", "failed", "cancelled", "awaiting_confirm"):
            return info
        time.sleep(0.05)
    raise AssertionError("fin.import 超时")


def _rows(payload):
    cols = payload["columns"]
    return [dict(zip(cols, r)) for r in payload["rows"]]


def test_import_task_and_views(client, tmp_path):
    assert client.get("/api/fin/low").status_code == 404 and client.get("/api/fin/industry").status_code == 404
    res = write_results(tmp_path / "results")
    db = write_duckdb(tmp_path / "finance.duckdb")
    assert (
        client.put(
            "/api/env/sources", json={"wb_results": str(res), "finance_db": str(db)}, headers=H
        ).status_code
        == 200
    )
    info = _run(client)
    assert info["status"] == "succeeded", info
    ds = {d["dataset_id"] for d in info["datasets"]}
    assert {
        "fin.stock_main",
        "fin.pbroe_list",
        "fin.meta",
        "ref.security_master",
        "fin.chip_main",
    } <= ds
    assert "PB-ROE 调仓日 2026-10-31" in info["summary"]

    meta = client.get("/api/fin/meta").json()
    assert meta["meta"]["参数"]["pb_max"] == 1.0

    low = _rows(client.get("/api/fin/low").json())
    # 剔除 ST；按低估命中数↓、净现金/总市值↓（银行净现金为空排在同命中数之后）
    assert [r["code"] for r in low] == [
        "000333.SZ",
        "601398.SH",
        "600000.SH",
        "688001.SH",
        "600519.SH",
    ]
    assert low[1]["主导资金"] == "南向"  # 筹码列已联好

    real = client.get("/api/fin/real").json()
    assert real["years"] == list(range(2019, 2026))
    rr = _rows(real)
    assert rr[0]["code"] == "000333.SZ" and rr[0]["兑现率2025"] == pytest.approx(1.04)

    nar = _rows(client.get("/api/fin/narrative").json())
    assert "688001.SH" not in {r["code"] for r in nar}  # mode_mid 为空不参与
    assert "000004.SZ" in {r["code"] for r in nar}  # 叙事反算含 ST
    assert [r["code"] for r in nar][:2] == ["601398.SH", "600519.SH"]  # 总市值↓

    q = _rows(client.get("/api/fin/quarterly").json())
    assert views.beat_tag({"外推/一致预期": 1.1}) == "超预期"  # 旧方式导入的没有误差列，按 5%
    assert views.beat_tag({"外推/一致预期": 1.1, "外推误差": 0.2}) == "符合预期"
    assert views.beat_tag({"外推/一致预期": 0.7, "外推误差": 0.2}) == "不及预期"
    assert views.beat_tag({"外推/一致预期": 1.3, "外推误差": None}) == ""  # 历史不足两年
    assert [r["code"] for r in q] == ["601398.SH", "600519.SH", "600000.SH", "000333.SZ"]
    assert q[0]["name"] == "工商银行"

    pb = client.get("/api/fin/pbroe").json()
    assert pb["latest"] == "2026-10-31" and len(pb["funnel"]["rows"]) == 2
    assert client.get("/api/fin/nope").status_code == 404

    d = client.get("/api/fin/industry").json()  # 行业汇总只数纳入筛选的，筹码行业按家数
    ind = {r["sw_l1"]: r for r in _rows(d["summary"])}
    assert sum(r["公司数"] for r in ind.values()) == len(low)
    for name, r in ind.items():
        mine = [x for x in low if x["sw_l1"] == name]
        ok = [x for x in mine if x["mode_mid"] == "geo"]
        assert r["总市值"] == pytest.approx(sum(x["market_cap"] for x in mine)) and r["有预期公司数"] == len(ok)
        assert r["低估家数"] == sum(x["低估命中数"] >= 2 for x in mine)
        want = sum(x["L/E3_mid"] * x["E3"] for x in ok) / sum(x["E3"] for x in ok) if ok else None
        assert r["合计L/E3"] == (pytest.approx(want) if ok else None)
    chips = _rows(client.get("/api/fin/chip").json())
    got = _rows(d["chip"])
    assert sum(r["公司数"] for r in got) == len(chips)
    assert sum(v for r in got for k, v in r.items() if k.startswith("主导:")) == len([c for c in chips if c["主导资金"]])

    s = client.get("/api/stocks/000333.SZ").json()
    labels = {(h["label"], h["detail"]) for h in s["hits"]}
    assert ("低估", "命中 3/4") in labels and ("兑现型", "我的规则") in labels
    assert any(h["label"] == "PB-ROE" and h["detail"].startswith("B 组") for h in s["hits"])
    assert any(h["label"] == "季报跟踪" and "超预期" in h["detail"] for h in s["hits"])
    assert s["annual"]["periods"][-1] == "2025-12-31"
    assert [i["item"] for i in s["annual"]["items"]] == ["营业总收入", "归母净利润", "毛利率"]
    assert s["annual"]["items"][2]["pct"] is True
    assert len(s["quarters"]["periods"]) == 12
    assert s["chip"] is None

    # A+H：用 H 股代码也能找到，筹码按 A 股代码汇总
    h = client.get("/api/stocks/1398.HK").json()
    assert h["security"]["company_id"] == "601398.SH" and h["main"]["name"] == "工商银行"
    assert h["chip"]["main"]["code"] == "601398.SH" and len(h["chip"]["series"]["rows"]) == 2
    hk = client.get("/api/stocks/0700.HK").json()
    assert hk["main"] is None and hk["chip"]["main"]["主导资金"] == "境外/港资（推定）"

    sr = client.get("/api/search", params={"q": "mdjt"}).json()
    assert sr["stocks"][0]["code"] == "000333.SZ"
    assert client.get("/api/search", params={"q": "agkb"}).json()["apps"][0]["id"] == "board"
    assert (
        client.get("/api/search", params={"q": "个股主表"}).json()["datasets"][0]["id"]
        == "fin.stock_main"
    )

    v = client.get("/api/stocks/600519.SH/valuation").json()
    assert v["ok"] and v["freq"] == "M" and v["windows"]["5y"]["current"] == 7.0
    v = client.get("/api/stocks/000333.SZ/valuation").json()
    assert v["ok"] and v["freq"] == "Q"

    # 结果表没重新生成：警告级，等待确认，当前数据不变
    v0 = client.get("/api/fin/meta").json()["version"]
    info = _run(client)
    assert info["status"] == "awaiting_confirm", info
    assert any("与当前数据相同" in w for w in info["warnings"])
    assert client.get("/api/fin/meta").json()["version"] == v0
    assert client.post(f"/api/tasks/runs/{info['id']}/confirm", headers=H).status_code == 200
    assert client.get("/api/fin/meta").json()["version"] != v0


def test_import_blocked_keeps_current(client, tmp_path):
    res = write_results(tmp_path / "results")
    client.put("/api/env/sources", json={"wb_results": str(res)}, headers=H)
    assert _run(client)["status"] == "succeeded"
    v0 = client.get("/api/fin/meta").json()["version"]
    (res / "meta.json").unlink()
    info = _run(client)
    assert info["status"] == "failed" and "没有读取" in info["error"]
    assert client.get("/api/fin/meta").json()["version"] == v0


def test_valuation_without_db(client, tmp_path):
    res = write_results(tmp_path / "results")
    client.put("/api/env/sources", json={"wb_results": str(res)}, headers=H)
    _run(client)
    v = client.get("/api/stocks/600519.SH/valuation").json()
    assert not v["ok"] and "没有登记财务数据库" in v["reason"]


# ---------------------------------------------------------------- PB 分位
def test_disclosure_alignment():
    assert valuation.disclosure_deadline(D(2025, 12, 31)) == D(2026, 4, 30)
    assert valuation.disclosure_deadline(D(2026, 6, 30)) == D(2026, 8, 31)
    mcap = [(D(2026, 3, 31), 100.0), (D(2026, 6, 30), 120.0), (D(2026, 9, 30), 130.0)]
    eq = [
        (D(2025, 9, 30), 50.0),
        (D(2025, 12, 31), 60.0),
        (D(2026, 3, 31), 65.0),
        (D(2026, 6, 30), 70.0),
    ]
    pb = dict(valuation.quarterly_pb(mcap, eq))
    # 3/31 时年报还没到截止日，只能用三季报；6/30 用一季报；9/30 用半年报
    assert pb[D(2026, 3, 31)] == pytest.approx(2.0)
    assert pb[D(2026, 6, 30)] == pytest.approx(120 / 65)
    assert pb[D(2026, 9, 30)] == pytest.approx(130 / 70)


def test_pb_same_basis():
    old, new = D(2026, 9, 30), D(2026, 12, 4)
    same = [(old, 100.0, "ifind"), (new, 101.0, "ifind"), (new, 100.0, "wind")]
    assert valuation.same_basis(same) == ([(old, 100.0), (new, 100.0)], False)
    ah = [(old, 65.0, "ifind"), (new, 65.0, "ifind"), (new, 100.0, "wind")]
    assert valuation.same_basis(ah) == ([(new, 100.0)], True)
    # 永续债：没取过的报告期用之前最近一次的；最早那次之前不知道余额，发过的公司这一期不要
    eq = [(D(2019, 12, 31), 100.0), (D(2020, 12, 31), 100.0), (D(2021, 3, 31), 100.0), (D(2021, 12, 31), 100.0)]
    got = valuation.common_equity(eq, {D(2020, 12, 31): 30.0, D(2021, 12, 31): 0.0})
    assert [v for _, v in got] == [70, 70, 100]
    assert valuation.common_equity(eq, {}) == eq


def test_percentile_window_and_min_points():
    s = [(D(2010 + i // 12, i % 12 + 1, 28), float(i)) for i in range(120)]
    w = valuation.summarize(s, "M", 0.0, D(2020, 1, 15), 5)
    assert w["points"] == 61 and w["percentile"] == pytest.approx(1 / 61)
    w = valuation.summarize(s[:5], "M", None, None, None)
    assert w["percentile"] is None and "样本不足" in w["note"]
    assert valuation.summarize(s[:4], "Q", None, None, None)["percentile"] == 1.0


def test_pb_history_reasons(tmp_path):
    assert "不存在" in valuation.pb_history(tmp_path / "none.duckdb", "600519.SH")["reason"]
    bad = tmp_path / "bad.duckdb"
    bad.write_bytes(b"not a duckdb file" * 100)
    r = valuation.pb_history(bad, "600519.SH")
    assert not r["ok"] and r["reason"]
    db = write_duckdb(tmp_path / "f.duckdb")
    r = valuation.pb_history(db, "999999.SH")
    assert not r["ok"] and "没有该标的" in r["reason"]


def test_pb_history_follows_db_update(tmp_path, monkeypatch):
    """财务库当天更新后马上用新数据；更新途中打不开时先显示上次读到的，并写明。"""
    import duckdb

    db = write_duckdb(tmp_path / "f.duckdb")
    n = len(valuation.pb_history(db, "600519.SH")["series"])
    real, opened = duckdb.connect, []
    monkeypatch.setattr(duckdb, "connect", lambda *a, **k: opened.append(1) or real(*a, **k))
    valuation.pb_history(db, "600519.SH")
    assert not opened  # 文件没变，不重复打开
    con = real(str(db))
    con.execute("insert into pbroe_pb values ('600519.SH', '2026-12-31', '2026-12-31', 9.9, 0, 'ifind', now())")
    con.close()

    def locked(*a, **k):
        raise OSError("file is being used by another process")

    monkeypatch.setattr(duckdb, "connect", locked)
    r = valuation.pb_history(db, "600519.SH")
    assert r["ok"] and len(r["series"]) == n and "上次读到" in r["source"]
    monkeypatch.setattr(duckdb, "connect", real)
    r = valuation.pb_history(db, "600519.SH")
    assert len(r["series"]) == n + 1 and r["series"][-1][1] == 9.9 and "上次读到" not in r["source"]


# ---------------------------------------------------------------- 对账比较规则
def _reconcile():
    p = Path(__file__).resolve().parents[1] / "scripts" / "reconcile_fin.py"
    spec = importlib.util.spec_from_file_location("reconcile_fin", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_reconcile_same_rules():
    r = _reconcile()
    assert r.same("✓", 1, "flag") and r.same("", 0, "flag") and r.same(None, 0, "flag")
    assert not r.same("✓", 0, "flag")
    assert r.same(1.0, 1.00005, "num") and not r.same(1.0, 1.01, "num")
    assert r.same(None, float("nan"), "num") and not r.same(None, 1.0, "num")
    assert r.same(11.86, 0.1186, "pct100")
    assert r.same(dt.datetime(2026, 9, 30), D(2026, 9, 30), "date")
    assert r.same("—", None, "text") and r.same("平台叙事", "平台叙事", "text")


def test_import_older_results_need_confirm(client, tmp_path):
    folder = tmp_path / "结果"
    write_results(folder, generated_at="2026-12-18T21:00:00+08:00")
    r = client.put("/api/env/sources", json={"wb_results": str(folder)}, headers=H)
    assert r.status_code == 200, r.text
    assert _run(client)["status"] == "succeeded"
    write_results(folder, generated_at="2026-09-01T21:00:00+08:00")
    info = _run(client)
    assert info["status"] == "awaiting_confirm"
    assert any("更旧" in w and "2026-09-01" in w for w in info["warnings"])


def test_quality_warnings_date_regression():
    from pathlib import Path

    from workbench.modules.fin.contract import Results, quality_warnings

    def meta(gen, snap, rep):
        return {"generated_at": gen, "数据日期": {"行情快照日": snap, "财务最新报告期": rep}}

    prev = meta("2026-12-18T21:00:00+08:00", "2026-12-18", "2026-09-30")
    # 生成时间更新，但里面的行情和财报倒退
    w = quality_warnings(Results(Path(), meta("2026-12-20T21:00:00+08:00", "2026-12-04", "2026-06-30")), prev, None)
    assert len(w) == 2 and "行情快照日" in w[0] and "财务最新报告期" in w[1]
    ok = meta("2026-12-20T21:00:00+08:00", "2026-12-18", "2026-09-30")
    assert quality_warnings(Results(Path(), ok), prev, None) == []
    # 时区写法不同不能误判；读不出的时间不比较
    same_later = meta("2026-12-18T14:00:00+00:00", "2026-12-18", "2026-09-30")
    assert quality_warnings(Results(Path(), same_later), prev, None) == []
    assert quality_warnings(Results(Path(), meta(None, None, None)), prev, None) == []
