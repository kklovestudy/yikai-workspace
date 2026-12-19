"""文件读写小工具：原子替换写入、YAML 读写、路径规范化。"""

from __future__ import annotations

import os
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

import yaml


def atomic_write_text(path: Path, text: str) -> None:
    """先写同目录临时文件再 os.replace，写到一半断电也不会留下半个文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_yaml(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise TypeError(f"{path} 的内容不是键值结构")
    return data


def write_yaml(path: Path, data: dict[str, Any], header: str = "") -> None:
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    atomic_write_text(path, header + body)


def nfc(s: str) -> str:
    """文件名和路径统一做 Unicode NFC 规范化，Windows / Mac / UOS 之间互认。"""
    return unicodedata.normalize("NFC", s)


def to_posix(rel: str) -> str:
    """工作区里保存的相对路径一律用 / 分隔。"""
    return nfc(rel.replace("\\", "/"))
