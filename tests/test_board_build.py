"""M1 看板构建：engine.py 搬入后口径不变、4 个分页数据集往返无损、生成任务与看板接口、交易日历。"""

import datetime as dt
import importlib.util
import json
import time

import pytest
from fastapi.testclient import TestClient

from workbench.calendar import covered, is_trading_day
from workbench.contracts.board_sample import build_sample
from workbench.contracts.board_xlsx import load_rows
from workbench.modules.board.pages import ALL_PAGE_IDS, CHIPS_PAGE, PAGE_IDS, read_page, to_legacy
from workbench.modules.board.pipeline import build_pages, run_engine
from workbench.modules.board.signals import js_round, style_tag
from workbench.server import create_app

PORT = 18799
TOKEN = "test-token"
H = {"X-Workbench-Token": TOKEN}


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build_sample(tmp_path_factory.mktemp("board") / "database01.xlsx")


@pytest.fixture(scope="module")
def payload(sample):
    return run_engine(load_rows(sample), sample.name)


def _canon(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True)


def test_pages_round_trip(payload, tmp_path):
    pages = build_pages(payload)
    assert list(pages) == list(ALL_PAGE_IDS)
    loaded = {}
    for pid, out in pages.items():
        files = out.write(tmp_path / pid)
        assert files == ["series.parquet", "tables.json", "charts.json"]
        loaded[pid] = read_page(tmp_path / pid)
    back = to_legacy(loaded)
    for k, v in payload.items():
        if k == "_meta":
            continue
        assert _canon(back[k]) == _canon(v), k
    # 宏观表按旧看板的分页归属
    names = {p: [m["name"] for m in loaded[p]["charts"]["meta"].get("macro", [])] for p in PAGE_IDS}
    assert names["board.overview"] == ["A股风险指数", "剩余流动性与股市房市"]
    assert names["board.style"] == ["A股风格", "中国大类资产价格走势", "黄金与美债实际利率"]
    # 频率列：周线 RSI 是 W，猪周期是 M
    s = loaded["board.overview"]["series"]
    assert s["rsi_w.rsi"]["freq"] == "W" and s["anchor.close"]["freq"] == "D"
    assert loaded["board.topic"]["series"]["hog.cpi"]["freq"] == "M"
    assert "signals" in loaded["board.overview"]["charts"]


def test_engine_matches_original_file(sample, payload, tmp_path):
    """工作台里搬过来的 engine 与原 engine.py 在同一份取数表上逐字一致（原文件不在仓库里时跳过）。"""
    import os

    src = os.environ.get("WORKBENCH_LEGACY_ENGINE")
    if not src:
        pytest.skip("设置 WORKBENCH_LEGACY_ENGINE=原 engine.py 路径 才对照")
    spec = importlib.util.spec_from_file_location("legacy_engine", src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.XLSX, mod.DASH_DIR, mod.LOG = sample, tmp_path, tmp_path / "refresh.log"
    ref = mod.build()
    for k in ref:
        if k != "_meta":
            assert _canon(ref[k]) == _canon(payload[k]), k


def test_signals(payload):
    sig = build_pages(payload)["board.overview"].signals
    assert sig["asof"] == payload["summary"]["asof"]
    assert 0 <= sig["thermo"]["value"] <= 100
    assert sig["logbias"]["total"] == len(payload["logbias"]["names"])
    assert set(sig["odds"]) == {"g1", "g2"}
    assert js_round(2.5) == 3 and js_round(-0.5) == 0  # 与 JS Math.round 一致
    g = {"spread": [1.0, 50.0], "rsi": [50, 80], "p90": 10.0, "p10": -10.0}
    assert style_tag(g)["key"] == "hot" and style_tag(g)["text"] == "过热 · 双共振"
    g["spread"][-1] = -20.0
    g["rsi"][-1] = 40
    assert style_tag(g)["text"] == "偏宜（<P10）"


def test_trading_calendar():
    # 调休补班的周末（2026-02-14 周六）A 股不开市：原 engine.py 把它算成交易日
    assert not is_trading_day(dt.date(2026, 2, 14))
    assert not is_trading_day(dt.date(2026, 10, 1))  # 国庆
    assert is_trading_day(dt.date(2026, 12, 18))  # 周五
    assert not is_trading_day(dt.date(2026, 12, 20))  # 周日
    assert covered(dt.date(2027, 1, 4)) and not covered(dt.date(2030, 1, 2))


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


def _register(client, path):
    r = client.put("/api/env/sources", json={"board_xlsx": str(path)}, headers=H)
    assert r.status_code == 200, r.text


def _run(client, task="board.build", timeout=60):
    r = client.post(f"/api/tasks/{task}/run", json={"params": {}}, headers=H)
    assert r.status_code == 202, r.text
    rid = r.json()["id"]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        info = client.get(f"/api/tasks/runs/{rid}").json()
        if info["status"] in ("succeeded", "failed", "cancelled", "awaiting_confirm"):
            return info
        time.sleep(0.05)
    raise AssertionError(f"{task} 超时")


def test_build_task_and_api(client, sample):
    assert client.get("/api/board/overview").status_code == 404
    idx = client.get("/api/board").json()
    assert [p["key"] for p in idx["pages"]] == ["overview", "rotation", "style", "topic", "chips"]
    assert idx["findings"] is None and idx["findings_error"] is None
    assert idx["signals"] is None and all(p["version"] is None for p in idx["pages"])

    _register(client, sample)
    info = _run(client)
    assert info["status"] == "succeeded", info
    assert {d["dataset_id"] for d in info["datasets"]} == set(ALL_PAGE_IDS)
    assert "5 个分页已生成" in info["summary"]

    idx = client.get("/api/board").json()
    assert all(p["version"] for p in idx["pages"])
    assert idx["signals"]["asof"] == idx["pages"][0]["data_date"]
    assert idx["source"]["file"] == "database01.xlsx"
    assert idx["findings_error"] is None
    assert idx["trends"]["erp"] and idx["trends"]["rsi_w"]
    assert len(idx["trends"]["stops"]) == idx["signals"]["logbias"]["stoploss"]
    assert any(c["id"] == "ind_stop" for c in idx["findings"]["triggered"])

    page = client.get("/api/board/overview").json()
    assert page["label"] == "总览与大势"
    assert [p["id"] for p in page["charts"]["panels"]][:3] == ["summary", "n0", "n3"]
    s = page["series"]["anchor.close"]
    assert len(s["dates"]) == len(s["values"]) > 1300
    assert client.get("/api/board/board.topic").json()["tables"]["liquor_forecast"]["rows"]
    assert client.get("/api/board/nope").status_code == 404

    # 数据日期没变：产出暂存，等待确认，当前看板不变
    v0 = idx["pages"][0]["version"]
    info = _run(client)
    assert info["status"] == "awaiting_confirm", info
    assert any("与当前看板相同" in w for w in info["warnings"])
    assert client.get("/api/board").json()["pages"][0]["version"] == v0
    r = client.post(f"/api/tasks/runs/{info['id']}/confirm", headers=H)
    assert r.status_code == 200
    assert client.get("/api/board").json()["pages"][0]["version"] != v0

    # 数据目录里 4 个分页都有来源说明
    ds = {d["id"]: d for d in client.get("/api/datasets").json()}
    m = ds["board.style"]["manifest"]
    assert m["extra"]["source"]["logical_name"] == "board_xlsx"
    assert set(m["extra"]["sheets"]) == {"A股风格", "中国大类资产价格走势", "黄金与美债实际利率", "红利资产择时"}


def test_build_blocked_keeps_current(client, sample, tmp_path):
    _register(client, sample)
    assert _run(client)["status"] == "succeeded"
    v0 = client.get("/api/board").json()["pages"][0]["version"]

    def bad(wb):
        wb["万得全A"]["B30"] = "#N/A"

    _register(client, build_sample(tmp_path / "bad.xlsx", mutate=bad))
    info = _run(client)
    assert info["status"] == "failed"
    assert "不符合契约" in info["message"]
    assert any("万得全A" in d and "B30" in d for d in info["details"])
    assert client.get("/api/board").json()["pages"][0]["version"] == v0


def test_build_older_workbook_waits_for_confirm(client, sample, tmp_path):
    """误选了旧的取数表：数据日期比当前看板早，4 页都暂存等确认，当前看板不变。"""

    def older(wb):
        ws = wb["万得全A"]
        ws.delete_rows(ws.max_row - 4, 5)

    _register(client, sample)
    assert _run(client)["status"] == "succeeded"
    before = client.get("/api/board").json()["pages"]

    _register(client, build_sample(tmp_path / "old.xlsx", mutate=older))
    info = _run(client)
    assert info["status"] == "awaiting_confirm", info
    assert any("早于当前看板" in w and before[0]["data_date"] in w for w in info["warnings"])
    assert client.get("/api/board").json()["pages"] == before

    # 确认后才换成旧数据
    assert client.post(f"/api/tasks/runs/{info['id']}/confirm", headers=H).status_code == 200
    after = client.get("/api/board").json()["pages"]
    assert after[0]["data_date"] < before[0]["data_date"]


def test_build_engine_check_blocks(client, tmp_path):
    # 契约只看关键列；engine.py 自己的自检（白酒盈利预测少于 5 家）也会阻断
    def few(wb):
        ws = wb["白酒行业看板"]
        for r in range(4, 16):
            for c in (2, 3, 4):
                ws.cell(row=r, column=c).value = None

    _register(client, build_sample(tmp_path / "few.xlsx", mutate=few))
    info = _run(client)
    assert info["status"] == "failed"
    assert "engine.py 自检没通过" in info["message"] and "盈利预测" in info["message"]


def test_calendar_2027_matches_official_notice():
    """国办发明电〔2026〕10 号、上期所 2027 年休市公告：工作日里只有这些天休市。"""
    closed = {"2027-01-01", *(f"2027-02-{d:02d}" for d in (5, 8, 9, 10, 11, 12)), "2027-04-05",
              "2027-05-03", "2027-05-04", "2027-05-05", "2027-06-09", "2027-09-15",
              *(f"2027-10-{d:02d}" for d in (1, 4, 5, 6, 7))}
    d, got = dt.date(2027, 1, 1), set()
    while d.year == 2027:
        if d.weekday() < 5 and not is_trading_day(d):
            got.add(d.isoformat())
        d += dt.timedelta(days=1)
    assert got == closed


def test_calendar_expiry_notice():
    from workbench.calendar import expiry_notice

    assert expiry_notice(dt.date(2026, 12, 21)) == ""  # 2027 已有表
    assert expiry_notice(dt.date(2027, 11, 30)) == ""
    assert "2028" in expiry_notice(dt.date(2027, 12, 1))
    assert "2028" in expiry_notice(dt.date(2028, 3, 1))


def test_build_without_chips_sheet_warns_and_keeps_old_chips_page(client, sample, tmp_path):
    """取数表缺筹码分表：原有 4 页照算但要确认，不写新的筹码分页，原来的保留。"""
    _register(client, sample)
    assert _run(client)["status"] == "succeeded"
    chips = client.get("/api/board/chips").json()
    assert {"chips", "overseas", "regime", "system", "journal"} <= set(chips["charts"]["meta"])

    def drop(wb):
        del wb["筹码面"]

    _register(client, build_sample(tmp_path / "nochips.xlsx", mutate=drop))
    info = _run(client)
    assert info["status"] == "awaiting_confirm", info
    assert any("「筹码面」" in w for w in info["warnings"])
    assert any("筹码与周期" in w for w in info["warnings"])
    assert CHIPS_PAGE not in {d["dataset_id"] for d in info["datasets"]}
    r = client.post(f"/api/tasks/runs/{info['id']}/confirm", headers=H)
    assert r.status_code == 200
    assert client.get("/api/board/chips").json()["version"] == chips["version"]


def test_dividend_spread_is_yield_minus_bond(payload, sample):
    """收益差 = 中证红利股息率 − 10 年国债收益率。"""
    rows = load_rows(sample)["红利资产择时"]
    last = max(i for i, r in enumerate(rows) if len(r) > 6 and r[6] is not None)
    want = rows[last][6] - rows[last][3]
    assert payload["dividend"]["spread"][last - 5] == pytest.approx(want, abs=1e-3)
