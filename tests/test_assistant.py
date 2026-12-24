"""投研助手：开关默认全关、字段白名单、只开放笔记和公告、不改任何文件、MCP 端到端。样本全部自造。"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest
from test_kb import MARGINAL, PROFILE, _master

from workbench.datasets import SNAPSHOTS_DIR, DatasetStore
from workbench.env import EnvConfig, env_file, load_env, logs_dir, save_env
from workbench.launcher import main
from workbench.modules.assistant import scope, tools
from workbench.modules.assistant.scope import AssistantError
from workbench.modules.docs import library as lib
from workbench.modules.kb.catalog import KbSettings, Vault, scan
from workbench.workspace import create_workspace

TODAY = dt.date(2026, 12, 20)
BOTH = {"notes", "filings"}


def _pdf(pages: list[str]) -> bytes:
    """最小的英文 PDF；空串是没有文字的页。"""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for t in pages:
        body = f"BT /F1 12 Tf 50 700 Td ({t}) Tj ET" if t else ""
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents {len(objs)} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()


def _docx(path: Path, xml: str) -> None:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body>{xml}</w:body></w:document>')


def _put(store: DatasetStore, ds: str, df=None, meta=None) -> None:
    sv = store.begin(ds)
    if df is not None:
        df.to_parquet(sv.path / "data.parquet", index=False)
    else:
        (sv.path / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    store.finalize(sv)
    store.publish(ds, sv.version)


@pytest.fixture
def ws(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(tools, "today", lambda: TODAY)
    root = tmp_path / "ws"
    create_workspace(root, "测试")
    save_env(EnvConfig(workspace=str(root)))
    vault = tmp_path / "食饮库"
    d = vault / "甲公司_600001.SH"
    d.mkdir(parents=True)
    (d / "公司主页.md").write_text(PROFILE, encoding="utf-8")
    (d / "边际变化.md").write_text(MARGINAL, encoding="utf-8")
    r = scan([Vault("食饮", vault)], KbSettings(), _master(), today=TODAY)
    store = DatasetStore(root / SNAPSHOTS_DIR)
    for ds, df in (("kb.company_profile", r.companies), ("kb.marginal_change", r.changes),
                   ("kb.catalysts", r.catalysts), ("kb.pending", r.pending)):
        _put(store, ds, df)
    _put(store, "kb.meta", meta=r.summary)
    return root


def _add(ws: Path, name: str, content: bytes, typ: str = "公告财报", **kw) -> str:
    src = ws.parent / f"src{Path(name).suffix}"
    src.write_bytes(content)
    meta = lib.DocMeta(title=Path(name).stem, type=typ, company_code="600001.SH", company_name="甲公司", **kw)
    return lib.add(ws, src, name, hashlib.sha256(content).hexdigest(), meta)["id"]


# ---------------------------------------------------------------- 开关
def test_closed_by_default(ws):
    assert scope.allowed() == set()
    for fn, a in ((tools.list_ratings, ()), (tools.get_research, ("600001.SH",)), (tools.list_catalysts, ()),
                  (tools.list_filings, ()), (tools.read_filing, ("x",))):
        with pytest.raises(AssistantError, match="没有开放"):
            fn(*a)
    assert tools.status()["data"]["open"] == []


def test_scopes_are_independent_and_take_effect_at_once(ws):
    scope.set_allowed({"notes"})
    assert tools.list_ratings()["data"]["total"] == 1
    with pytest.raises(AssistantError, match="没有开放"):
        tools.list_filings()
    scope.set_allowed({"filings"})
    assert tools.list_filings()["data"]["total"] == 0
    with pytest.raises(AssistantError, match="没有开放"):
        tools.list_ratings()


def test_switch_keeps_other_env_settings_and_ignores_unknown(ws):
    save_env(load_env().model_copy(update={"sources": {"finance_db": "D:/x.duckdb"}}))
    scope.set_allowed(BOTH)
    env = load_env()
    assert env.workspace == str(ws) and env.sources == {"finance_db": "D:/x.duckdb"}
    save_env(env.model_copy(update={"assistant_allow": ["market", "全部"]}))
    assert scope.allowed() == set()
    with pytest.raises(AssistantError):
        scope.set_allowed({"reports"})


def test_cli_switch(ws, capsys):
    assert main(["assistant"]) == 0
    assert "已关闭" in capsys.readouterr().out
    assert main(["assistant", "on", "--only", "notes"]) == 0
    assert scope.allowed() == {"notes"}
    assert main(["assistant", "on"]) == 0
    assert scope.allowed() == BOTH
    assert main(["assistant", "off"]) == 0
    assert scope.allowed() == set()


# ---------------------------------------------------------------- 研究笔记
def test_research_has_sources_and_no_price(ws):
    scope.set_allowed(BOTH)
    r = tools.get_research("sh600001")
    p = r["data"]["profiles"][0]
    assert p["rating"] == "Hold" and p["target_raw"] == "30–35" and p["currency"] == "CNY"
    assert any("核心判断" in s["text"] for s in p["sections"])
    ch = r["data"]["changes"]
    assert ch["total"] == 2 and ch["rows"][0]["path"].endswith("边际变化.md")
    assert "研究知识库" in r["sources"][0]
    text = json.dumps([r, tools.list_ratings()], ensure_ascii=False)
    for word in ("price", "upside", "market_cap", str(ws.parent)):
        assert word not in text


def test_whitelist_blocks_new_columns(ws):
    """以后别处给公司档案加了列，也不会自动跟着外发。"""
    store = DatasetStore(ws / SNAPSHOTS_DIR)
    df = tools.KbData(store).table("kb.company_profile").assign(price=12.34, 持仓="机密")
    _put(store, "kb.company_profile", df)
    scope.set_allowed(BOTH)
    text = json.dumps([tools.get_research("600001.SH"), tools.list_ratings()], ensure_ascii=False)
    assert "12.34" not in text and "机密" not in text


def test_catalysts_rejudged_by_today(ws, monkeypatch):
    scope.set_allowed(BOTH)
    ev = lambda w, **k: [x["event"] for x in tools.list_catalysts(w, **k)["data"]["rows"]]
    assert ev("overdue") == ["三季报", "去库存"]
    assert ev("resolved") == ["股东会"]
    assert ev("broad") == ["年报"] and ev("upcoming") == []
    monkeypatch.setattr(tools, "today", lambda: dt.date(2027, 5, 1))  # 没有重新扫描，也按今天判断
    assert "年报" in ev("overdue")
    assert ev("overdue", code="600001.SH") == ev("overdue")
    with pytest.raises(AssistantError):
        tools.list_catalysts("全部")


def test_catalyst_evidence_window(ws):
    scope.set_allowed(BOTH)
    a = _add(ws, "三季报.md", b"a", date="2026-10-28")  # 比预计 10-30 早两天
    _add(ws, "去年三季报.md", b"b", date="2025-10-28")
    n = _add(ws, "没填日期.md", b"c")
    _add(ws, "三季报点评.md", b"d", typ="公司点评", date="2026-10-31")
    r = tools.catalyst_evidence("600001.SH")
    q3, stock = r["data"]["rows"]
    assert (q3["event"], stock["event"]) == ("三季报", "去库存")
    e = q3["evidence"]
    assert [d["id"] for d in e["filings"]] == [a] and [d["id"] for d in e["undated_filings"]] == [n]
    assert len(e["changes_after"]) == 2 and e["changes_before"] == []
    assert stock["evidence"]["filings"][0]["id"] == a  # 11 月起，往前两周含 10-28
    assert tools.catalyst_evidence(limit=1)["data"]["next_offset"] == 1
    scope.set_allowed({"notes"})
    r = tools.catalyst_evidence()
    assert r["data"]["rows"][0]["evidence"]["filings"] == [] and "公告没有开放" in r["warnings"][0]
    scope.set_allowed({"filings"})
    with pytest.raises(AssistantError, match="没有开放"):
        tools.catalyst_evidence()


def test_catalyst_evidence_without_code(ws):
    """没有代码的公司不能靠空代码匹配到别家的边际变化。"""
    store = DatasetStore(ws / SNAPSHOTS_DIR)
    data = tools.KbData(store)
    cat = data.table("kb.catalysts").assign(code="", company_id="", company="无代码公司")
    _put(store, "kb.catalysts", cat)
    scope.set_allowed(BOTH)
    e = tools.catalyst_evidence()["data"]["rows"][0]["evidence"]
    assert e["changes_after"] == e["changes_before"] == []


def test_review_prompt(ws):
    from mcp import Client

    from workbench.modules.assistant.server import build

    async def go():
        async with Client(build()) as c:
            return [(await c.get_prompt("review_catalysts", a)).messages[0].content.text for a in ({}, {"code": "600001.SH"})]

    everyone, one = asyncio.run(go())
    assert "核查全部公司" in everyone and "核查 600001.SH 已经" in one


def test_workflows_are_tools_too(ws):
    """不是每个 AI 工具都支持 MCP 提示词，同样的步骤也能当工具取，内容和提示词一致。不含用户数据，不需要开放范围。"""
    from mcp import Client

    from workbench.modules.assistant.server import build

    async def go():
        async with Client(build()) as c:
            prompts = {p.name for p in (await c.list_prompts()).prompts}
            text = (await c.get_prompt("draft_change", {"filing": "三季报"})).messages[0].content.text
            tool = await c.call_tool("get_workflow", {"name": "draft_change", "target": "三季报"})
            bad = [await c.call_tool("get_workflow", a) for a in ({"name": "draft_change"}, {"name": "x"})]
            return prompts, text, tool, bad

    prompts, text, tool, bad = asyncio.run(go())
    assert prompts == {"review_catalysts", "draft_change", "digest_filings"}
    assert json.loads(tool.content[0].text)["data"]["steps"] == text and "三季报" in text
    assert "公告标题或公司代码" in bad[0].content[0].text and "review_catalysts" in bad[1].content[0].text
    assert tools.get_workflow("review_catalysts")["data"]["steps"].startswith("请核查全部公司")


def test_server_text_is_not_tied_to_one_client():
    from workbench.modules.assistant import server

    text = server.INSTRUCTIONS + "".join(server.DESCRIPTIONS.values())
    assert "Claude" not in text
    assert len(server.INSTRUCTIONS) <= 512  # Codex 建议前 512 个字符就能说清楚
    assert "get_workflow" in server.INSTRUCTIONS


def test_change_prompt_matches_kb_contract(ws):
    """草稿格式要能被知识库按契约写法读出来。"""
    from workbench.modules.assistant.workflows import CHANGE_PROMPT
    from workbench.modules.kb.parse import FIELDS, parse_marginal

    text = CHANGE_PROMPT.format(target="三季报", today="2026-12-20")
    draft = text[text.index("## 2026"):text.index("5. ")].replace("影响方向：**", "影响方向：** 正面")
    _, entries, issues = parse_marginal("---\ntype: marginal-change\n---\n" + draft)
    assert len(entries) == 1 and entries[0]["date"] == "2026-12-20" and entries[0]["direction"] == "正面"
    assert entries[0]["missing_fields"] == [] and issues == [] and len(FIELDS) == 5


def test_truncation_reports_total(ws):
    scope.set_allowed(BOTH)
    d = tools.list_catalysts("all", limit=1)["data"]
    assert (d["total"], d["returned"], d["next_offset"]) == (4, 1, 1)
    d = tools.list_catalysts("all", limit=10, offset=3)["data"]
    assert (d["returned"], d["next_offset"]) == (1, None)


def test_missing_data_says_so(ws):
    scope.set_allowed(BOTH)
    with pytest.raises(AssistantError, match="没有 600002.SH"):
        tools.get_research("600002.SH")
    with pytest.raises(AssistantError, match="写法不对"):
        tools.get_research("甲公司")
    (ws / SNAPSHOTS_DIR / "kb.company_profile" / "current.json").unlink()
    with pytest.raises(AssistantError, match="还没有扫描"):
        tools.list_ratings()
    save_env(load_env().model_copy(update={"workspace": None}))
    with pytest.raises(AssistantError, match="工作区"):
        tools.list_ratings()


def test_stale_vault_warned(ws):
    store = DatasetStore(ws / SNAPSHOTS_DIR)
    meta = tools.KbData(store).meta()
    bad = {**meta, "vaults": [{**meta["vaults"][0], "error": f"{ws} 打不开"}]}
    _put(store, "kb.meta", meta=bad)
    scope.set_allowed(BOTH)
    r = tools.list_ratings()
    assert "旧" in r["warnings"][0] and str(ws) not in json.dumps(r, ensure_ascii=False)


# ---------------------------------------------------------------- 公告
def test_only_filings_listed_and_read(ws):
    scope.set_allowed(BOTH)
    a = _add(ws, "三季报.md", "营业收入 100 亿元".encode())
    b = _add(ws, "某券商深度.md", "研报内容".encode(), typ="深度报告", note="私人备注")
    rows = tools.list_filings("600001")["data"]["rows"]
    assert [r["id"] for r in rows] == [a]
    assert "营业收入" in tools.read_filing(a)["data"]["pages"][0]["text"]
    for bad in (b, "不存在"):
        with pytest.raises(AssistantError, match="没有这个编号"):
            tools.read_filing(bad)


def test_broker_report_filed_as_announcement_is_refused(ws):
    scope.set_allowed(BOTH)
    a = _add(ws, "年报分析.md", "甲公司 2026 年报\n证 券 研 究 报 告\n买入".encode())
    with pytest.raises(AssistantError, match="券商研报"):
        tools.read_filing(a)


def test_pdf_pages_and_resume(ws):
    scope.set_allowed(BOTH)
    a = _add(ws, "年报.pdf", _pdf(["Revenue 100", "", "Profit 20"]))
    r = tools.read_filing(a)
    assert [p["page"] for p in r["data"]["pages"]] == [1, 2, 3] and r["data"]["next"] is None
    assert "第 2 页" in r["warnings"][0]
    got, pos = "", {"page": 1, "offset": 0}
    while pos:
        d = tools.read_filing(a, max_chars=4, **pos)["data"]
        got += "".join(p["text"] for p in d["pages"])
        pos = d["next"]
    assert got == "Revenue 100Profit 20"
    with pytest.raises(AssistantError, match="共 3 页"):
        tools.read_filing(a, page=4)
    scan_only = _add(ws, "扫描.pdf", _pdf(["", ""]))
    with pytest.raises(AssistantError, match="扫描件"):
        tools.read_filing(scan_only)
    broken = _add(ws, "坏.pdf", b"%PDF-1.4 broken")
    with pytest.raises(AssistantError, match="解析失败"):
        tools.read_filing(broken)


def test_docx_table_and_missing_original(ws):
    scope.set_allowed(BOTH)
    p = ws.parent / "a.docx"
    t = lambda s: f"<w:p><w:r><w:t>{s}</w:t></w:r></w:p>"
    _docx(p, t("公告正文") + f"<w:tbl><w:tr><w:tc>{t('收入')}</w:tc><w:tc>{t('100')}</w:tc></w:tr></w:tbl>")
    a = _add(ws, "公告.docx", p.read_bytes())
    assert tools.read_filing(a)["data"]["pages"][0]["text"] == "公告正文\n| 收入 | 100 |"
    lib.doc_file(ws, lib.find(ws, a)).unlink()
    with pytest.raises(AssistantError, match="原文不在本机"):
        tools.read_filing(a)


# ---------------------------------------------------------------- 新公告摘要
def _imported(ws: Path, doc_id: str, at: str) -> None:
    idx = lib.load_index(ws)
    next(d for d in idx["docs"] if d["id"] == doc_id)["imported_at"] = at
    lib.save_index(ws, idx)


def test_list_filings_by_import_date(ws):
    """“新公告”按导入日期算，不按公告日期：补导的旧公告也算新的。"""
    scope.set_allowed(BOTH)
    old = _add(ws, "旧导入.md", b"a", date="2026-12-19")
    new = _add(ws, "补导的半年报.md", b"b", date="2026-08-28")
    _imported(ws, old, "2026-11-01T09:00:00")
    _imported(ws, new, "2026-12-01T00:00:00")
    ids = lambda **k: [r["id"] for r in tools.list_filings(**k)["data"]["rows"]]
    assert ids() == [old, new]
    assert ids(imported_since="2026-12-01") == [new]  # 含当天
    assert ids(imported_since="2026-12-02") == []
    with pytest.raises(AssistantError, match="YYYY-MM-DD"):
        tools.list_filings(imported_since="上周")


def test_read_on_only_after_reading_to_the_end(ws):
    """读到末页才算读过；读一半就断了的下次还当新的。清单本身不写任何东西。"""
    scope.set_allowed(BOTH)
    a = _add(ws, "年报.pdf", _pdf(["Revenue 100", "Profit 20"]))
    b = _add(ws, "三季报.md", "营业收入".encode())
    read_on = lambda: {r["id"]: r["read_on"] for r in tools.list_filings()["data"]["rows"]}
    assert read_on() == {a: None, b: None}
    _call([("read_filing", {"doc_id": a, "max_chars": 4}), ("list_filings", {})])
    assert read_on() == {a: None, b: None}
    _call([("read_filing", {"doc_id": a, "page": 2})])
    today = dt.date.today().isoformat()
    assert read_on() == {a: today, b: None}


def test_damaged_log_line_is_skipped(ws):
    scope.set_allowed(BOTH)
    a = _add(ws, "三季报.md", b"a")
    _call([("read_filing", {"doc_id": a})])
    with open(logs_dir() / scope.LOG_FILE, "ab") as f:
        f.write(b'[1]\n{"tool": "read_filing", "args": \n\xff\xfe\n')
    assert tools.list_filings()["data"]["rows"][0]["read_on"]


def test_unreadable_log_is_warned(ws):
    """记录读不了时不能装作“全都没读过”。"""
    scope.set_allowed(BOTH)
    _add(ws, "三季报.md", b"a")
    (logs_dir() / scope.LOG_FILE).mkdir(parents=True)
    r = tools.list_filings()
    assert r["data"]["rows"][0]["read_on"] is None and "读过" in r["warnings"][0]


def test_digest_steps(ws):
    steps = lambda target="": tools.get_workflow("digest_filings", target)["data"]["steps"]
    assert 'imported_since="2026-11-20"' in steps() and "query=" not in steps()  # 默认往前 30 天
    assert 'imported_since="2026-12-01"' in steps("2026-12-01") and "query=" not in steps("2026-12-01")
    assert 'query="600001.SH"' in steps("600001.SH")
    assert 'imported_since="2026-12-01", query="甲公司"' in steps("甲公司 2026-12-01")
    for bad in ("2026-13-01", "2026/12/01", "12-01"):
        with pytest.raises(AssistantError, match="YYYY-MM-DD"):
            steps(bad)


def test_digest_prompt_and_draft_format(ws):
    """提示词和工具给的步骤一致；附带的边际变化草稿也要能被知识库读出来。"""
    from mcp import Client

    from workbench.modules.assistant.server import build
    from workbench.modules.kb.parse import parse_marginal

    async def go():
        async with Client(build()) as c:
            return [(await c.get_prompt("digest_filings", a)).messages[0].content.text for a in ({}, {"target": "甲公司"})]

    text, one = asyncio.run(go())
    assert text == tools.get_workflow("digest_filings")["data"]["steps"] and 'query="甲公司"' in one
    start = text.index("## 2026")
    draft = text[start:text.index("\n6. ")].replace("影响方向：**", "影响方向：** 正面")
    _, entries, issues = parse_marginal("---\ntype: marginal-change\n---\n" + draft)
    assert len(entries) == 1 and entries[0]["missing_fields"] == [] and issues == []


# ---------------------------------------------------------------- 只读、记录、协议
def _snapshot(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def _call(calls):
    from mcp import Client

    from workbench.modules.assistant.server import build

    async def go():
        async with Client(build()) as c:
            names = {t.name: t for t in (await c.list_tools()).tools}
            return names, [await c.call_tool(n, a) for n, a in calls]

    return asyncio.run(go())


def test_mcp_tools_read_only_and_logged(ws):
    scope.set_allowed(BOTH)
    a = _add(ws, "三季报.md", "营业收入".encode())
    before = _snapshot(ws)
    names, res = _call([("status", {}), ("list_ratings", {}), ("get_research", {"code": "600001.SH"}),
                        ("list_catalysts", {"when": "all"}), ("list_filings", {}), ("read_filing", {"doc_id": a}),
                        ("get_research", {"code": "600002.SH"})])
    assert set(names) == {"status", "list_ratings", "get_research", "list_catalysts", "list_filings", "read_filing",
                          "catalyst_evidence", "get_workflow", "list_note_updates", "start_update", "update_status"}
    assert [n for n, t in names.items() if not t.annotations.read_only_hint] == ["start_update"]
    assert names["get_research"].input_schema["required"] == ["code"]
    assert [r.is_error for r in res] == [False] * 6 + [True]
    assert json.loads(res[1].content[0].text)["data"]["rows"][0]["company"] == "甲公司"
    assert "没有 600002.SH" in res[6].content[0].text
    assert _snapshot(ws) == before
    log = [json.loads(x) for x in (logs_dir() / scope.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    assert len(log) == 6 and log[2]["args"] == {"code": "600001.SH", "changes": 10} and log[2]["chars"] > 0


def test_no_log_no_answer(ws):
    scope.set_allowed(BOTH)
    (logs_dir() / scope.LOG_FILE).mkdir(parents=True)  # 让日志写不进去
    _, res = _call([("list_ratings", {})])
    assert res[0].is_error and "甲公司" not in res[0].content[0].text


def test_bad_env_does_not_leak_path(ws):
    env_file().write_text("port: [", encoding="utf-8")
    _, res = _call([("list_ratings", {})])
    assert res[0].is_error and "格式有误" in res[0].content[0].text
    assert str(env_file().parent) not in res[0].content[0].text
    assert main(["assistant"]) == 1


def test_stdio_process(ws):
    """真的拉起 python -m workbench mcp，确认标准输出只有协议内容。"""
    from mcp import Client, StdioServerParameters

    scope.set_allowed({"notes"})
    params = StdioServerParameters(command=sys.executable, args=["-m", "workbench", "mcp"],
                                   env={"WORKBENCH_HOME": str(env_file().parent)})

    async def go():
        async with Client(params) as c:
            return await c.call_tool("list_ratings", {})

    r = asyncio.run(asyncio.wait_for(go(), 60))
    assert json.loads(r.content[0].text)["data"]["total"] == 1
