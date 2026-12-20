"""文件读写小工具：原子替换写入、YAML 读写、路径规范化。"""

from __future__ import annotations

import os
import re
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any

import yaml


def _replace_with_retry(src: str, dst: Path, attempts: int = 6) -> None:
    """Windows 上目标文件被杀软、云盘客户端或编辑器短暂打开时 os.replace 会报
    PermissionError，退避重试几次（合计约 0.6 秒）再放弃。"""
    delay = 0.02
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or i == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2


def atomic_write_text(path: Path, text: str) -> None:
    """先写同目录临时文件再 os.replace，写到一半断电也不会留下半个文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp, path)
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


_DRIVE_ONLY = re.compile(r"^[A-Za-z]:$")


def user_path(raw: str) -> Path:
    """把用户输入或粘贴的路径整理成 Path：去掉两端空白和引号，展开 ~，
    盘符 "D:" 补成 "D:\\"（Windows 上 "D:" 是“D 盘当前目录”，不是绝对路径）。"""
    s = raw.strip().strip('"').strip("'").strip()
    if _DRIVE_ONLY.match(s):
        s += "\\"
    return Path(nfc(s)).expanduser()


def is_absolute_user_path(p: Path) -> bool:
    """Windows 要求带盘符或 UNC；同时接受 POSIX 绝对路径以便在 Mac / Linux 上使用和测试。"""
    return p.is_absolute() or (os.name != "nt" and str(p).startswith("/"))
