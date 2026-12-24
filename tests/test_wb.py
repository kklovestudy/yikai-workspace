"""财务数据更新（modules/wb）：在副本上算、备份后替换、失败和断电后恢复、只有数据库也能生成。"""

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time

import duckdb
import openpyxl
import pytest
from fastapi.testclient import TestClient
from ifind_fake import Fake
from wb_sample import SRC, make_root, refresh

from workbench.modules.fin import dbguard
from workbench.modules.wb import files, pipeline
from workbench.modules.wb.watch import DbWatcher
from workbench.server import create_app

PORT = 18797
TOKEN = "test-token"
H = {"X-Workbench-Token": TOKEN}
OLD, NEW = "2026-12-04", "2026-12-21"


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    root = make_root(tmp_path_factory.mktemp("wb") / "财务工作台")
    refresh(root / pipeline.WIND, dt.date(2026, 12, 21), 1.1)
    return root


@pytest.fixture
def root(sample, tmp_path):
    return shutil.copytree(sample, tmp_path / "财务工作台")


@pytest.fixture
def client(tmp_path, monkeypatch):
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(d))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}", headers=H) as c:
        r = c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "测试"})
        assert r.status_code == 200, r.text
        yield c


def _sources(client, **paths):
    assert client.put("/api/env/sources", json={k: str(v) for k, v in paths.items()}).status_code == 200


def _wait(client, rid, timeout=120):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        info = client.get(f"/api/tasks/runs/{rid}").json()
        if info["status"] not in ("queued", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("任务超时")


def _run(client, task, **params):
    r = client.post(f"/api/tasks/{task}/run", json={"params": params})
    assert r.status_code == 202, r.text
    return _wait(client, r.json()["id"])


def _tree(root):
    """文件夹里全部文件的内容，用来确认一个字节都没动。"""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _date(client):
    r = client.get("/api/fin/meta")
    return r.json()["meta"]["数据日期"]["行情快照日"] if r.status_code == 200 else None


# ---------------------------------------------------------------- 和原财务工作台不同的口径
FIXED = """
import datetime as dt, json
from workbench.modules.wb.core import calc, db, parquet_export
from workbench.modules.wb.core.config import load_params

con, p, code = db.connect(), load_params(), "000333.SZ"
def put(year, month, day, **items):
    for item, v in items.items():
        con.execute("delete from fin_fact where code=? and period=? and item=?", [code, dt.date(year, month, day), item])
        con.execute("insert into fin_fact by name select ? as code, ? as period, ? as item, ?::double as value, "
                    "'wind' as source, now() as fetched_at", [code, dt.date(year, month, day), item, v])

put(2026, 9, 30, cash=100, trading_fin_assets=50, st_loan=60, ncl_due_1y=20, lt_loan=10, bonds_payable=5)
r = calc.master(con, p)
m = r["master"].set_index("code")
before = calc.earnings_volatility(con, p).set_index("code"), calc.realisation(con, p)[1].set_index("code")
put(2024, 12, 31, net_profit_parent=-10, operating_cash_flow=-20, equity_parent=-5)
s = parquet_export.fin_series_table(con, p, r["meta"])
s = s[(s["code"] == code) & (s["period"] == dt.date(2024, 12, 31)) & (s["频率"] == "年")]["项目"].tolist()
put(2024, 12, 31, net_profit_parent=352)
con.execute("insert into fin_fact by name select * replace (date '2026-12-31' as period) from fin_fact "
            "where code='600519.SH' and item='net_profit_parent' and period=date '2025-12-31'")
after = calc.earnings_volatility(con, p).set_index("code"), calc.realisation(con, p)[1].set_index("code")
import pandas as pd
x = pd.DataFrame({"E0": [100, 10, 100, -5], "dy_ttm": [2, 5, None, 1], "market_cap": [2500.0] * 4, "total_shares": [250.0] * 4,
                  "payout_ratio_2025": [16, 1950, 30, None], "dps_pretax_2025": [None] * 4})
pay = [calc.payout_ratio(d, 2025).round(6).astype(object).where(lambda s: s.notna(), None).tolist() for d in (x, x.assign(dy_ttm=None), x.assign(dy_ttm=[2, None, None, None], payout_ratio_2025=[16, -5, 30, None]))]
p.update(t1_auto="是")
first = [round(calc.first_period(p, d, 2026), 3) for d in (dt.date(2026, 6, 30), dt.date(2026, 12, 31), dt.date(2027, 1, 31), dt.date(2030, 1, 1))]
def steady(day, base):  # 每年 7 月 1 日把上年利润全部派掉、利润不变的公司：哪天算 L/E3 都是 1
    from workbench.modules.wb.core import dcf
    left = (dt.date(base + 1, 12, 31) - day).days / 365.25 + 0.5
    e = pd.DataFrame({"net_profit_parent_%d" % base: [10.0], "payout_ratio_%d" % base: [100.0], "dps_pretax_%d" % base: [None], "total_shares": [1.0]})
    ex = sum(10 / 1.1 ** (left + k) for k in range(400))
    v = ex + (10 if day < dt.date(base + 1, 7, 1) else 0)  # 除息前还含上年股息
    v -= calc.unpaid_dividend(e, p, day, base)[0]
    return round(float(dcf.solve_L([v], [10], [10], [10], 0.1, 0, 7, calc.first_period(p, day, base + 1))[0][0]) / 10, 2)
flat = [steady(dt.date(*d), b) for *d, b in ((2026, 5, 1, 2025), (2026, 6, 30, 2025), (2026, 7, 2, 2025), (2026, 12, 31, 2025), (2027, 4, 30, 2025))]
p.update(t1_auto="否", t1=0.5)
first.append(calc.first_period(p, dt.date(2026, 6, 30), 2026))
p.update(t1_auto="是", t1=1)
def annual(stock, npm, years=range(2020, 2026), debt=100, cash=15):  # 收入 100、资产 200、净资产 100，净利润按年给
    for y, v in zip(years, npm):
        for item, x in (("revenue", 100), ("net_profit_parent", v), ("total_assets", 200), ("equity_parent", 100),
                        ("total_liabilities", debt), ("operating_cash_flow", cash)):
            con.execute("insert into fin_fact by name select ? as code, ? as period, ? as item, ?::double as value, "
                        "'wind' as source, now() as fetched_at", [stock, dt.date(y, 12, 31), item, x])
annual("A1", [15] * 6); annual("A2", [15, 15, 15, 9, 15, 15]); annual("A3", [15, 15, 15, -1, 15, 15])
annual("A4", [30, 2, 30, 2, 5, 2]); annual("A5", [15] * 3, range(2023, 2026))
annual("B1", [15] * 6, debt=141); annual("B2", [15] * 6, cash=10); annual("B3", [15] * 6, debt=140, cash=10.6)
annual("B4", [15] * 6, cash=None)
b = calc.business_type(con, p).set_index("code")
tiers = {c: b.at[c, "折现率档"] for c in ("A1", "A2", "A3", "A4", "A5", "B1", "B2", "B3", "B4", "601398.SH")}
for i in range(30):  # 每年都有 30 家发过永续债，才算取过这个科目
    annual(f"P{i}", [15] * 6)
    for y in range(2020, 2026):
        con.execute("insert into fin_fact by name select ? as code, ? as period, 'other_equity' as item, 50.0::double as value, "
                    "'wind' as source, now() as fetched_at", [f"P{i}", dt.date(y, 12, 31)])
annual("A6", [11] * 6)
for y in range(2020, 2026):
    con.execute("insert into fin_fact by name select ? as code, ? as period, 'other_equity' as item, 50.0::double as value, "
                "'wind' as source, now() as fetched_at", ["A6", dt.date(y, 12, 31)])
b2 = calc.business_type(con, p).set_index("code")
tiers["A6"] = b2.at["A6", "折现率档"]  # 剔除后 ROE 是 (11 - 2) / 50 = 18%
con.execute("delete from fin_fact where item='other_equity' and period=date '2022-12-31'")
a = calc.fin_wide(con, ["net_profit_parent", "equity_parent", "other_equity"])
a = a[a["q"] == 4]
partial = bool(calc.common_equity(a, 5)["equity_parent"].equals(a["equity_parent"]))  # 缺一年就都不剔除
put(2026, 9, 30, equity_parent=1000, other_equity=200)
from workbench.modules.wb.core import pbroe
pbroe.sync_live(con, p)
live = con.execute("select mv / pb from pbroe_pb where code=? and source='wind_snap' order by month_end desc limit 1", [code]).fetchone()[0]
pb = calc.master(con, p)["master"].set_index("code").loc[code]
pb = bool(abs(pb["PB"] - pb["market_cap"] / 800) < 1e-9)
def ytd(year, *v):
    return [{"code": "x", "year": year, "q": q, "net_profit_parent": n} for q, n in zip((1, 2, 3, 4), v)]
w = [*ytd(2020, 10, 20, 30, 40), *ytd(2021, 10, 20, 30, 40), *ytd(2022, 10, 20, 30, 40), *ytd(2023, 10, 20, 30, 40)]
def fc(*rows):
    f = calc.forecast_year(pd.DataFrame([*w, *rows]))
    r = f[f["year"] == rows[-1]["year"]].iloc[-1]
    return [None if pd.isna(v) else round(v, 4) for v in (r["外推"], r["外推误差"])]
forecast = {
    "up": fc(*ytd(2024, 10, 20, 43.2)),                                # 同比 1.44 倍，剩余 10 × 1.2
    "impaired": fc(*ytd(2024, 10, 20, 30, 12), *ytd(2025, 10, 20, 30)),  # 去年四季度大额减值，剩余用三年中位数
    "loss": fc(*ytd(2024, -5)), "ly_loss": fc(*ytd(2024, -5, -5, -5, 5), *ytd(2025, 10)), "annual": fc(*ytd(2024, 10, 20, 30, 50)),
    "q4_loss": fc(*ytd(2024, 10, 20, 50, 40), *ytd(2025, 10, 20, 50, 40), *ytd(2026, 10, 20, 50)),  # 四季度常亏，按 0
}
def flow(code, *v):  # 年, 季, 经营现金流；净利润每季 25
    return pd.DataFrame([{"code": code, "year": y, "q": q, "operating_cash_flow": x, "net_profit_parent": 25 * q} for y, q, x in v])
years3 = [(2023, 4, 100), (2024, 4, 100), (2025, 4, 100)]
cash = calc.cash_ratio(pd.concat([
    flow("roll", (2023, 3, 90), *years3, (2026, 3, 15)),  # 15 + 300 - 90 = 225，净利 300
    flow("annual", (2022, 4, 999), *years3), flow("gap", *years3, (2026, 3, 15)), flow("short", *years3[1:])])).round(4)
cash = {k: None if pd.isna(v) else v for k, v in cash.items()}
print(json.dumps({
    "cash": cash, "first": first, "flat": flat, "tpl": bool((m["兑现型_模板规则"] & ~m["L/E3_mid"].between(0.8, 1.3)).sum() == 0), "tiers": tiers, "bank": b.at["601398.SH", "杜邦类型"], "rate": m["折现率"].tolist(),
    "same": bool((m["L/E3"] - m["L/E3_low"].where(m["折现率"] == 0.08, m["L/E3_mid"])).abs().max() < 1e-9), "forecast": forecast, "partial": partial, "live": round(live, 6), "pb": pb, "pay": pay, "net": m.at[code, "净现金"], "bank_blank": bool(m["净现金"].isna()["601398.SH"]), "series": s,
    "vol_years": [int(x[0].at[code, "波动率样本年数"]) for x in (before, after)],
    "real_years": [int(x[1].at[code, "兑现率_样本年数"]) for x in (before, after)],
}, ensure_ascii=False))
"""


def test_fixed_formulas(root):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(SRC), "WB_ROOT": str(root)}
    r = subprocess.run([sys.executable, "-c", FIXED], check=False, env=env, capture_output=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout.splitlines()[-1])
    assert d["net"] == 100 + 50 - 60 - 20 - 10 - 5 and d["bank_blank"]  # 短期借款、一年内到期的也要扣
    # 含中期分红；封顶 100%；没有派息按 0；亏损不算。整列没有股息率时退回年报口径
    assert d["pay"] == [[0.5, 1, 0, None], [0.16, 1, 0.3, None], [0.16, 0, 0.3, None]]
    assert d["partial"] and d["pb"] and d["live"] == 800
    assert d["forecast"] == {"up": [55.2, 0.05], "impaired": [40, 0.05], "loss": [-5, 0.05], "ly_loss": [None, 0.05], "annual": [50, None], "q4_loss": [50, d["forecast"]["q4_loss"][1]]}
    assert d["flat"] == [1] * 5 and d["tpl"]
    assert d["first"] == [1.004, 0.5, 0.415, 0.167, 0.5]  # 跨年时连续；填“否”用固定值
    # 滚动到最新季报；缺三年前同期的退回三个年报；不足三年没有数
    assert d["cash"] == {"roll": 0.75, "annual": 1, "gap": 1, "short": None}
    # 稳定高 ROE 用低档，但负债率超过 70%、现金流不到净利 70% 或缺现金流的用中档；一年低于 10% 用中档；亏过或大起大落用高档；年报不足、金融用中档
    assert d["tiers"] == {"A1": "low", "A2": "mid", "A3": "high", "A4": "high", "A5": "mid", "A6": "low",
                          "B1": "mid", "B2": "mid", "B3": "low", "B4": "mid", "601398.SH": "mid"}
    assert d["bank"] == "金融" and d["same"]
    assert "资产负债率" in d["series"]
    assert not {"经营现金流/归母", "ROE(期末)"} & set(d["series"])  # 负数除以负数不显示
    assert d["vol_years"] == [6, 6] and d["real_years"] == [1, 1]  # 别家先发年报，不影响这家的窗口


# ---------------------------------------------------------------- 真实跑 core
def test_update_end_to_end(client, root):
    import duckdb

    db = root / pipeline.DB
    before = db.read_bytes()
    _sources(client, finance_db=db)  # 取数表在财务工作台文件夹里，不用登记
    info = _run(client, "fin.update")
    assert info["status"] == "succeeded", (info["error"], info["details"])
    assert _date(client) == NEW and NEW in info["summary"]
    con = duckdb.connect(str(db), read_only=True)
    assert str(con.execute("select max(trade_date) from mkt_snap").fetchone()[0]) == NEW
    con.close()
    meta = json.loads((root / pipeline.RESULTS / "meta.json").read_text(encoding="utf-8"))
    assert meta["workbook"] == str(root / pipeline.BOOK) and (root / pipeline.BOOK).is_file()
    assert list((root / "_系统" / "更新日志").glob("*.md")) and list((root / "_系统" / "已入库").glob("*.xlsx"))
    base = files.base_dir(db)
    backup = next((base / "备份").iterdir())
    assert next(backup.glob("*_finance.duckdb")).read_bytes() == before
    assert not list((base / "进行中").iterdir())
    assert not list(root.rglob("*.tmp"))


def test_build_from_database_only(client, root, tmp_path):
    db = tmp_path / "U盘" / "finance.duckdb"
    db.parent.mkdir()
    shutil.copy2(root / pipeline.DB, db)
    before = db.read_bytes()
    _sources(client, finance_db=db)
    watcher = DbWatcher(client.app.state.wb, client.app.state.tasks)
    assert watcher.check_once() == "settling"  # 刚复制完，可能还没写完
    os.utime(db, (time.time() - 3600,) * 2)
    assert watcher.check_once() == "started"
    info = _wait(client, client.app.state.tasks.runs()[0].id)
    assert info["status"] == "succeeded", (info["error"], info["details"])
    assert _date(client) == OLD
    assert db.read_bytes() == before and [p.name for p in db.parent.iterdir()] == [db.name]
    assert watcher.check_once() == "unchanged"
    assert DbWatcher(client.app.state.wb, client.app.state.tasks).check_once() == "unchanged"


def test_reads_again_after_old_program(client, root):
    """原程序导入过的取数表，工作台还要再读一次；自己读过的不重复读。"""
    import duckdb

    path = root / pipeline.WIND
    refresh(path, dt.date(2026, 12, 22), 1.1)
    con = duckdb.connect(str(root / pipeline.DB))
    con.execute("insert into file_log values (?,?,?,?,now()::timestamp)", [hashlib.sha256(path.read_bytes()).hexdigest(), path.name, "Wind取数表", "旧"])
    con.close()
    _sources(client, finance_db=root / pipeline.DB)
    for _ in range(2):
        info = _run(client, "fin.update")
        assert info["status"] == "succeeded", (info["error"], info["details"])
    con = duckdb.connect(str(root / pipeline.DB), read_only=True)
    days = con.execute("select count(*) from mkt_snap where trade_date='2026-12-22'").fetchone()[0]
    logs = con.execute("select count(*) from file_log where kind='Wind取数表' and result<>'旧'").fetchone()[0]
    con.close()
    assert days > 0 and logs == 1


def test_new_columns(client, root):
    """旧取数表没有新列照常导入并自动补列；成交额合计按第 2 行的天数换算成日均。"""
    import duckdb
    import openpyxl

    path = root / pipeline.WIND
    wb = openpyxl.load_workbook(path)
    ws = wb["行情"]
    ws.delete_cols(next(c.column for c in ws[5] if c.value == "mkt:amount_nd"))
    wb.save(path)
    _sources(client, finance_db=root / pipeline.DB)
    assert _run(client, "fin.update")["status"] == "succeeded"

    wb = openpyxl.load_workbook(path)
    assert "fin:operating_profit" in [c.value for c in wb["财务"][5]]
    for page in ("财务", "财务-年报"):  # 其他权益工具：合计、优先股、永续债，报告期跟 C2 走
        ws = wb[page]
        cells = [c for c in ws[5] if str(c.value).startswith("fin:other_equity")]
        assert [ws.cell(4, c.column).value for c in cells] == [
            "bs_other_equity_instruments", "bs_other_equity_instruments_PRE", "bs_perpetual_debt"]
        assert all('"rptDate="&TEXT($C$2,"yyyymmdd")' in ws.cell(6, c.column).value for c in cells)
    ws = wb["财务-年报"]  # 历史年末：报告期在各列第 2 行
    cells = [c for c in ws[5] if str(c.value).startswith("hist:other_equity")]
    assert [ws.cell(2, c.column).value.date() for c in cells] == [dt.date(y, 12, 31) for y in range(2020, 2026)]
    assert all(f'"rptDate="&TEXT({c.column_letter}$2,"yyyymmdd")' in ws.cell(6, c.column).value for c in cells)
    ws = wb["行情"]
    cell = next(c for c in ws[5] if c.value == "mkt:amount_nd")
    assert ws.cell(2, cell.column).value == 120
    assert ws.cell(4, cell.column).value == "amt_nd"
    assert f'"days="&(1-{cell.column_letter}$2)' in ws.cell(6, cell.column).value
    ws.cell(2, cell.column).value = 60
    wb.save(path)

    refresh(path, dt.date(2026, 12, 22), 1.1)
    wb = openpyxl.load_workbook(path)
    ws = wb.create_sheet("财务")
    for row in ([], [None, None, dt.datetime(2026, 9, 30)], [], [], ["导入键", None, "fin:other_equity", "fin:other_equity_perp"],
                ["601398.SH", None, 3000.0, 2500.0], ["600519.SH", None, None, None]):
        ws.append(row)
    ws = wb.create_sheet("财务-年报")
    day = [dt.datetime(y, 12, 31) for y in (2025, 2020, 2025)]
    for row in ([], [None, None, day[0], day[1], day[2], "未填"], [], [],
                ["导入键", None, "fin:other_equity", *(f"hist:other_equity:{y}" for y in (2020, 2025, 2021))],
                ["601398.SH", None, 2900.0, 2000.0, 9.0, 9.0]):
        ws.append(row)
    wb.save(path)
    info = _run(client, "fin.update")
    assert info["status"] == "succeeded", (info["error"], info["details"])
    con = duckdb.connect(str(root / pipeline.DB), read_only=True)
    got = con.execute("select count(*), max(value) from mkt_snap where item='amount_6m' and trade_date='2026-12-22'").fetchone()
    other = con.execute("select code, item, value from fin_fact where item like 'other_equity%' and period='2026-09-30' order by item").fetchall()
    hist = con.execute("select period, value from fin_fact where item='other_equity' and period<'2026-01-01' order by period").fetchall()
    con.close()
    # 历史列按自己的报告期入库；和 C2 同期的以原列为准；日期填错的不导入
    assert hist == [(dt.date(2020, 12, 31), 2000.0), (dt.date(2025, 12, 31), 2900.0)]
    assert other == [("601398.SH", "other_equity", 3000.0), ("601398.SH", "other_equity_perp", 2500.0)]  # 没有的留空，不当 0
    assert got == (3, 6.0)  # 360 万万元 ÷ 60 天 = 6 亿元


@pytest.mark.parametrize(("scale", "days"), [(1e4, 60), (1e-4, 60), (30, 1)])
def test_wrong_amount_unit_is_skipped(client, root, scale, days):
    """成交额写成元、亿元，或者天数填错，和总市值对不上：这一列不导入，其他列照常。"""
    import duckdb
    import openpyxl

    path = root / pipeline.WIND
    refresh(path, dt.date(2026, 12, 22), 1.1)
    wb = openpyxl.load_workbook(path)
    ws = wb["行情"]
    col = next(c.column for c in ws[5] if c.value == "mkt:amount_nd")
    ws.cell(2, col).value = days
    for r in range(6, ws.max_row + 1):
        if ws.cell(r, col).value is not None:
            ws.cell(r, col).value *= scale
    wb.save(path)
    _sources(client, finance_db=root / pipeline.DB)
    info = _run(client, "fin.update")
    assert info["status"] == "succeeded", (info["error"], info["details"])
    con = duckdb.connect(str(root / pipeline.DB), read_only=True)
    got = dict(con.execute("select item, count(*) from mkt_snap where trade_date='2026-12-22' group by item").fetchall())
    con.close()
    assert got["market_cap"] == 3 and "amount_6m" not in got


# ---------------------------------------------------------------- 取数表拆成日常、财报两份
def _split(root, folder):
    """把样本取数表拆成两份：日常是刷新过的行情，财报只有一家公司的一个科目。"""
    folder.mkdir(parents=True, exist_ok=True)
    daily, fin = folder / pipeline.WIND_DAILY, folder / pipeline.WIND_FIN
    shutil.move(root / pipeline.WIND, daily)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "财务"
    for row in ([], [None, None, dt.datetime(2026, 9, 30)], [], [], ["导入键", None, "fin:other_equity"], ["601398.SH", None, 3000.0]):
        ws.append(row)
    wb.save(fin)
    return daily, fin


def _pages(path):
    book = openpyxl.load_workbook(path, read_only=True)
    names = book.sheetnames
    book.close()
    return names


OTHER = "select value from fin_fact where item='other_equity' and period='2026-09-30'"
CAPS = "select count(*) from mkt_snap where item='market_cap' and trade_date='2026-12-{}'"


def test_split_workbooks(client, root, tmp_path):
    """两份分别登记、一起导入；之后只刷新日常那份，财报数据还在，重建时各补各的列。"""
    daily, fin = _split(root, tmp_path / "取数表")
    _sources(client, finance_db=root / pipeline.DB, wind_xlsx=daily, wind_fin_xlsx=fin)
    info = _run(client, "fin.update")
    assert info["status"] == "succeeded", (info["error"], info["details"])
    assert NEW in info["summary"] and "相同" not in info["summary"]
    assert _sql(root, OTHER) == [(3000.0,)] and _sql(root, CAPS.format(21)) == [(3,)]
    # 财报样本缺列，自动重建；两份都没有混进另一份的页，原来的文件名也没有冒出来
    assert _pages(fin) == ["使用说明", "财务", "财务-年报"] and "行情" in _pages(daily) and "财务" not in _pages(daily)
    assert not (root / pipeline.WIND).exists()

    refresh(daily, dt.date(2026, 12, 22), 1.2)  # 财报那份刚重建，还没有数值
    kept = fin.read_bytes()
    info = _run(client, "fin.update")
    assert info["status"] == "succeeded", (info["error"], info["details"])
    assert "2026-12-22" in info["summary"] and "相同" not in info["summary"]
    assert _sql(root, OTHER) == [(3000.0,)] and _sql(root, CAPS.format(22)) == [(3,)] and fin.read_bytes() == kept

    assert "只重新计算" in _run(client, "fin.update")["summary"]  # 两份都没有新数据


def test_split_only_reports(client, root, tmp_path):
    """只有财报那份也能更新，行情不动；登记在“日常”那一格也认得。"""
    fin = _split(root, tmp_path / "取数表")[1]
    before = _sql(root, "select * from mkt_snap order by all")
    _sources(client, finance_db=root / pipeline.DB, wind_xlsx=fin)
    info = _run(client, "fin.update")
    assert info["status"] == "succeeded", (info["error"], info["details"])
    assert _sql(root, OTHER) == [(3000.0,)] and _sql(root, "select * from mkt_snap order by all") == before
    assert _pages(fin) == ["使用说明", "财务", "财务-年报"]


def test_split_daily_not_refreshed(client, root, tmp_path):
    """日常那份没有出数、财报也没有新数据：停下来，什么都不改。"""
    daily, fin = _split(root, tmp_path / "取数表")
    for path in (daily, fin):
        book = openpyxl.load_workbook(path)
        for ws in book:
            for row in ws.iter_rows(min_row=6, min_col=2):
                for c in row:
                    c.value = None
        book.save(path)
    _sources(client, finance_db=root / pipeline.DB, wind_xlsx=daily, wind_fin_xlsx=fin)
    before = _tree(root)
    info = _run(client, "fin.update")
    assert info["status"] == "failed" and "取数表里还没有数值" in "".join(info["details"])
    assert _tree(root) == before


def test_find_workbooks(client, root, tmp_path):
    """放在财务工作台文件夹里的不用登记，拆开的优先；两格登记成同一种时说清楚。"""
    lay = pipeline.layout_of(root / pipeline.DB)
    old = root / pipeline.WIND
    assert pipeline._find_wind(lambda _: None, lay) == [old]
    keep = tmp_path / "单份.xlsx"
    shutil.copy2(old, keep)
    daily, fin = _split(root, root)
    shutil.copy2(keep, old)
    assert pipeline._find_wind(lambda _: None, lay) == [daily, fin]
    assert pipeline._find_wind({"wind_xlsx": keep}.get, lay) == [keep, fin]
    assert pipeline._wind_name(daily, True) == pipeline.WIND_DAILY and pipeline._wind_name(fin, False) == pipeline.WIND_FIN
    _sources(client, finance_db=root / pipeline.DB, wind_xlsx=daily, wind_fin_xlsx=keep)
    info = _run(client, "fin.update")
    assert info["status"] in ("failed", "blocked") and "同一种" in info["error"]


def test_rebuild_keeps_amount_days(tmp_path):
    """用户在取数表里改过的天数，重建后保留；没有这一列时用默认值。"""
    import os
    import subprocess
    import sys

    import openpyxl

    path = tmp_path / "旧表.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "行情"
    ws["C5"], ws["C2"] = "mkt:amount_nd", 90
    wb.save(path)
    code = ("import sys; from pathlib import Path; from workbench.modules.wb.core import wind; "
            "print(wind._amount_days(Path(sys.argv[1])), wind._amount_days(Path(sys.argv[1] + '无')))")
    env = {**os.environ, "WB_ROOT": str(tmp_path)}
    out = subprocess.run([sys.executable, "-c", code, str(path)], env=env, check=True, capture_output=True, text=True).stdout
    assert out.split() == ["90", "120"]


# ---------------------------------------------------------------- 失败时原文件不动
def _fake(monkeypatch, code):
    monkeypatch.setattr(pipeline, "_command", lambda root, mode, args=None: [sys.executable, "-c", code, str(root), mode])


@pytest.mark.parametrize("code", [
    "print('① 读取'); raise SystemExit(1)",
    "print('   ⚠ PB-ROE选股月度 PB 写入失败（不影响工作台）：x')",
    "print('取数表里还没有数值——请先在 Wind 插件中刷新')",
    "print('完成')",  # 说完成了，但没有写出结果
])
def test_failure_changes_nothing(client, root, monkeypatch, code):
    _sources(client, finance_db=root / pipeline.DB)
    before = _tree(root)
    _fake(monkeypatch, code)
    info = _run(client, "fin.update")
    assert info["status"] == "failed" and "没有" in info["error"] + "".join(info["details"])
    assert _tree(root) == before and _date(client) is None


def test_cancel_kills_process(client, root, monkeypatch):
    _sources(client, finance_db=root / pipeline.DB)
    before = _tree(root)
    _fake(monkeypatch, "import time; print('① 读取', flush=True); time.sleep(60)")
    rid = client.post("/api/tasks/fin.update/run", json={"params": {}}).json()["id"]
    end = time.monotonic() + 30
    while "①" not in client.get(f"/api/tasks/runs/{rid}").json()["message"] and time.monotonic() < end:
        time.sleep(0.05)
    client.post(f"/api/tasks/runs/{rid}/cancel")
    t0 = time.monotonic()
    assert _wait(client, rid)["status"] == "cancelled" and time.monotonic() - t0 < 20
    assert _tree(root) == before


def test_blocked_before_start(client, root, tmp_path):
    db = tmp_path / "finance.duckdb"
    shutil.copy2(root / pipeline.DB, db)
    _sources(client, finance_db=db)
    r = client.post("/api/tasks/fin.update/run", json={"params": {}})  # 点按钮时就提示，不排队
    assert r.status_code == 409 and "没有找到 Wind 取数表" in r.text
    assert not client.app.state.tasks.runs()
    # 手上的库比上次看到的旧
    ws = client.app.state.wb.current_workspace()[0]
    dbguard._save(ws, {"latest_period": "2099-12-31", "fingerprint": "x"})
    assert "以手上这份为准" in _run(client, "fin.build")["error"]


def test_params_copy_follows_workspace(client, root, tmp_path):
    ws = client.app.state.wb.current_workspace()[0]

    class Ctx:
        workspace = ws

        def log(self, text, level="info"):
            pass

    pipeline._copy_params(Ctx(), pipeline.layout_of(root / pipeline.DB), tmp_path / "a")
    assert (ws / pipeline.WS_PARAMS).read_bytes() == (root / pipeline.PARAMS).read_bytes()
    lone = tmp_path / "x" / "finance.duckdb"
    pipeline._copy_params(Ctx(), pipeline.layout_of(lone), tmp_path / "b")
    assert (tmp_path / "b" / pipeline.PARAMS).read_bytes() == (root / pipeline.PARAMS).read_bytes()


# ---------------------------------------------------------------- 替换和恢复
@pytest.fixture
def trio(tmp_path):
    live, new = tmp_path / "live", tmp_path / "new"
    live.mkdir()
    new.mkdir()
    db = live / "finance.duckdb"
    for n in ("finance.duckdb", "b.xlsx", "meta.json"):
        (live / n).write_text("旧" + n, encoding="utf-8")
        (new / n).write_text("新的" + n, encoding="utf-8")
    items = [
        files.Item(db, new / "finance.duckdb"),
        files.Item(live / "b.xlsx", new / "b.xlsx"),
        files.Item(live / "meta.json", None),
        files.Item(live / "日志.md", new / "日志.md"),
        files.Item(live / "meta.json", new / "meta.json"),
    ]
    (new / "日志.md").write_text("新增", encoding="utf-8")
    return db, items


def _live(db):
    return {p.name: p.read_text(encoding="utf-8") for p in db.parent.iterdir() if p.is_file()}


def test_publish_rolls_back(trio, monkeypatch):
    db, items = trio
    before = _live(db)
    real = files._replace

    def fail(src, dst, wait):
        if dst.name == "日志.md":
            raise PermissionError("被占用")
        real(src, dst, wait)

    monkeypatch.setattr(files, "_replace", fail)
    with pytest.raises(PermissionError):
        files.publish(items, files.base_dir(db) / "备份" / "1", wait=0)
    assert _live(db) == before


@pytest.mark.parametrize("steps", [1, 3, 5])
def test_recover_after_power_loss(trio, monkeypatch, steps):
    """替换到第 steps 步时断电：下次启动恢复成旧的；五步都做完了就只补记完成。"""
    db, items = trio
    before = _live(db)
    n = 0

    class PowerLoss(BaseException):
        pass

    def step(real):
        def f(*a):
            nonlocal n
            if n == steps:
                raise PowerLoss
            n += 1
            real(*a)
        return f

    monkeypatch.setattr(files, "_replace", step(files._replace))
    monkeypatch.setattr(files, "_unlink", step(files._unlink))
    monkeypatch.setattr(files, "_restore", lambda *a: None)  # 断电时来不及恢复
    real_save = files._save
    monkeypatch.setattr(files, "_save", lambda d, doc: None if doc["state"] == "done" else real_save(d, doc))
    try:
        files.publish(items, files.base_dir(db) / "备份" / "1", wait=0)
    except PowerLoss:
        pass
    monkeypatch.undo()
    assert files.recover(db, lambda t: None) is (steps < 5)
    assert (_live(db) == before) is (steps < 5)
    assert files.recover(db, lambda t: None) is False


def test_recover_refuses_when_changed(trio, monkeypatch):
    db, items = trio
    folder = files.base_dir(db) / "备份" / "1"
    files.publish(items, folder)
    doc = json.loads((folder / files.JOURNAL).read_text(encoding="utf-8"))
    doc["state"] = "publishing"
    files._save(folder, doc)
    db.write_text("别的程序后来写的内容", encoding="utf-8")
    with pytest.raises(files.RecoveryError):
        files.recover(db, lambda t: None)
    assert db.read_text(encoding="utf-8") == "别的程序后来写的内容"


def test_prune_keeps_two(trio):
    db, _ = trio
    base = files.base_dir(db) / "备份"
    for i in range(4):
        (base / str(i)).mkdir(parents=True)
        files._save(base / str(i), {"state": "done", "items": []})
    (base / "0-我自己放的").mkdir()
    files.prune(db)
    assert sorted(p.name for p in base.iterdir()) == ["0-我自己放的", "2", "3"]


# ---------------------------------------------------------------- 报告
def test_reports(client, root):
    before = _tree(root)
    _sources(client, finance_db=root / pipeline.DB)
    for params, title in (
        ({"kind": "stock", "target": "000333.SZ"}, "000333.SZ"),
        ({"kind": "chain", "target": "整机:000333.SZ;其他:600519.SH", "title": "../样例"}, "样例"),
    ):
        info = _run(client, "fin.report", **params)
        assert info["status"] == "succeeded", info
        assert title in info["summary"]
    rows = client.get("/api/reports").json()["reports"]
    assert {(r["kind"], r["code"]) for r in rows} == {("stock", "000333.SZ"), ("chain", None)}
    for r in rows:
        page = client.get(f"/api/reports/{r['name']}")
        assert page.status_code == 200 and "叙事" in page.text
        assert page.headers["content-security-policy"].startswith("sandbox; default-src 'none'")
    assert client.get("/api/reports/..%2Fworkspace.yaml").status_code == 404
    info = _run(client, "fin.report", kind="stock", target="没有这家公司")
    assert info["status"] == "failed" and "找不到证券" in json.dumps(info, ensure_ascii=False)
    assert _run(client, "fin.report", kind="stock", target="")["status"] == "failed"
    assert _tree(root) == before  # 只读：原文件夹一个字节都不动


# ---------------------------------------------------------------- 导出和改参数
def test_exports(client, root):
    before = _tree(root)
    _sources(client, finance_db=root / pipeline.DB)
    for kind, target in (("个股", "样本乙"), ("财务截面", ""), ("一致预期", ""), ("行情", "2026-12-04"), ("全部指标", "")):
        info = _run(client, "fin.export", kind=kind, target=target)
        assert info["status"] == "succeeded", (kind, info)
    files_ = {f["name"].split("_")[0]: f["name"] for f in client.get("/api/exports").json()["files"]}
    assert set(files_) == {"000333.SZ", "财务截面", "一致预期", "行情", "全部指标"}
    got = client.get(f"/api/exports/{files_['行情']}")
    rows = list(openpyxl.load_workbook(io.BytesIO(got.content)).active.iter_rows(values_only=True))
    caps = {r[0]: r[rows[0].index("总市值(亿元)")] for r in rows[1:]}
    assert caps["000333.SZ"] == 5000  # 两个来源里取 Wind，不是平均
    for kind, target, why in (("个股", "", "请填写股票"), ("行情", "12月4日", "日期请写成"), ("行情", "2020-01-01", "没有"), ("别的", "", "不认识")):
        info = _run(client, "fin.export", kind=kind, target=target)
        assert info["status"] == "failed" and why in json.dumps(info, ensure_ascii=False), info
    assert client.get("/api/exports/没有.xlsx").status_code == 404
    assert _tree(root) == before


def test_blank_workbooks(client, root):
    """重新生成空的取数表：放进工作区，不动手上那份；用的是《指标字典》里改过的字段代码。"""
    book = openpyxl.load_workbook(root / pipeline.PARAMS)
    ws = book["指标字典"]
    row = next(r for r in ws.iter_rows(min_row=2) if r[0].value == "revenue")
    row[4].value = "my_revenue"
    book.save(root / pipeline.PARAMS)
    before = _tree(root)
    _sources(client, finance_db=root / pipeline.DB)
    pages = {}
    for name in (pipeline.WIND_DAILY, pipeline.WIND_FIN):
        info = _run(client, "fin.export", kind=name.removesuffix(".xlsx"))
        assert info["status"] == "succeeded", info
        pages[name] = openpyxl.load_workbook(io.BytesIO(client.get(f"/api/exports/{name}").content))
    assert pages[pipeline.WIND_DAILY].sheetnames == ["使用说明", "一致预期", "行情", "全A代码表"]
    assert pages[pipeline.WIND_FIN].sheetnames == ["使用说明", "财务", "财务-年报"]
    fin = pages[pipeline.WIND_FIN]["财务"]
    col = next(c.column for c in fin[5] if c.value == "fin:revenue")
    assert fin.cell(4, col).value == "my_revenue" and str(fin.cell(6, col).value).startswith("=WSS(")
    assert {fin.cell(r, 1).value for r in range(6, fin.max_row + 1)} == {"600519.SH", "000333.SZ", "601398.SH"}
    assert _tree(root) == before


def _params(client):
    d = client.get("/api/fin/params").json()
    return {i["key"]: i["value"] for i in d["items"]}, {b["code"]: b["model"] for b in d["biz"]}


def test_edit_params(client, root):
    f = root / pipeline.PARAMS
    _sources(client, finance_db=root / pipeline.DB)
    ws = client.app.state.wb.current_workspace()[0]
    old, before = f.read_bytes(), _tree(root)
    values, biz = _params(client)
    assert values["pb_max"] == 1 and biz["600519.SH"] == "品牌消费"

    for bad, why in (({"pb_max": "abc"}, "要填数字"), ({"r_low": 0.2}, "从小到大"), ({"N": 2.5}, "正整数"), ({"xx": 1}, "没有这个参数"), ({}, "没有要改的内容")):
        info = _run(client, "fin.params", values=bad)
        assert info["status"] == "failed" and why in json.dumps(info, ensure_ascii=False), info
    assert "找不到证券" in json.dumps(_run(client, "fin.params", biz={"没有这家": "金融"}), ensure_ascii=False)
    assert _tree(root) == before

    info = _run(client, "fin.params", values={"pb_max": "3", "rate_auto": "否"}, biz={"样本乙": "品牌消费", "600519.SH": ""})
    assert info["status"] in ("succeeded", "awaiting_confirm"), info
    values, biz = _params(client)
    assert values["pb_max"] == 3 and values["rate_auto"] == "否" and values["r_mid"] == 0.1
    assert biz["000333.SZ"] == "品牌消费" and "600519.SH" not in biz and biz["300750.SZ"] == "新能源与高端制造"
    after = _tree(root)
    assert {k for k in after if after[k] != before.get(k)} == {pipeline.PARAMS.as_posix()}  # 只动了参数表
    assert (ws / pipeline.PARAMS_BEFORE).read_bytes() == old
    assert (ws / pipeline.WS_PARAMS).read_bytes() == f.read_bytes()
    assert client.get("/api/fin/meta").json()["meta"]["参数"]["pb_max"] == 3
    assert [x["name"] for x in client.get("/api/exports").json()["files"]] == ["工作台.xlsx"]
    book = openpyxl.load_workbook(f)
    assert book["参数"]["C2"].font.b and book["商业模式"].data_validations.dataValidation


def test_params_kept_when_calc_fails(client, root, monkeypatch):
    _sources(client, finance_db=root / pipeline.DB)
    before = _tree(root)
    real = pipeline._command
    monkeypatch.setattr(pipeline, "_command", lambda r, mode, args=None: real(r, mode, args) if mode == "params" else [sys.executable, "-c", "raise SystemExit(1)"])
    assert _run(client, "fin.params", values={"pb_max": 3})["status"] == "failed"
    assert _tree(root) == before


def test_params_without_folder(client, sample, tmp_path):
    """数据库单独放时，参数存在工作区。"""
    db = tmp_path / "单独" / "finance.duckdb"
    db.parent.mkdir()
    shutil.copyfile(sample / pipeline.DB, db)
    _sources(client, finance_db=db)
    assert _run(client, "fin.params", values={"pb_max": 2})["status"] in ("succeeded", "awaiting_confirm")
    assert _params(client)[0]["pb_max"] == 2
    assert [p.name for p in db.parent.iterdir()] == [db.name]


# ---------------------------------------------------------------- 联网取数：筹码、PB-ROE 历史
FETCH = """
import os, sys
os.environ["WB_ROOT"] = sys.argv[1]
from workbench.modules.wb.core import chip
chip.HKEX_URL = os.environ["HK_URL"]
chip.time.sleep = lambda s: None
from workbench.modules.wb import run
raise SystemExit(run.main(sys.argv[1:]))
"""


@pytest.fixture
def ifind(monkeypatch):
    fake = Fake()
    for k in ("IFIND_API_REFRESH_TOKEN", "ifind_api_access_token", "IFIND_API_ACCESS_TOKEN", "IFIND_TOKEN_FILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ifind_api_refresh_token", "fake-token")
    monkeypatch.setenv("IFIND_DATA_API_BASE_URL", fake.url)
    monkeypatch.setenv("HK_URL", fake.url + "/hk")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    real = pipeline._command
    monkeypatch.setattr(pipeline, "_command", lambda r, mode, args=None: [real(r, mode, args)[0], "-c", FETCH, *real(r, mode, args)[3:]])
    yield fake
    fake.close()


def _set_param(root, key, value):
    book = openpyxl.load_workbook(root / pipeline.PARAMS)
    next(r for r in book["参数"].iter_rows(min_row=2) if r[1].value == key)[2].value = value
    book.save(root / pipeline.PARAMS)


def _sql(root, q):
    with duckdb.connect(str(root / pipeline.DB), read_only=True) as con:
        return con.execute(q).fetchall()


def test_chip_update(client, root, ifind):
    _set_param(root, "chip_quarters", 4)
    _sources(client, finance_db=root / pipeline.DB)
    wind = (root / pipeline.WIND).read_bytes()
    info = _run(client, "fin.chip")
    assert info["status"] == "succeeded" and info["summary"] == "已更新", json.dumps(info, ensure_ascii=False)
    got = dict(_sql(root, "select category, pct_total from chip_struct where company='000333.SZ' and period='2026-09-30'"))
    assert got["保险"] == 5 and got["外资"] == pytest.approx(3 * 0.8) and got["南向"] == pytest.approx(10)
    v = client.get("/api/fin/chip").json()
    rows = [dict(zip(v["columns"], r, strict=True)) for r in v["rows"]]
    assert {r["code"]: r["类型"] for r in rows} == {"600519.SH": "A股", "000333.SZ": "A+H", "601398.SH": "A股", "0700.HK": "港股"}
    assert (root / pipeline.WIND).read_bytes() == wind
    assert list((files.base_dir(root / pipeline.DB) / "备份").glob("*/*finance.duckdb"))
    n = len(ifind.calls)
    assert _run(client, "fin.chip")["status"] == "succeeded"
    assert len(ifind.calls) - n < n  # 第二次只刷新标的池，前十大不重取
    assert "fake-token" not in json.dumps(ifind.calls, ensure_ascii=False)


def test_chip_partly_missing(client, root, ifind):
    """港交所打不开：A 股这边照样更新，结果写明缺了哪些。"""
    _set_param(root, "chip_quarters", 4)
    _sources(client, finance_db=root / pipeline.DB)
    ifind.hk_down = True
    info = _run(client, "fin.chip")
    assert info["status"] == "succeeded" and "没有取到" in info["summary"], info
    assert _sql(root, "select count(*) from chip_holder")[0][0] > 0


@pytest.mark.parametrize("task", ["fin.chip", "fin.pbroe"])
def test_fetch_failure_changes_nothing(client, root, ifind, task, monkeypatch):
    _sources(client, finance_db=root / pipeline.DB)
    before = _tree(root)
    ifind.fail_after = 0
    info = _run(client, task)
    assert info["status"] == "failed" and "额度用完" in json.dumps(info, ensure_ascii=False), info
    monkeypatch.delenv("ifind_api_refresh_token")
    info = _run(client, task)
    assert info["status"] == "failed" and "没有找到 iFinD 令牌" in json.dumps(info, ensure_ascii=False), info
    assert _tree(root) == before


def test_pbroe_history_resumes(client, root, ifind):
    _sources(client, finance_db=root / pipeline.DB)
    ifind.fail_after = 20
    info = _run(client, "fin.pbroe")
    assert info["status"] == "succeeded" and "额度用完" in info["summary"], info
    part = _sql(root, "select count(distinct snap_date) from pbroe_univ where source='ifind'")[0][0]
    assert 0 < part < 20
    ifind.fail_after = None
    n = len(ifind.calls)
    info = _run(client, "fin.pbroe")
    assert info["status"] == "succeeded" and info["summary"] == "已更新", json.dumps(info, ensure_ascii=False)
    assert _sql(root, "select count(distinct snap_date) from pbroe_univ where source='ifind'")[0][0] > part
    # 只取行业范围内的；银行不在里面
    assert _sql(root, "select distinct code from pbroe_fin where source='ifind' order by 1") == [("000333.SZ",), ("600519.SH",)]
    assert _sql(root, "select np, eq from pbroe_fin where code='600519.SH' and period='2026-09-30'") == [(40.0, 300.0)]
    snaps = [b for name, b in ifind.calls[n:] if name == "data_pool"]
    assert len(snaps) == 34 - part  # 已经补过的不重取


# ---------------------------------------------------------------- 写库要么全做要么不做
ATOMIC = """
import datetime as dt, json
import pandas as pd
from workbench.modules.wb.core import chip, db, pbroe
from workbench.modules.wb.core.config import load_params

p, con = load_params(), db.connect()
out = {}
def count(q):
    return con.execute(q).fetchone()[0]

# 导入表里主键重复：插入失败时旧数据要还在
con.execute("insert into fin_fact values ('X', date '2025-12-31', 'revenue', 1, 'wind', now())")
row = ["X", dt.date(2025, 12, 31), "revenue", 2.0, "wind", dt.datetime(2026, 1, 1)]
dup = pd.DataFrame([row, row], columns=["code", "period", "item", "value", "source", "fetched_at"])
try:
    db.upsert_df(con, "fin_fact", dup, ["code", "period", "item", "source"])
except Exception as e:
    out["error"] = type(e).__name__
out["upsert"] = con.execute("select value from fin_fact where code='X'").fetchall()
db.upsert_df(con, "fin_fact", dup.head(1), ["code", "period", "item", "source"])
out["after"] = con.execute("select value from fin_fact where code='X'").fetchall()

# 先删一片、再 upsert 的几处：后一步失败时，先删掉的也要回来
def boom(*a, **k):
    raise RuntimeError("写入失败")
period = dt.date(2026, 9, 30)
con.execute("insert into chip_holder (code, period, rank, holder) values ('X', ?, 1, '旧股东')", [period])
con.execute("insert into chip_struct values ('X', ?, '外资', 1, ?, '旧')", [period, period])
con.execute("insert into chip_universe (asof_date, code, market) values (?, 'X', 'A')", [period])
pbroe.sync_live(con, p)
pb0 = count("select count(*) from pbroe_pb where source='wind_snap'")
univ0 = count("select count(*) from pbroe_univ where source='security'")
real, db.upsert_df = db.upsert_df, boom
holder = pd.DataFrame([{"股票代码": "X", "流通股东排名": 1, "流通股东名称": "新股东", "流通股东类型": "", "流通股东持股数量": 1,
                        "流通股东持股比例": 1, "流通股东持股市值": 1, "流通股东持股状态": ""}])
for f in (lambda: chip.save_a_period(con, period, ["X"], holder, [], pd.DataFrame(), []),
          lambda: chip.rebuild_struct(con), lambda: pbroe.sync_live(con, p)):
    try:
        f()
    except RuntimeError:
        pass
# sync_live 第二处：PB 写成功、证券池写失败
def second(c, table, *a, **k):
    if table == "pbroe_univ":
        boom()
    return real(c, table, *a, **k)
db.upsert_df = second
try:
    pbroe.sync_live(con, p)
except RuntimeError:
    pass
out["holder"] = con.execute("select holder from chip_holder where code='X'").fetchall()
out["struct"] = count("select count(*) from chip_struct where company='X'")
out["pb"] = [pb0, count("select count(*) from pbroe_pb where source='wind_snap'")]
out["univ"] = [univ0, count("select count(*) from pbroe_univ where source='security'")]
con.close()
print(json.dumps(out, ensure_ascii=False))
"""


def test_delete_then_insert_is_atomic(root):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(SRC), "WB_ROOT": str(root)}
    r = subprocess.run([sys.executable, "-c", ATOMIC], check=False, env=env, capture_output=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout.splitlines()[-1])
    assert d["error"] == "ConstraintException"
    assert d["upsert"] == [[1.0]] and d["after"] == [[2.0]]
    assert d["holder"] == [["旧股东"]] and d["struct"] == 1
    assert d["pb"][0] == d["pb"][1] > 0 and d["univ"][0] == d["univ"][1] > 0


# ---------------------------------------------------------------- 读库失败的结果不缓存
def test_read_error_is_not_cached(root, tmp_path, monkeypatch):
    """打开数据库失败一次（文件本身读得到，大小、修改时间不变）：下一次要重新打开。"""
    db = root / pipeline.DB
    real, failed = duckdb.connect, []

    def connect(*a, **k):
        if not failed:
            failed.append(1)
            raise duckdb.IOException("正被另一个程序使用")
        return real(*a, **k)

    monkeypatch.setattr(duckdb, "connect", connect)
    assert dbguard.check(tmp_path, db)["status"] == "unknown"
    got = dbguard.check(tmp_path, db)
    assert got["status"] == "ok", got["message"]
    assert got["current"]["latest_period"] == "2026-09-30"


HOLD = "import duckdb, sys\ncon = duckdb.connect(sys.argv[1])\nprint('ok', flush=True)\nsys.stdin.read()\n"


def test_database_held_by_another_program(root, tmp_path):
    """别的程序占着数据库：说明打不开，不报错退出、不改记录；放开之后照常。"""
    db = root / pipeline.DB
    assert dbguard.check(tmp_path, db)["status"] == "ok"
    rec = dbguard.load_state(tmp_path)["finance_db"]
    os.utime(db, (time.time() - 60,) * 2)  # 换一个缓存键
    holder = subprocess.Popen([sys.executable, "-c", HOLD, str(db)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "ok"
        for got in (dbguard.check(tmp_path, db), dbguard.accept(tmp_path, db)):
            assert got["status"] == "unknown" and "打不开" in got["message"], got
        assert dbguard.load_state(tmp_path)["finance_db"] == rec
    finally:
        holder.communicate(timeout=30)
    assert dbguard.check(tmp_path, db)["status"] == "ok"


# ---------------------------------------------------------------- 写回时的 .wal、取消和先后顺序
def _after_core(monkeypatch, code):
    """真实跑完 core 之后，在同一个子进程里接着执行一段。"""
    head = "import os, sys\nfrom workbench.modules.wb import run\nrc = run.main(sys.argv[1:])\n"
    real = pipeline._command
    monkeypatch.setattr(pipeline, "_command",
                        lambda r, mode, args=None: [real(r, mode, args)[0], "-c", head + code, *real(r, mode, args)[3:]])


MARK = "insert into ingest_log values ('mark', '测试', '', 0, '', '', now())"


def test_wal_left_in_the_copy_is_not_lost(client, root, monkeypatch):
    """core 进程没有正常关库（改动还在 .wal 里）：替换前要并回数据库文件。"""
    _sources(client, finance_db=root / pipeline.DB)
    _after_core(monkeypatch, f"""
import duckdb
con = duckdb.connect(os.path.join(sys.argv[1], "_系统", "数据", "finance.duckdb"))
con.execute({MARK!r})
os._exit(rc)
""")
    info = _run(client, "fin.update")
    assert info["status"] == "succeeded", (info["error"], info["details"])
    assert _sql(root, "select count(*) from ingest_log where batch_id='mark'") == [(1,)]
    assert not files.wal_of(root / pipeline.DB).exists()


def test_other_writer_wal_is_not_discarded(client, root, monkeypatch):
    """更新期间别的程序写了原库，改动还只在 .wal 里（主文件没变）：停下来，不替换。"""
    db = root / pipeline.DB
    _sources(client, finance_db=db)
    write = f"import duckdb, os, sys\ncon = duckdb.connect(sys.argv[1])\ncon.execute({MARK!r})\nos._exit(0)\n"
    _after_core(monkeypatch, f"""
import subprocess
subprocess.run([sys.executable, "-c", {write!r}, {str(db)!r}], check=True)
raise SystemExit(rc)
""")
    info = _run(client, "fin.update")
    assert info["status"] == "failed" and "又被改过" in info["error"], info
    assert _sql(root, "select count(*) from ingest_log where batch_id='mark'") == [(1,)]


def test_cancel_is_refused_once_replacing(client, root, monkeypatch):
    """开始替换之后点取消：拒绝掉，任务照常完成，磁盘和网页一致。"""
    _sources(client, finance_db=root / pipeline.DB)
    tasks = client.app.state.tasks
    real, seen = files.publish, []

    def publish(items, backup, wait=60.0):
        real(items, backup, wait)
        rid = tasks.runs()[0].id
        seen.append(client.post(f"/api/tasks/runs/{rid}/cancel").status_code)

    monkeypatch.setattr(files, "publish", publish)
    info = _run(client, "fin.update")
    assert seen == [409]
    assert info["status"] == "succeeded" and _date(client) == NEW, info


def test_workbook_copy_waits_for_the_replacement(client, root, monkeypatch):
    """替换没有成功时，工作区里的《工作台.xlsx》不能先换成新的。"""
    _sources(client, finance_db=root / pipeline.DB)
    out = client.app.state.wb.current_workspace()[0] / pipeline.EXPORTS / pipeline.BOOK

    def fail(*a, **k):
        raise PermissionError("被占用")

    monkeypatch.setattr(files, "publish", fail)
    assert _run(client, "fin.update")["status"] == "failed"
    assert not out.exists()
    monkeypatch.undo()
    assert _run(client, "fin.update")["status"] == "succeeded"
    assert out.read_bytes() == (root / pipeline.BOOK).read_bytes()


def test_params_not_saved_when_data_is_doubtful(client, root, monkeypatch):
    """数据检查有疑问：参数表不动；确认忽略后才写。"""
    _sources(client, finance_db=root / pipeline.DB)
    monkeypatch.setattr(pipeline, "quality_warnings", lambda *a: ["个股数量变化很大"])
    before = _tree(root)
    info = _run(client, "fin.params", values={"pb_max": 3})
    assert info["status"] == "failed" and "参数没有保存" in info["error"], info
    assert _tree(root) == before
    info = _run(client, "fin.params", values={"pb_max": 3}, ignore_checks=True)
    assert info["status"] == "succeeded", info
    assert _params(client)[0]["pb_max"] == 3


def test_params_untouched_when_cancelled(client, root, monkeypatch):
    """写网页数据时点取消：任务报“当前数据不变”，参数表也确实不能变。"""
    _sources(client, finance_db=root / pipeline.DB)
    tasks = client.app.state.tasks
    real = pipeline.ingest

    def ingest(ctx, *a):
        tasks.cancel(ctx.run_id)
        real(ctx, *a)

    monkeypatch.setattr(pipeline, "ingest", ingest)
    before = _tree(root)
    assert _run(client, "fin.params", values={"pb_max": 3})["status"] == "cancelled"
    assert _tree(root) == before


def test_params_wait_for_excel_to_let_go(client, root, monkeypatch):
    """Windows 上参数表被别的程序短暂开着时，等一下再换。"""
    _sources(client, finance_db=root / pipeline.DB)
    real, tried = os.replace, []

    def replace(src, dst):
        if str(dst) == str(root / pipeline.PARAMS) and len(tried) < 2:
            tried.append(1)
            raise PermissionError("被占用")
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    info = _run(client, "fin.params", values={"pb_max": 3})
    assert info["status"] == "succeeded" and len(tried) == 2, info


# ---------------------------------------------------------------- 备份目录
def test_failed_backup_leaves_no_folder(trio, monkeypatch):
    db, items = trio
    before = _live(db)
    real = files.copy_stable

    def copy(src, dst):
        if src.name == "b.xlsx":
            raise OSError("磁盘满了")
        return real(src, dst)

    monkeypatch.setattr(files, "copy_stable", copy)
    with pytest.raises(OSError):
        files.publish(items, files.base_dir(db) / "备份" / "1", wait=0)
    assert _live(db) == before and not list((files.base_dir(db) / "备份").iterdir())


def test_prune_removes_interrupted_backups(trio, monkeypatch):
    """备份到一半进程被结束：下次清理时删掉，恢复时不理它。"""
    db, items = trio
    real = files.copy_stable

    class PowerLoss(BaseException):
        pass

    def copy(src, dst):
        if src.name == "b.xlsx":
            raise PowerLoss
        return real(src, dst)

    monkeypatch.setattr(files, "copy_stable", copy)
    monkeypatch.setattr(files.shutil, "rmtree", lambda *a, **k: None)  # 断电时来不及删
    folder = files.base_dir(db) / "备份" / "1"
    with pytest.raises(PowerLoss):
        files.publish(items, folder, wait=0)
    monkeypatch.undo()
    assert folder.is_dir() and files.recover(db, lambda t: None) is False
    files.prune(db)
    assert not folder.exists()


def test_chip_update_stops_at_time_limit(client, root, ifind, monkeypatch):
    """到时间就不再取下一个报告期，已经取到的照样算完写回。"""
    _set_param(root, "chip_quarters", 4)
    _sources(client, finance_db=root / pipeline.DB)
    monkeypatch.setattr(pipeline, "FETCH_SECONDS", -1)
    info = _run(client, "fin.chip")
    assert info["status"] == "succeeded" and "到时间了" in info["summary"], json.dumps(info, ensure_ascii=False)
    assert _sql(root, "select count(*) from chip_holder")[0][0] == 0
    monkeypatch.setattr(pipeline, "FETCH_SECONDS", 1200)
    info = _run(client, "fin.chip")
    assert info["status"] == "succeeded" and info["summary"] == "已更新", json.dumps(info, ensure_ascii=False)
    assert _sql(root, "select count(*) from chip_holder")[0][0] > 0
