"""前端类型用的模型（api/schemas.py）和接口实际返回一致。

其他测试里的每次调用也会核对（见 response_check.py）；这里再用一套完整样本和一个空工作区，把声明了模型的
查询接口全部调一遍，免得某个接口从来没有被核对过。
"""

from __future__ import annotations

import e2e_server
import pytest
import response_check
from fastapi.testclient import TestClient

from workbench.modules.mkt import pipeline
from workbench.server import create_app

CODES = ("600519.SH", "0700.HK", "300750.SZ", "999999.SH")
# 要先有文档，单独测
SKIP = {"/api/docs/{doc_id}/text"}


def _urls(path: str) -> list[str]:
    if "{view}" in path:
        return [path.replace("{view}", v) for v in ("low", "real", "narrative", "quarterly", "pbroe", "chip")]
    if "{strategy_id}" in path:
        return [path.replace("{strategy_id}", "pbroe")]
    if "{dataset_id}" in path:
        return [path.replace("{dataset_id}", d) for d in ("fin.stock_main", "kb.meta", "mkt.fx", "board.style")]
    if "{code}" in path:
        return [path.replace("{code}", c) for c in CODES]
    if path == "/api/search":
        return [f"{path}?q={q}" for q in ("6005", "甲", "行情", "")]
    return [path]


@pytest.mark.parametrize("empty", [False, True], ids=["有数据", "空工作区"])
def test_declared_responses(tmp_path, monkeypatch, empty):
    for name in ("make_sources", "now_cn"):  # e2e_server 会直接替换，测试结束后还原
        monkeypatch.setattr(pipeline, name, getattr(pipeline, name))
    e2e_server.prepare(tmp_path, 18765, empty)
    app = create_app(port=18765, token=e2e_server.TOKEN, kb_watch=False)
    got = set()
    with TestClient(app, base_url="http://127.0.0.1:18765", headers=e2e_server.H) as c:
        paths = [r.path for r in response_check.api_routes(app.routes)
                 if "GET" in r.methods and (r.responses.get(200) or {}).get("model") and r.path not in SKIP]
        assert len(paths) > 20
        for p in paths:
            for u in _urls(p):
                res = c.get(u)
                assert res.status_code in (200, 404, 409), f"{u} {res.status_code} {res.text}"
                if res.status_code == 200:
                    got.add(p)
    if not empty:
        assert set(paths) == got


def test_doc_text(tmp_path, monkeypatch):
    from workbench.api import docs

    md = tmp_path / "a.md"
    md.write_text("正文", encoding="utf-8")
    monkeypatch.setattr(docs, "_file", lambda state, doc_id: md)
    app = create_app(port=18765, token="t", kb_watch=False)
    with TestClient(app, base_url="http://127.0.0.1:18765") as c:
        assert c.get("/api/docs/x/text").json() == {"text": "正文"}


def test_mismatch_is_reported(tmp_path, monkeypatch):
    """返回里多一列时要报出来，确认核对真的在起作用。"""
    from workbench.api import home

    monkeypatch.setattr(home, "_guard", lambda state: {"status": "none", "message": "", "新字段": 1})
    app = create_app(port=18765, token="t", kb_watch=False)
    with TestClient(app, base_url="http://127.0.0.1:18765") as c, pytest.raises(AssertionError, match="新字段"):
        c.get("/api/finance-db/guard")
