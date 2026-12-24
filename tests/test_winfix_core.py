"""Windows 文件名、文件定位、取数表和 Parquet 的文件句柄；筹码和 PB-ROE 联网补数。

core 的路径是模块级常量，碰到它的用例在单独的进程里跑。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from ifind_fake import Fake
from wb_sample import SRC, make_root

from workbench.modules.wb.core import ifind_bootstrap
from workbench.utils import osopen


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return make_root(tmp_path_factory.mktemp("winfix") / "财务工作台")


@pytest.fixture
def root(sample, tmp_path):
    import shutil

    return shutil.copytree(sample, tmp_path / "财务工作台")


def _core(root: Path, code: str) -> dict:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(SRC), "WB_ROOT": str(root)}
    r = subprocess.run([sys.executable, "-c", code], check=False, env=env, capture_output=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.splitlines()[-1])


# ---------------------------------------------------------------- 文件
STAR = """
import json
from workbench.modules.wb.core import db, export, paths, report
from workbench.modules.wb.core.config import load_params

paths.ensure_dirs()
with db.connect() as con:
    con.execute("update security set name='*ST样本:甲/乙?' where code='600519.SH'")
con = db.connect(read_only=True)
x = export.run(con, "个股", "600519.SH")
c = export.run(con, "一致预期", "*ST样本:甲/乙?")
h = report.stock_report(con, load_params(), "600519.SH")
print(json.dumps({"names": [x.name, c.name, h.name], "exist": [x.is_file(), c.is_file(), h.is_file()]}))
"""


def test_stock_name_with_characters_windows_forbids(root):
    d = _core(root, STAR)
    assert d["exist"] == [True, True, True]
    assert not any(ch in n for n in d["names"] for ch in '\\/:*?"<>|')
    assert d["names"][0].startswith("600519.SH_＊ST样本")
    assert d["names"][2].split("_")[:2] == ["＊ST样本：甲／乙？", "600519.SH"]  # 报告列表按 _ 拆名称和代码


def test_reveal_quotes_path_for_explorer(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(osopen.sys, "platform", "win32")
    monkeypatch.setattr(osopen.subprocess, "Popen", lambda cmd, *a, **k: seen.append(cmd))
    p = tmp_path / "研报,2026 年" / "甲,乙.pdf"
    assert osopen.reveal(p) == (True, "")
    assert seen == [f'explorer /select,"{p}"']


CLOSED = """
import json, openpyxl
from pathlib import Path
from workbench.modules.wb import pipeline
from workbench.modules.wb.core import db, paths, wind
from workbench.modules.wb.core.config import load_params

books, real = [], openpyxl.load_workbook
def keep(*a, **k):
    wb = real(*a, **k)
    if k.get("read_only"):
        books.append(wb)
    return wb
openpyxl.load_workbook = keep
p = paths.TEMPLATE_FILE
with db.connect() as con:
    wind.import_workbench_template(con, p, p.name)
    wind.import_wind_export(con, p, p.name)
wind.missing_columns(p, load_params())
wind._amount_days(p)
pipeline._wind_name(p, False)
# 读到一半出错也要关
wind._to_date = lambda v: 1 / 0
try:
    with db.connect() as con:
        wind.import_workbench_template(con, p, p.name)
except ZeroDivisionError:
    pass
print(json.dumps({"n": len(books), "open": sum(wb._archive.fp is not None for wb in books)}))
"""


def test_workbooks_are_closed_after_reading(root):
    d = _core(root, CLOSED)
    assert d["n"] >= 6 and d["open"] == 0, d


# ---------------------------------------------------------------- iFinD 接口
@pytest.fixture
def api(monkeypatch):
    fake = Fake()
    for k in ("IFIND_API_REFRESH_TOKEN", "ifind_api_access_token", "IFIND_API_ACCESS_TOKEN", "IFIND_TOKEN_FILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ifind_api_refresh_token", "fake-token")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(ifind_bootstrap, "BASE", fake.url)
    monkeypatch.setattr(ifind_bootstrap.time, "sleep", lambda s: None)
    cl = ifind_bootstrap.Client()
    cl._access = "t"
    yield fake, cl
    fake.close()


DATES = ("get_trade_dates", {"functionpara": {"period": "D"}})


def test_ifind_retries_busy_server(api):
    fake, cl = api
    fake.glitches = [(503, "busy"), (502, "busy")]
    assert cl.post(*DATES)["tables"]["time"]


@pytest.mark.parametrize(("glitch", "why"), [
    ((500, "{}"), "HTTP 500"),
    ((200, "<html>"), "非 JSON"),
    ((200, "[1]"), "非 JSON"),
])
def test_ifind_bad_answers_are_errors(api, glitch, why):
    fake, cl = api
    fake.glitches = [glitch]
    with pytest.raises(ifind_bootstrap.IFinDError, match=why):
        cl.post(*DATES)


def test_ifind_token_exchange_with_bad_answer(api):
    fake, cl = api
    cl._access = None
    fake.glitches = [(200, "<html>")]
    with pytest.raises(ifind_bootstrap.IFinDError, match="非 JSON"):
        cl.token()


def test_ifind_unreachable(api, monkeypatch):
    _, cl = api
    monkeypatch.setattr(ifind_bootstrap, "BASE", "http://127.0.0.1:1")
    with pytest.raises(ifind_bootstrap.IFinDError, match="连不上"):
        cl.post(*DATES)


# ---------------------------------------------------------------- 港交所和筹码
HKEX = """
import datetime as dt, json
from workbench.modules.wb.core import chip, db

class S:
    headers = {}
    def get(self, *a, **k):
        return type("R", (), {"text": ""})()
    def post(self, url, data, **k):
        row = lambda *v: "<tr>" + "".join(f"<td>{x}</td>" for x in v) + "</tr>"
        page = "<tbody>" + row("700", "甲", "-", "1.5%") + row("5", "乙", "1,000", "-") + row("9", "丙", "-", "-") + "</tbody>"
        return type("R", (), {"text": page})()

df = chip.hkex_southbound(dt.date(2026, 9, 30), S())
with db.connect() as con:
    chip.save_south(con, df)
    rows = con.execute("select hk_code, shares, pct_issued from chip_south where trade_date=date '2026-09-30' order by 1").fetchall()
print(json.dumps(rows))
"""


def test_hkex_dash_values(root):
    assert _core(root, HKEX) == [["0005.HK", 1000.0, None], ["0700.HK", None, 1.5]]


WEEKEND = """
import datetime as dt, json
import pandas as pd
from workbench.modules.wb.core import chip, db

asked = []
def hk(date, session=None):  # 查哪天都给前一天的数据，和周末、假日一样
    asked.append(date)
    return pd.DataFrame([{"hk_code": "0700.HK", "shares": 1.0, "pct_issued": 1.0, "trade_date": date - dt.timedelta(days=1)}])
def stop(*a, **k):
    raise KeyboardInterrupt
chip.hkex_southbound, chip.build_universe = hk, stop
runs = []
with db.connect() as con:
    for _ in range(2):
        asked.clear()
        try:
            chip.update(con, {}, progress=lambda t: None)
        except KeyboardInterrupt:
            pass
        runs.append(len(asked))
print(json.dumps({"runs": runs}))
"""


def test_quarter_end_on_a_holiday_is_fetched_once(root):
    first, second = _core(root, WEEKEND)["runs"]
    assert first >= 4 and second <= 2  # 第二次只取最新一天（刚过的季末最多再确认一次）


MISSING = """
import datetime as dt, json
import pandas as pd
from workbench.modules.wb.core import chip, db

def holder(code, rank=1):
    return {"股票代码": code, "流通股东排名": rank, "流通股东名称": "某某", "流通股东类型": "", "流通股东持股数量": 1,
            "流通股东持股比例": 1, "流通股东持股市值": 1, "流通股东持股状态": ""}
q = dt.date(2026, 6, 30)
out = []
with db.connect() as con:
    def missing():
        return con.execute("select missing from chip_fetch_log where period=? and kind='holder'", [q]).fetchone()[0]
    for codes, got, miss in (["A", "B"], ["A"], ["B"]), (["C"], ["C"], []), (["B", "D"], ["B"], ["D"]):
        chip.save_a_period(con, q, codes, pd.DataFrame([holder(c) for c in got]), miss, pd.DataFrame(), miss)
        out.append(missing())
    chip.save_a_period(con, q, ["E", "F"], pd.DataFrame([holder("E", "-"), holder("F")]), [], pd.DataFrame(), [])
    ranks = con.execute("select code, rank from chip_holder where code in ('E','F')").fetchall()
print(json.dumps({"missing": out, "ranks": ranks}))
"""


def test_missing_codes_are_remembered_and_dash_rank_skipped(root):
    d = _core(root, MISSING)
    assert d["missing"] == ["B", "B", "D"]
    assert d["ranks"] == [["F", 1]]


STRUCT = """
import datetime as dt, json
import pandas as pd
from workbench.modules.wb.core import chip, db

q = dt.date(2026, 6, 30)
with db.connect() as con:
    for code, hk in (("0700.HK", None), ("0005.HK", None), ("X", "0001.HK")):
        con.execute("insert into chip_universe (asof_date, code, market, name, hk_code, mcap) values (?,?,?,?,?,1e10)",
                    [q, code, "A" if hk else "HK", code, hk])
    con.execute("insert into chip_agg values ('X', ?, 'total_shares', 1000, 't', now())", [q])
    # 故意先写靠后的日期
    for day, pct in ((dt.date(2026, 7, 2), 30.0), (dt.date(2026, 6, 29), 20.0)):
        con.execute("insert into chip_south values ('0700.HK', ?, 1, ?, 't', now())", [day, pct])
    con.execute("insert into chip_south values ('0001.HK', ?, null, 5, 't', now())", [q])
    chip.rebuild_struct(con)
    pct = con.execute("select pct_total from chip_struct where company='0700.HK' and category='南向'").fetchone()[0]
    dash = con.execute("select count(*) from chip_struct where company='X'").fetchone()[0]
    con.execute("insert into chip_struct values ('0005.HK', ?, '南向', 'nan'::double, ?, 't')", [q, q])
    ov = chip.summary(con, {})["overview"].set_index("code")
    lead = ov.loc["0005.HK"].get("主导资金")
print(json.dumps({"pct": pct, "dash": dash, "lead": None if pd.isna(lead) else lead}))
"""


def test_struct_uses_latest_snapshot_and_ignores_blanks(root):
    d = _core(root, STRUCT)
    assert d["pct"] == 30 and d["dash"] == 0
    assert d["lead"] in (None, "", "无前十大数据"), d


UNIVERSE = """
import datetime as dt, json
import pandas as pd
from workbench.modules.wb.core import chip, db

class Cl:
    def post(self, *a, **k):
        return {"tables": [{"table": {"p03291_f002": ["600519.SH"], "p03291_f004": ["甲"]}}]}
    def basic(self, codes, para):
        return pd.DataFrame({"code": codes, "ths_corp_cn_name_stock": ["甲公司"], "ths_the_sw_industry_stock": ["食品饮料"]})
chip.latest_trade_date = lambda cl: dt.date(2026, 12, 22)
chip._wc = lambda cl, q: pd.DataFrame({"股票代码": ["600519.SH"], "股票简称": ["甲"], "总市值": ["-"]})
with db.connect() as con:
    chip.build_universe(Cl(), con, {}, None, progress=lambda t: None)
    cap = con.execute("select mcap from chip_universe").fetchall()
print(json.dumps(cap))
"""


def test_universe_dash_market_cap(root):
    assert _core(root, UNIVERSE) == [[None]]


FAILED_QUERY = """
import datetime as dt, json
from workbench.modules.wb.core import chip, db, ifind_bootstrap as I

calls = []
class Cl:
    def post(self, endpoint, payload):
        q = payload["searchstring"]
        calls.append(q)
        if "600000.SH" in q:
            raise I.IFinDUnreachable("连不上")
        return {"tables": [{"table": {}}]}
chip.time.sleep = lambda s: None
q = dt.date(2026, 6, 30)
said = []
with db.connect() as con:
    chip.fetch_a_period(Cl(), con, q, ["600000.SH"], said.append)
    tries = len(calls)
    chip.fetch_a_period(Cl(), con, q, ["000001.SZ"], said.append)
    missing = con.execute("select missing from chip_fetch_log where period=? and kind='holder'", [q]).fetchone()[0]
print(json.dumps({"missing": missing, "tries": tries, "warned": any("没查成" in t for t in said)}))
"""


def test_failed_query_is_not_recorded_as_missing(root):
    d = _core(root, FAILED_QUERY)
    assert d["missing"] == "000001.SZ" and d["warned"], d  # 断网的那只下次还要查
    assert d["tries"] == 6  # 前十大、汇总各三种批量，连不上的不在原批量上反复连


# ---------------------------------------------------------------- PB-ROE 补数
L2 = """
import json
from workbench.modules.wb.core import db, pbroe_bootstrap
from workbench.modules.wb.core.config import load_params

p = load_params()
p["rev_cycle_on"] = "是"
q = "select count(*) from pbroe_univ where source='ifind' and sw_l2 is not null and sw_l2<>''"
with db.connect() as con:
    pbroe_bootstrap.run(con, p, progress=lambda t: None)
    print(json.dumps({"filled": con.execute(q).fetchone()[0]}))
"""


def test_empty_second_industry_is_retried(root, api, monkeypatch):
    fake, _ = api
    monkeypatch.setenv("IFIND_DATA_API_BASE_URL", fake.url)
    fake.no_l2 = True
    assert _core(root, L2) == {"filled": 0}  # 整批没取到不能记成“（无）”
    fake.no_l2 = False
    assert _core(root, L2)["filled"] > 0
