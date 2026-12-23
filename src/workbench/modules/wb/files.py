"""更新财务数据时的文件处理：在副本上算，全部成功后才替换原文件。

原文件只在最后一步被替换，每个文件都是同目录改名，所以任何时刻看到的数据库不是旧的就是新的，不会是写了一半的。
替换前先备份并写 journal.json；中途失败或断电，按 journal 恢复。恢复前核对文件还是不是这次写的那份，
被别的程序改过就停下，不覆盖。

目录都在数据库旁边：网页更新/进行中/<运行 ID>/ 是副本，用完删掉；网页更新/备份/<运行 ID>/ 留最近两份。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from workbench.utils.fileio import atomic_write_text

BASE = "网页更新"
JOURNAL = "journal.json"
KEEP_BACKUPS = 2
Sig = list[int] | None  # [大小, 修改时间]；None 表示文件不存在


class RecoveryError(Exception):
    pass


@dataclass(frozen=True)
class Item:
    dst: Path
    src: Path | None  # None 表示删掉原文件（先备份）


def signature(p: Path) -> Sig:
    try:
        st = p.stat()
    except FileNotFoundError:
        return None
    return [st.st_size, st.st_mtime_ns]


def base_dir(db: Path) -> Path:
    return db.parent / BASE


def wal_of(db: Path) -> Path:
    return db.with_name(db.name + ".wal")


def copy_stable(src: Path, dst: Path) -> Sig:
    """复制，并确认复制期间原文件没有变。返回原文件的签名。"""
    before = signature(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if before is None or signature(src) != before:
        raise RuntimeError(f"复制 {src.name} 时它正在被修改，请稍后重试")
    return before


def _replace(src: Path, dst: Path, wait: float) -> None:
    """Windows 上别的程序开着目标文件时不能替换，等它关闭。"""
    end = time.monotonic() + wait
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.2)


def _unlink(p: Path, wait: float) -> None:
    end = time.monotonic() + wait
    while True:
        try:
            p.unlink(missing_ok=True)
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.2)


def _tmp(dst: Path) -> Path:
    return dst.with_name(f".{dst.name}.网页更新.tmp")


def _save(folder: Path, doc: dict) -> None:
    atomic_write_text(folder / JOURNAL, json.dumps(doc, ensure_ascii=False, indent=2))


def replace(src: Path, dst: Path, wait: float) -> None:
    """把一个文件写到 dst：先复制到同目录，再改名换掉；dst 被别的程序开着时等一会儿。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp(dst)
    try:
        shutil.copyfile(src, tmp)
        _replace(tmp, dst, wait)
    finally:
        tmp.unlink(missing_ok=True)


def publish(items: list[Item], backup: Path, wait: float = 60.0) -> None:
    """备份 → 写 journal → 逐个替换。失败时恢复成替换前的样子，再把原异常抛出去。"""
    backup.mkdir(parents=True)
    rows: list[dict] = []
    try:
        try:
            _save(backup, {"state": "preparing", "items": []})  # 进程在备份途中被结束，靠它认出这个目录
            for i, it in enumerate(items):
                old = signature(it.dst)
                name = f"{i:02d}_{it.dst.name}" if old else None
                if name:
                    copy_stable(it.dst, backup / name)
                new: Sig = None
                if it.src:
                    it.dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(it.src), str(_tmp(it.dst)))
                    new = signature(_tmp(it.dst))
                rows.append({"dst": str(it.dst), "backup": name, "old": old, "new": new})
            doc = {"state": "publishing", "items": rows}
            _save(backup, doc)
        except BaseException:
            shutil.rmtree(backup, ignore_errors=True)  # 原文件还一个都没动，这份不完整的备份没有用
            raise
        try:
            for it in items:
                if it.src:
                    _replace(_tmp(it.dst), it.dst, wait)
                else:
                    _unlink(it.dst, wait)
        except BaseException:
            _restore(backup, doc, wait)
            raise
        doc["state"] = "done"
        _save(backup, doc)
    finally:
        for it in items:
            try:
                _tmp(it.dst).unlink(missing_ok=True)
            except OSError:
                pass


def _restore(folder: Path, doc: dict, wait: float) -> None:
    known: dict[str, list[Sig]] = {}  # 同一个文件可能先删后写，两步的样子都算认得
    for r in doc["items"]:
        known.setdefault(r["dst"], [None]).extend([r["old"], r["new"]])
    changed = [d for d, sigs in known.items() if signature(Path(d)) not in sigs]
    if changed:
        raise RecoveryError(
            f"上次更新中断后，{'、'.join(Path(c).name for c in changed)} 又被别的程序改过，没有自动恢复。"
            f"更新前的备份在 {folder}"
        )
    for r in reversed(doc["items"]):
        dst = Path(r["dst"])
        if signature(dst) == r["old"]:
            continue
        if r["backup"]:
            tmp = _tmp(dst)
            shutil.copy2(folder / r["backup"], tmp)
            _replace(tmp, dst, wait)
        else:
            _unlink(dst, wait)
    doc["state"] = "restored"
    _save(folder, doc)


def recover(db: Path, log: Callable[[str], None], wait: float = 10.0) -> bool:
    """上次替换到一半断电或被强行结束时，恢复成更新前的样子。返回有没有恢复过。"""
    done = False
    for f in sorted((base_dir(db) / "备份").glob(f"*/{JOURNAL}")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        if doc.get("state") != "publishing":
            continue
        final = {r["dst"]: r["new"] for r in doc["items"]}
        if all(signature(Path(d)) == sig for d, sig in final.items()):
            doc["state"] = "done"  # 其实已经全部替换完，只差最后记一笔
            _save(f.parent, doc)
            continue
        _restore(f.parent, doc, wait)
        log(f"上次更新在替换文件时中断，已用备份恢复：{f.parent}")
        done = True
    return done


def prune(db: Path) -> None:
    """只留最近两份备份，备份到一半的直接删掉。只删带 journal 的，不碰别的文件夹。"""
    found = []
    for f in sorted((base_dir(db) / "备份").glob(f"*/{JOURNAL}")):
        try:
            state = json.loads(f.read_text(encoding="utf-8")).get("state")
        except (OSError, ValueError):
            continue
        if state == "preparing":
            shutil.rmtree(f.parent, ignore_errors=True)
        elif state in ("done", "restored"):
            found.append(f.parent)
    for d in found[:-KEEP_BACKUPS]:
        shutil.rmtree(d, ignore_errors=True)


def need_space(folder: Path, need: int) -> str | None:
    free = shutil.disk_usage(folder).free
    if free >= need:
        return None
    return f"{folder} 所在磁盘只剩 {free / 1e9:.1f} GB，这一步需要约 {need / 1e9:.1f} GB"
