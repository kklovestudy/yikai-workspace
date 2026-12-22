"""网关客户端：探测、连通性测试和业务模块统一调用的 chat()。只走 OpenAI 兼容协议。

故障转移和额度调度交给 Magpie 的路由组，这里不重试、不换模型。
Magpie 的行为按其 v0.1.7042 源码和文档核对，见 docs/tech/模型网关.md。
"""

from __future__ import annotations

import datetime as dt
import logging
import time
import uuid
from typing import Any, Literal

import requests
from pydantic import BaseModel

from workbench import app_version
from workbench.env import GATEWAY_SLOTS, load_env
from workbench.modules.gateway import audit
from workbench.modules.gateway.config import (
    AuditError,
    Conn,
    GatewayError,
    Key,
    check_remote,
    clean_base_url,
    clean_key,
    clean_model,
    connect,
    is_loopback,
    redact,
    slot_model,
)

log = logging.getLogger(__name__)

CONNECT_TIMEOUT = 5
PROBE_TIMEOUT = 15
MAX_NAME = 200
TEST_MESSAGES = [{"role": "user", "content": "Reply OK only."}]
TEST_CALLER = "gateway.test"
USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


class ModelInfo(BaseModel):
    id: str
    kind: Literal["group", "model"]
    provider: str
    label: str = ""


class ProbeResult(BaseModel):
    status: Literal["ok", "auth_required", "unreachable", "invalid_response"]
    message: str
    base_url: str
    models: list[ModelInfo] = []
    groups: int = 0
    key_source: Literal["env", "file", "form", "none"] = "none"
    key_ignored: bool = False  # 带了 Key，但 Magpie 没认出来（权限限制没有生效）
    checked_at: str = ""


class TestResult(BaseModel):
    __test__ = False  # 不是 pytest 用例

    ok: bool
    elapsed_ms: int
    requested_model: str
    actual_model: str = ""
    error: str = ""
    checked_at: str = ""


class ChatResult(BaseModel):
    text: str
    model: str  # 实际回答的模型；网关没说明时为空
    finish_reason: str | None  # length 表示被 max_tokens 截断
    usage: dict[str, int]
    elapsed_ms: int
    request_id: str  # 对应审计日志的 id
    warnings: list[str] = []


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- HTTP
def _send(method: str, conn: Conn, path: str, body: dict | None = None,
          timeout: float | None = None) -> requests.Response:
    headers = {"User-Agent": f"InvestWorkbench/{app_version()}", "Accept": "application/json"}
    if conn.preset == "magpie" and body is not None:
        # 让响应的 model 写实际回答的成员；带 Key 时 Magpie 不给 X-Magpie-Model 头，只有这一个办法
        headers["X-Magpie-Response-Model"] = "member"

    def auth(r: requests.PreparedRequest) -> requests.PreparedRequest:
        # 只用 Bearer。自己设置鉴权头，requests 就不会再去读 .netrc 覆盖它
        if conn.key.value:
            r.headers["Authorization"] = f"Bearer {conn.key.value}"
        return r

    with requests.Session() as s:
        if is_loopback(conn.base_url):
            # 环境变量和 Windows 系统代理（Clash、公司代理）会把本机地址也接管走
            s.trust_env = False
            s.proxies = {"http": None, "https": None}  # type: ignore[dict-item]
        elif proxy := load_env().proxy:
            s.proxies = {"http": proxy, "https": proxy}
        # 不跟随跳转：否则本机地址可以把内容转到非本机地址
        return s.request(method, conn.base_url + path, json=body, headers=headers, auth=auth,
                         timeout=(CONNECT_TIMEOUT, timeout or conn.timeout_s), allow_redirects=False)


# ---------------------------------------------------------------- 探测
def _classify(rows: list[dict]) -> list[ModelInfo]:
    out = []
    for m in rows:
        mid = m["id"]
        group = mid.startswith("group/")
        provider = mid.split("/", 1)[0] if "/" in mid else str(m.get("owned_by") or "")
        out.append(ModelInfo(id=mid, kind="group" if group else "model", provider=provider,
                             label=str(m.get("display_name") or "")))
    # 路由组在前、保持网关给的顺序；模型按来源归类
    return sorted(out, key=lambda m: (m.kind != "group", "" if m.kind == "group" else m.provider.lower()))


def _probe(conn: Conn) -> ProbeResult:
    def result(status, message, **kw) -> ProbeResult:
        return ProbeResult(status=status, message=message, base_url=conn.base_url,
                           key_source=conn.key.source, checked_at=_now(), **kw)

    try:
        r = _send("GET", conn, "/models", timeout=min(conn.timeout_s, PROBE_TIMEOUT))
    except requests.Timeout:
        return result("unreachable", "连接超时，网关没有回应")
    except requests.RequestException as e:
        return result("unreachable", f"连不上网关（{type(e).__name__}），请确认它已经启动、端口正确")
    if r.status_code in (401, 403):
        why = "没有接受这把 Key" if conn.key.value else "需要 Key"
        return result("auth_required", f"网关已连通，但{why}（HTTP {r.status_code}）")
    if r.status_code != 200:
        return result("invalid_response", f"网关返回 HTTP {r.status_code}，请检查地址，通常以 /v1 结尾")
    try:
        d = r.json()
        rows = d["data"]
        if rows is None and d.get("object") == "list":
            rows = []  # Ollama 一个模型都没有时返回 null
        if not isinstance(rows, list) or not all(isinstance(m["id"], str) and m["id"] for m in rows):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        return result("invalid_response", "返回的不是 OpenAI 格式的模型列表，这个地址可能不是模型网关")
    models = _classify(rows)
    groups = sum(m.kind == "group" for m in models)
    # Magpie 对本机访问放行任何 Key，写错也能连上；认出 Key 时才会去掉 magpie_ 开头的字段
    ignored = conn.key.value is not None and any(k.startswith("magpie_") for m in rows for k in m)
    message = "连接正常" if models else "连接正常，但网关里没有可用的模型"
    if ignored:
        message += "；网关没有认出这把 Key，它的权限限制没有生效，请检查是否复制完整、是否已停用"
    return result("ok", message, models=models, groups=groups, key_ignored=ignored)


def probe(base_url: str, api_key: str | None = None, *, allow_remote: bool = False) -> ProbeResult:
    """探测任意地址，不读也不发已保存的 Key。只取模型列表，不发送任何内容。"""
    url = clean_base_url(base_url)
    check_remote(url, allow_remote)
    return _probe(Conn(url, Key(clean_key(api_key), "form") if api_key else Key()))


def probe_saved(**form: Any) -> ProbeResult:
    """用已保存的配置探测；form 是页面上还没保存的临时值（见 config.connect）。"""
    return _probe(connect(load_env().gateway, **form))


# ---------------------------------------------------------------- 调用
_STATUS_HINT = {
    400: "请求没有被接受，可能是模型不支持某个参数",
    401: "Key 无效或没有权限",
    403: "Key 没有这个模型的权限，或模型已在网关里停用",
    404: "找不到这个模型，请检查模型 ID",
    429: "额度用完或请求过快",
}


def _upstream_text(r: requests.Response, key: Key) -> str:
    try:
        d = r.json()
        e = d.get("error") if isinstance(d, dict) else None
        text = e.get("message") if isinstance(e, dict) else e
    except ValueError:
        text = None
    return redact(str(text), key)[:300] if text else ""


def _complete(conn: Conn, model: str, messages: list[dict], *, caller: str, slot: str,
              sources: list[str], need_text: bool, **params: Any) -> ChatResult:
    rid = uuid.uuid4().hex[:12]
    base = {"id": rid, "caller": caller, "slot": slot, "requested_model": model}
    audit.write({"event": "start", **base, "base_url": conn.base_url,
                 "input_chars": sum(len(m["content"]) for m in messages), "sources": sources})
    end: dict[str, Any] = {"status": "error", "error": "internal", "actual_model": "", "usage": {}}
    warnings: list[str] = []
    t0 = time.monotonic()

    def fail(kind: str, message: str, detail: str = "") -> GatewayError:
        end["error"] = kind
        return GatewayError(message, detail)

    try:
        try:
            r = _send("POST", conn, "/chat/completions",
                      {"model": model, "messages": messages, "stream": False, **params})
        except requests.Timeout as e:
            raise fail("timeout", f"网关在 {conn.timeout_s} 秒内没有答完") from e
        except requests.RequestException as e:
            raise fail("unreachable", f"连不上网关（{type(e).__name__}），请确认它已经启动") from e
        end["actual_model"] = r.headers.get("X-Magpie-Model", "")[:MAX_NAME]
        if r.status_code != 200:
            hint = _STATUS_HINT.get(r.status_code, "网关或上游服务出错")
            raise fail(f"http_{r.status_code}", f"网关返回 HTTP {r.status_code}：{hint}", _upstream_text(r, conn.key))
        try:
            d = r.json()
            choice = d["choices"][0]
            content = choice["message"].get("content")
            finish = choice.get("finish_reason")
            usage = d.get("usage") or {}
            end["usage"] = {k: usage[k] for k in USAGE_FIELDS if isinstance(usage.get(k), int)}
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
            raise fail("invalid_response", "网关返回的内容不是 OpenAI 格式的回答", _upstream_text(r, conn.key)) from e
        end["actual_model"] = end["actual_model"] or str(d.get("model") or "")[:MAX_NAME]
        text = content if isinstance(content, str) else ""
        if need_text and not text.strip():
            why = "输出长度用完了还没给出正文，请调大 max_tokens" if finish == "length" else "模型没有给出正文"
            raise fail("empty_response", why)
        end.update(status="ok", error="")
    finally:
        end["elapsed_ms"] = round((time.monotonic() - t0) * 1000)
        try:
            audit.write({"event": "end", **base, **end})
        except AuditError:
            # 内容已经发出，start 那行也在；保留本来的结果或错误，另外提醒
            log.warning("网关调用 %s 的结束记录没有写进审计日志", rid)
            warnings.append("这次调用的结束记录没有写进审计日志，请检查日志目录")
    return ChatResult(text=text, model=end["actual_model"], finish_reason=finish, usage=end["usage"],
                      elapsed_ms=end["elapsed_ms"], request_id=rid, warnings=warnings)


def test_completion(slot_or_model: str, **form: Any) -> TestResult:
    """发一句固定的话，不含业务数据。启用之前就能测；非本机地址和审计日志的限制照样适用。"""
    cfg = load_env().gateway
    conn = connect(cfg, **form)
    slot = slot_or_model if slot_or_model in GATEWAY_SLOTS else ""
    model = slot_model(cfg, slot) if slot else clean_model(slot_or_model)
    if not model:
        raise GatewayError("请先选择或填写要测试的模型")
    t0 = time.monotonic()
    try:
        r = _complete(conn, model, TEST_MESSAGES, caller=TEST_CALLER, slot=slot, sources=[],
                      need_text=False, max_tokens=16, temperature=0)
    except AuditError:
        raise
    except GatewayError as e:
        error = f"{e}。网关原话：{e.detail}" if e.detail else str(e)
        return TestResult(ok=False, elapsed_ms=round((time.monotonic() - t0) * 1000), requested_model=model,
                          error=error, checked_at=_now())
    return TestResult(ok=True, elapsed_ms=r.elapsed_ms, requested_model=model, actual_model=r.model,
                      checked_at=_now())


def chat(slot: str, messages: list[dict[str, str]], *, caller: str, sources: list[str] | None = None,
         max_tokens: int | None = None, temperature: float | None = None,
         response_format: dict | None = None) -> ChatResult:
    """业务模块调用大模型的唯一入口。

    网关没启用、槽位没绑定、地址不允许或审计日志写不进去时抛 GatewayError，不换模型、不降级。
    caller 写功能名，sources 写用到了哪些材料（标题或路径，不要放正文），都会进审计日志。
    接入新功能前要先征得用户同意：所绑模型可能在云端（CLAUDE.md）。
    """
    if not caller.strip():
        raise GatewayError("调用网关要写明 caller（哪个功能在用）")
    if not messages or not all(isinstance(m.get("role"), str) and isinstance(m.get("content"), str)
                               for m in messages):
        raise GatewayError("messages 不能为空，每条都要有文字形式的 role 和 content")
    cfg = load_env().gateway  # 每次重新读，命令行关闭后立即生效
    if not cfg.enabled:
        raise GatewayError("本机 AI 模型网关没有启用，请在数据中心的“本机 AI 模型网关”里启用")
    model = slot_model(cfg, slot)
    params = {"max_tokens": max_tokens, "temperature": temperature, "response_format": response_format}
    return _complete(connect(cfg), model, messages, caller=caller.strip(), slot=slot,
                     sources=[str(s)[:300] for s in sources or []], need_text=True,
                     **{k: v for k, v in params.items() if v is not None})
