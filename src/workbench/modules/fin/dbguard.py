"""防旧财务库覆盖新库（PRD 9，技术设计 4.3）。

工作区 config/state.yaml 的 finance_db 记下上次看到的库：库内最新的报告期、行情日、一致预期日期，
文件大小、快速指纹（首尾各 1 MB 的 SHA-256）、电脑名和时间。每次检查时：

- 三个日期里任何一个比记录的早 → 提醒“手上的库比上次看到的旧”，记录不动。只看报告期不够：
  11 月到次年 3 月报告期一直停在三季报，这几个月的旧库看不出来；
- 都不早再比指纹，只用来判断是不是同一份文件（不同就更新记录，不报警）；
- 任一日期更新或第一次看到 → 更新记录。旧版本留下的记录没有后两个日期，不比，补记上。
不看修改时间判断新旧（跨机复制经常改掉它），修改时间只用作本进程里的缓存键，避免每次重算指纹。
用户确认“以手上这份为准”后（accept），把记录改成当前这份。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import socket
import threading
from pathlib import Path
from typing import Any

import yaml

from workbench.utils.fileio import atomic_write_text

STATE_FILE = Path("config") / "state.yaml"
CHUNK = 1024 * 1024
DATES = {"latest_period": "报告期", "latest_mkt": "行情日", "latest_cons": "一致预期日期"}
_cache: dict[tuple[str, int, int], dict] = {}
_lock = threading.Lock()


def fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    size = path.stat().st_size
    with open(path, "rb") as f:
        h.update(f.read(CHUNK))
        if size > CHUNK:
            f.seek(max(CHUNK, size - CHUNK))
            h.update(f.read(CHUNK))
    h.update(str(size).encode())
    return h.hexdigest()[:32]


def _iso(v: Any) -> str | None:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v)[:10] if v else None)


def latest_dates(path: Path) -> tuple[dict[str, str | None], str | None]:
    """库内三个最新日期；打不开或读不出报告期时返回 (全空, 原因)。没有行情或预期表的，那一项为空。"""
    out: dict[str, str | None] = dict.fromkeys(DATES)
    try:
        import duckdb
    except ImportError:
        return out, "工作台没有安装 duckdb"
    try:
        con = duckdb.connect(str(path), read_only=True)
    except Exception as e:  # noqa: BLE001
        return out, f"财务数据库暂时打不开（{str(e)[:80]}）"
    try:
        row = con.execute("select max(period) from fin_latest").fetchone()
        out["latest_period"] = _iso(row[0] if row else None)
        for key, sql in (("latest_mkt", "select max(trade_date) from mkt_snap"),
                         ("latest_cons", "select max(asof_date) from cons_snap")):
            try:
                row = con.execute(sql).fetchone()
            except duckdb.CatalogException:
                continue
            out[key] = _iso(row[0] if row else None)
    except Exception as e:  # noqa: BLE001
        return dict.fromkeys(DATES), f"读不出库内最新报告期（{str(e)[:80]}）"
    finally:
        con.close()
    return out, None


def observe(path: Path) -> dict[str, Any]:
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    with _lock:
        if key in _cache:
            return dict(_cache[key])
    dates, err = latest_dates(path)
    try:
        fp = fingerprint(path)
    except OSError as e:  # Windows 上别的程序占着库时，连文件都读不了
        fp, dates = "", dict.fromkeys(DATES)
        err = err or f"财务数据库暂时打不开（{str(e)[:80]}）"
    cur = {**dates, "size": st.st_size, "fingerprint": fp, "error": err}
    if err is None:  # 失败多半是一时的，缓存下来会到重启前都读不出
        with _lock:
            _cache[key] = cur
    return dict(cur)


def load_state(ws: Path) -> dict:
    p = ws / STATE_FILE
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _save(ws: Path, record: dict) -> None:
    doc = load_state(ws)
    doc["finance_db"] = record
    (ws / "config").mkdir(parents=True, exist_ok=True)
    atomic_write_text(ws / STATE_FILE, yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))


def _record(cur: dict) -> dict:
    return {**{k: cur[k] for k in DATES}, "size": cur["size"], "fingerprint": cur["fingerprint"],
            "host": socket.gethostname(), "seen_at": dt.datetime.now().isoformat(timespec="seconds")}


def older_date(cur: dict, rec: dict | None) -> str | None:
    """手上的库哪个日期比记录的早（DATES 的键），都不早返回 None。"""
    return next((k for k in DATES if rec and rec.get(k) and (cur.get(k) or "") < rec[k]), None)


def check(ws: Path, db: Path | None) -> dict[str, Any]:
    """返回 {status: ok / older / unknown / none, current, recorded, message}。"""
    if not db:
        return {"status": "none", "message": "此电脑没有登记财务数据库"}
    if not db.is_file():
        return {"status": "unknown", "message": "财务数据库文件不存在"}
    cur = observe(db)
    rec = load_state(ws).get("finance_db") or None
    out: dict[str, Any] = {"current": cur, "recorded": rec, "status": "ok", "message": ""}
    if not cur["latest_period"]:
        out.update(status="unknown", message=cur["error"] or "读不出库内最新报告期，无法判断新旧")
        return out
    k = older_date(cur, rec)
    if rec and k:
        out.update(status="older", message=(
            f"手上的财务数据库比上次看到的旧：库内最新{DATES[k]} {cur[k] or '没有'}，"
            f"上次在 {rec.get('host') or '另一台电脑'}（{(rec.get('seen_at') or '')[:16].replace('T', ' ')}）"
            f"看到的是 {rec[k]}。可能复制时用旧库覆盖了新库"))
        return out
    same = rec and all(rec.get(k) == cur[k] for k in (*DATES, "fingerprint"))
    if not same:
        _save(ws, _record(cur))
        out["recorded"] = _record(cur)
    return out


def accept(ws: Path, db: Path) -> dict[str, Any]:
    """用户确认以手上这份为准：把记录改成当前这份。"""
    cur = observe(db)
    if cur["error"]:  # 读不出就不改记录，免得把比较用的日期清空
        return {"status": "unknown", "current": cur, "recorded": load_state(ws).get("finance_db") or None,
                "message": cur["error"]}
    rec = _record(cur)
    _save(ws, rec)
    return {"status": "ok", "current": cur, "recorded": rec, "message": ""}
