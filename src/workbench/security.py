"""本机接口安全（技术设计第 11 节）。

1. 所有请求的 Host 必须是 127.0.0.1:<port> 或 localhost:<port>（防 DNS 重绑定）；
2. 写操作带 Origin 时必须是本机地址；
3. 写操作和 /api/os/* 必须带启动令牌 X-Workbench-Token。
开发模式（WORKBENCH_DEV=1）额外放行 Vite 开发服务器的地址。
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass, field

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

TOKEN_HEADER = "x-workbench-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
VITE_PORT = 5173


@dataclass
class SecurityPolicy:
    port: int
    token: str
    dev: bool = False
    allowed_hosts: set[str] = field(init=False)
    allowed_origins: set[str] = field(init=False)

    def __post_init__(self) -> None:
        ports = [self.port] + ([VITE_PORT] if self.dev else [])
        self.allowed_hosts = {f"{h}:{p}" for h in ("127.0.0.1", "localhost") for p in ports}
        self.allowed_origins = {f"http://{h}" for h in self.allowed_hosts}

    def token_ok(self, given: str | None) -> bool:
        return bool(given) and hmac.compare_digest(given, self.token)


def _deny(status: int, msg: str) -> JSONResponse:
    return JSONResponse({"detail": msg}, status_code=status)


class LocalOnlyMiddleware:
    def __init__(self, app: ASGIApp, policy: SecurityPolicy) -> None:
        self.app = app
        self.policy = policy

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        req = Request(scope)
        p = self.policy
        host = (req.headers.get("host") or "").lower()
        if host not in p.allowed_hosts:
            await _deny(403, "只接受本机访问")(scope, receive, send)
            return
        path = scope["path"]
        needs_token = path.startswith("/api/os/") or (
            path.startswith("/api/") and req.method not in SAFE_METHODS
        )
        if needs_token:
            origin = req.headers.get("origin")
            if origin is not None and origin.lower() not in p.allowed_origins:
                await _deny(403, "来源不是本机工作台页面")(scope, receive, send)
                return
            if not p.token_ok(req.headers.get(TOKEN_HEADER)):
                await _deny(403, "缺少或错误的工作台令牌，请刷新页面")(scope, receive, send)
                return
        await self.app(scope, receive, send)
