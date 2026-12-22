"""用 api/schemas.py 的模型核对测试里每一次成功的接口返回，免得前端类型和实际返回悄悄对不上。

conftest.py 对全部测试启用：凡是用 TestClient 调到、又声明了 responses 模型的接口都会核对，不用逐个写断言。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError
from starlette.routing import Match


@lru_cache(maxsize=256)
def _adapter(model: Any) -> TypeAdapter:
    return TypeAdapter(model)


def api_routes(routes):
    """新版 FastAPI 把 include_router 的路由包了一层，这里摊平。"""
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif inner := getattr(r, "original_router", None):
            yield from api_routes(inner.routes)


def model_of(app, method: str, path: str) -> tuple[str, Any] | None:
    scope = {"type": "http", "method": method.upper(), "path": path, "root_path": "", "headers": []}
    for r in api_routes(app.routes):
        if r.matches(scope)[0] is Match.FULL:
            model = (r.responses.get(200) or {}).get("model")
            return (f"{method.upper()} {r.path}", model) if model else None
    return None


def install(monkeypatch) -> None:
    raw = TestClient.request

    def request(self, method, url, *a, **kw):
        res = raw(self, method, url, *a, **kw)
        if res.status_code == 200 and (hit := model_of(self.app, method, res.request.url.path)):
            name, model = hit
            try:
                _adapter(model).validate_json(res.content, strict=True)
            except ValidationError as e:
                raise AssertionError(f"{name} 的返回和 api/schemas.py 对不上：\n{e}") from None
        return res

    monkeypatch.setattr(TestClient, "request", request)
