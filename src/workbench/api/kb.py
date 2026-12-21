"""研究知识库接口（技术设计 6.4、8）。

- GET /api/kb/meta：扫描摘要（各库目录数、一页纸数、待补数、扫描时间）；
- GET /api/kb/ratings：覆盖公司评级表（A 股现价取财务数据库快照，港股暂缺）；
- GET /api/kb/catalysts、/api/kb/followups、/api/kb/pending；
- GET /api/kb/company/{code}：公司档案（个股页“研究”标签）；
- GET /api/kb/asset?vault=&path=：正文里的本地图片，只读，限制在库根目录内、只放行图片扩展名；
  响应一律带沙箱 CSP 和 nosniff：库里的 SVG 可能内嵌脚本，在新标签页直接打开时也不能执行；
- POST /api/kb/reveal：在资源管理器 / 访达里定位原文（Obsidian 打不开时的退路）。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from workbench.api.deps import StateDep, TasksDep
from workbench.modules.kb import views
from workbench.modules.kb.views import KbData, NoKb

router = APIRouter(prefix="/api/kb")

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}
# 库内文件不可信：SVG 是可以带 <script> 的文档，和工作台同源打开就能读到页面里的令牌。
# sandbox 让浏览器把它当成不同源且禁用脚本；default-src 'none' 禁止它再去拉任何东西。
# 当 <img> 显示时这些头不影响渲染（img 里的 SVG 本来就不跑脚本）。
ASSET_HEADERS = {
    "Cache-Control": "max-age=300",
    "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox",
    "X-Content-Type-Options": "nosniff",
}


def _data(tasks) -> KbData:
    return KbData(tasks.store())


def _db(state) -> Path | None:
    p = state.source_path("finance_db")
    return Path(p) if p else None


def _run(fn, *a):
    try:
        return fn(*a)
    except NoKb as e:
        raise HTTPException(404, str(e)) from e


@router.get("/meta")
def kb_meta(tasks: TasksDep) -> dict:
    return _run(lambda d: d.meta(), _data(tasks))


@router.get("/ratings")
def kb_ratings(tasks: TasksDep, state: StateDep) -> dict:
    return _run(views.ratings, _data(tasks), _db(state))


@router.get("/catalysts")
def kb_catalysts(tasks: TasksDep) -> dict:
    return _run(views.catalysts, _data(tasks))


@router.get("/followups")
def kb_followups(tasks: TasksDep) -> dict:
    return _run(views.followups, _data(tasks))


@router.get("/pending")
def kb_pending(tasks: TasksDep) -> dict:
    return _run(views.pending, _data(tasks))


@router.get("/company/{code}")
def kb_company(code: str, tasks: TasksDep, state: StateDep) -> dict:
    from workbench.modules.fin.views import FinData, resolve_code

    sec = resolve_code(FinData(tasks.store()), code)
    return _run(views.company, _data(tasks), code, sec.get("company_id"), _db(state))


def _vault_root(state, vault: str) -> Path:
    root_raw = state.source_path(f"obsidian:{vault}")
    if not root_raw:
        raise HTTPException(404, "这个库没有在本机登记")
    return Path(root_raw).resolve()


def _inside(root: Path, p: Path) -> Path:
    try:
        rp = p.resolve()
        rp.relative_to(root)
    except (ValueError, OSError) as e:
        raise HTTPException(403, "路径不在库目录内") from e
    return rp


def _vault_file(state, vault: str, path: str) -> Path:
    root = _vault_root(state, vault)
    p = _inside(root, root / path)
    if not p.exists():
        raise HTTPException(404, "文件不存在")
    return p


@router.get("/asset")
def kb_asset(vault: str, path: str, state: StateDep) -> FileResponse:
    root = _vault_root(state, vault)
    want = _inside(root, root / path)
    if want.suffix.lower() not in IMAGE_EXT:
        raise HTTPException(403, "只放行库内图片")
    p = want
    if not p.is_file():
        # Obsidian 的 ![[图片]] 按文件名在整个库里找；这里只试笔记目录和库根下的附件目录
        folder = (root / path).parent
        for c in (folder / "assets", folder / "images", root / "assets", root / "attachments", root):
            cand = _inside(root, c / want.name)
            if cand.is_file():
                p = cand
                break
    if not p.is_file() or p.suffix.lower() not in IMAGE_EXT:
        raise HTTPException(403, "只放行库内图片")
    headers = dict(ASSET_HEADERS)
    if p.suffix.lower() == ".svg":
        # 直接导航过来时作为下载而不是页面打开；<img> 显示不受 Content-Disposition 影响
        headers["Content-Disposition"] = "attachment"
        return FileResponse(p, media_type="image/svg+xml", headers=headers)
    return FileResponse(p, headers=headers)


class RevealBody(BaseModel):
    vault: str
    path: str


@router.post("/reveal")
def kb_reveal(body: RevealBody, state: StateDep) -> dict:
    from workbench.utils.osopen import reveal

    p = _vault_file(state, body.vault, body.path)
    ok, msg = reveal(p)
    if not ok:
        raise HTTPException(500, msg)
    return {"ok": True, "path": str(p)}
