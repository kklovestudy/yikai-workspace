"""文档库接口（技术设计 6.6、8）。

- GET  /api/docs：全部文档（含“缺原文”标记）、类型清单、申万一级清单；前端本地筛选；
- POST /api/docs/upload?name=：请求体是文件原始字节，写进本机暂存区，返回指纹、是否重复、识别出的元数据；
- POST /api/docs/import：{items: [{upload_id, meta}]}，起任务 docs.import（任务中心能看到日志）；
- PATCH /api/docs/{id}：改元数据；DELETE /api/docs/{id}：原文移进 files/.trash/；
- POST /api/docs/{id}/open、/reveal：默认程序打开 / 在文件管理器里定位；原文不在本机时返回明确提示。
- GET  /api/docs/company/{code}：个股页“研究”标签里这家公司的文档（A+H 两个代码都算）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ValidationError

from workbench.api import schemas as s
from workbench.api.deps import StateDep, TasksDep
from workbench.modules.docs import library as lib
from workbench.tasks.manager import RunInfo, TaskConflict, TaskError
from workbench.workspace import runtime_dir

router = APIRouter(prefix="/api/docs")


def _ws(state):
    ws = state.current_workspace()
    if not ws:
        raise HTTPException(409, "还没有打开工作区")
    return ws


def _master_records(tasks) -> list[dict]:
    from workbench.modules.fin.views import FinData

    m = FinData(tasks.store()).master()
    if m is None or m.empty:
        return []
    return m[["code", "name", "sw_l1", "company_id"]].to_dict("records")


def _err(e: Exception) -> HTTPException:
    return HTTPException(422 if isinstance(e, (lib.DocError, ValueError)) else 500, str(e))


@router.get("", responses=s.doc(s.DocsPayload))
def docs_list(state: StateDep) -> dict:
    ws, _ = _ws(state)
    try:
        docs = lib.list_docs(ws)
    except lib.DocError as e:
        raise HTTPException(500, str(e)) from e
    return {"docs": docs, "types": lib.DOC_TYPES, "industries": lib.SW_L1,
            "missing": sum(1 for d in docs if d["missing"])}


@router.post("/upload", responses=s.doc(s.UploadInfo))
async def docs_upload(request: Request, name: str, state: StateDep, tasks: TasksDep) -> dict:
    """流式收文件：每块在线程池里写盘，不把整份文件放进内存，也不卡住事件循环。"""
    ws, wid = _ws(state)
    runtime = runtime_dir(wid)
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > lib.MAX_BYTES:
        raise HTTPException(413, f"文件超过 {lib.MAX_BYTES // 1024 // 1024} MB")
    try:
        w = await run_in_threadpool(lib.UploadWriter, runtime, name)
    except lib.DocError as e:
        raise _err(e) from e
    try:
        async for chunk in request.stream():
            if chunk:
                await run_in_threadpool(w.write, chunk)
        info = await run_in_threadpool(w.finish)
    except lib.DocError as e:
        w.abort()
        raise (HTTPException(413, str(e)) if w.size > lib.MAX_BYTES else _err(e)) from e
    except BaseException:
        w.abort()
        raise
    dup = lib.by_sha(ws).get(info["sha256"])
    info["duplicate"] = {"id": dup["id"], "title": dup["title"], "path": dup["path"]} if dup else None
    info["guess"] = lib.guess(info["name"], _master_records(tasks))
    return info


class ImportItem(BaseModel):
    upload_id: str
    name: str = ""
    meta: dict[str, Any]


class ImportBody(BaseModel):
    items: list[ImportItem]


@router.post("/import", responses=s.doc(RunInfo))
def docs_import(body: ImportBody, state: StateDep, tasks: TasksDep) -> dict:
    _ws(state)
    errors = []
    for it in body.items:
        try:
            lib.DocMeta.model_validate(it.meta)
        except ValidationError as e:
            errors.append(f"{it.name or it.upload_id}：" + "；".join(
                x["msg"].removeprefix("Value error, ") for x in e.errors()))
    if errors:
        raise HTTPException(422, "；".join(errors))
    try:
        run = tasks.start("docs.import", {"items": [it.model_dump() for it in body.items]})
    except (TaskConflict, TaskError) as e:
        raise HTTPException(409, str(e)) from e
    return run.model_dump()


@router.patch("/{doc_id}", responses=s.doc(s.DocRecord))
def docs_patch(doc_id: str, body: dict[str, Any], state: StateDep) -> dict:
    ws, _ = _ws(state)
    try:
        cur = lib.find(ws, doc_id)
        meta = lib.DocMeta.model_validate({**{k: cur.get(k, "") for k in lib.DocMeta.model_fields}, **body})
        return lib.update(ws, doc_id, meta)
    except ValidationError as e:
        raise HTTPException(422, "；".join(x["msg"].removeprefix("Value error, ") for x in e.errors())) from e
    except lib.DocError as e:
        raise HTTPException(404, str(e)) from e


@router.delete("/{doc_id}", responses=s.doc(s.DocRemoved))
def docs_delete(doc_id: str, state: StateDep) -> dict:
    ws, _ = _ws(state)
    try:
        return lib.remove(ws, doc_id)
    except lib.DocError as e:
        raise HTTPException(404, str(e)) from e


def _file(state, doc_id: str):
    ws, _ = _ws(state)
    try:
        d = lib.find(ws, doc_id)
        p = lib.doc_file(ws, d)
    except lib.DocError as e:
        raise HTTPException(404, str(e)) from e
    if not p.is_file():
        raise HTTPException(409, f"原文未同步到本机 files/ 目录：{d['path']}。把另一台电脑工作区里的 files/ 复制过来即可")
    return p


PREVIEW_MD_MAX = 2 * 1024 * 1024


@router.get("/{doc_id}/raw")
def docs_raw(doc_id: str, state: StateDep):
    """页内预览 PDF：只放行 .pdf，inline 交给浏览器自带的 PDF 查看器；nosniff 防止按内容猜成别的类型。
    （PDF 查看器不支持 CSP sandbox，所以这里不加 sandbox；文档都是用户自己导入的。）"""
    from fastapi.responses import FileResponse

    p = _file(state, doc_id)
    if p.suffix.lower() != ".pdf":
        raise HTTPException(415, "只有 PDF 能在页内预览，其他格式请用“打开”")
    return FileResponse(p, media_type="application/pdf", content_disposition_type="inline",
                        filename=p.name, headers={"X-Content-Type-Options": "nosniff",
                                                  "Cache-Control": "no-store"})


@router.get("/{doc_id}/text", responses=s.doc(s.DocText))
def docs_text(doc_id: str, state: StateDep) -> dict:
    """页内预览 Markdown：返回原文，前端用和知识库一样的渲染（不放行 HTML）。"""
    p = _file(state, doc_id)
    if p.suffix.lower() != ".md":
        raise HTTPException(415, "只有 Markdown 能按文本预览")
    if p.stat().st_size > PREVIEW_MD_MAX:
        raise HTTPException(413, "文件太大，不在页内预览，请用“打开”")
    return {"text": p.read_text(encoding="utf-8", errors="replace")}


@router.post("/{doc_id}/open", responses=s.doc(s.Ok))
def docs_open(doc_id: str, state: StateDep) -> dict:
    from workbench.utils.osopen import open_file

    p = _file(state, doc_id)
    ok, msg = open_file(p)
    if not ok:
        raise HTTPException(500, msg)
    return {"ok": True}


@router.post("/{doc_id}/reveal", responses=s.doc(s.Ok))
def docs_reveal(doc_id: str, state: StateDep) -> dict:
    from workbench.utils.osopen import reveal

    p = _file(state, doc_id)
    ok, msg = reveal(p)
    if not ok:
        raise HTTPException(500, msg)
    return {"ok": True}


@router.get("/company/{code}", responses=s.doc(s.CompanyDocs))
def docs_company(code: str, state: StateDep, tasks: TasksDep) -> dict:
    from workbench.modules.fin.views import FinData, resolve_code

    ws, _ = _ws(state)
    sec = resolve_code(FinData(tasks.store()), code)
    keys = {code.upper(), sec.get("code"), sec.get("company_id"), sec.get("a_code"), sec.get("hk_code")}
    keys = {k for k in keys if k}
    m = FinData(tasks.store()).master()
    if m is not None and len(m) and sec.get("company_id"):
        keys |= set(m[m["company_id"] == sec["company_id"]]["code"])
    names = {sec.get("name") or ""}
    return {"docs": lib.for_company(lib.list_docs(ws), keys, names)}
