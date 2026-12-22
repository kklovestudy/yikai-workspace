"""把文档原文读成纯文本：PDF 按页，Word（.docx）按段落和表格，Markdown 原样。只读，不做 OCR。"""

from __future__ import annotations

import logging
import zipfile
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

from workbench.modules.assistant.scope import AssistantError

MAX_XML = 100 * 1024 * 1024
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read_pages(path: Path) -> list[str]:
    """每页一段文本；Word 和 Markdown 不分页，只有一段。"""
    try:
        return list(_read(str(path), path.stat().st_mtime_ns))
    except OSError as e:
        raise AssistantError("原文打不开（可能没同步到本机，或被其他程序占用）") from e


@lru_cache(maxsize=8)
def _read(path: str, _mtime: int) -> tuple[str, ...]:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".pdf":
        return _pdf(p)
    if ext == ".docx":
        return (_docx(p),)
    if ext == ".md":
        try:
            return (p.read_text(encoding="utf-8-sig"),)
        except UnicodeDecodeError as e:
            raise AssistantError("这份 Markdown 不是 UTF-8 编码，读不了") from e
    raise AssistantError(f"读不了 {ext} 格式，请另存为 .docx 或 PDF 后重新导入")


def _pdf(p: Path) -> tuple[str, ...]:
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)  # 不规范的 PDF 会刷大量警告
    try:
        r = PdfReader(p)
        if r.is_encrypted and not r.decrypt(""):
            raise AssistantError("这份 PDF 有打开密码，读不了")
        return tuple((page.extract_text() or "").strip() for page in r.pages)
    except (AssistantError, OSError):
        raise
    except Exception as e:  # pypdf 对坏文件抛的异常种类很多
        raise AssistantError(f"这份 PDF 解析失败（{type(e).__name__}）") from e


def _docx(p: Path) -> str:
    try:
        with zipfile.ZipFile(p) as z:
            if z.getinfo("word/document.xml").file_size > MAX_XML:
                raise AssistantError("这份 Word 正文过大，读不了")
            root = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
        raise AssistantError("这份 Word 文件损坏或格式不对，读不了") from e
    body = root.find(f"{_W}body")
    return "\n".join(_blocks(body)) if body is not None else ""


def _para(el) -> str:
    out = []
    for n in el.iter():
        if n.tag == f"{_W}t":
            out.append(n.text or "")
        elif n.tag == f"{_W}tab":
            out.append("\t")
        elif n.tag in (f"{_W}br", f"{_W}cr"):
            out.append("\n")
    return "".join(out)


def _blocks(parent) -> list[str]:
    out = []
    for el in parent:
        if el.tag == f"{_W}p":
            out.append(_para(el))
        elif el.tag == f"{_W}tbl":
            for row in el.iter(f"{_W}tr"):
                cells = [" ".join(_para(x) for x in c.iter(f"{_W}p")) for c in row.findall(f"{_W}tc")]
                out.append("| " + " | ".join(cells) + " |")
        elif el.tag == f"{_W}sdt":  # 目录、内容控件
            c = el.find(f"{_W}sdtContent")
            out += _blocks(c) if c is not None else []
    return out
