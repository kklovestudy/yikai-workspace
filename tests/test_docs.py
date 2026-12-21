"""文档库（技术设计 6.6）：文件名识别、上传去重、元数据校验、导入任务、改删、缺原文提示、个股页和搜索。"""

from __future__ import annotations

import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from workbench.modules.docs import library as lib

MASTER = [
    {"code": "600887.SH", "name": "伊利股份", "sw_l1": "食品饮料", "company_id": "600887.SH"},
    {"code": "600600.SH", "name": "青岛啤酒", "sw_l1": "食品饮料", "company_id": "600600.SH"},
    {"code": "0168.HK", "name": "青岛啤酒股份", "sw_l1": "食品饮料", "company_id": "600600.SH"},
    {"code": "2319.HK", "name": "蒙牛乳业", "sw_l1": "食品饮料", "company_id": "2319.HK"},
]


@pytest.mark.parametrize(
    ("name", "company", "industry", "typ", "date"),
    [
        ("伊利股份-2026年三季报点评-20261031.pdf", "600887.SH", "食品饮料", "公司点评", "2026-10-31"),
        ("【调研纪要】青岛啤酒 2026.11.05 交流.docx", "600600.SH", "食品饮料", "调研纪要", "2026-11-05"),
        ("02319 蒙牛乳业深度：奶价周期拐点.pdf", "2319.HK", "食品饮料", "深度报告", ""),
        ("家用电器行业2027年度策略-2026年12月1日.pdf", "", "家用电器", "策略报告", "2026-12-01"),
        ("食品饮料行业周观察.md", "", "食品饮料", "行业报告", ""),
        ("随手记.md", "", "", "", ""),
    ],
)
def test_guess(name, company, industry, typ, date):
    g = lib.guess(name, MASTER)
    assert (g["company_code"], g["industry"], g["type"], g["date"]) == (company, industry, typ, date)


def test_meta_rules():
    with pytest.raises(ValueError, match="类型"):
        lib.DocMeta(title="x", type="", industry="食品饮料")
    with pytest.raises(ValueError, match="至少填一项"):
        lib.DocMeta(title="x", type="深度报告")
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        lib.DocMeta(title="x", type="深度报告", industry="电子", date="2026/1/1")
    assert lib.DocMeta(title="x", type="行业报告", industry="电子").industry == "电子"


def test_library_add_dup_update_remove(tmp_path):
    ws = tmp_path / "ws"
    src = tmp_path / "a.pdf"
    src.write_bytes(b"%PDF-1.4 hello")
    rt = tmp_path / "rt"
    info = lib.save_upload(rt, "伊利 点评.pdf", [src.read_bytes()])
    meta = lib.DocMeta(title="伊利点评", type="公司点评", company_code="600887.SH", company_name="伊利股份",
                       industry="食品饮料", date="2026-10-31")
    p, _ = lib.get_upload(rt, info["upload_id"])
    d = lib.add(ws, p, info["name"], info["sha256"], meta)
    assert d["path"] == "files/2026-10/伊利 点评.pdf" and (ws / d["path"]).read_bytes() == src.read_bytes()
    with pytest.raises(lib.DocError, match="重复"):
        lib.add(ws, p, info["name"], info["sha256"], meta)
    # 重名不同内容：加指纹
    src2 = tmp_path / "b.pdf"
    src2.write_bytes(b"%PDF-1.4 other")
    i2 = lib.save_upload(rt, "伊利 点评.pdf", [src2.read_bytes()])
    d2 = lib.add(ws, lib.get_upload(rt, i2["upload_id"])[0], i2["name"], i2["sha256"], meta)
    assert d2["filename"] != d["filename"] and i2["sha256"][:8] in d2["filename"]
    u = lib.update(ws, d["id"], meta.model_copy(update={"type": "深度报告"}))
    assert u["type"] == "深度报告"
    r = lib.remove(ws, d["id"])
    assert r["trash"].startswith("files/.trash/") and (ws / r["trash"]).is_file()
    assert [x["id"] for x in lib.list_docs(ws)] == [d2["id"]]
    # 原文不在本机：列表标出
    (ws / d2["path"]).unlink()
    assert lib.list_docs(ws)[0]["missing"] is True
    with pytest.raises(lib.DocError):
        lib.save_upload(rt, "x.exe", [b"MZ"])
    with pytest.raises(lib.DocError):
        lib.get_upload(rt, "../../etc")


def test_for_company():
    docs = [{"company_code": "600600.SH"}, {"company_code": "0168.HK"}, {"company_code": "", "company_name": "青岛啤酒"},
            {"company_code": "", "industry": "食品饮料"}]
    assert len(lib.for_company(docs, {"600600.SH", "0168.HK"}, {"青岛啤酒"})) == 3


PORT = 18796
TOKEN = "d" * 32
H = {"X-Workbench-Token": TOKEN}


def _wait(c, rid):
    for _ in range(200):
        info = c.get(f"/api/tasks/runs/{rid}").json()
        if info["status"] not in ("queued", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("任务超时")


def test_docs_api(tmp_path, monkeypatch):
    from workbench.server import create_app

    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        assert c.get("/api/docs").status_code == 409
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H)
        store = app.state.tasks.store()
        sv = store.begin("ref.security_master")
        pd.DataFrame([{**m, "market": "A", "a_code": "600600.SH", "hk_code": "0168.HK", "py": "", "py_full": ""}
                      for m in MASTER[1:3]]).to_parquet(sv.path / "data.parquet", index=False)
        store.finalize(sv, rows=2)
        store.publish("ref.security_master", sv.version)
        # 上传要令牌
        assert c.post("/api/docs/upload", params={"name": "a.pdf"}, content=b"x").status_code == 403
        up = c.post("/api/docs/upload", params={"name": "青岛啤酒 调研纪要 20261105.pdf"}, content=b"%PDF-x",
                    headers=H).json()
        assert up["duplicate"] is None and up["guess"]["company_code"] == "600600.SH"
        assert up["guess"]["type"] == "调研纪要" and up["guess"]["date"] == "2026-11-05"
        assert c.post("/api/docs/upload", params={"name": "a.exe"}, content=b"MZ", headers=H).status_code == 422
        bad = c.post("/api/docs/import", json={"items": [{"upload_id": up["upload_id"], "meta": {"title": "x", "type": "调研纪要"}}]},
                     headers=H)
        assert bad.status_code == 422 and "至少填一项" in bad.json()["detail"]
        g = up["guess"]
        meta = {k: g[k] for k in ("title", "type", "company_code", "company_name", "industry", "date")}
        run = c.post("/api/docs/import", json={"items": [{"upload_id": up["upload_id"], "name": up["name"], "meta": meta}]},
                     headers=H).json()
        info = _wait(c, run["id"])
        assert info["status"] == "succeeded" and "导入 1 份" in info["summary"], info
        docs = c.get("/api/docs").json()
        assert len(docs["docs"]) == 1 and docs["types"][0] == "深度报告"
        did = docs["docs"][0]["id"]
        # 同一文件再拖一次：预检就提示重复
        up2 = c.post("/api/docs/upload", params={"name": "副本.pdf"}, content=b"%PDF-x", headers=H).json()
        assert up2["duplicate"]["id"] == did
        # 港股代码也能列出（A+H 同一公司）
        assert len(c.get("/api/docs/company/0168.HK").json()["docs"]) == 1
        assert c.get("/api/search", params={"q": "调研"}).json()["docs"][0]["id"] == did
        r = c.patch(f"/api/docs/{did}", json={"type": "深度报告"}, headers=H)
        assert r.status_code == 200 and r.json()["type"] == "深度报告"
        assert c.patch(f"/api/docs/{did}", json={"type": "乱写"}, headers=H).status_code == 422
        # 原文不在本机：打开时给出明确提示，不是 500
        (tmp_path / "ws" / docs["docs"][0]["path"]).unlink()
        r = c.post(f"/api/docs/{did}/open", headers=H)
        assert r.status_code == 409 and "原文未同步" in r.json()["detail"]
        assert c.delete(f"/api/docs/{did}", headers=H).status_code == 200
        assert c.get("/api/docs").json()["docs"] == []


# ---------------------------------------------------------------- 审计回归
YEARLIKE = [{"code": "2020.HK", "name": "安踏体育", "sw_l1": "纺织服饰", "company_id": "2020.HK"},
            {"code": "1999.HK", "name": "敏华控股", "sw_l1": "轻工制造", "company_id": "1999.HK"}]


@pytest.mark.parametrize(
    ("name", "company"),
    [
        ("食品饮料2020年报回顾.pdf", ""),  # 年份不是港股代码
        ("1999-2026 行业复盘.pdf", ""),
        ("2020.HK 年度点评.pdf", "2020.HK"),
        ("02020 安踏深度.pdf", "2020.HK"),
        ("安踏体育 2020年报点评.pdf", "2020.HK"),  # 按简称认出
    ],
)
def test_guess_year_not_hk_code(name, company):
    assert lib.guess(name, YEARLIKE)["company_code"] == company


def test_upload_writer_streams_and_limits(tmp_path, monkeypatch):
    w = lib.UploadWriter(tmp_path, "a.pdf")
    for _ in range(3):
        w.write(b"x" * 10)
    info = w.finish()
    assert info["size"] == 30 and (tmp_path / "cache" / "doc_upload" / f"{info['upload_id']}.pdf").is_file()
    # 超过上限：报错并删掉半截文件
    monkeypatch.setattr(lib, "MAX_BYTES", 15)
    w = lib.UploadWriter(tmp_path, "b.pdf")
    w.write(b"x" * 10)
    with pytest.raises(lib.DocError, match="超过"):
        w.write(b"x" * 10)
    assert not w.path.exists()
    # 扩展名在收正文前就拒
    with pytest.raises(lib.DocError, match="不支持"):
        lib.UploadWriter(tmp_path, "c.exe")


def test_upload_api_too_large(tmp_path, monkeypatch):
    from workbench.server import create_app

    monkeypatch.setattr(lib, "MAX_BYTES", 8)
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H)
        r = c.post("/api/docs/upload", params={"name": "a.pdf"}, content=b"x" * 20, headers=H)
        assert r.status_code == 413
        assert c.post("/api/docs/upload", params={"name": "a.pdf"}, content=b"", headers=H).status_code == 422
