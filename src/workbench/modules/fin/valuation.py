"""个股历史 PB 分位（技术设计 4.3、4.5）：只读外部 finance.duckdb，查完立即关闭。

库里能用的 PB 历史（2026-12 实测）：
- `pbroe_pb`：月末 PB，iFinD 补的 1,000 多只从 2010 年起，加上每次行情快照对全市场写的当月一行；
- `mkt_snap` 的 `pb_reported` 只有最近一次快照，没有历史；`market_cap` 有 2018 年起各季末快照；
- `fin_latest` 的 `equity_parent`（归母净资产）从 2018-12-31 起。

所以：月度点数 ≥ 12 的用 `pbroe_pb` 月度序列；否则用季末总市值 ÷ 当时已披露的最新归母净资产
（按法定披露截止日对齐：一季报 4/30、半年报 8/31、三季报 10/31、年报次年 4/30，避免用到未来数据），
口径与 wb 的 PB（总市值 ÷ 最新归母净资产）一致。当前值用 wb 个股主表的 PB（最近一次行情快照）。

分位 = 窗口内（含当前值）≤ 当前值的比例。默认近 5 年，可切全部；样本不足（月度 < 12、季度 < 4）不显示分位。
结果按文件大小和修改时间缓存，库一更新就重读。更新途中打不开时先给上次读到的结果，并在来源里写明。
打开失败又没有上次结果的（被 wb 占用、正在复制、版本过新）不抛错，返回原因给页面显示。
"""

from __future__ import annotations

import datetime as dt
import threading
from pathlib import Path
from typing import Any

MIN_POINTS = {"M": 12, "Q": 4}
_cache: dict[tuple[str, str], tuple[tuple[int, int], dict]] = {}  # (库, 代码) → (文件大小与修改时间, 结果)
_lock = threading.Lock()


def disclosure_deadline(period: dt.date) -> dt.date:
    if period.month == 3:
        return dt.date(period.year, 4, 30)
    if period.month == 6:
        return dt.date(period.year, 8, 31)
    if period.month == 9:
        return dt.date(period.year, 10, 31)
    return dt.date(period.year + 1, 4, 30)


def quarterly_pb(
    mcap: list[tuple[dt.date, float]], equity: list[tuple[dt.date, float]]
) -> list[tuple[dt.date, float]]:
    """季末总市值 ÷ 截至当日已过披露截止日的最新归母净资产。"""
    eq = sorted((disclosure_deadline(p), p, v) for p, v in equity if v is not None)
    out = []
    for d, mv in sorted(mcap):
        if mv is None:
            continue
        avail = [(p, v) for dl, p, v in eq if dl <= d]
        if not avail:
            continue
        _, v = max(avail)
        if v and v > 0:
            out.append((d, mv / v))
    return out


def percentile(values: list[float], current: float) -> float:
    return sum(1 for v in values if v <= current) / len(values)


def summarize(
    series: list[tuple[dt.date, float]],
    freq: str,
    current: float | None,
    current_date: dt.date | None,
    years: int | None,
) -> dict[str, Any]:
    pts = list(series)
    if current is not None and current_date is not None:
        pts = [(d, v) for d, v in pts if d < current_date] + [(current_date, current)]
    if years and pts:
        end = pts[-1][0]
        start = dt.date(end.year - years, end.month, min(end.day, 28))
        pts = [(d, v) for d, v in pts if d > start]
    vals = [v for _, v in pts]
    cur = pts[-1][1] if pts else None
    out: dict[str, Any] = {
        "freq": freq,
        "points": len(pts),
        "start": pts[0][0].isoformat() if pts else None,
        "end": pts[-1][0].isoformat() if pts else None,
        "current": cur,
        "percentile": None,
        "min": min(vals) if vals else None,
        "max": max(vals) if vals else None,
        "median": sorted(vals)[len(vals) // 2] if vals else None,
    }
    if len(pts) >= MIN_POINTS[freq] and cur is not None:
        out["percentile"] = percentile(vals, cur)
    else:
        out["note"] = (
            f"样本不足（{'月度少于 12 个点' if freq == 'M' else '季度少于 4 个点'}），不显示分位"
        )
    return out


def pb_history(
    db_path: Path, code: str, current: float | None = None, current_date: dt.date | None = None
) -> dict[str, Any]:
    """返回 {"ok", "freq", "series": [[date, pb], ...], "windows": {"5y": ..., "all": ...}} 或 {"ok": False, "reason"}。"""
    key = (str(db_path), code)
    try:
        st = db_path.stat()
    except OSError:
        return {"ok": False, "reason": "财务数据库文件不存在"}
    stamp = (st.st_size, st.st_mtime_ns)  # 打开之前取：读的途中又更新了，下次会再读
    with _lock:
        old_stamp, old = _cache.get(key, (None, None))
    if old and old_stamp == stamp:
        return _with_current(old, current, current_date)

    def failed(reason: str) -> dict[str, Any]:
        if not old:
            return {"ok": False, "reason": reason}
        return _with_current({**old, "source": f"{old['source']}；{reason}，这是更新前上次读到的结果"}, current, current_date)

    try:
        import duckdb
    except ImportError:
        return {"ok": False, "reason": "工作台没有安装 duckdb，不能读财务数据库"}
    try:
        con = duckdb.connect(str(db_path), read_only=True)
    except Exception as e:  # noqa: BLE001  被 wb 写锁占用、版本不兼容、文件不完整都不弹错
        msg = str(e)
        if "version" in msg.lower() or "storage" in msg.lower():
            reason = "库文件由较新的 DuckDB 写出，工作台需要升级"
        elif "lock" in msg.lower() or "being used" in msg.lower() or "conflict" in msg.lower():
            reason = "财务数据库正被 wb 使用，稍后重试"
        else:
            reason = f"财务数据库暂不可用，稍后重试（{msg[:120]}）"
        return failed(reason)
    try:
        monthly = con.execute(
            "select month_end, pb from pbroe_pb where code = ? and pb > 0 "
            "qualify row_number() over (partition by month_end order by snap_date desc) = 1 order by month_end",
            [code],
        ).fetchall()
        mcap = con.execute(
            "select trade_date, value from mkt_snap where code = ? and item = 'market_cap' "
            "qualify row_number() over (partition by trade_date order by fetched_at desc) = 1",
            [code],
        ).fetchall()
        equity = con.execute(
            "select period, value from fin_latest where code = ? and item = 'equity_parent'", [code]
        ).fetchall()
    except Exception as e:  # noqa: BLE001
        return failed(f"查询财务数据库失败：{str(e)[:160]}")
    finally:
        con.close()
    if len(monthly) >= MIN_POINTS["M"]:
        freq, series = "M", [(d, float(v)) for d, v in monthly]
        src = "pbroe_pb 月末 PB（iFinD 补数 + 行情快照）"
    else:
        freq = "Q"
        series = quarterly_pb(
            [(d, float(v)) for d, v in mcap if v is not None],
            [(p, float(v)) for p, v in equity if v is not None],
        )
        src = "季末总市值 ÷ 当时已披露的归母净资产（按法定披露截止日对齐）"
    hit = {"ok": True, "code": code, "freq": freq, "source": src, "raw": series}
    with _lock:
        _cache[key] = (stamp, hit)
    return _with_current(hit, current, current_date)


def _with_current(hit: dict, current: float | None, current_date: dt.date | None) -> dict:
    if not hit.get("ok"):
        return hit
    series = hit["raw"]
    freq = hit["freq"]
    if not series and current is None:
        return {"ok": False, "reason": "财务数据库里没有该标的的 PB 历史，只显示当日估值"}
    return {
        "ok": True,
        "code": hit["code"],
        "freq": freq,
        "source": hit["source"],
        "series": [[d.isoformat(), v] for d, v in series],
        "windows": {
            "5y": summarize(series, freq, current, current_date, 5),
            "all": summarize(series, freq, current, current_date, None),
        },
    }
