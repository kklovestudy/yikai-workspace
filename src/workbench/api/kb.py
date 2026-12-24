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
from typing import Self

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from workbench.api import schemas as s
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


@router.get("/ratings", responses=s.doc(s.KbRatings))
def kb_ratings(tasks: TasksDep, state: StateDep) -> dict:
    """评级表，每行另带财务筛选的交叉信息 fin（筛选命中、最新季报判断、PB-ROE 当期 PB 分位）。"""
    from workbench.modules.fin.views import FinData, cross_signals

    out = _run(views.ratings, _data(tasks), _db(state))
    sig = cross_signals(FinData(tasks.store()), [views.a_code_of(r) for r in out["rows"]])
    for r in out["rows"]:
        r["a_code"] = views.a_code_of(r)
        r["fin"] = sig.get(r["a_code"])
    out["fin_ready"] = bool(sig)
    return out


class _Held:
    """逐只查询期间让财务数据库保持打开。DuckDB 对同一个文件只载入一次，里面每次开关连接就不用从头读库
    （合成库 100 只从 3.8 秒降到 1 秒）。打不开不在这里报，逐只查询会给出原因。"""

    def __init__(self, db: Path) -> None:
        self.db, self.con, self.stamp = db, None, self._stamp(db)
        try:
            import duckdb

            self.con = duckdb.connect(str(db), read_only=True)
        except Exception:  # noqa: BLE001
            self.con = None

    @staticmethod
    def _stamp(db: Path):
        try:
            st = db.stat()
        except OSError:
            return None
        return st.st_size, st.st_mtime_ns

    def check(self) -> None:
        """途中库被换掉就放手，后面重新打开读新的，不拿旧库的内容当新库的缓存。"""
        if self.con is not None and self._stamp(self.db) != self.stamp:
            self.close()

    def close(self) -> None:
        if self.con is not None:
            self.con.close()
            self.con = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


@router.get("/ratings/pb", responses=s.doc(s.KbRatingsPb))
def kb_ratings_pb(tasks: TasksDep, state: StateDep) -> dict:
    """评级表的 PB 历史分位（近 5 年）：逐只读财务数据库，较慢，所以和评级表分开取、按天缓存。"""
    import datetime as dt
    import math

    from workbench.modules.fin import valuation
    from workbench.modules.fin.views import FinData, NoData

    db = _db(state)
    if not db:
        return {"ok": False, "reason": "此电脑没有登记财务数据库，不显示 PB 分位", "rows": {}}
    data = _data(tasks)
    fd = FinData(tasks.store())
    try:
        main = fd.table("个股主表")
        snap = ((fd.meta().get("数据日期") or {}).get("行情快照日"))
    except NoData:
        main, snap = None, None
    cur = dict(zip(main["code"], main["PB"], strict=False)) if main is not None and "PB" in main else {}
    cd = dt.date.fromisoformat(snap) if snap else None
    comp = _run(lambda d: d.table("kb.company_profile"), data)
    codes = sorted({c for c in (views.a_code_of(r) for r in views.records(comp, ["code", "secondary_code"])) if c})
    rows, reason = {}, None
    with _Held(db) as held:
        for c in codes:
            held.check()
            pb = cur.get(c)
            pb = None if pb is None or math.isnan(pb) else float(pb)
            res = valuation.pb_history(db, c, pb, cd if pb is not None else None)
            if not res.get("ok"):
                reason = reason or res.get("reason")
                if "财务数据库" in (res.get("reason") or "") and "没有该标的" not in (res.get("reason") or ""):
                    break
                continue
            w = res["windows"]["5y"]
            rows[c] = {"pct": w.get("percentile"), "current": w.get("current"), "freq": res["freq"]}
    return {"ok": bool(rows), "reason": None if rows else reason, "rows": rows, "current_date": snap}


@router.get("/coverage", responses=s.doc(s.KbCoverage))
def kb_coverage(tasks: TasksDep) -> dict:
    """财务筛选的“覆盖/评级”列：没扫描知识库时返回空表，不报错。"""
    try:
        return {"ok": True, "rows": views.coverage_map(_data(tasks))}
    except NoKb as e:
        return {"ok": False, "reason": str(e), "rows": {}}


@router.get("/catalysts", responses=s.doc(s.KbCatalysts))
def kb_catalysts(tasks: TasksDep) -> dict:
    return _run(views.catalysts, _data(tasks))


@router.get("/followups", responses=s.doc(s.KbFollowups))
def kb_followups(tasks: TasksDep) -> dict:
    return _run(views.followups, _data(tasks))


@router.get("/pending", responses=s.doc(s.KbPending))
def kb_pending(tasks: TasksDep) -> dict:
    return _run(views.pending, _data(tasks))


@router.get("/company/{code}", responses=s.doc(s.CompanyPayload))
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


@router.post("/reveal", responses=s.doc(s.Ok))
def kb_reveal(body: RevealBody, state: StateDep) -> dict:
    from workbench.utils.osopen import reveal

    p = _vault_file(state, body.vault, body.path)
    ok, msg = reveal(p)
    if not ok:
        raise HTTPException(500, msg)
    return {"ok": True}
