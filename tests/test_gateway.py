"""本机 AI 模型网关：探测、连通性测试、统一调用入口、密钥与审计日志。

全部对着测试里起的本机假网关跑，不访问公网，也不需要真实 Magpie。
"""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from workbench import launcher
from workbench.env import EnvConfig, GatewayConfig, env_dir, env_file, load_env, logs_dir, save_env
from workbench.modules.gateway import client as gw
from workbench.modules.gateway import config as gwc
from workbench.modules.gateway.config import GatewayError
from workbench.server import create_app

PORT = 18797
TOKEN = "test-token"
BASE = f"http://127.0.0.1:{PORT}"
AUTH = {"X-Workbench-Token": TOKEN}
KEY = "sk-magpie-abcdefgh12345678"
SECRET_TEXT = "绝密正文：某公司目标价"
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


class FakeGateway:
    """假网关：记下收到的请求，按 routes 里的设定回复。"""

    def __init__(self):
        self.hits: list[dict] = []
        self.models: object = {"object": "list", "data": []}
        self.status = 200
        self.raw: bytes | None = None
        self.headers: dict[str, str] = {}
        self.reply: object = {
            "model": "claude/claude-opus",
            "choices": [{"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
        }
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                outer.hits.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                   "body": json.loads(body) if body else None})
                payload = outer.models if self.command == "GET" else outer.reply
                out = outer.raw if outer.raw is not None else json.dumps(payload).encode()
                self.send_response(outer.status)
                for k, v in outer.headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = _do

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("WORKBENCH_GATEWAY_API_KEY", raising=False)
    for k in PROXY_VARS:
        monkeypatch.delenv(k, raising=False)
        monkeypatch.delenv(k.lower(), raising=False)


@pytest.fixture
def make_gateway():
    made = []

    def make():
        made.append(FakeGateway())
        return made[-1]

    yield make
    for g in made:
        g.close()


@pytest.fixture
def fake(make_gateway):
    return make_gateway()


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(tmp_path / "dist"))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    return TestClient(app, base_url=BASE, headers=AUTH)


def configure(url, **kw):
    kw = {"enabled": True, "models": {"default": "group/workbench"}, **kw}
    save_env(EnvConfig(gateway=GatewayConfig(base_url=url, **kw)))


def audit_lines():
    f = logs_dir() / "gateway.jsonl"
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.is_file() else []


def ask(slot="default", **kw):
    return gw.chat(slot, [{"role": "user", "content": SECRET_TEXT}], caller="test.case", **kw)


# ---------------------------------------------------------------- 配置与地址
def test_disabled_by_default():
    c = load_env().gateway
    assert (c.enabled, c.preset, c.base_url, c.allow_remote, c.timeout_s) == (
        False, "magpie", "http://127.0.0.1:3425/v1", False, 60)
    assert c.models == {"default": "", "fast": "", "local_only": ""}


@pytest.mark.parametrize("url", ["http://127.0.0.1:3425/v1", "http://localhost:1/v1", "http://[::1]:3425/v1"])
def test_loopback_urls(url):
    assert gwc.is_loopback(gwc.clean_base_url(url))


@pytest.mark.parametrize("url", ["http://192.168.1.2:3425/v1", "http://127.0.0.1.evil.example/v1",
                                 "http://localhost.evil.example/v1", "http://0.0.0.0:3425/v1"])
def test_non_loopback_urls(url):
    assert not gwc.is_loopback(gwc.clean_base_url(url))


@pytest.mark.parametrize("url", ["", "127.0.0.1:3425", "ftp://127.0.0.1/v1", "http://u:p@127.0.0.1/v1",
                                 "http://127.0.0.1\\@evil.example/v1", "http://127.0.0.1/v1?key=abc",
                                 "http://127.0.0.1:99999/v1", "http://127.0.0.1/v1#x", "http://127.0 .0.1/v1"])
def test_bad_urls_rejected(url):
    with pytest.raises(GatewayError):
        gwc.clean_base_url(url)


def test_base_url_trailing_slash_and_full_endpoint_trimmed():
    assert gwc.clean_base_url(" http://127.0.0.1:3425/v1/ ") == "http://127.0.0.1:3425/v1"
    assert gwc.clean_base_url("http://127.0.0.1:3425/v1/models") == "http://127.0.0.1:3425/v1"
    assert gwc.clean_base_url("http://127.0.0.1:3425/v1/chat/completions") == "http://127.0.0.1:3425/v1"


# ---------------------------------------------------------------- 探测
def test_probe_ok_groups_first(fake):
    fake.models = {"object": "list", "data": [
        {"id": "openai/gpt-x", "owned_by": "openai"},
        {"id": "group/workbench", "owned_by": "group", "display_name": "工作台"},
        {"id": "claude/opus", "owned_by": "claude"},
        {"id": "qwen3:8b", "owned_by": "library"},
        {"id": "openai/gpt-y", "owned_by": "openai"},
        {"id": "group/fast"},
    ]}
    r = gw.probe(fake.url)
    assert r.status == "ok"
    assert [(m.id, m.kind, m.provider) for m in r.models] == [
        ("group/workbench", "group", "group"), ("group/fast", "group", "group"),
        ("claude/opus", "model", "claude"), ("qwen3:8b", "model", "library"),
        ("openai/gpt-x", "model", "openai"), ("openai/gpt-y", "model", "openai"),
    ]
    assert fake.hits[0]["path"] == "/v1/models"
    assert "Authorization" not in fake.hits[0]["headers"]


def test_probe_sends_only_bearer(fake):
    gw.probe(fake.url, KEY)
    h = {k.lower(): v for k, v in fake.hits[0]["headers"].items()}
    assert h["authorization"] == f"Bearer {KEY}"
    assert "x-api-key" not in h


@pytest.mark.parametrize("code", [401, 403])
def test_probe_auth_required(fake, code):
    fake.status = code
    fake.models = {"error": {"message": f"bad key {KEY}"}}
    r = gw.probe(fake.url, KEY)
    assert r.status == "auth_required"
    assert "Key" in r.message
    assert KEY not in r.model_dump_json()


def test_probe_unreachable():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    r = gw.probe(f"http://127.0.0.1:{port}/v1")
    assert r.status == "unreachable" and r.models == []


@pytest.mark.parametrize("raw", [b"<html>not json", b"[]", b'{"data": "x"}', b'{"data": [{"name": "x"}]}', b"\xff\xfe"])
def test_probe_invalid_response(fake, raw):
    fake.raw = raw
    assert gw.probe(fake.url).status == "invalid_response"


@pytest.mark.parametrize("code", [404, 500])
def test_probe_http_error_is_invalid_response(fake, code):
    fake.status = code
    r = gw.probe(fake.url)
    assert r.status == "invalid_response" and str(code) in r.message


def test_probe_ollama_without_models_is_ok(fake):
    fake.models = {"object": "list", "data": None}
    r = gw.probe(fake.url)
    assert r.status == "ok" and r.models == [] and "没有" in r.message


def test_redirect_is_not_followed(fake, make_gateway):
    """本机地址上的程序把请求转到别处时不跟，否则内容会绕过非本机地址检查。"""
    other = make_gateway()
    fake.status, fake.headers = 307, {"Location": other.url + "/models"}
    assert gw.probe(fake.url).status == "invalid_response"
    configure(fake.url)
    with pytest.raises(GatewayError):
        ask()
    assert other.hits == []


def test_probe_warns_when_magpie_ignores_key(fake):
    """Magpie 对本机访问放行任何 Key；认出 Key 时列表只剩通用字段，还带 magpie_ 字段就是没认出。"""
    fake.models = {"data": [{"id": "group/workbench", "magpie_label": "工作台"}]}
    assert gw.probe(fake.url, KEY).key_ignored is True
    assert gw.probe(fake.url).key_ignored is False
    fake.models = {"data": [{"id": "group/workbench"}]}
    assert gw.probe(fake.url, KEY).key_ignored is False


# ---------------------------------------------------------------- 代理与非本机地址
def test_loopback_bypasses_proxy(fake, make_gateway, monkeypatch):
    proxy = make_gateway()
    for k in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(k, proxy.url.removesuffix("/v1"))
    configure(fake.url)
    assert gw.probe(fake.url).status == "ok"
    assert ask().text == "OK"
    assert proxy.hits == [] and len(fake.hits) == 2


def test_remote_blocked_until_allowed(make_gateway, monkeypatch):
    proxy = make_gateway()  # 非本机地址走系统代理：用假网关当代理，不产生真实外网请求
    monkeypatch.setenv("HTTP_PROXY", proxy.url.removesuffix("/v1"))
    monkeypatch.setenv("http_proxy", proxy.url.removesuffix("/v1"))
    remote = "http://gateway.example/v1"
    with pytest.raises(GatewayError, match="非本机"):
        gw.probe(remote)
    configure(remote)
    with pytest.raises(GatewayError, match="非本机"):
        ask()
    with pytest.raises(GatewayError, match="非本机"):
        gw.test_completion("default")
    assert proxy.hits == []
    assert gw.probe(remote, allow_remote=True).status == "ok"
    configure(remote, allow_remote=True)
    assert ask().text == "OK"
    assert proxy.hits[-1]["path"] == "http://gateway.example/v1/chat/completions"


# ---------------------------------------------------------------- 密钥
def test_key_env_over_file_and_clear(monkeypatch):
    url = GatewayConfig().base_url
    assert gwc.read_key(url).source == "none"
    gwc.save_key(KEY, url)
    k = gwc.read_key(url)
    assert (k.value, k.source, k.masked) == (KEY, "file", "****5678")
    assert KEY not in repr(k)
    monkeypatch.setenv("WORKBENCH_GATEWAY_API_KEY", "env-key-abcdef-9999")
    assert (gwc.read_key(url).source, gwc.read_key(url).masked) == ("env", "****9999")
    monkeypatch.delenv("WORKBENCH_GATEWAY_API_KEY")
    gwc.clear_key()
    assert gwc.read_key(url).source == "none"
    assert not (env_dir() / "gateway.secret").exists()


def test_short_key_tail_hidden():
    gwc.save_key("short12", "http://127.0.0.1:1/v1")
    assert gwc.read_key("http://127.0.0.1:1/v1").masked == "****"


def test_key_file_permission_and_not_in_env_yaml():
    import os

    save_env(EnvConfig())
    gwc.save_key(KEY, GatewayConfig().base_url)
    assert KEY not in env_file().read_text(encoding="utf-8")
    if os.name != "nt":
        assert (env_dir() / "gateway.secret").stat().st_mode & 0o077 == 0


def test_saved_key_is_bound_to_its_address():
    """换了地址不能把旧网关的 Key 发给新网关；换回来仍可用。"""
    gwc.save_key(KEY, "http://127.0.0.1:3425/v1")
    assert gwc.read_key("http://127.0.0.1:11434/v1").source == "none"
    assert gwc.read_key("http://127.0.0.1:3425/v1").value == KEY


@pytest.mark.parametrize("bad", ["含中文的key", "a b", "a\nb"])
def test_bad_key_rejected(bad):
    with pytest.raises(GatewayError):
        gwc.save_key(bad, "http://127.0.0.1:1/v1")


def test_broken_secret_file_reported(api):
    env_dir().mkdir(parents=True, exist_ok=True)
    (env_dir() / "gateway.secret").write_text("{坏了", encoding="utf-8")
    r = api.get("/api/gateway").json()
    assert r["has_key"] is False and "gateway.secret" in r["key_error"]
    configure("http://127.0.0.1:1/v1")
    with pytest.raises(GatewayError, match="gateway.secret"):
        ask()


# ---------------------------------------------------------------- 统一调用入口
def test_chat_refused_when_disabled(fake):
    configure(fake.url, enabled=False)
    with pytest.raises(GatewayError, match="没有启用"):
        ask()
    assert fake.hits == []


def test_chat_refused_when_slot_empty_or_unknown(fake):
    configure(fake.url)
    with pytest.raises(GatewayError, match="fast"):
        ask("fast")
    with pytest.raises(GatewayError, match="local_only"):
        ask("local_only")
    with pytest.raises(GatewayError, match="没有这个槽位"):
        ask("group/workbench")
    assert fake.hits == []


@pytest.mark.parametrize("kw", [{"caller": " "}, {"messages": []}, {"messages": [{"role": "user"}]}])
def test_chat_rejects_bad_arguments(fake, kw):
    configure(fake.url)
    args = {"caller": "x", "messages": [{"role": "user", "content": "a"}], **kw}
    with pytest.raises(GatewayError):
        gw.chat("default", args.pop("messages"), **args)
    assert fake.hits == []


def test_chat_refused_when_audit_not_writable(fake):
    configure(fake.url)
    (logs_dir() / "gateway.jsonl").mkdir(parents=True)  # 同名目录：三个平台上都写不进去
    with pytest.raises(GatewayError, match="审计日志"):
        ask()
    with pytest.raises(GatewayError, match="审计日志"):
        gw.test_completion("default")
    assert fake.hits == []


def test_chat_ok_and_audited(fake):
    configure(fake.url)
    gwc.save_key(KEY, fake.url)
    fake.headers = {"X-Magpie-Model": "claude/opus-member"}
    r = ask(sources=["公告：某公司 2025 年报"], max_tokens=50)
    assert (r.text, r.model, r.finish_reason) == ("OK", "claude/opus-member", "stop")
    body = fake.hits[0]["body"]
    assert body["model"] == "group/workbench" and body["max_tokens"] == 50 and body["stream"] is False
    start, end = audit_lines()
    assert start["event"] == "start" and end["event"] == "end" and start["id"] == end["id"]
    assert start["caller"] == "test.case" and start["slot"] == "default"
    assert start["requested_model"] == "group/workbench"
    assert start["input_chars"] == len(SECRET_TEXT)
    assert start["sources"] == ["公告：某公司 2025 年报"]
    assert end["status"] == "ok" and end["actual_model"] == "claude/opus-member"
    assert end["usage"] == {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}
    assert end["elapsed_ms"] >= 0
    text = (logs_dir() / "gateway.jsonl").read_text(encoding="utf-8")
    assert KEY not in text and SECRET_TEXT not in text and '"OK"' not in text


def test_audit_written_before_request(fake, monkeypatch):
    configure(fake.url)
    seen = []
    real = gw._send
    monkeypatch.setattr(gw, "_send", lambda *a, **k: (seen.append(audit_lines()), real(*a, **k))[1])
    ask()
    assert [x["event"] for x in seen[0]] == ["start"]


def test_chat_failure_audited_without_content(fake):
    """上游的报错里可能带着 Prompt 或 Key，审计日志和异常文字都不能带出来。"""
    configure(fake.url)
    gwc.save_key(KEY, fake.url)
    fake.status = 429
    fake.reply = {"error": {"message": f"limit for {KEY}: {SECRET_TEXT}"}}
    with pytest.raises(GatewayError, match="429") as e:
        ask()
    assert KEY not in str(e.value) and SECRET_TEXT not in str(e.value)
    assert KEY not in e.value.detail
    end = audit_lines()[-1]
    assert end["status"] == "error" and end["error"] == "http_429"
    text = (logs_dir() / "gateway.jsonl").read_text(encoding="utf-8")
    assert KEY not in text and SECRET_TEXT not in text


@pytest.mark.parametrize("reply", [{"error": {"message": "x"}}, {"choices": []}, [],
                                   {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}])
def test_chat_unusable_reply_is_error(fake, reply):
    configure(fake.url)
    fake.reply = reply
    with pytest.raises(GatewayError):
        ask()
    assert audit_lines()[-1]["status"] == "error"


def test_chat_result_kept_when_final_audit_fails(fake, monkeypatch):
    """开始记录已落盘、内容已发出，结束记录写不进去：结果照给，但要带上提醒。"""
    configure(fake.url)
    real = gw.audit.write

    def flaky(rec):
        if rec["event"] == "end":
            raise gwc.AuditError("审计日志写不进去")
        real(rec)

    monkeypatch.setattr(gw.audit, "write", flaky)
    assert ask().warnings


# ---------------------------------------------------------------- 连通性测试
def test_test_completion_works_before_enabling(fake):
    configure(fake.url, enabled=False)
    r = gw.test_completion("default")
    assert r.ok and r.requested_model == "group/workbench" and r.actual_model == "claude/claude-opus"
    hit = fake.hits[0]
    assert hit["body"] == {"model": "group/workbench", "stream": False, "max_tokens": 16, "temperature": 0,
                           "messages": [{"role": "user", "content": "Reply OK only."}]}
    assert hit["headers"]["X-Magpie-Response-Model"] == "member"
    assert audit_lines()[0]["caller"] == "gateway.test"


def test_test_completion_accepts_truncated_reasoning_reply(fake):
    configure(fake.url)
    fake.reply = {"model": "m", "choices": [{"message": {"content": None}, "finish_reason": "length"}]}
    assert gw.test_completion("default").ok


def test_magpie_header_only_for_magpie(fake):
    configure(fake.url, preset="ollama")
    gw.test_completion("qwen3:8b")
    assert fake.hits[0]["body"]["model"] == "qwen3:8b"
    assert "X-Magpie-Response-Model" not in fake.hits[0]["headers"]


def test_test_completion_error_is_redacted(fake):
    configure(fake.url)
    gwc.save_key(KEY, fake.url)
    fake.status = 403
    fake.reply = {"error": {"message": f"Incorrect API key {KEY}, also sk-other-key-1234567890"}}
    r = gw.test_completion("default")
    assert not r.ok and "403" in r.error
    assert KEY not in r.error and "sk-other-key-1234567890" not in r.error


# ---------------------------------------------------------------- REST
def test_api_requires_token(api):
    for method, path in [("PUT", ""), ("POST", "/probe"), ("POST", "/test")]:
        r = api.request(method, "/api/gateway" + path, json={}, headers={"X-Workbench-Token": "x"})
        assert r.status_code == 403


def test_api_never_returns_key(api, fake):
    r = api.put("/api/gateway", json={"base_url": fake.url, "api_key": KEY, "models": {"default": "group/a"}})
    assert r.status_code == 200
    got = api.get("/api/gateway")
    assert KEY not in r.text + got.text
    d = got.json()
    assert (d["has_key"], d["key_source"], d["key_masked"]) == (True, "file", "****5678")
    assert d["enabled"] is False and d["models"] == {"default": "group/a", "fast": "", "local_only": ""}
    r = api.put("/api/gateway", json={"clear_key": True})
    assert r.json()["has_key"] is False


@pytest.mark.parametrize("path,body", [("", {"api_key": [KEY]}), ("", {"timeout_s": "x", "api_key": {"k": KEY}}),
                                       ("/probe", {"api_key": [KEY]}), ("", {"timeout_s": KEY})])
def test_api_validation_error_does_not_echo_input(api, path, body):
    r = api.request("POST" if path else "PUT", "/api/gateway" + path, json=body)
    assert r.status_code == 422 and KEY not in r.text
    assert isinstance(r.json()["detail"], str)


def test_api_remote_needs_explicit_consent(api):
    remote = "http://10.0.0.8:3425/v1"
    assert api.put("/api/gateway", json={"base_url": remote}).status_code == 400
    assert api.post("/api/gateway/probe", json={"base_url": remote}).status_code == 400
    assert load_env().gateway.base_url == GatewayConfig().base_url
    r = api.put("/api/gateway", json={"base_url": remote, "allow_remote": True})
    assert r.status_code == 200 and r.json()["allow_remote"] is True
    # 换到另一个非本机地址要重新确认，不沿用上一个的
    assert api.put("/api/gateway", json={"base_url": "http://10.0.0.9:3425/v1"}).status_code == 400
    # 换回本机地址时自动收回
    r = api.put("/api/gateway", json={"base_url": "http://127.0.0.1:3425/v1"})
    assert r.json()["allow_remote"] is False


def test_api_enable_needs_a_bound_slot(api):
    r = api.put("/api/gateway", json={"enabled": True})
    assert r.status_code == 400 and "槽位" in r.json()["detail"]
    r = api.put("/api/gateway", json={"enabled": True, "models": {"default": "group/a"}})
    assert r.json()["enabled"] is True
    assert api.put("/api/gateway", json={"models": {"nope": "x"}}).status_code == 400


def test_api_changing_address_turns_gateway_off(api):
    """换了网关，原来的实测就不作数了：先关掉，测过再由用户打开。"""
    api.put("/api/gateway", json={"enabled": True, "models": {"default": "group/a"}})
    r = api.put("/api/gateway", json={"base_url": "http://127.0.0.1:11434/v1", "preset": "ollama"})
    assert r.json()["enabled"] is False
    r = api.put("/api/gateway", json={"enabled": True})
    assert api.put("/api/gateway", json={"timeout_s": 90}).json()["enabled"] is True


def test_api_failed_save_changes_nothing(api):
    r = api.put("/api/gateway", json={"api_key": "含中文", "timeout_s": 30})
    assert r.status_code == 400
    assert load_env().gateway.timeout_s == 60


def test_api_probe_unsaved_form(api, fake):
    fake.models = {"data": [{"id": "m/a"}, {"id": "group/w"}]}
    r = api.post("/api/gateway/probe", json={"base_url": fake.url, "api_key": KEY}).json()
    assert r["status"] == "ok" and [m["id"] for m in r["models"]] == ["group/w", "m/a"]
    assert not env_file().is_file()  # 只探测不保存
    assert api.get("/api/gateway").json()["last_probe"]["status"] == "ok"


def test_api_saved_key_not_sent_to_other_address(api, fake):
    gwc.save_key(KEY, GatewayConfig().base_url)
    r = api.post("/api/gateway/probe", json={"base_url": fake.url})
    assert r.json()["status"] == "ok"
    assert "Authorization" not in fake.hits[0]["headers"]


def test_api_reports_leftover_key_of_other_address(api):
    """换了地址后旧 Key 不再使用，但文件还在，页面要能清除它。"""
    api.put("/api/gateway", json={"api_key": KEY})
    d = api.put("/api/gateway", json={"base_url": "http://127.0.0.1:11434/v1"}).json()
    assert (d["has_key"], d["key_stored"]) == (False, True)
    assert api.put("/api/gateway", json={"clear_key": True}).json()["key_stored"] is False


def test_env_key_not_sent_to_unsaved_address(api, fake, monkeypatch):
    monkeypatch.setenv("WORKBENCH_GATEWAY_API_KEY", KEY)
    api.post("/api/gateway/probe", json={"base_url": fake.url})
    assert "Authorization" not in fake.hits[0]["headers"]
    api.put("/api/gateway", json={"base_url": fake.url})
    api.post("/api/gateway/probe", json={})
    assert fake.hits[1]["headers"]["Authorization"] == f"Bearer {KEY}"


def test_api_test(api, fake):
    configure(fake.url, enabled=False)
    r = api.post("/api/gateway/test", json={"target": "default"}).json()
    assert r["ok"] and r["actual_model"] == "claude/claude-opus"
    assert api.get("/api/gateway").json()["last_test"]["ok"] is True
    r = api.post("/api/gateway/test", json={"target": "fast"})
    assert r.status_code == 400 and "fast" in r.json()["detail"]


def test_api_broken_env_file(api):
    env_file().parent.mkdir(parents=True, exist_ok=True)
    env_file().write_text("gateway: {preset: 不存在}\n", encoding="utf-8")
    r = api.get("/api/gateway")
    assert r.status_code == 409 and "env.yaml" in r.json()["detail"]


# ---------------------------------------------------------------- 命令行
def test_cli_status_probe_test_off(fake, capsys):
    fake.models = {"data": [{"id": "group/workbench"}, {"id": "claude/opus"}]}
    configure(fake.url)
    gwc.save_key(KEY, fake.url)
    assert launcher.main(["gateway"]) == 0
    assert launcher.main(["gateway", "status"]) == 0
    assert launcher.main(["gateway", "probe"]) == 0
    assert launcher.main(["gateway", "test"]) == 0
    assert launcher.main(["gateway", "test", "claude/opus"]) == 0
    out = capsys.readouterr().out
    assert "已启用" in out and "group/workbench" in out and "****5678" in out and "claude/claude-opus" in out
    assert KEY not in out
    assert fake.hits[-1]["body"]["model"] == "claude/opus"
    assert launcher.main(["gateway", "off"]) == 0
    assert load_env().gateway.enabled is False
    assert load_env().gateway.models["default"] == "group/workbench"  # 只关开关，不清配置


def test_cli_failures_return_nonzero(fake, capsys):
    configure(fake.url, models={})
    fake.status = 401
    assert launcher.main(["gateway", "probe"]) == 1
    assert launcher.main(["gateway", "test"]) == 1
    assert "default" in capsys.readouterr().out


def test_cli_off_survives_running_server(fake, tmp_path, monkeypatch):
    """工作台开着时用命令行关闭：立即生效，之后在页面改别的设置也不能把它又打开。"""
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(tmp_path / "dist"))
    configure(fake.url)
    api = TestClient(create_app(port=PORT, token=TOKEN, kb_watch=False), base_url=BASE, headers=AUTH)
    assert api.get("/api/gateway").json()["enabled"] is True
    assert launcher.main(["gateway", "off"]) == 0
    assert api.get("/api/gateway").json()["enabled"] is False
    with pytest.raises(GatewayError, match="没有启用"):
        ask()
    assert api.post("/api/wizard/workspace",
                    json={"mode": "create", "path": str(tmp_path / "ws"), "name": "t"}).status_code == 200
    api.put("/api/env/sources", json={"board_xlsx": str(tmp_path / "a.xlsx")})
    env = load_env()
    assert env.sources and env.gateway.enabled is False
    assert env.gateway.models["default"] == "group/workbench"
