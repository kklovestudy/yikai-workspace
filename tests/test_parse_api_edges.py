"""知识库解析、文档库元数据和两个接口返回的边角情况。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_kb import TODAY, _wait, vault  # noqa: F401

from workbench.modules.docs import library as lib
from workbench.modules.kb.parse import (
    is_overdue,
    is_resolved,
    parse_marginal,
    parse_profile,
    parse_target,
)

PORT = 18811
TOKEN = "p" * 32
H = {"X-Workbench-Token": TOKEN}


# ---------------------------------------------------------------- 解析
@pytest.mark.parametrize("status", ["已验证：未达预期", "未中标", "收入未及预期", "议案未通过", "已披露，增速未超预期",
                                    "未获批", "进度未达标"])
def test_negative_outcome_counts_as_verified(status):
    assert is_resolved(status)
    assert not is_overdue("2026-01-01", status, TODAY)


@pytest.mark.parametrize("status", ["", "待核验", "未公布", "尚未中标", "仍未达披露时点", "暂未通过", "未验证", "尚无数据",
                                    "跟踪中", "继续观察", "公司未回应"])
def test_pending_status_stays_pending(status):
    assert not is_resolved(status)


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "0", "-5", "0-30", float("nan")])
def test_target_must_be_positive_number(raw):
    t = parse_target(raw)
    assert t["ok"] is False and t["mid"] is None and t["low"] is None


def test_one_line_code_fence_does_not_swallow_the_rest():
    md = "---\ntype: company\n---\n## 当前认识\n```PE = 价 / 利```\n## 关键证据与口径\n证据\n"
    assert [s["key"] for s in parse_profile(md, TODAY).sections] == ["view", "evidence"]
    log = ("---\ntype: marginal-change\n---\n## 2026-11-06\n- 事件：甲\n```x=1```\n## 2026-11-09\n- 事件：乙\n")
    _, entries, _ = parse_marginal(log)
    assert [e["date"] for e in entries] == ["2026-11-06", "2026-11-09"]


def test_multi_line_code_fence_still_hides_headings():
    md = "---\ntype: company\n---\n## 当前认识\n```text\n## 不是标题\n```\n## 关键证据与口径\n证据\n"
    assert [s["key"] for s in parse_profile(md, TODAY).sections] == ["view", "evidence"]


# ---------------------------------------------------------------- 文档库
def test_compact_date_is_stored_with_dashes():
    m = lib.DocMeta(title="x", type="行业报告", industry="电子", date="20261031")
    assert m.date == "2026-10-31"


def _index(ws: Path, **extra) -> None:
    doc = {"id": "abc", "title": "旧记录", "type": "公司点评", "industry": "食品饮料", "date": "20261031", "note": "",
           "company_code": "600600.SH", "company_name": "青岛啤酒", "filename": "a.pdf", "original_name": "a.pdf",
           "path": "files/2026-10/a.pdf", "ext": ".pdf", "size": 1, "sha256": "abc",
           "imported_at": "2026-11-01T00:00:00", "updated_at": "2026-11-01T00:00:00", **extra}
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "docs_index.json").write_text(
        json.dumps({"schema_version": 1, "docs": [doc]}, ensure_ascii=False), encoding="utf-8")


def test_old_compact_date_reads_with_dashes(tmp_path):
    _index(tmp_path)
    assert lib.list_docs(tmp_path)[0]["date"] == "2026-10-31"


def test_patch_old_record_without_companies(tmp_path):
    _index(tmp_path)
    d = lib.patch(tmp_path, "abc", {"note": "补一句"})
    assert d["note"] == "补一句" and d["companies"] == [{"code": "600600.SH", "name": "青岛啤酒"}]


def test_patch_first_company_by_legacy_fields(tmp_path):
    two = [{"code": "600600.SH", "name": "青岛啤酒"}, {"code": "600132.SH", "name": "重庆啤酒"}]
    _index(tmp_path, companies=two)
    d = lib.patch(tmp_path, "abc", {"company_code": "000729.SZ", "company_name": "燕京啤酒"})
    assert d["companies"] == [{"code": "000729.SZ", "name": "燕京啤酒"}, two[1]]
    assert d["company_code"] == "000729.SZ" and d["company_name"] == "燕京啤酒"
    # 只改一项：另一项保留
    d = lib.patch(tmp_path, "abc", {"company_name": "燕啤"})
    assert d["companies"][0] == {"code": "000729.SZ", "name": "燕啤"}
    # 两项都清空：去掉第一家
    d = lib.patch(tmp_path, "abc", {"company_code": "", "company_name": ""})
    assert d["companies"] == [two[1]] and d["company_code"] == "600132.SH"
    # 同时给了完整清单时以清单为准
    d = lib.patch(tmp_path, "abc", {"companies": two[:1], "company_code": "000729.SZ"})
    assert d["companies"] == two[:1]


def test_concurrent_patches_keep_both_fields(tmp_path, monkeypatch):
    """两个请求各改一项：读和写在同一把锁里，后写的不能把先写的盖回去。"""
    import threading

    _index(tmp_path)
    real, first_read, release = lib.load_index, threading.Event(), threading.Event()

    def slow(ws):
        out = real(ws)
        if threading.current_thread().name == "a" and not first_read.is_set():
            first_read.set()
            release.wait(2)
        return out

    monkeypatch.setattr(lib, "load_index", slow)
    a = threading.Thread(target=lib.patch, args=(tmp_path, "abc", {"note": "甲改的"}), name="a")
    b = threading.Thread(target=lib.patch, args=(tmp_path, "abc", {"title": "乙改的"}), name="b")
    a.start()
    assert first_read.wait(2)
    b.start()
    b.join(0.2)
    release.set()
    a.join(5)
    b.join(5)
    d = lib.find(tmp_path, "abc")
    assert (d["note"], d["title"]) == ("甲改的", "乙改的")


# ---------------------------------------------------------------- 接口
@pytest.fixture
def kb_client(vault: Path, tmp_path: Path, monkeypatch):  # noqa: F811
    from workbench.server import create_app

    monkeypatch.setenv("WORKBENCH_HOME", str(tmp_path / "home"))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H)
        c.post("/api/wizard/obsidian", json={"name": "食饮", "path": str(vault)}, headers=H)
        assert _wait(c, c.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=H).json()["id"])["status"] == "succeeded"
        yield c


def test_company_payload_sends_sections_once(kb_client):
    prof = kb_client.get("/api/kb/company/600001.SH").json()["profiles"][0]
    assert prof["sections"] and "sections_json" not in prof


def test_reveal_success_matches_declared_shape(kb_client, monkeypatch):
    from workbench.utils import osopen

    seen = []
    monkeypatch.setattr(osopen, "reveal", lambda p: (seen.append(p), (True, ""))[1])
    r = kb_client.post("/api/kb/reveal", json={"vault": "食饮", "path": "甲公司_600001.SH/公司主页.md"}, headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert seen and seen[0].name == "公司主页.md"


