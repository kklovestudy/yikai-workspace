"""本机 AI 模型网关的配置、探测和连通性测试（docs/tech/模型网关.md）。任何响应都不含明文 Key。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from workbench.env import GATEWAY_SLOTS, EnvError, GatewayConfig, load_env, update_env
from workbench.modules.gateway import client
from workbench.modules.gateway import config as gwc
from workbench.modules.gateway.config import GatewayError


class _SafeRoute(APIRoute):
    """统一转换错误。FastAPI 默认的 422 会把提交的内容原样写回，里面可能有 Key，这里只说是哪个字段。"""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def run(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as e:
                fields = sorted({str(x["loc"][1]) if len(x["loc"]) > 1 else "请求内容" for x in e.errors()})
                raise HTTPException(422, f"参数不对：{'、'.join(fields)}") from None
            except GatewayError as e:
                raise HTTPException(400, str(e)) from e
            except EnvError as e:
                raise HTTPException(409, str(e)) from e

        return run


router = APIRouter(prefix="/api/gateway", route_class=_SafeRoute)


Preset = Literal["magpie", "ollama", "custom"]


class LastProbe(BaseModel):
    status: Literal["ok", "auth_required", "unreachable", "invalid_response"]
    message: str
    base_url: str
    groups: int
    models: int
    checked_at: str


class GatewayView(BaseModel):
    enabled: bool
    preset: Preset
    base_url: str
    allow_remote: bool
    models: dict[str, str]
    timeout_s: int
    loopback: bool
    has_key: bool
    key_source: Literal["env", "file", "form", "none"]
    key_masked: str
    key_error: str | None
    key_stored: bool
    audit_log: str
    last_probe: LastProbe | None = None
    last_test: client.TestResult | None = None


class GatewayPatch(BaseModel):
    """只改给出的字段。"""

    enabled: bool | None = None
    preset: Preset | None = None
    base_url: str | None = None
    allow_remote: bool | None = None
    models: dict[str, str] | None = None
    timeout_s: int | None = Field(default=None, ge=5, le=600)
    api_key: str | None = None
    clear_key: bool = False


class ProbeBody(BaseModel):
    """都可以不填，不填就用已保存的配置。"""

    base_url: str | None = None
    api_key: str | None = None
    allow_remote: bool | None = None
    preset: Preset | None = None

    def form(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("base_url", "api_key", "allow_remote", "preset")}


class TestBody(ProbeBody):
    __test__ = False  # 不是 pytest 用例

    target: str = "default"  # 槽位名或模型 ID


def _view(request: Request) -> dict[str, Any]:
    return {**gwc.public_view(load_env().gateway), **request.app.state.gateway_last}


@router.get("", response_model=GatewayView)
def get_gateway(request: Request) -> dict:
    return _view(request)


def _merged(cur: GatewayConfig, body: GatewayPatch) -> GatewayConfig:
    new = {k: v for k, v in body.model_dump(exclude={"api_key", "clear_key"}).items() if v is not None}
    url = gwc.clean_base_url(body.base_url if body.base_url is not None else cur.base_url)
    if gwc.is_loopback(url):
        allow = False  # 换回本机就收回，下次连非本机地址要重新确认
    elif body.allow_remote is not None:
        allow = body.allow_remote
    else:
        allow = cur.allow_remote and url == cur.base_url
    gwc.check_remote(url, allow)
    if url != cur.base_url and body.enabled is None:
        new["enabled"] = False  # 换了网关要重新实测，再由用户打开
    models = dict(cur.models)
    for slot, model in (body.models or {}).items():
        if slot not in GATEWAY_SLOTS:
            raise GatewayError(f"没有这个槽位：{slot}（可选 {'、'.join(GATEWAY_SLOTS)}）")
        models[slot] = gwc.clean_model(model)
    cfg = GatewayConfig.model_validate(
        {**cur.model_dump(), **new, "base_url": url, "allow_remote": allow, "models": models})
    if cfg.enabled and not any(cfg.models.values()):
        raise GatewayError("还没有绑定任何模型槽位，请先绑定再启用")
    return cfg


@router.put("", response_model=GatewayView)
def put_gateway(body: GatewayPatch, request: Request) -> dict:
    cur = load_env().gateway
    cfg = _merged(cur, body)
    key = gwc.clean_key(body.api_key) if body.api_key and body.api_key.strip() else None
    try:
        if body.clear_key:
            gwc.clear_key()
        update_env(gateway=cfg)
        if key:
            gwc.save_key(key, cfg.base_url)
    except OSError as e:
        raise HTTPException(500, f"没有全部保存，写入本机环境目录失败：{e.strerror or e}") from e
    if key or body.clear_key or cfg.base_url != cur.base_url:
        request.app.state.gateway_last = {}  # 连接变了，旧的检测结果不再有意义
    return _view(request)


@router.post("/probe", response_model=client.ProbeResult)
def probe(body: ProbeBody, request: Request) -> client.ProbeResult:
    r = client.probe_saved(**body.form())
    last = LastProbe(**{**r.model_dump(exclude={"models"}), "models": len(r.models) - r.groups})
    request.app.state.gateway_last = {**request.app.state.gateway_last, "last_probe": last}
    return r


@router.post("/test", response_model=client.TestResult)
def test(body: TestBody, request: Request) -> client.TestResult:
    r = client.test_completion(body.target.strip(), **body.form())
    request.app.state.gateway_last = {**request.app.state.gateway_last, "last_test": r}
    return r
