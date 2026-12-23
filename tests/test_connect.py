"""连接 AI 工具：各工具的配置能被对应格式读出来、开关只由用户改、旧的网关设置不影响启动。"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from workbench.env import env_dir, env_file, load_env
from workbench.launcher import main
from workbench.modules.assistant import connect, scope
from workbench.server import create_app

PORT = 18797
BASE = f"http://127.0.0.1:{PORT}"
AUTH = {"X-Workbench-Token": "t"}
ARGS = ["-m", "workbench", "mcp"]


@pytest.fixture
def api():
    with TestClient(create_app(port=PORT, token="t", kb_watch=False), base_url=BASE) as c:
        yield c


def _client(key: str) -> dict:
    return next(c for c in connect.clients() if c["key"] == key)


def test_covers_the_tools_user_asked_for():
    assert [c["key"] for c in connect.clients()] == ["codex", "workbuddy", "pi", "claude-code", "claude-desktop", "other"]


@pytest.mark.parametrize("path", [r"D:\Claude Workspace\投研 工具\.venv\Scripts\python.exe", "/opt/it's/python"])
def test_snippets_parse_back_to_the_same_command(monkeypatch, path):
    monkeypatch.setattr(connect, "python_path", lambda: path)
    monkeypatch.delenv("WORKBENCH_HOME")
    toml = tomllib.loads(_client("codex")["snippet"])["mcp_servers"]["workbench"]
    assert toml["command"] == path and toml["args"] == ARGS and toml["startup_timeout_sec"] >= 30
    for key in ("workbuddy", "pi", "claude-desktop", "other"):
        c = _client(key)
        whole = json.loads(c["snippet"])["mcpServers"]["workbench"]
        assert whole["command"] == path and whole["args"] == ARGS and "env" not in whole
        # 文件里已有别的工具时只加这一段
        assert json.loads("{" + c["entry"] + "}") == {"workbench": whole}
    assert json.loads(_client("workbuddy")["snippet"])["mcpServers"]["workbench"]["type"] == "stdio"


def test_custom_home_is_passed_on():
    """便携使用时改过环境目录，AI 工具拉起的进程也要用同一个。"""
    home = str(env_dir())
    assert tomllib.loads(_client("codex")["snippet"])["mcp_servers"]["workbench"]["env"] == {"WORKBENCH_HOME": home}
    assert json.loads(_client("pi")["snippet"])["mcpServers"]["workbench"]["env"] == {"WORKBENCH_HOME": home}
    assert f"WORKBENCH_HOME={home}" in _client("codex")["command"]


def test_background_pythonw_becomes_python(tmp_path, monkeypatch):
    """网页服务由 pythonw 运行，它没有标准输入输出，不能写进配置。"""
    for n in ("python.exe", "pythonw.exe"):
        (tmp_path / n).touch()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "pythonw.exe"))
    assert Path(connect.python_path()).name == "python.exe"


def test_api_switch(api):
    r = api.get("/api/assistant").json()
    assert [(s["key"], s["open"]) for s in r["scopes"]] == [("notes", False), ("filings", False)]
    assert r["log"].endswith(scope.LOG_FILE) and len(r["clients"]) == 6
    assert api.put("/api/assistant", json={"open": ["notes"]}).status_code == 403  # 没有令牌
    assert scope.allowed() == set()
    r = api.put("/api/assistant", json={"open": ["notes"]}, headers=AUTH).json()
    assert [s["open"] for s in r["scopes"]] == [True, False] and scope.allowed() == {"notes"}
    assert api.put("/api/assistant", json={"open": ["行情"]}, headers=AUTH).status_code == 400
    assert scope.allowed() == {"notes"}
    api.put("/api/assistant", json={"open": []}, headers=AUTH)
    assert scope.allowed() == set()


def test_api_broken_env_file(api):
    env_file().parent.mkdir(parents=True, exist_ok=True)
    env_file().write_text("port: [", encoding="utf-8")
    assert api.get("/api/assistant").status_code == 409
    assert api.put("/api/assistant", json={"open": []}, headers=AUTH).status_code == 409


def test_cli_off_survives_running_server(tmp_path):
    """工作台开着时用命令行关掉，之后在页面上改别的设置不能把它改回去。"""
    scope.set_allowed({"notes"})
    with TestClient(create_app(port=PORT, token="t", kb_watch=False), base_url=BASE, headers=AUTH) as c:
        assert main(["assistant", "off"]) == 0
        r = c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"})
        assert r.status_code == 200, r.text
    assert scope.allowed() == set() and load_env().workspace


def test_old_gateway_settings_are_ignored(api):
    """升级前 env.yaml 里留着的网关设置不影响启动，下次保存时去掉。"""
    env_file().parent.mkdir(parents=True, exist_ok=True)
    env_file().write_text("port: 19000\ngateway:\n  enabled: true\n  base_url: http://127.0.0.1:3425/v1\n", encoding="utf-8")
    assert load_env().port == 19000
    scope.set_allowed({"notes"})
    text = env_file().read_text(encoding="utf-8")
    assert "gateway" not in text and "19000" in text
    assert api.get("/api/gateway").status_code == 404
