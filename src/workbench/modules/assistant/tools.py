"""投研助手的查询函数。每个都先查开关，再按字段白名单取数，返回 {data, sources, warnings}。

白名单而不是黑名单：别处给评级行加了现价、空间、财务字段，也不会跟着发出去。
只读研究知识库的编目结果（kb.*）和文档库，不碰行情、财务数据集，也不打开 finance.duckdb。
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from workbench.datasets import SNAPSHOTS_DIR, DatasetStore
from workbench.modules.assistant import scope, workflows
from workbench.modules.assistant.scope import AssistantError
from workbench.modules.assistant.text import read_pages
from workbench.modules.docs import library
from workbench.modules.kb.parse import is_overdue
from workbench.modules.kb.pipeline import current_files
from workbench.modules.kb.views import KbData, NoKb, records
from workbench.modules.mkt.codes import CodeError, normalize
from workbench.state import AppState

FILING_TYPE = "公告财报"
MAX_LIMIT = 200
MAX_CHARS = 40_000
WHEN = ("overdue", "upcoming", "broad", "undated", "resolved", "all")
EARLY_DAYS = 14  # 实际发生常比预计早几天，找证据时从预计开始日往前多看两周
BROAD_DAYS = 14  # 日期跨度超过两周（“2026H2”“2027 年”）算宽泛，和首页一致
UPDATE_DAYS = 7  # 查笔记改动时不给起点就看最近一周

RATING_FIELDS = [
    "vault", "company", "code", "secondary_code", "industry", "coverage_level", "rating", "rating_raw",
    "target_raw", "currency", "currency_inferred", "rating_date", "last_updated", "evidence_status",
    "latest_change_date", "latest_change_direction", "latest_change_title", "path_profile",
]
CHANGE_FIELDS = ["vault", "company", "code", "date", "title", "event", "direction", "direction_raw", "evidence",
                 "revision", "path"]
CATALYST_FIELDS = ["vault", "company", "code", "event", "date_raw", "start", "due", "type", "status", "path"]
DOC_FIELDS = ["id", "title", "type", "companies", "industry", "date", "ext", "imported_at", "missing"]
# 券商研报首页的法定标识。文件名带“年报”的研报点评容易被存成“公告财报”，靠它拦下来
_BROKER = re.compile(r"证券研究报告|分析师承诺|执业证书编号|证券分析师")


def today() -> dt.date:
    return dt.date.today()


# ---------------------------------------------------------------- 打开数据
def _workspace() -> Path:
    """每次调用都重新读配置：在工作台里换了工作区，下一次查询就跟着换。"""
    ws = AppState().current_workspace()
    if not ws:
        raise AssistantError("工作台还没有打开工作区，或工作区读不出来")
    return ws[0]


def _kb() -> KbData:
    # 只读 kb.*，它们都在工作区里。不用任务框架的 store()：那个会顺手清理半成品、恢复任务
    return KbData(DatasetStore(_workspace() / SNAPSHOTS_DIR))


def _kb_table(data: KbData, ds: str):
    try:
        return data.table(ds)
    except NoKb as e:
        raise AssistantError("还没有扫描研究知识库，请先在工作台里运行「扫描研究知识库」") from e
    except OSError as e:
        raise AssistantError("知识库数据刚好在更新，请再试一次") from e


def _kb_source(data: KbData) -> tuple[list[str], list[str]]:
    """(来源说明, 提醒)。某个库读不到、沿用旧数据时要让读的人知道。"""
    try:
        m = data.meta()
    except (NoKb, OSError) as e:
        raise AssistantError("知识库扫描摘要读不到，请在工作台里重新扫描") from e
    warn = [f"{v['lib']}库这次没读到，内容可能是旧的" for v in m.get("vaults", []) if v.get("error")]
    # 库删了或没挂载时不会再扫描，上次的结果会一直留着，不说就像是最新的
    warn += [f"{v['lib']}库在本机找不到了，内容是上次扫描时的"
             for v in m.get("vaults", []) if not v.get("error") and v.get("root") and not Path(v["root"]).is_dir()]
    return [f"研究知识库，{str(m.get('scanned_at') or '时间未知')[:16].replace('T', ' ')} 扫描"], warn


def _code(code: str) -> str:
    try:
        return normalize(code)
    except CodeError as e:
        raise AssistantError(f"证券代码写法不对：{code}（例：600519.SH、0700.HK）") from e


def _limit(n: int, top: int = MAX_LIMIT) -> int:
    if n < 1:
        raise AssistantError("数量至少是 1")
    return min(n, top)


def _cut(rows: list, limit: int, offset: int = 0) -> dict[str, Any]:
    """截断时一定写明总数，免得被当成全部。"""
    if offset < 0:
        raise AssistantError("offset 不能是负数")
    part = rows[offset:offset + _limit(limit)]
    end = offset + len(part)
    return {"total": len(rows), "returned": len(part), "next_offset": end if end < len(rows) else None, "rows": part}


def _out(data: Any, sources: list[str], warnings: list[str] | None = None) -> dict[str, Any]:
    return {"data": data, "sources": sources, "warnings": warnings or []}


def _company_rows(data: KbData, code: str):
    comp = _kb_table(data, "kb.company_profile")
    hit = comp[(comp["code"] == code) | (comp["company_id"] == code) | (comp["secondary_code"] == code)]
    keys = {code} | {str(x) for c in ("code", "company_id", "secondary_code") for x in hit[c].dropna() if x}
    return hit, keys


# ---------------------------------------------------------------- 状态
def status() -> dict[str, Any]:
    on = scope.allowed()
    return _out({"open": [f"{k}：{v}" for k, v in scope.SCOPES.items() if k in on],
                 "closed": [f"{k}：{v}" for k, v in scope.SCOPES.items() if k not in on],
                 "never": "行情、财务筛选结果、券商研报、调研纪要不提供给助手",
                 "update": "可以触发更新" if scope.update_allowed() else "不能触发更新",
                 "today": today().isoformat()}, ["工作台本机设置"])


def get_workflow(name: str, target: str = "") -> dict[str, Any]:
    """步骤是程序自带的文字，不含用户的数据，所以不看开关；照着做时用到的查询各自再查。"""
    return _out({"name": name, "steps": workflows.steps(name, target, today())}, ["工作台内置的研究流程"])


# ---------------------------------------------------------------- 研究笔记
def list_ratings(query: str = "", rating: str = "", limit: int = 50, offset: int = 0) -> dict[str, Any]:
    scope.require("notes")
    data = _kb()
    comp = _kb_table(data, "kb.company_profile")
    rows = records(comp, RATING_FIELDS)
    q = query.strip().upper()
    if q:
        rows = [r for r in rows if any(q in str(r[k] or "").upper()
                                       for k in ("company", "code", "secondary_code", "industry"))]
    if rating.strip():
        rows = [r for r in rows if (r["rating"] or "").lower() == rating.strip().lower()]
    rows.sort(key=lambda r: (r["vault"], r["code"] or ""))
    src, warn = _kb_source(data)
    return _out(_cut(rows, limit, offset), src, warn)


def get_research(code: str, changes: int = 10) -> dict[str, Any]:
    scope.require("notes")
    code = _code(code)
    data = _kb()
    hit, keys = _company_rows(data, code)
    ch = _kb_table(data, "kb.marginal_change")
    ch = ch[ch["code"].isin(keys) | ch["company_id"].isin(keys)]
    if not len(hit) and not len(ch):
        raise AssistantError(f"研究知识库里没有 {code}")
    cat = _kb_table(data, "kb.catalysts")
    profiles = []
    for r in records(hit, [*RATING_FIELDS, "folder", "sections_json"]):
        folder = r.pop("folder")
        r["sections"] = [{"title": s["title"], "text": s["md"]} for s in json.loads(r.pop("sections_json") or "[]")]
        r["catalysts"] = _catalyst_rows(cat[(cat["vault"] == r["vault"]) & (cat["folder"] == folder)])
        profiles.append(r)
    timeline = []
    for r in records(ch, [*CHANGE_FIELDS, "seq", "followups_json"]):
        r["followups"] = json.loads(r.pop("followups_json") or "[]")
        timeline.append(r)
    timeline.sort(key=lambda x: (x["date"] or "", -x.pop("seq")), reverse=True)
    src, warn = _kb_source(data)
    if not profiles:
        warn.append("这家公司没有公司主页，只有边际变化")
    if len(profiles) > 1:
        warn.append("这家公司在多个库里都有主页，评级可能不同，请分别引用")
    return _out({"code": code, "profiles": profiles, "changes": _cut(timeline, changes)}, src, warn)


def _since(since: str) -> dt.datetime:
    text = since.strip()
    if not text:
        return dt.datetime.now().astimezone() - dt.timedelta(days=UPDATE_DAYS)
    try:
        return dt.datetime.fromisoformat(text).astimezone()  # 只给日期就是当天零点
    except ValueError as e:
        raise AssistantError(f"since 写成 YYYY-MM-DD，或用上次返回的 scanned_at：{since}") from e


def _changed_at(f: dict) -> dt.datetime:
    # 取整到秒，和 scanned_at 一个精度：同一秒里刚扫过的文件不重复报。漏不掉，下次扫描会记 seen_at
    at = dt.datetime.fromtimestamp(f["mtime_ns"] // 1_000_000_000).astimezone()
    return max(at, dt.datetime.fromisoformat(f["seen_at"])) if f.get("seen_at") else at


def list_note_updates(since: str = "", limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """since 之后改过或新增的公司主页、边际变化。只看扫描结果，要最新的先触发一次扫描。"""
    scope.require("notes")
    after = _since(since)
    data = _kb()
    src, warn = _kb_source(data)
    files = current_files(data.store)
    if files is None:
        raise AssistantError("；".join([*warn, "现有扫描结果没有记录文件时间，请先重新扫描研究知识库"]))
    ch = _kb_table(data, "kb.marginal_change")
    rows: dict[tuple[str, str], dict] = {}
    for f in files:
        at = _changed_at(f)
        if at <= after:
            continue
        row = rows.setdefault((f["vault"], f["folder"]), {
            "vault": f["vault"], "company": f["company"], "code": f["code"], "updated_at": "", "files": [],
            "recent_changes": []})
        stamp = at.isoformat(timespec="seconds")
        row["files"].append({"file": f["kind"], "path": f["path"], "updated_at": stamp})
        row["updated_at"] = max(row["updated_at"], stamp)
        if f["kind"] == "边际变化":
            mine = ch[(ch["vault"] == f["vault"]) & (ch["folder"] == f["folder"])]
            latest = sorted(records(mine, ["date", "title", "direction", "seq"]),
                            key=lambda r: (r["date"] or "", -r["seq"]), reverse=True)[:3]
            row["recent_changes"] = [{k: r[k] for k in ("date", "title", "direction")} for r in latest]
    out = sorted(rows.values(), key=lambda r: r["updated_at"], reverse=True)
    scanned = data.meta().get("scanned_at")
    return _out({"since": after.isoformat(timespec="seconds"), "scanned_at": scanned, **_cut(out, limit, offset)},
                src, warn)


def _state(c: dict, now: dt.date) -> str:
    """按今天重新判断，不用扫描那天的结论。"""
    if is_overdue(c["due"], c["status"] or "", now):
        return "overdue"
    if not c["due"]:
        return "undated"
    if c["due"] < now.isoformat():
        return "resolved"  # 过了日期又不算待核查，说明已写了验证结果
    span = (dt.date.fromisoformat(c["due"]) - dt.date.fromisoformat(c["start"] or c["due"])).days
    return "broad" if span > BROAD_DAYS else "upcoming"


def _catalyst_rows(df) -> list[dict]:
    now = today()
    rows = records(df, CATALYST_FIELDS)
    for r in rows:
        r["state"] = _state(r, now)
    return sorted(rows, key=lambda r: (r["due"] or "9999", r["company"] or ""))


def list_catalysts(when: str = "overdue", code: str = "", days: int = 14, limit: int = 50,
                   offset: int = 0) -> dict[str, Any]:
    scope.require("notes")
    if when not in WHEN:
        raise AssistantError(f"when 只能是 {'、'.join(WHEN)}")
    data = _kb()
    df = _kb_table(data, "kb.catalysts")
    if code.strip():
        _, keys = _company_rows(data, _code(code))
        df = df[df["code"].isin(keys) | df["company_id"].isin(keys)]
    rows = _catalyst_rows(df)
    if when != "all":
        rows = [r for r in rows if r["state"] == when]
    if when == "upcoming":
        end = (today() + dt.timedelta(days=days)).isoformat()
        rows = [r for r in rows if (r["start"] or r["due"]) <= end]
    src, warn = _kb_source(data)
    return _out({"today": today().isoformat(), **_cut(rows, limit, offset)}, src, warn)


def catalyst_evidence(code: str = "", limit: int = 5, offset: int = 0) -> dict[str, Any]:
    """到期待核查的催化剂，逐条配上可能的证据。只按公司和日期归拢，是否真的相关由读的人判断。"""
    scope.require("notes")
    filings_open = "filings" in scope.allowed()
    data = _kb()
    df = _kb_table(data, "kb.catalysts")
    if code.strip():
        _, keys = _company_rows(data, _code(code))
        df = df[df["code"].isin(keys) | df["company_id"].isin(keys)]
    due = [r for r in _catalyst_rows(df) if r["state"] == "overdue"]
    page = _cut(due, limit, offset)
    ch = _kb_table(data, "kb.marginal_change")
    docs = [d for d in _docs(_workspace()) if d.get("type") == FILING_TYPE] if filings_open else []
    src, warn = _kb_source(data)
    if filings_open:
        src.append("工作台文档库（只列“公告财报”类）")
    else:
        warn.append("公告没有开放，只能从笔记里找结果")
    for c in page["rows"]:
        # 没有代码的公司只按库和名称认，空代码不能拿去匹配
        keys = _company_rows(data, c["code"])[1] if c["code"] else set()
        mine = ch["code"].isin(keys) | ch["company_id"].isin(keys)
        if not keys:
            mine = (ch["vault"] == c["vault"]) & (ch["company"] == c["company"])
        rows = []
        for r in records(ch[mine], [*CHANGE_FIELDS, "followups_json"]):
            r["followups"] = json.loads(r.pop("followups_json") or "[]")
            rows.append(r)
        since = ""
        if c["start"] or c["due"]:
            since = (dt.date.fromisoformat(c["start"] or c["due"]) - dt.timedelta(days=EARLY_DAYS)).isoformat()
        rows.sort(key=lambda r: r["date"] or "", reverse=True)
        filings = library.for_company(docs, keys, {c["company"]})
        c["evidence"] = {
            "since": since,
            "changes_after": [r for r in rows if r["date"] and r["date"] >= since],
            "changes_before": [r for r in rows if r["date"] and r["date"] < since][:3],
            "filings": [{k: d.get(k) for k in DOC_FIELDS} for d in filings if (d.get("date") or "") >= since],
            "undated_filings": [{k: d.get(k) for k in DOC_FIELDS} for d in filings if since and not d.get("date")],
            "undated_changes": sum(1 for r in rows if not r["date"]),
        }
    return _out({"today": today().isoformat(), **page}, src, warn)


# ---------------------------------------------------------------- 公告类文档
def _docs(ws: Path) -> list[dict]:
    try:
        return library.list_docs(ws)
    except library.DocError as e:
        raise AssistantError("文档库索引读不出来，请在工作台里检查") from e


def list_filings(query: str = "", limit: int = 50, offset: int = 0, imported_since: str = "") -> dict[str, Any]:
    scope.require("filings")
    q = query.strip().lower()
    since = imported_since.strip()
    if since:
        try:
            since = dt.date.fromisoformat(since).isoformat()
        except ValueError as e:
            raise AssistantError(f"imported_since 写成 YYYY-MM-DD：{imported_since}") from e
    try:
        read, warn = scope.read_dates(), []
    except OSError:
        read, warn = {}, ["外发记录读不了，分不清哪些公告以前读过，read_on 都是空的"]
    rows = []
    for d in _docs(_workspace()):
        if d.get("type") != FILING_TYPE or str(d.get("imported_at") or "")[:10] < since:
            continue
        words = [d.get("title"), d.get("industry"), *(x for c in d["companies"] for x in (c.get("code"), c.get("name")))]
        if q and not any(q in str(w or "").lower() for w in words):
            continue
        rows.append({**{k: d.get(k) for k in DOC_FIELDS}, "read_on": read.get(d["id"])})
    return _out(_cut(rows, limit, offset), ["工作台文档库（只列“公告财报”类）"], warn)


def read_filing(doc_id: str, page: int = 1, max_chars: int = 20_000, offset: int = 0) -> dict[str, Any]:
    """从第 page 页的第 offset 个字开始，最多返回 max_chars 个字；没读完时给出接着读的位置。"""
    scope.require("filings")
    ws = _workspace()
    d = next((x for x in _docs(ws) if x["id"] == doc_id), None)
    if not d or d.get("type") != FILING_TYPE:
        # 不区分“没有”和“不是公告”，不透露其他文档的存在
        raise AssistantError("公告类文档里没有这个编号，先用 list_filings 查")
    if d["missing"]:
        raise AssistantError("索引里有这份文档，但原文不在本机")
    try:
        pages = read_pages(library.doc_file(ws, d))
    except library.DocError as e:
        raise AssistantError("文档索引里的位置不对，没有读取") from e
    if not any(pages):
        raise AssistantError("读不出文字，可能是扫描件，工作台不做文字识别")
    if _BROKER.search(re.sub(r"\s+", "", d["title"] + "".join(pages[:3])[:20_000])):
        raise AssistantError("这份文档看起来是券商研报，不在允许外发的范围，没有返回。"
                             "请用户在文档库里核对它的类型")
    if not 1 <= page <= len(pages):
        raise AssistantError(f"这份文档共 {len(pages)} 页，没有第 {page} 页")
    if offset < 0:
        raise AssistantError("offset 不能是负数")
    left = _limit(max_chars, MAX_CHARS)
    out, nxt, i, start = [], None, page, offset
    while i <= len(pages):
        body = pages[i - 1][start:start + left]
        out.append({"page": i, "text": body})
        left -= len(body)
        if start + len(body) < len(pages[i - 1]):
            nxt = {"page": i, "offset": start + len(body)}
            break
        i, start = i + 1, 0
        if left <= 0:
            nxt = {"page": i, "offset": 0} if i <= len(pages) else None
            break
    blank = [x["page"] for x in out if not pages[x["page"] - 1]]
    warn = [f"第 {'、'.join(map(str, blank))} 页没有文字，可能是图片"] if blank else []
    return _out({**{k: d.get(k) for k in DOC_FIELDS}, "total_pages": len(pages), "pages": out, "next": nxt},
                [f"文档库《{d['title']}》，日期 {d.get('date') or '未填'}"], warn)
