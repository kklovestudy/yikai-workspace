from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from workbench.server import create_app

PORT = 18799
TOKEN = "test-token"
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def dist(tmp_path, monkeypatch):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text(
        "<!DOCTYPE html><html><head><title>t</title></head><body></body></html>",
        encoding="utf-8",
    )
    (d / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(d))
    return d


@pytest.fixture
def shutdown_calls():
    return []


@pytest.fixture
def client(dist, shutdown_calls):
    app = create_app(port=PORT, token=TOKEN, request_shutdown=lambda: shutdown_calls.append(1))
    return TestClient(app, base_url=BASE)


def auth(**extra):
    return {"X-Workbench-Token": TOKEN, **extra}


# ---- Host / Origin / 令牌（技术设计第 11 节）----
def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["app"] == "invest-workbench"


def test_rejects_foreign_host(client):
    r = client.get("/api/health", headers={"Host": "evil.example:18799"})
    assert r.status_code == 403


def test_rejects_wrong_port_host(client):
    assert client.get("/api/health", headers={"Host": "127.0.0.1:5173"}).status_code == 403


def test_localhost_host_ok(client):
    assert client.get("/api/health", headers={"Host": f"localhost:{PORT}"}).status_code == 200


def test_write_requires_token(client):
    assert client.post("/api/system/shutdown").status_code == 403
    assert (
        client.post("/api/system/shutdown", headers={"X-Workbench-Token": "x"}).status_code == 403
    )


def test_write_rejects_foreign_origin(client, shutdown_calls):
    r = client.post("/api/system/shutdown", headers=auth(Origin="http://evil.example"))
    assert r.status_code == 403
    assert shutdown_calls == []


def test_shutdown_with_token(client, shutdown_calls):
    r = client.post("/api/system/shutdown", headers=auth(Origin=BASE))
    assert r.status_code == 200
    assert shutdown_calls == [1]


def test_os_browse_requires_token_even_for_get(client, tmp_path):
    assert client.get("/api/os/browse").status_code == 403
    root = tmp_path / "浏览"
    (root / "子目录").mkdir(parents=True)
    (root / "a.xlsx").write_bytes(b"x")
    (root / "~$a.xlsx").write_bytes(b"x")
    r = client.get("/api/os/browse", params={"path": str(root)}, headers=auth())
    assert r.status_code == 200
    names = [e["name"] for e in r.json()["entries"]]
    assert names[0] == "子目录"  # 文件夹在前
    assert "a.xlsx" in names
    assert "~$a.xlsx" not in names  # Excel 锁文件不显示


def test_os_browse_roots(client):
    r = client.get("/api/os/browse", headers=auth())
    assert r.status_code == 200
    assert r.json()["path"] is None and r.json()["entries"]


def test_os_browse_missing(client, tmp_path):
    r = client.get("/api/os/browse", params={"path": str(tmp_path / "无")}, headers=auth())
    assert r.status_code == 404


def test_dev_token_only_in_dev(dist):
    prod = TestClient(create_app(port=PORT, token=TOKEN), base_url=BASE)
    assert prod.get("/api/dev/token").status_code == 404
    dev = TestClient(create_app(port=PORT, token=TOKEN, dev=True), base_url=BASE)
    assert dev.get("/api/dev/token").json() == {"token": TOKEN}
    # 开发模式放行 Vite 的地址
    assert dev.get("/api/health", headers={"Host": "localhost:5173"}).status_code == 200


# ---- 前端托管 ----
def test_index_injects_token(client):
    r = client.get("/")
    assert r.status_code == 200
    assert f'<meta name="workbench-token" content="{TOKEN}">' in r.text
    assert r.headers["cache-control"] == "no-store"


def test_static_assets(client):
    assert client.get("/assets/app.js").text == "console.log(1)"


def test_unknown_api_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert "接口不存在" in r.json()["detail"]


def test_frontend_not_built(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(tmp_path / "none"))
    c = TestClient(create_app(port=PORT, token=TOKEN), base_url=BASE)
    r = c.get("/")
    assert r.status_code == 503
    assert "前端还没有构建" in r.text


# ---- 向导与配置 ----
def test_wizard_flow(client, tmp_path):
    s = client.get("/api/system/status").json()
    assert s["workspace"] is None
    assert [a["level"] for a in s["apps"]] == ["unavailable"] * 3
    assert client.get("/api/workspace").status_code == 409

    ws = tmp_path / "投研工作区"
    r = client.post(
        "/api/wizard/workspace",
        json={"mode": "create", "path": str(ws), "name": "测试"},
        headers=auth(),
    )
    assert r.status_code == 200, r.text

    xlsx = tmp_path / "database01.xlsx"
    xlsx.write_bytes(b"x")
    r = client.put(
        "/api/env/sources",
        json={"board_xlsx": str(xlsx), "wb_results": str(tmp_path / "不存在")},
        headers=auth(),
    )
    assert r.status_code == 200
    s = client.get("/api/system/status").json()
    assert s["workspace"]["name"] == "测试"
    states = {x["name"]: x["state"] for x in s["sources"]}
    assert states == {"board_xlsx": "ok", "wb_results": "missing", "finance_db": "unconfigured",
                      "wind_xlsx": "unconfigured", "wind_fin_xlsx": "unconfigured", "quant_strategies": "unconfigured"}
    levels = {a["id"]: a["level"] for a in s["apps"]}
    assert levels == {"board": "full", "screen": "unavailable", "kb": "unavailable"}

    # 有快照时降级为“只能查看”
    snap = ws / "snapshots" / "fin.stock_main"
    snap.mkdir(parents=True)
    (ws / "snapshots" / "fin_old").mkdir()  # 不是 <领域>.<名称> 的目录不算
    levels = {a["id"]: a["level"] for a in client.get("/api/system/apps").json()}
    assert levels["screen"] == "unavailable"  # 还没有 current.json
    (snap / "current.json").write_text('{"version": "20261219_184201"}', encoding="utf-8")
    levels = {a["id"]: a["level"] for a in client.get("/api/system/apps").json()}
    assert levels["screen"] == "unavailable"  # 指向的版本目录不存在
    (snap / "20261219_184201").mkdir()
    levels = {a["id"]: a["level"] for a in client.get("/api/system/apps").json()}
    assert levels["screen"] == "view"

    # Obsidian 库：选文件夹时一并登记路径
    vault = tmp_path / "食饮 库"
    (vault / ".obsidian").mkdir(parents=True)
    r = client.post(
        "/api/wizard/obsidian", json={"name": "食饮 库", "path": str(vault)}, headers=auth()
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"name": "obsidian:食饮 库", "is_vault": True}
    r = client.post(
        "/api/wizard/obsidian", json={"name": "无库", "path": str(tmp_path / "无")}, headers=auth()
    )
    assert r.status_code == 400
    levels = {a["id"]: a["level"] for a in client.get("/api/system/apps").json()}
    assert levels["kb"] == "full"

    # 未声明的逻辑名不能登记
    r = client.put("/api/env/sources", json={"random": "x"}, headers=auth())
    assert r.status_code == 400


def test_open_existing_workspace_in_new_process(client, tmp_path, dist):
    ws = tmp_path / "w"
    client.post("/api/wizard/workspace", json={"mode": "create", "path": str(ws)}, headers=auth())
    # 模拟下次启动：新的进程从 env.yaml 恢复工作区
    c2 = TestClient(create_app(port=PORT, token=TOKEN), base_url=BASE)
    assert c2.get("/api/system/status").json()["workspace"]["path"] == str(ws)


def test_wizard_rejects_relative_and_bad_paths(client, tmp_path):
    r = client.post(
        "/api/wizard/workspace", json={"mode": "create", "path": "相对路径"}, headers=auth()
    )
    assert r.status_code == 400
    r = client.post(
        "/api/wizard/workspace",
        json={"mode": "open", "path": str(tmp_path / "无")},
        headers=auth(),
    )
    assert r.status_code == 400


def test_open_plain_folder_offers_init(client, tmp_path):
    folder = tmp_path / "已有资料"
    folder.mkdir()
    (folder / "a.md").write_text("x", encoding="utf-8")
    r = client.post(
        "/api/wizard/workspace", json={"mode": "open", "path": str(folder)}, headers=auth()
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "not_workspace"
    # 用户确认后前端改用 create 重发
    r = client.post(
        "/api/wizard/workspace", json={"mode": "create", "path": str(folder)}, headers=auth()
    )
    assert r.status_code == 200
    assert (folder / "a.md").read_text(encoding="utf-8") == "x"
    assert client.get("/api/system/status").json()["workspace"]["path"] == str(folder)


def test_put_workspace_name(client, tmp_path):
    client.post(
        "/api/wizard/workspace",
        json={"mode": "create", "path": str(tmp_path / "w")},
        headers=auth(),
    )
    r = client.put("/api/workspace", json={"name": "新名字"}, headers=auth())
    assert r.status_code == 200
    assert client.get("/api/workspace").json()["name"] == "新名字"


def test_frontend_built_after_start(tmp_path, monkeypatch):
    d = tmp_path / "later"
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(d))
    c = TestClient(create_app(port=PORT, token=TOKEN), base_url=BASE)
    assert c.get("/").status_code == 503
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<head></head>", encoding="utf-8")
    (d / "assets" / "a.js").write_text("1", encoding="utf-8")
    assert c.get("/").status_code == 200
    assert c.get("/assets/a.js").text == "1"


def test_status_survives_os_errors(client, tmp_path, monkeypatch):
    client.post(
        "/api/wizard/workspace",
        json={"mode": "create", "path": str(tmp_path / "w")},
        headers=auth(),
    )
    client.put("/api/env/sources", json={"board_xlsx": str(tmp_path / "x.xlsx")}, headers=auth())
    real_exists = __import__("pathlib").Path.exists

    def flaky_exists(self, *a, **k):
        if self.name == "x.xlsx":
            raise OSError(21, "设备未就绪")
        return real_exists(self, *a, **k)

    monkeypatch.setattr("pathlib.Path.exists", flaky_exists)
    r = client.get("/api/system/status")
    assert r.status_code == 200
    src = {s["name"]: s for s in r.json()["sources"]}["board_xlsx"]
    assert src["state"] == "error" and "设备未就绪" in src["detail"]


def test_browse_device_not_ready(client, monkeypatch):
    def boom(*a, **k):
        raise OSError(21, "设备未就绪")

    monkeypatch.setattr("workbench.api.os.list_dir", boom)
    r = client.get("/api/os/browse", params={"path": "/x"}, headers=auth())
    assert r.status_code == 503


def test_sources_reject_relative_path(client, tmp_path):
    client.post(
        "/api/wizard/workspace",
        json={"mode": "create", "path": str(tmp_path / "w")},
        headers=auth(),
    )
    r = client.put("/api/env/sources", json={"board_xlsx": "相对\\a.xlsx"}, headers=auth())
    assert r.status_code == 400
    # 粘贴带引号的路径也能识别
    r = client.put("/api/env/sources", json={"board_xlsx": f'"{tmp_path}/a.xlsx"'}, headers=auth())
    assert r.status_code == 200
    # Windows 上服务端会把 / 规范成 \
    assert r.json()["board_xlsx"] == str(Path(f"{tmp_path}/a.xlsx"))


def test_remove_obsidian_lib(client, tmp_path):
    client.post(
        "/api/wizard/workspace",
        json={"mode": "create", "path": str(tmp_path / "w")},
        headers=auth(),
    )
    vault = tmp_path / "v"
    vault.mkdir()
    client.post("/api/wizard/obsidian", json={"name": "输错", "path": str(vault)}, headers=auth())
    assert "obsidian:输错" in client.get("/api/workspace").json()["sources"]
    r = client.delete("/api/workspace/sources/obsidian:输错", headers=auth())
    assert r.status_code == 200
    assert "obsidian:输错" not in client.get("/api/workspace").json()["sources"]
    assert "obsidian:输错" not in client.get("/api/env/sources").json()
    # 内置数据源不能删
    assert client.delete("/api/workspace/sources/board_xlsx", headers=auth()).status_code == 400
    assert client.delete("/api/workspace/sources/obsidian:无", headers=auth()).status_code == 404
