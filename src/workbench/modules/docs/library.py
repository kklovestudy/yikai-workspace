"""文档库（技术设计 6.6）：拖入 PDF、Word、Markdown → SHA-256 去重 → 从文件名识别公司、行业、日期、类型 →
前端补填（类型必填，公司和行业至少填一项）→ 复制原文到工作区 files/ → 写 config/docs_index.json。

- 原文在工作区 files/<年-月>/ 下，保留原文件名，重名时加指纹前 8 位；索引里的路径用 / 分隔的相对路径；
- docs_index.json 随配置层同步，files/ 要离线复制，两者可能不同步：原文不在时列表标“缺原文”，打开时明确提示；
- 删除只把原文移进 files/.trash/，不直接删；
- 不做 OCR 和全文索引，预览用系统默认程序打开。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, model_validator

from workbench.utils.fileio import atomic_write_text, nfc

INDEX_FILE = Path("config") / "docs_index.json"
FILES_DIR = "files"
TRASH = ".trash"
ALLOWED_EXT = {".pdf", ".doc", ".docx", ".md"}
MAX_BYTES = 300 * 1024 * 1024
UPLOAD_TTL = dt.timedelta(hours=24)
DOC_TYPES = ["深度报告", "公司点评", "调研纪要", "行业报告", "策略报告", "公告财报", "其他"]
SW_L1 = [
    "农林牧渔", "基础化工", "钢铁", "有色金属", "电子", "家用电器", "食品饮料", "纺织服饰", "轻工制造", "医药生物",
    "公用事业", "交通运输", "房地产", "商贸零售", "社会服务", "综合", "建筑材料", "建筑装饰", "电力设备", "国防军工",
    "计算机", "传媒", "通信", "银行", "非银金融", "汽车", "机械设备", "煤炭", "石油石化", "环保", "美容护理",
]
# 文件名关键词 → 类型（先命中先用）
TYPE_WORDS = [
    (("纪要", "调研", "交流会", "电话会", "路演", "访谈", "业绩会", "专家"), "调研纪要"),
    (("深度", "首次覆盖", "首覆", "initiation"), "深度报告"),
    (("点评", "简评", "快评", "跟踪", "事件"), "公司点评"),
    (("年报", "半年报", "中报", "季报", "季度报告", "年度报告", "公告", "招股", "说明书"), "公告财报"),
    (("策略", "宏观", "月报", "周报", "展望", "配置"), "策略报告"),
    (("行业",), "行业报告"),
]
_lock = threading.RLock()


class DocError(Exception):
    pass


class DocCompany(BaseModel):
    code: str = ""
    name: str = ""


MAX_COMPANIES = 12


class DocMeta(BaseModel):
    """前端补填 / 事后修改的元数据。

    一篇文档可关联多家公司（PRD 5）：companies 是完整清单；company_code / company_name 保留为第一家，
    兼容旧索引和只认单个公司的地方。只传旧字段时自动补成 companies。
    """

    title: str = Field(min_length=1, max_length=200)
    type: str
    companies: list[DocCompany] = Field(default_factory=list)
    company_code: str = ""
    company_name: str = ""
    industry: str = ""
    date: str = ""  # YYYY-MM-DD，可空
    note: str = ""

    @model_validator(mode="after")
    def _check(self) -> DocMeta:
        if self.type not in DOC_TYPES:
            raise ValueError(f"文档类型必填，可选：{'、'.join(DOC_TYPES)}")
        seen, comps = set(), []
        for c in self.companies:
            c = DocCompany(code=c.code.strip().upper(), name=c.name.strip())
            k = c.code or c.name
            if k and k not in seen:
                seen.add(k)
                comps.append(c)
        if not comps and (self.company_code.strip() or self.company_name.strip()):
            comps = [DocCompany(code=self.company_code.strip().upper(), name=self.company_name.strip())]
        if len(comps) > MAX_COMPANIES:
            raise ValueError(f"一篇文档最多关联 {MAX_COMPANIES} 家公司")
        self.companies = comps
        self.company_code = comps[0].code if comps else ""
        self.company_name = comps[0].name if comps else ""
        if not (comps or self.industry.strip()):
            raise ValueError("公司和行业至少填一项")
        if self.date:
            try:  # 20261031 这类写法也认，但只存 2026-10-31：归档目录和日期比较都按字符串来
                self.date = dt.date.fromisoformat(self.date).isoformat()
            except ValueError as e:
                raise ValueError(f"日期写成 YYYY-MM-DD：{self.date}") from e
        return self


# ---------------------------------------------------------------- 识别
def guess_date(name: str) -> str:
    pats = [
        r"(20\d{2})[-_.年/ ]?(0[1-9]|1[0-2])[-_.月/ ]?(0[1-9]|[12]\d|3[01])日?",
        r"(20\d{2})[-_.年/](\d{1,2})[-_.月/](\d{1,2})日?",
    ]
    for p in pats:
        for m in re.finditer(p, name):
            try:
                return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
            except ValueError:
                continue
    return ""


def guess_type(name: str, has_company: bool) -> str:
    low = name.lower()
    for words, t in TYPE_WORDS:
        if any(w.lower() in low for w in words):
            if t == "行业报告" and has_company:
                continue
            return t
    return ""


def _code_in(stem: str, code: str, bare: str) -> bool:
    """文件名里是否写了这个代码。港股 4 位代码像年份（2020、1999）时，只认带 HK 后缀或补 0 的写法，
    免得“2020年报”被认成 2020.HK。"""
    if len(bare) < 4 or not bare.isdigit():
        return False
    if code.upper().endswith(".HK"):
        if re.search(rf"(?<!\d)0?{bare}\s*\.?\s*HK", stem, re.IGNORECASE):
            return True
        if re.search(rf"(?<!\d)0{bare}(?!\d)", stem):
            return True
        if 1900 <= int(bare) <= 2099:
            return False
    return re.search(rf"(?<!\d){re.escape(bare)}(?!\d)", stem) is not None


def guess(name: str, master: list[dict] | None) -> dict[str, Any]:
    """master: 标的主数据记录（code, name, sw_l1, company_id）。返回建议的元数据和识别依据。"""
    stem = nfc(Path(name).stem)
    out: dict[str, Any] = {"title": stem, "companies": [], "company_code": "", "company_name": "", "industry": "",
                           "type": "",
                           "date": guess_date(stem), "basis": []}
    if out["date"]:
        out["basis"].append(f"日期 {out['date']} 取自文件名")
    best = None
    found: dict[str, tuple[int, dict, str]] = {}
    for r in master or []:
        nm = (r.get("name") or "").replace(" ", "")
        code = r.get("code") or ""
        bare = code.split(".")[0]
        hit_code = _code_in(stem, code, bare)
        hit_name = len(nm) >= 2 and nm in stem.replace(" ", "")
        if hit_code or hit_name:
            score = (2 if hit_code else 0) + len(nm)
            cid = r.get("company_id") or code
            prev = found.get(cid)
            if prev is None or score > prev[0] or (score == prev[0] and not code.endswith(".HK")):
                found[cid] = (score, r, "代码" if hit_code else "简称")
            # A+H 公司优先 A 股代码
            if best is None or score > best[0] or (score == best[0] and not code.endswith(".HK")):
                best = (score, r, "代码" if hit_code else "简称")
    if best:
        r = best[1]
        out.update(company_code=r.get("code") or "", company_name=(r.get("name") or "").replace(" ", ""),
                   industry=r.get("sw_l1") or "")
        ranked = sorted(found.values(), key=lambda x: -x[0])[:MAX_COMPANIES]
        out["companies"] = [{"code": x[1].get("code") or "", "name": (x[1].get("name") or "").replace(" ", "")}
                            for x in ranked]
        # 第一家放识别得分最高的那家（和 company_code 一致）
        out["companies"].sort(key=lambda c: c["code"] != out["company_code"])
        names = "、".join(f"{c['name']}（{c['code']}）" for c in out["companies"])
        out["basis"].append(f"公司按{best[2]}识别为 {names}")
    if not out["industry"]:
        ind = next((s for s in SW_L1 if s in stem), "")
        if ind:
            out["industry"] = ind
            out["basis"].append(f"行业 {ind} 取自文件名")
    out["type"] = guess_type(stem, bool(best))
    if out["type"]:
        out["basis"].append(f"类型按关键词识别为 {out['type']}")
    return out


# ---------------------------------------------------------------- 索引
def index_path(ws: Path) -> Path:
    return ws / INDEX_FILE


def load_index(ws: Path) -> dict[str, Any]:
    p = index_path(ws)
    if not p.is_file():
        return {"schema_version": 1, "docs": []}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DocError(f"{p} 读取失败：{e}。可以用记事本修正，或删掉它重新导入") from e
    doc.setdefault("docs", [])
    return doc


def save_index(ws: Path, doc: dict[str, Any]) -> None:
    doc["docs"].sort(key=lambda d: (d.get("date") or d.get("imported_at", "")[:10], d["imported_at"]), reverse=True)
    atomic_write_text(index_path(ws), json.dumps(doc, ensure_ascii=False, indent=1))


def list_docs(ws: Path) -> list[dict]:
    out = []
    for d in load_index(ws)["docs"]:
        p = ws / d["path"]
        out.append({**d, "date": _iso_or_raw(d.get("date") or ""), "companies": companies_of(d), "missing": not p.is_file()})
    return out


def _iso_or_raw(date: str) -> str:
    """旧索引里可能存着 20261031：读出来统一成 2026-10-31；认不出的原样给。"""
    try:
        return dt.date.fromisoformat(date).isoformat()
    except ValueError:
        return date


def companies_of(d: dict) -> list[dict]:
    """旧索引只有 company_code / company_name：补成一家公司的清单。"""
    comps = d.get("companies")
    if isinstance(comps, list) and comps:
        return [{"code": c.get("code") or "", "name": c.get("name") or ""} for c in comps if isinstance(c, dict)]
    if d.get("company_code") or d.get("company_name"):
        return [{"code": d.get("company_code") or "", "name": d.get("company_name") or ""}]
    return []


def find(ws: Path, doc_id: str) -> dict:
    for d in load_index(ws)["docs"]:
        if d["id"] == doc_id:
            return d
    raise DocError("没有这份文档")


def by_sha(ws: Path) -> dict[str, dict]:
    return {d["sha256"]: d for d in load_index(ws)["docs"]}


def doc_file(ws: Path, d: dict) -> Path:
    p = (ws / d["path"]).resolve()
    root = (ws / FILES_DIR).resolve()
    try:
        p.relative_to(root)
    except ValueError as e:
        raise DocError("索引里的路径不在工作区 files/ 目录内") from e
    return p


def _safe_name(name: str) -> str:
    name = nfc(Path(name).name)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name or "未命名"


def add(ws: Path, src: Path, original_name: str, sha: str, meta: DocMeta) -> dict:
    """复制原文进 files/ 并登记；同指纹已存在时抛 DocError。"""
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise DocError(f"不支持的文件类型：{ext}（只收 PDF、Word、Markdown）")
    with _lock:
        idx = load_index(ws)
        dup = next((d for d in idx["docs"] if d["sha256"] == sha), None)
        if dup:
            raise DocError(f"重复文件，已在文档库：{dup['title']}")
        month = (meta.date or dt.date.today().isoformat())[:7]
        folder = ws / FILES_DIR / month
        folder.mkdir(parents=True, exist_ok=True)
        name = _safe_name(original_name)
        dst = folder / name
        if dst.exists():
            dst = folder / f"{Path(name).stem}_{sha[:8]}{ext}"
        tmp = dst.with_name(dst.name + ".part")
        shutil.copyfile(src, tmp)
        tmp.replace(dst)
        now = dt.datetime.now().isoformat(timespec="seconds")
        d = {
            "id": sha[:12],
            **meta.model_dump(),
            "filename": dst.name,
            "original_name": nfc(original_name),
            "path": dst.relative_to(ws).as_posix(),
            "ext": ext,
            "size": dst.stat().st_size,
            "sha256": sha,
            "imported_at": now,
            "updated_at": now,
        }
        idx["docs"].append(d)
        save_index(ws, idx)
        return d


def patch(ws: Path, doc_id: str, changes: dict[str, Any]) -> dict:
    """只改给了的几项。读旧值、合并、校验、写回在同一把锁里，两个请求各改一项不会互相盖掉。

    只给 company_code / company_name（不给 companies）时改第一家公司，两项都清空就去掉这一家。
    校验不过抛 pydantic.ValidationError。
    """
    with _lock:
        cur = find(ws, doc_id)
        base = {k: cur[k] for k in DocMeta.model_fields if k in cur}
        if "companies" not in changes:
            comps = companies_of(cur)
            if "company_code" in changes or "company_name" in changes:
                first = comps[0] if comps else {"code": "", "name": ""}
                new = {"code": changes.get("company_code", first["code"]),
                       "name": changes.get("company_name", first["name"])}
                comps = ([new] if any(str(v or "").strip() for v in new.values()) else []) + comps[1:]
            changes = {**changes, "companies": comps}
        # 第一家公司跟着 companies 走，旧字段清空后由校验补上，免得移掉的公司又从旧字段里回来
        meta = DocMeta.model_validate({**base, **changes, "company_code": "", "company_name": ""})
        return update(ws, doc_id, meta)


def update(ws: Path, doc_id: str, meta: DocMeta) -> dict:
    with _lock:
        idx = load_index(ws)
        for d in idx["docs"]:
            if d["id"] == doc_id:
                d.update(meta.model_dump())
                d["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
                save_index(ws, idx)
                return d
    raise DocError("没有这份文档")


def remove(ws: Path, doc_id: str) -> dict:
    """原文移进 files/.trash/，从索引里去掉。原文本来就不在本机时只去掉索引。"""
    with _lock:
        idx = load_index(ws)
        d = next((x for x in idx["docs"] if x["id"] == doc_id), None)
        if not d:
            raise DocError("没有这份文档")
        p = doc_file(ws, d)
        moved = None
        if p.is_file():
            trash = ws / FILES_DIR / TRASH
            trash.mkdir(parents=True, exist_ok=True)
            dst = trash / f"{dt.datetime.now():%Y%m%d_%H%M%S}_{p.name}"
            shutil.move(str(p), dst)
            moved = dst.relative_to(ws).as_posix()
        idx["docs"] = [x for x in idx["docs"] if x["id"] != doc_id]
        save_index(ws, idx)
        return {**d, "trash": moved}


# ---------------------------------------------------------------- 上传暂存
def upload_dir(runtime: Path) -> Path:
    d = runtime / "cache" / "doc_upload"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sweep_uploads(runtime: Path) -> None:
    cut = dt.datetime.now().timestamp() - UPLOAD_TTL.total_seconds()
    for p in upload_dir(runtime).iterdir():
        try:
            if p.stat().st_mtime < cut:
                p.unlink()
        except OSError:
            pass


class UploadWriter:
    """边收边写进暂存区，边写边算 SHA-256，不把整个文件读进内存。

    构造时先查扩展名（不合格的请求不用收完正文就能拒），write() 超过上限时删掉半截文件并报错。
    """

    def __init__(self, runtime: Path, name: str) -> None:
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise DocError(f"不支持的文件类型：{ext or '无扩展名'}（只收 PDF、Word、Markdown）")
        sweep_uploads(runtime)
        self.name, self.ext = nfc(Path(name).name), ext
        self.uid = uuid.uuid4().hex
        self.dir = upload_dir(runtime)
        self.path = self.dir / f"{self.uid}{ext}"
        self._h, self.size = hashlib.sha256(), 0
        self._f = open(self.path, "wb")  # noqa: SIM115

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > MAX_BYTES:
            self.abort()
            raise DocError(f"文件超过 {MAX_BYTES // 1024 // 1024} MB")
        self._h.update(chunk)
        self._f.write(chunk)

    def abort(self) -> None:
        if not self._f.closed:
            self._f.close()
        self.path.unlink(missing_ok=True)

    def finish(self) -> dict:
        self._f.close()
        if self.size == 0:
            self.path.unlink(missing_ok=True)
            raise DocError("空文件")
        info = {"upload_id": self.uid, "name": self.name, "ext": self.ext, "size": self.size,
                "sha256": self._h.hexdigest()}
        atomic_write_text(self.dir / f"{self.uid}.json", json.dumps(info, ensure_ascii=False))
        return info


def save_upload(runtime: Path, name: str, chunks) -> dict:
    """把上传的字节流写进暂存区（同步版本，测试和脚本用）。chunks 是 bytes 的可迭代对象。"""
    w = UploadWriter(runtime, name)
    try:
        for c in chunks:
            w.write(c)
    except BaseException:
        w.abort()
        raise
    return w.finish()


def get_upload(runtime: Path, uid: str) -> tuple[Path, dict]:
    if not re.fullmatch(r"[0-9a-f]{32}", uid or ""):
        raise DocError("暂存编号不合法")
    d = upload_dir(runtime)
    try:
        info = json.loads((d / f"{uid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DocError("暂存文件已过期或不存在，请重新拖入") from e
    p = d / f"{uid}{info['ext']}"
    if not p.is_file():
        raise DocError("暂存文件已过期或不存在，请重新拖入")
    return p, info


def drop_upload(runtime: Path, uid: str) -> None:
    d = upload_dir(runtime)
    for p in d.glob(f"{uid}*"):
        try:
            p.unlink()
        except OSError:
            pass


def for_company(docs: list[dict], keys: set[str], names: set[str]) -> list[dict]:
    keys = {k for k in keys if k}
    names = {n for n in names if n}

    def hit(c: dict) -> bool:
        return bool((c.get("code") and c["code"] in keys) or (not c.get("code") and c.get("name") in names))

    return [d for d in docs if any(hit(c) for c in companies_of(d))]
