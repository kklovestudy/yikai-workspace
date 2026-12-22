"""量化策略：结果文件的约定、读取任务的阻断和警告、接口、旧工作区补数据源。"""

import json
import time

import pytest
from fastapi.testclient import TestClient
from quant_sample import sample, write_strategy

from workbench.modules.quant.contract import compare, find_files, read_strategy
from workbench.server import create_app
from workbench.utils.fileio import read_yaml, write_yaml
from workbench.workspace import create_workspace, load_workspace

PORT = 18797
TOKEN = "test-token"
H = {"X-Workbench-Token": TOKEN}


# ---------------------------------------------------------------- 约定
def _issues(tmp_path, data) -> str:
    return "；".join(read_strategy(find_files(write_strategy(tmp_path, data))[0]).issues)


def test_contract_ok(tmp_path):
    root = write_strategy(tmp_path)
    s = read_strategy(find_files(root)[0])
    assert s.issues == []
    assert s.selected == 2 and len(s.rows) == 3
    assert "多写的列" not in s.rows[0]  # 约定以外的内容不带进来
    assert s.rows[1]["负债率"] is None  # 算不出的数保持空，不变成 0
    assert find_files(root / "样例策略") == find_files(root)  # 直接登记策略文件夹也认


def _row(**kw) -> dict:
    d = sample()
    d["rows"][0].update(kw)
    return d


@pytest.mark.parametrize(("data", "text"), [
    (sample(schema_version=2), "schema_version 是 2"),
    (sample(id="PB/ROE"), "不合法"),
    (sample(kind="回测"), "kind 是“回测”"),
    (sample(data_date="12月4日"), "不是日期"),
    (sample(generated_at="2026-12-05T18:00:00"), "不是带时区的时间"),
    (sample(notes=None), "notes 应为文字列表"),
    (sample(funnel=[{"step": "全部"}]), "funnel 第 1 项的 count"),
    (sample(rows=None), "rows 应为列表"),
    (_row(code="600519"), "代码“600519”不合法"),
    (_row(code="601398.SH"), "601398.SH 重复"),
    (_row(PB="1.2"), "“PB”类型不对"),
    (_row(PB=float("nan")), "“PB”类型不对"),
    (_row(状态=""), "应以“入选”或“候补”开头"),
    (_row(weight=0.9), "权重合计 140.0%"),
])
def test_contract_blocks(tmp_path, data, text):
    assert text in _issues(tmp_path, data)


def test_contract_missing_column(tmp_path):
    d = sample()
    del d["rows"][2]["PB"]
    assert "000333.SZ 缺少“PB”" in _issues(tmp_path, d)


def test_compare(tmp_path):
    s = read_strategy(find_files(write_strategy(tmp_path))[0])
    assert compare(s, None) == []
    assert "相同" in compare(s, s.info)[0]
    # 同一时刻换个时区写法，也认得出是同一份
    assert "相同" in compare(s, {**s.info, "generated_at": "2026-12-05T10:00:00+00:00"})[0]
    newer = {**s.info, "generated_at": "2026-12-08T18:00:00+08:00", "data_date": "2026-12-08"}
    assert [w[:6] for w in compare(s, newer)] == ["生成时间倒退", "行情日倒退："]
    none = read_strategy(find_files(write_strategy(tmp_path / "b", sample(rows=[])))[0])
    assert "一只股票都没有入选" in compare(none, None)[0]


# ---------------------------------------------------------------- 任务与接口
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


def _run(client) -> dict:
    r = client.post("/api/tasks/quant.import/run", json={"params": {}})
    assert r.status_code == 202, r.text
    end = time.monotonic() + 30
    while time.monotonic() < end:
        info = client.get(f"/api/tasks/runs/{r.json()['id']}").json()
        if info["status"] not in ("queued", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("quant.import 超时")


def test_import_and_api(client, tmp_path):
    assert client.get("/api/quant").json() == {"strategies": []}
    assert client.get("/api/quant/pbroe").status_code == 404
    root = write_strategy(tmp_path / "策略")
    client.put("/api/env/sources", json={"quant_strategies": str(root)})
    info = _run(client)
    assert info["status"] == "succeeded", info
    assert info["summary"] == "PB-ROE 样例 行情 2026-12-04，入选 2 只"

    assert client.get("/api/quant").json()["strategies"] == [
        {"id": "pbroe", "name": "PB-ROE 样例", "data_date": "2026-12-04", "kind": "监测"}]
    p = client.get("/api/quant/pbroe").json()
    rows = [dict(zip(p["table"]["columns"], r)) for r in p["table"]["rows"]]
    assert [r["code"] for r in rows] == ["600519.SH", "601398.SH", "000333.SZ"]
    assert rows[1]["负债率"] is None and rows[2]["weight"] is None
    assert p["funnel"][0] == {"step": "全部股票", "count": 100}
    # id 只在已有的策略里找，不拼路径
    assert client.get("/api/quant/..%5Cfin.meta").status_code == 404


def test_bad_file_keeps_old(client, tmp_path):
    root = write_strategy(tmp_path / "策略")
    client.put("/api/env/sources", json={"quant_strategies": str(root)})
    assert _run(client)["status"] == "succeeded"
    # 一个策略写坏了，整批不读，好的那个也不更新
    write_strategy(root, sample(generated_at="2026-12-09T18:00:00+08:00", data_date="2026-12-09"))
    write_strategy(root, sample(id="other", rows=None), "写坏的策略")
    info = _run(client)
    assert info["status"] == "failed" and any("写坏的策略：rows" in x for x in info["details"])
    assert client.get("/api/quant/pbroe").json()["data_date"] == "2026-12-04"
    # 两个文件夹用了同一个 id
    write_strategy(root, sample(), "写坏的策略")
    info = _run(client)
    assert info["status"] == "failed" and "出现在多个文件夹里" in info["details"][0]


def test_older_waits_for_confirm(client, tmp_path):
    root = write_strategy(tmp_path / "策略")
    client.put("/api/env/sources", json={"quant_strategies": str(root)})
    assert _run(client)["status"] == "succeeded"
    write_strategy(root, sample(generated_at="2026-12-01T18:00:00+08:00", data_date="2026-11-30"))
    info = _run(client)
    assert info["status"] == "awaiting_confirm" and "行情日倒退" in " ".join(info["warnings"])
    assert client.get("/api/quant/pbroe").json()["data_date"] == "2026-12-04"


def test_empty_folder(client, tmp_path):
    (tmp_path / "空").mkdir()
    client.put("/api/env/sources", json={"quant_strategies": str(tmp_path / "空")})
    info = _run(client)
    assert info["status"] == "failed" and "没有找到策略结果" in info["message"]


def test_interrupted_write(tmp_path):
    f = find_files(write_strategy(tmp_path))[0]
    f.write_text(json.dumps(sample(), ensure_ascii=False)[:200], encoding="utf-8")
    assert "读不出来" in read_strategy(f).issues[0]


# ---------------------------------------------------------------- 旧工作区
def test_old_workspace_gets_new_source(tmp_path):
    ws = tmp_path / "ws"
    create_workspace(ws, "测试")
    raw = read_yaml(ws / "workspace.yaml")
    del raw["sources"]["quant_strategies"]
    raw["sources"]["finance_db"]["label"] = "我改过的名字"
    write_yaml(ws / "workspace.yaml", raw)
    src = load_workspace(ws).sources
    assert src["quant_strategies"].kind == "dir"
    assert src["finance_db"].label == "我改过的名字"
