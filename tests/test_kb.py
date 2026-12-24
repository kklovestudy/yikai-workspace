"""研究知识库（M3）：一页纸与边际变化解析、库编目与待补清单、kb.scan 任务、接口。

库内容是按真实写法造的小样本（契约写法、带后缀的日期标题、表格写法、旧模板、NFD 文件名），
不含真实研究内容。
"""

from __future__ import annotations

import datetime as dt
import time
import unicodedata
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from workbench.modules.kb.catalog import KbSettings, Vault, fingerprint, list_company_dirs, scan
from workbench.modules.kb.parse import (
    normalize_code,
    parse_marginal,
    parse_profile,
    parse_target,
    parse_when,
)

TODAY = dt.date(2026, 12, 20)

PROFILE = """---
type: company
company: 甲公司
ticker: 600001.SH
industry: 白酒
coverage_level: L1
Stock Rating: Hold
target_price: 30–35
rating_date: 2026-11-06
currency: CNY
last_updated: 2026-11-09
evidence_status: 基于库内笔记整理，未回查官方原件
tags:
  - 甲公司
---

# 甲公司

> 资料范围与日期：研究资料更新至 2026-11-03。

## 当前认识

核心判断见 [[纪要20261103|纪要]]，图 ![[chart.png]]。

## 关键证据与口径

| 指标 | 值 |
| --- | --- |
| 收入 | 100 |

## 观点变化与分歧

无。

## 估值记录

PE 20x。

## 催化剂与预期跟踪

| 事件 | 日期 | 类型 | 验证状态 |
| --- | --- | --- | --- |
| 三季报 | 2026-10-30 | 财报 | 待核验 |
| 年报 | 预计 2027-03/04 | 财报 | 待发布 |
| 股东会 | 2026-06-20 | 股东会 | 已召开，通过分红 |
| 去库存 | 2026 年 11 月起 | 经营 | 待观察 |

## 下一次更新需回答的问题

- [ ] 收入能否守住百亿

## 研究入口

- [[资料索引]]

## 页面更新记录

- 2026-11-09 更新
"""

MARGINAL = """---
type: marginal-change
company: 甲公司
ticker: 600001.SH
last_updated: 2026-11-06
---

# 甲公司 边际变化

## 2026-11-06（资料日期 2026-11-03）

- **事件：** 线上交流。
  ①第一点；②第二点
- **影响方向：** 正面（单季改善）。
- **证据：** 调研纪要。[纪要]
- **对原有逻辑的修正：**
  1. 成长逻辑弱化。
- **后续验证点：**
  - 年报收入。
  - 去库存影响。

## 2026-11-06｜同日第二条

- 事件：董事会决议。
- 影响方向：中性偏正面
- 证据：公告。
- 对原有逻辑的修正：无。
- 验证点：回购进度

## 附录：原始汇编

- 事件：这里是原文，不算条目。
"""

MARGINAL_TABLE = """---
type: marginal-change
company: 乙公司
ticker: 1070.HK
---

## 边际变化记录

| 资料日期 | 事件 | 影响方向 | 证据（来源） | 对原有逻辑的修正 | 验证点 |
| --- | --- | --- | --- | --- | --- |
| 2026-08-28 | 中报 | 正面 | 公告 | 无 | 下半年 |
| 2026-07 中旬 | 收购 | 偏正 | 公告 | 无 | 交割 |
"""

MARGINAL_LEGACY = """---
type: marginal-change
company: 丙公司
ticker: 9985.HK
---

### [20260814] 中报点评

- **边际方向**：📈边际改善
- **事件内容**：收入增长。
- **信息来源**：业绩会
"""


# ---------------------------------------------------------------- 解析
def test_parse_profile_sections_and_catalysts():
    p = parse_profile(PROFILE, TODAY)
    keys = [s["key"] for s in p.sections]
    assert keys[:2] == ["scope", "view"]
    assert {"evidence", "change", "valuation", "catalyst", "questions", "entry", "log"} <= set(keys)
    assert p.issues == []
    assert p.attrs["Stock Rating"] == "Hold"
    cats = {c["event"]: c for c in p.catalysts}
    assert cats["三季报"]["overdue"] is True  # 过期且“待核验”
    assert cats["股东会"]["overdue"] is False  # 已有结果
    assert cats["年报"]["start"] == "2027-03-01" and cats["年报"]["due"] == "2027-04-30"
    assert cats["去库存"]["due"] == "2026-11-30" and cats["去库存"]["overdue"] is True


def test_parse_profile_missing_sections_and_type():
    p = parse_profile("---\ntype: company\nticker: 600001.SH\n---\n## 当前认识\n文字\n", TODAY)
    assert p.issues and p.issues[0].item == "正文缺章节"
    q = parse_profile("---\ntype: industry\n---\n", TODAY)
    assert q.is_company is False


def test_parse_marginal_contract_and_suffix_headings():
    _attrs, entries, issues = parse_marginal(MARGINAL)
    assert len(entries) == 2  # 附录不算
    a, b = entries
    assert a["date"] == b["date"] == "2026-11-06"
    assert (a["seq"], b["seq"]) == (1, 2)
    assert a["direction"] == "正面"
    assert a["followups"] == ["年报收入。", "去库存影响。"]
    assert "第二点" in a["event"]
    assert b["title"] == "同日第二条"
    assert b["direction"] is None and b["followups"] == ["回购进度"]  # “验证点”别写也认
    assert [i.item for i in issues] == ["影响方向不规范"]


def test_parse_marginal_table_and_legacy():
    _, entries, issues = parse_marginal(MARGINAL_TABLE)
    assert len(entries) == 2 and entries[0]["date"] == "2026-08-28" and entries[1]["date"] is None
    items = {i.item for i in issues}
    assert {"边际变化用表格记录", "影响方向不规范", "边际变化日期不完整"} <= items
    _, entries, issues = parse_marginal(MARGINAL_LEGACY)
    assert entries[0]["date"] == "2026-08-14" and entries[0]["event"] == "收入增长。"
    assert "边际变化是旧模板写法" in {i.item for i in issues}


@pytest.mark.parametrize(
    "text,expect",
    [
        ("2026-11-20", ("2026-11-20", "2026-11-20")),
        ("预计 2026-10（去年同期为 2025-10-27）", ("2026-10-01", "2026-10-31")),
        ("预计 2027-03/04", ("2027-03-01", "2027-04-30")),
        ("2026 年 11 月起", ("2026-11-01", "2026-11-30")),
        ("2026H2", ("2026-07-01", "2026-12-31")),
        ("预计 2026Q3 末", ("2026-07-01", "2026-09-30")),
        ("2027 年", ("2027-01-01", "2027-12-31")),
        ("待定", (None, None)),
    ],
)
def test_parse_when(text, expect):
    assert parse_when(text) == expect


def test_codes_and_targets():
    assert normalize_code("06055.HK") == "6055.HK"
    assert normalize_code("2319") == "2319.HK"
    assert normalize_code("600887") == "600887.SH"
    assert normalize_code("000333", {"000333.SZ"}) == "000333.SZ"
    assert normalize_code("sh600600") == "600600.SH"
    t = parse_target("30 ~ 35")
    assert t["is_range"] and t["mid"] == 32.5
    assert parse_target(35.0)["mid"] == 35.0
    assert parse_target("abc")["ok"] is False


# ---------------------------------------------------------------- 编目
def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    root = tmp_path / "食饮库"
    (root / ".obsidian").mkdir(parents=True)
    _write(root / "甲公司_600001.SH" / "公司主页.md", PROFILE)
    _write(root / "甲公司_600001.SH" / "边际变化.md", MARGINAL)
    # 缺边际变化、评级三项不完整、过期未更新、代码不一致
    _write(
        root / "丁公司_600002.SH" / "公司主页.md",
        PROFILE.replace("600001.SH", "600003.SH").replace("甲公司", "丁公司")
        .replace("target_price: 30–35", "target_price:").replace("last_updated: 2026-11-09", "last_updated: 2026-06-01"),
    )
    # NFD 文件名（Mac 上的写法）
    nfd = unicodedata.normalize("NFD", "边际变化.md")
    _write(root / "丙公司_9985.HK" / nfd, MARGINAL_LEGACY)  # 只有边际变化 → 待确认（缺主页）
    _write(root / "戊公司_600004.SH" / "资料索引.md", "x")  # L2：不报待补
    _write(root / "99_系统" / "备份" / "甲公司_600001.SH" / "公司主页.md", PROFILE)  # 排除
    _write(root / "行业_白酒" / "边际变化.md", MARGINAL)  # 排除
    _write(root / "Clippings" / "a.md", "x")  # 不符合写法 → 已跳过
    return root


def _master() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"code": "600001.SH", "name": "甲公司", "market": "A", "company_id": "600001.SH"},
            {"code": "600003.SH", "name": "丁公司", "market": "A", "company_id": "600003.SH"},
        ]
    )


def test_list_company_dirs(vault: Path):
    dirs, skipped = list_company_dirs(vault)
    assert [n for n, _ in dirs] == sorted(["甲公司_600001.SH", "丁公司_600002.SH", "丙公司_9985.HK", "戊公司_600004.SH"])
    assert skipped == ["Clippings"]
    dirs, skipped = list_company_dirs(vault, ["Clip*"])
    assert skipped == []


def test_scan_tables_and_pending(vault: Path):
    r = scan([Vault("食饮", vault)], KbSettings(), _master(), today=TODAY)
    assert len(r.companies) == 2
    jia = r.companies.set_index("code").loc["600001.SH"]
    assert jia["company_id"] == "600001.SH" and jia["target_mid"] == 32.5 and bool(jia["target_is_range"])
    assert jia["latest_change_date"] == "2026-11-06" and jia["n_changes"] == 2
    assert jia["n_overdue"] == 2
    assert len(r.changes) == 3  # 甲 2 条 + 丙（缺主页）1 条
    pen = r.pending
    items = set(pen[pen["folder"] == "丁公司_600002.SH"]["item"])
    assert {"缺边际变化", "评级三项不完整", "超过 90 天未更新", "代码不一致"} <= items
    assert set(pen[pen["folder"] == "丙公司_9985.HK"]["group"]) == {"待确认（缺主页）"}
    assert "戊公司_600004.SH" not in set(pen["folder"])
    v = r.summary["vaults"][0]
    assert v["no_profile"] == ["戊公司_600004.SH"] and v["skipped"] == ["Clippings"]
    # 增量：第二次全部沿用缓存
    r2 = scan([Vault("食饮", vault)], KbSettings(), _master(), cache=r.cache, today=TODAY)
    assert (r2.parsed, r2.reused) == (0, r.parsed)


def test_scan_duplicates_across_vaults(vault: Path, tmp_path: Path):
    other = tmp_path / "另一库"
    _write(other / "甲公司_600001.SH" / "公司主页.md", PROFILE)
    _write(other / "甲公司_600001.SH" / "边际变化.md", MARGINAL)
    r = scan([Vault("食饮", vault), Vault("另一库", other)], KbSettings(), _master(), today=TODAY)
    dup = r.pending[r.pending["group"] == "同一公司在多个库"]
    assert set(dup["vault"]) == {"食饮", "另一库"}


def test_fingerprint_changes_with_files(vault: Path):
    s = KbSettings()
    a = fingerprint([Vault("食饮", vault)], s)
    assert a == fingerprint([Vault("食饮", vault)], s)
    p = vault / "甲公司_600001.SH" / "边际变化.md"
    p.write_text(MARGINAL + "\n", encoding="utf-8")
    assert fingerprint([Vault("食饮", vault)], s) != a


# ---------------------------------------------------------------- 任务与接口
PORT = 18799
TOKEN = "t" * 32
H = {"X-Workbench-Token": TOKEN}


def _wait(c: TestClient, rid: str) -> dict:
    for _ in range(200):
        info = c.get(f"/api/tasks/runs/{rid}").json()
        if info["status"] not in ("queued", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("任务超时")


def test_kb_scan_task_and_api(vault: Path, tmp_path: Path, monkeypatch):
    from workbench.server import create_app

    monkeypatch.setenv("WORKBENCH_HOME", str(tmp_path / "home"))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        assert c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H).status_code == 200
        assert c.get("/api/kb/ratings").status_code == 404
        r = c.post("/api/wizard/obsidian", json={"name": "食饮", "path": str(vault)}, headers=H).json()
        assert r["is_vault"] is True
        info = _wait(c, c.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=H).json()["id"])
        assert info["status"] == "succeeded", info
        assert "2 家公司" in info["summary"]
        # 没有变化时不写新版本
        info2 = _wait(c, c.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=H).json()["id"])
        assert info2["summary"].startswith("没有变化")
        rat = c.get("/api/kb/ratings").json()
        assert {x["company"] for x in rat["rows"]} == {"甲公司", "丁公司"}
        jia = next(x for x in rat["rows"] if x["company"] == "甲公司")
        assert jia["upside"] is None and jia["price"] is None  # 没登记财务数据库
        co = c.get("/api/kb/company/600001.SH").json()
        assert len(co["profiles"]) == 1 and len(co["timeline"]) == 2
        assert co["profiles"][0]["vault_dir"] == vault.name
        assert any(s["key"] == "view" for s in co["profiles"][0]["sections"])
        assert len(c.get("/api/kb/catalysts").json()["rows"]) == 8
        assert c.get("/api/kb/followups").json()["rows"][0]["point"]
        pen = c.get("/api/kb/pending").json()
        assert any(x["group"] == "待确认（缺主页）" for x in pen["rows"])
        assert c.get("/api/search", params={"q": "甲公司"}).json()["research"][0]["code"] == "600001.SH"
        # 图片代理：库内图片放行（找不到时按文件名到 assets/ 里找），库外路径和非图片拒绝
        (vault / "甲公司_600001.SH" / "assets").mkdir()
        (vault / "甲公司_600001.SH" / "assets" / "chart.png").write_bytes(b"\x89PNG\r\n")
        ok = c.get("/api/kb/asset", params={"vault": "食饮", "path": "甲公司_600001.SH/chart.png"})
        assert ok.status_code == 200
        assert ok.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in ok.headers["content-security-policy"]
        # 库里的 SVG 可能带脚本：沙箱 CSP 禁用脚本，直接打开时作为下载
        (vault / "甲公司_600001.SH" / "evil.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', encoding="utf-8"
        )
        svg = c.get("/api/kb/asset", params={"vault": "食饮", "path": "甲公司_600001.SH/evil.svg"})
        assert svg.status_code == 200
        assert svg.headers["content-type"].startswith("image/svg+xml")
        csp = svg.headers["content-security-policy"]
        assert "sandbox" in csp and "default-src 'none'" in csp and "script-src" not in csp
        assert svg.headers["content-disposition"] == "attachment"
        assert svg.headers["x-content-type-options"] == "nosniff"
        assert c.get("/api/kb/asset", params={"vault": "食饮", "path": "../x.png"}).status_code == 403
        assert c.get("/api/kb/asset", params={"vault": "食饮", "path": "甲公司_600001.SH/公司主页.md"}).status_code == 403
        assert c.post("/api/kb/reveal", json={"vault": "食饮", "path": "../../etc/passwd"}, headers=H).status_code == 403


# ---------------------------------------------------------------- 单个库读不到时沿用旧数据
@pytest.fixture
def two_vaults(vault: Path, tmp_path: Path, monkeypatch):
    from workbench.server import create_app

    other = tmp_path / "电新库"
    _write(other / "己公司_300001.SZ" / "公司主页.md", PROFILE.replace("600001.SH", "300001.SZ").replace("甲公司", "己公司"))
    _write(other / "己公司_300001.SZ" / "边际变化.md", MARGINAL)
    monkeypatch.setenv("WORKBENCH_HOME", str(tmp_path / "home"))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H)
        for n, p in (("食饮", vault), ("电新", other)):
            assert c.post("/api/wizard/obsidian", json={"name": n, "path": str(p)}, headers=H).status_code == 200
        c.scan = lambda: _wait(c, c.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=H).json()["id"])
        c.other = other
        assert c.scan()["status"] == "succeeded"
        yield c


def _companies(c):
    return {x["company"] for x in c.get("/api/kb/ratings").json()["rows"]}


@pytest.mark.parametrize("how", ["gone", "empty"])
def test_unreadable_vault_keeps_old_rows(two_vaults, how):
    c = two_vaults
    n_cat = len(c.get("/api/kb/catalysts").json()["rows"])
    away = c.other.with_name("移走")
    c.other.rename(away)
    if how == "empty":  # 网盘没同步下来：目录在，里面是空的
        c.other.mkdir()
    info = c.scan()
    assert info["status"] == "succeeded"
    assert "电新" in info["summary"] and "沿用" in info["summary"]
    assert _companies(c) == {"甲公司", "丁公司", "己公司"}
    assert len(c.get("/api/kb/catalysts").json()["rows"]) == n_cat
    meta = c.get("/api/kb/ratings").json()["meta"]
    v = {x["lib"]: x for x in meta["vaults"]}["电新"]
    assert "沿用" in v["error"] and meta["companies"] == 3
    first = v["error"]
    # 断开期间另一库有变化：仍沿用，且写明的是最初那次扫描的时间
    p = two_vaults.other.parent / "食饮库" / "甲公司_600001.SH" / "边际变化.md"
    p.write_text(MARGINAL + "\n", encoding="utf-8")
    c.scan()
    assert _companies(c) == {"甲公司", "丁公司", "己公司"}
    v = {x["lib"]: x for x in c.get("/api/kb/ratings").json()["meta"]["vaults"]}["电新"]
    assert v["error"] == first
    # 重新连上后恢复正常
    if how == "empty":
        c.other.rmdir()
    away.rename(c.other)
    c.scan()
    assert _companies(c) == {"甲公司", "丁公司", "己公司"}
    assert all(not x["error"] for x in c.get("/api/kb/ratings").json()["meta"]["vaults"])


def test_ratings_hide_upside_after_exright(two_vaults):
    """评级日 2026-11-06 之后股价因 10 转 10 减半：不给出虚高的空间，写明原因。"""
    c = two_vaults
    store = c.app.state.tasks.store()

    def quote(rows):
        df = pd.DataFrame([{"code": k, "date": d, "close": x, "source": "eastmoney", "currency": "CNY"}
                           for k, d, x in rows])
        sv = store.begin("mkt.daily_quote")
        df.to_parquet(sv.path / "data.parquet", index=False)
        store.finalize(sv, rows=len(df))
        store.publish("mkt.daily_quote", sv.version)

    row = lambda: next(x for x in c.get("/api/kb/ratings").json()["rows"] if x["company"] == "甲公司")
    quote([("600001.SH", "2026-12-17", 26.0), ("600001.SH", "2026-12-18", 25.0)])
    assert row()["upside"] == pytest.approx(32.5 / 25 - 1)
    quote([("600001.SH", "2026-12-17", 26.0), ("600001.SH", "2026-12-18", 13.0)])
    r = row()
    assert r["price"] == 13.0 and r["upside"] is None
    assert "2026-12-18" in r["upside_note"] and "除权" in r["upside_note"]


def test_all_vaults_empty_blocks(two_vaults):
    c = two_vaults
    for p in (c.other, c.other.parent / "食饮库"):
        p.rename(p.with_name(p.name + "_移走"))
        p.mkdir()
    info = c.scan()
    assert info["status"] == "failed" and "当前数据不变" in info["message"]
    assert _companies(c) == {"甲公司", "丁公司", "己公司"}


def test_watch_check_once(vault: Path, tmp_path: Path, monkeypatch):
    from workbench.modules.kb.watch import check_once
    from workbench.server import create_app

    monkeypatch.setenv("WORKBENCH_HOME", str(tmp_path / "home"))
    app = create_app(port=PORT, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        state, tasks = app.state.wb, app.state.tasks
        assert check_once(state, tasks) == "no-vault"
        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp_path / "ws"), "name": "x"}, headers=H)
        c.post("/api/wizard/obsidian", json={"name": "食饮", "path": str(vault)}, headers=H)
        assert check_once(state, tasks) == "started"
        run = tasks._active_run("kb.scan")
        if run:
            _wait(c, run.info.id)
        assert check_once(state, tasks) == "unchanged"
        # 首页驾驶舱、财务筛选的覆盖列、数据中心分组与样例
        b = c.get("/api/home/brief").json()
        assert b["kb_reason"] is None
        assert {x["company"] for x in b["coverage"]["rows"]} == {"甲公司", "丁公司"}
        assert all({"price_date", "price_source"} <= set(x) for x in b["coverage"]["rows"])  # 空间榜现价要能标日期和来源
        assert b["finance_db"]["status"] == "none"
        cov = c.get("/api/kb/coverage").json()["rows"]
        assert cov["600001.SH"]["company"] == "甲公司"
        rat = c.get("/api/kb/ratings").json()
        jia = next(x for x in rat["rows"] if x["company"] == "甲公司")
        assert rat["fin_ready"] is False and jia["a_code"] == "600001.SH"
        cats = c.get("/api/kb/catalysts").json()["rows"]
        assert cats[0]["vault_dir"] == vault.name
        g = c.get("/api/datasets/groups").json()
        kbg = next(x for x in g["groups"] if x["key"] == "kb")
        assert set(kbg["last_ids"]) >= {"kb.company_profile", "kb.marginal_change", "kb.meta"}
        assert kbg["can_rollback"] is False
        import pyarrow.parquet as pq

        opened, real = [], pq.ParquetFile
        with monkeypatch.context() as m:  # 预览完要关文件，不然 Windows 上随后删、移会报占用
            m.setattr(pq, "ParquetFile", lambda *x, **k: opened.append(real(*x, **k)) or opened[-1])
            smp = c.get("/api/datasets/kb.company_profile/sample", params={"n": 1}).json()
        assert opened and all(f.closed for f in opened)
        assert smp["total"] == 2 and len(smp["rows"]) == 1 and "company" in smp["columns"]
        assert c.post("/api/datasets/groups/kb/rollback", headers=H).status_code == 409
        # 改一下库再扫：整组回滚把同一次扫描写出的表一起指回上一份
        p = vault / "甲公司_600001.SH" / "边际变化.md"
        p.write_text(p.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        info3 = _wait(c, c.post("/api/tasks/kb.scan/run", json={"params": {}}, headers=H).json()["id"])
        assert info3["status"] == "succeeded"
        g = c.get("/api/datasets/groups").json()
        kbg = next(x for x in g["groups"] if x["key"] == "kb")
        if kbg["can_rollback"]:
            r = c.post("/api/datasets/groups/kb/rollback", headers=H).json()
            assert set(r["rolled_back"]) == set(kbg["last_ids"])


def test_watch_does_not_repeat_a_failing_scan(two_vaults):
    """本机的库删空了（目录还在）：扫描会失败，定时比对不能每 10 分钟再失败一次。"""
    from workbench.modules.kb.watch import check_once

    c = two_vaults
    for p in (c.other, c.other.parent / "食饮库"):
        p.rename(p.with_name(p.name + "_移走"))
        p.mkdir()
    state, tasks = c.app.state.wb, c.app.state.tasks
    tried: set[str] = set()
    assert check_once(state, tasks, tried) == "started"
    assert tasks.wait_idle()
    assert check_once(state, tasks, tried) == "waiting"
    assert _companies(c) == {"甲公司", "丁公司", "己公司"}
