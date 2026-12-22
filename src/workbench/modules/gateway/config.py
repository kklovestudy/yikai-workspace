"""网关地址检查、密钥存取和对外展示用的脱敏配置。

密钥优先取环境变量 WORKBENCH_GATEWAY_API_KEY，否则取本机环境目录的 gateway.secret。
它和 env.yaml 分开放，贴 env.yaml 排错时不会带出去；文件里同时记下对应的地址，换了地址就不再使用，
避免把一个网关的 Key 发给另一个网关。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from workbench.env import GATEWAY_SLOTS, GatewayConfig, env_dir, logs_dir
from workbench.utils.fileio import atomic_write_text

KEY_ENV = "WORKBENCH_GATEWAY_API_KEY"
SECRET_FILE = "gateway.secret"
AUDIT_FILE = "gateway.jsonl"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
MAX_KEY = 512
MAX_MODEL = 200


class GatewayError(Exception):
    """可以原样给用户看的失败原因，不含密钥、Prompt 和响应正文。

    detail 是网关自己的报错（已去掉密钥，但可能引用了请求内容），不要写进日志。"""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


class AuditError(GatewayError):
    """审计日志写不进去。"""


# ---------------------------------------------------------------- 地址
def clean_base_url(raw: str) -> str:
    """检查并规范地址。带用户名、参数或反斜杠的一律拒绝：不同的库对它们指向哪台主机理解不一。"""
    s = (raw or "").strip().rstrip("/")
    for tail in ("/models", "/chat/completions"):  # 误贴完整接口地址
        s = s.removesuffix(tail)
    if not s or re.search(r"[\s\\@?#\x00-\x1f\x7f]", s):
        raise GatewayError("网关地址格式不对，请填写类似 http://127.0.0.1:3425/v1 的地址，不要带账号或参数")
    try:
        u = urlsplit(s)
        host, _ = u.hostname, u.port  # 端口越界时 .port 抛 ValueError
    except ValueError as e:
        raise GatewayError("网关地址格式不对，请检查主机名和端口") from e
    if u.scheme not in ("http", "https") or not host:
        raise GatewayError("网关地址要以 http:// 或 https:// 开头，例如 http://127.0.0.1:3425/v1")
    return f"{u.scheme}://{u.netloc.lower()}{u.path}"


def is_loopback(base_url: str) -> bool:
    return (urlsplit(base_url).hostname or "") in LOOPBACK_HOSTS


def check_remote(base_url: str, allow_remote: bool) -> None:
    if not allow_remote and not is_loopback(base_url):
        raise GatewayError(f"{base_url} 是非本机地址，内容会离开这台电脑。确认要用，请先勾选“确认允许连接非本机地址”")


def clean_model(raw: str) -> str:
    s = (raw or "").strip()
    if len(s) > MAX_MODEL or re.search(r"[\x00-\x1f\x7f]", s):
        raise GatewayError(f"模型 ID 不对：不能换行，最长 {MAX_MODEL} 个字符")
    return s


# ---------------------------------------------------------------- 密钥
@dataclass(frozen=True)
class Key:
    value: str | None = field(default=None, repr=False)
    source: Literal["env", "file", "form", "none"] = "none"

    @property
    def masked(self) -> str:
        if not self.value:
            return ""
        return "****" + (self.value[-4:] if len(self.value) >= 12 else "")  # 太短的不露尾号


def clean_key(raw: str) -> str:
    s = raw.strip()
    if not s or len(s) > MAX_KEY or not all("!" <= c <= "~" for c in s):
        raise GatewayError("Key 格式不对：只能是英文字母、数字和符号，中间不能有空格或换行")
    return s


def read_key(base_url: str) -> Key:
    """这个地址能用的 Key。"""
    env = os.environ.get(KEY_ENV, "").strip()
    if env:
        try:
            return Key(clean_key(env), "env")
        except GatewayError as e:
            raise GatewayError(f"环境变量 {KEY_ENV} 里的 {e}") from e
    f = env_dir() / SECRET_FILE
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        saved_for, value = d["base_url"], clean_key(d["key"])
    except FileNotFoundError:
        return Key()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, GatewayError) as e:
        raise GatewayError(f"本机密钥文件 {SECRET_FILE} 读不了，请在数据中心清除密钥后重新填写") from e
    return Key(value, "file") if saved_for == base_url else Key()


def save_key(raw: str, base_url: str) -> None:
    # 临时文件由 mkstemp 创建，Mac / Linux 上权限是 600；Windows 上继承 %LOCALAPPDATA% 的用户权限
    atomic_write_text(env_dir() / SECRET_FILE, json.dumps({"base_url": base_url, "key": clean_key(raw)}) + "\n")


def clear_key() -> None:
    (env_dir() / SECRET_FILE).unlink(missing_ok=True)


def redact(text: str, key: Key) -> str:
    """网关报错原文里可能带着 Key。"""
    if key.value:
        text = text.replace(key.value, "****")
    text = re.sub(r"(?i)bearer\s+\S+", "Bearer ****", text)
    return re.sub(r"\b(sk|key|api)-[\w\-*.]{6,}", "****", text)


# ---------------------------------------------------------------- 一次连接用到的全部参数
@dataclass(frozen=True)
class Conn:
    base_url: str
    key: Key
    preset: str = "custom"
    timeout_s: int = 60


def connect(cfg: GatewayConfig, base_url: str | None = None, api_key: str | None = None,
            allow_remote: bool | None = None, preset: str | None = None) -> Conn:
    """已保存的配置，加上页面表单里还没保存的临时值。已保存的 Key 只发给已保存的地址。"""
    saved = clean_base_url(cfg.base_url)
    url = clean_base_url(base_url) if base_url else saved
    # 对已保存地址的确认不能沿用到临时填的另一个地址
    allowed = allow_remote if allow_remote is not None else (cfg.allow_remote and url == saved)
    check_remote(url, allowed)
    if api_key and api_key.strip():
        key = Key(clean_key(api_key), "form")
    else:
        key = read_key(url) if url == saved else Key()
    return Conn(url, key, preset or cfg.preset, cfg.timeout_s)


def public_view(cfg: GatewayConfig) -> dict[str, Any]:
    """给接口和命令行看的配置：没有明文 Key。手改 env.yaml 写坏地址时也要能打开页面改回来。"""
    key, key_error, loopback = Key(), None, False
    try:
        url = clean_base_url(cfg.base_url)
        loopback = is_loopback(url)
        key = read_key(url)
    except GatewayError as e:
        key_error = str(e)
    return {
        **cfg.model_dump(),
        "loopback": loopback,
        "has_key": key.value is not None,
        "key_source": key.source,
        "key_masked": key.masked,
        "key_error": key_error,
        "key_stored": (env_dir() / SECRET_FILE).exists(),  # 可能是给另一个地址存的
        "audit_log": str(logs_dir() / AUDIT_FILE),
    }


def slot_model(cfg: GatewayConfig, slot: str) -> str:
    if slot not in GATEWAY_SLOTS:
        raise GatewayError(f"没有这个槽位：{slot}（可选 {'、'.join(GATEWAY_SLOTS)}）")
    model = clean_model(cfg.models.get(slot, ""))
    if not model:
        raise GatewayError(f"槽位 {slot} 还没有绑定模型，请在数据中心的“本机 AI 模型网关”里绑定")
    return model
