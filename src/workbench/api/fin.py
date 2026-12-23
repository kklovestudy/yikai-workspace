"""财务筛选、个股一页通、全局搜索接口（技术设计 8）。

- GET /api/fin/meta：结果表的生成时间、数据日期、参数（阈值说明从这里读，不在前端写死）；
- GET /api/fin/{view}：low / real / narrative / quarterly / pbroe / chip，紧凑格式 columns + rows；
- GET /api/fin/industry：申万一级行业的估值汇总和筹码家数；
- GET /api/stocks/{code}：个股一页通（主表、筛选命中、季报跟踪、兑现率、财务序列、PB-ROE、筹码）；
- GET /api/stocks/{code}/valuation：PB 历史分位（只读 finance.duckdb，查完即关）；
- GET /api/reports、/api/reports/{name}：已生成的个股和产业链报告（生成走任务 fin.report）；
- GET /api/exports、/api/exports/{name}：已导出的 Excel（导出走任务 fin.export）；
- GET /api/fin/params：现在的参数和商业模式（修改走任务 fin.params）；
- GET /api/search?q=：股票（代码、简称、拼音首字母）、应用、数据集、研究知识库里的公司。
"""

from __future__ import annotations

import datetime as dt
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from workbench.api import schemas as s
from workbench.api.deps import StateDep, TasksDep
from workbench.modules.fin import valuation
from workbench.modules.fin.contract import DATASET_LABELS
from workbench.modules.fin.master import search as search_master
from workbench.modules.fin.views import (
    VIEWS,
    FinData,
    NoData,
    industry_payload,
    stock_payload,
    view_payload,
)
from workbench.modules.kb.pipeline import DATASETS as KB_DATASETS
from workbench.modules.kb.views import KbData
from workbench.modules.kb.views import search as kb_search
from workbench.modules.mkt.pipeline import DATASETS as MKT_DATASETS
from workbench.modules.wb import params as wb_params
from workbench.modules.wb.core.param_defs import BIZ_MODELS, PARAM_DEFAULTS
from workbench.modules.wb.pipeline import EXPORTS, REPORTS, WS_PARAMS, layout_of

router = APIRouter(prefix="/api")

APPS = [
    {"id": "home", "label": "首页", "path": "/", "py": "sy"},
    {"id": "board", "label": "A股看板", "path": "/board", "py": "agkb"},
    {"id": "screen", "label": "财务筛选", "path": "/screen", "py": "cwsx"},
    {"id": "kb", "label": "研究知识库", "path": "/kb", "py": "yjzsk"},
    {"id": "data", "label": "数据中心", "path": "/data", "py": "sjzx"},
    {"id": "tasks", "label": "任务中心", "path": "/tasks", "py": "rwzx"},
]


def _data(tasks) -> FinData:
    return FinData(tasks.store())


@router.get("/fin/meta", responses=s.doc(s.FinMeta))
def fin_meta(tasks: TasksDep) -> dict:
    data = _data(tasks)
    try:
        meta = data.meta()
    except NoData as e:
        raise HTTPException(404, str(e)) from e
    st = data.store
    m = st.info("fin.stock_main").manifest if st and st.current_version("fin.stock_main") else None
    return {
        "meta": meta,
        "version": m.version if m else None,
        "imported_at": m.created_at if m else None,
        "quality": m.quality if m else None,
        "warnings": m.warnings if m else [],
    }


@router.get("/fin/params", responses=s.doc(s.FinParams))
def fin_params(state: StateDep) -> dict:
    ws = state.current_workspace()
    if not ws:
        raise HTTPException(404, "还没有选择工作区")
    db = state.source_path("finance_db")
    path = (layout_of(db).params if db else None) or ws[0] / WS_PARAMS
    try:
        values, biz = wb_params.read(path)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        raise HTTPException(409, f"{path.name} 读不出来：{e}") from e
    return {"path": str(path), "models": BIZ_MODELS, "biz": biz,
            "items": [{"group": g, "key": k, "name": cn, "note": note, "kind": wb_params.kind_of(k),
                       "value": values[k], "default": v} for g, k, v, cn, note in PARAM_DEFAULTS]}


@router.get("/fin/industry", responses=s.doc(s.IndustryPayload))
def fin_industry(tasks: TasksDep) -> dict:
    try:
        return industry_payload(_data(tasks))
    except NoData as e:
        raise HTTPException(404, str(e)) from e


@router.get("/fin/{view}", responses=s.doc(s.ViewPayload))
def fin_view(view: str, tasks: TasksDep) -> dict:
    if view not in VIEWS:
        raise HTTPException(404, f"没有这个子视图：{view}")
    try:
        return view_payload(_data(tasks), view)
    except NoData as e:
        raise HTTPException(404, str(e)) from e


def _outputs(state, folder: str, pattern: str) -> list[Path]:
    ws = state.current_workspace()
    return [p for p in (ws[0] / folder).glob(pattern) if p.is_file() and not p.name.startswith((".", "~"))] if ws else []


def _reports(state) -> list[Path]:
    return _outputs(state, REPORTS, "*.html")


def _modified(p: Path) -> str:
    return dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")


@router.get("/exports", responses=s.doc(s.ExportList))
def export_list(state: StateDep) -> dict:
    out = [{"name": p.name, "size": p.stat().st_size, "modified": _modified(p)} for p in _outputs(state, EXPORTS, "*.xlsx")]
    return {"files": sorted(out, key=lambda x: x["modified"], reverse=True)}


@router.get("/exports/{name}")
def export_file(name: str, state: StateDep) -> FileResponse:
    p = next((p for p in _outputs(state, EXPORTS, "*.xlsx") if p.name == name), None)
    if not p:
        raise HTTPException(404, "没有这个文件")
    return FileResponse(p, filename=p.name)


@router.get("/reports", responses=s.doc(s.ReportList))
def report_list(state: StateDep) -> dict:
    out = []
    for p in _reports(state):
        chain = p.stem.startswith("产业链_")
        parts = p.stem.split("_")
        out.append({"name": p.name, "kind": "chain" if chain else "stock",
                    "title": "_".join(parts[1:-1]) if chain else f"{parts[0]} {parts[1]}" if len(parts) > 2 else p.stem,
                    "code": None if chain or len(parts) < 3 else parts[1],
                    "modified": _modified(p)})
    return {"reports": sorted(out, key=lambda x: x["modified"], reverse=True)}


@router.get("/reports/{name}")
def report_page(name: str, state: StateDep) -> HTMLResponse:
    p = next((p for p in _reports(state) if p.name == name), None)  # 只认目录里列出的文件，不拼路径
    if not p:
        raise HTTPException(404, "没有这份报告")
    # 报告是静态页：不许运行脚本，也不许访问网络
    return HTMLResponse(p.read_text(encoding="utf-8"),
                        headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"})


@router.get("/stocks/{code}", responses=s.doc(s.StockPayload))
def stock(code: str, tasks: TasksDep) -> dict:
    from workbench.modules.mkt.views import MktData, a_live

    data = _data(tasks)
    try:
        out = stock_payload(data, code)
    except NoData as e:
        raise HTTPException(404, str(e)) from e
    out["live"] = a_live(MktData(data.store), out["security"], out["main"], data.meta())
    return out


@router.get("/stocks/{code}/valuation", responses=s.doc(s.ValuationOk | s.ValuationNone))
def stock_valuation(code: str, tasks: TasksDep, state: StateDep) -> dict:
    raw = state.source_path("finance_db")
    if not raw:
        return {"ok": False, "reason": "此电脑没有登记财务数据库，不显示历史估值分位"}
    data = _data(tasks)
    try:
        sec = stock_payload(data, code)
    except NoData:
        sec = None
    main = (sec or {}).get("main") or {}
    a_code = ((sec or {}).get("security") or {}).get("a_code") or code
    cur = main.get("PB")
    d = (((sec or {}).get("meta") or {}).get("数据日期") or {}).get("行情快照日")
    cur_date = dt.date.fromisoformat(d) if d else None
    res = valuation.pb_history(Path(raw), a_code, cur, cur_date if cur is not None else None)
    res["current_date"] = d
    return res


@router.get("/search", responses=s.doc(s.SearchResult))
def global_search(q: str, tasks: TasksDep, state: StateDep) -> dict:
    q = (q or "").strip()
    if not q:
        return {"stocks": [], "apps": [], "datasets": [], "research": [], "docs": []}
    data = _data(tasks)
    stocks = search_master(data.master(), q, 12)
    ql = q.lower()
    apps = [a for a in APPS if q in a["label"] or a["py"].startswith(ql)]
    datasets = []
    st = data.store
    if st:
        for ds_id in st.dataset_ids():
            label = DATASET_LABELS.get(ds_id) or KB_DATASETS.get(ds_id) or MKT_DATASETS.get(ds_id, "")
            if ql in ds_id.lower() or (label and q in label):
                datasets.append({"id": ds_id, "label": label or ds_id})
    research = kb_search(KbData(st), q, 8) if st else []
    return {"stocks": stocks, "apps": apps, "datasets": datasets[:8], "research": research,
            "docs": _doc_hits(state, q)}


def _doc_hits(state, q: str, limit: int = 8) -> list[dict]:
    """文档按标题、公司、代码、行业、类型匹配（MVP 只按元数据，不做全文）。"""
    from workbench.modules.docs.library import DocError, list_docs

    ws = state.current_workspace()
    if not ws:
        return []
    try:
        docs = list_docs(ws[0])
    except DocError:
        return []
    ql = q.lower()
    keys = ("title", "industry", "type")

    def text(d: dict) -> list[str]:
        return [str(d.get(k) or "") for k in keys] + [f"{c.get('code', '')} {c.get('name', '')}"
                                                       for c in d.get("companies") or []]

    hits = [d for d in docs if any(ql in t.lower() for t in text(d))]
    return [{k: d.get(k) for k in ("id", "title", "type", "company_name", "company_code", "companies", "industry",
                                   "date", "missing")} for d in hits[:limit]]
