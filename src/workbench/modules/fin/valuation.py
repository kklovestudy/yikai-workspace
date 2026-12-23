"""个股历史 PB 分位（技术设计 4.3、4.5）：只读外部 finance.duckdb，查完立即关闭。

库里能用的 PB 历史（2026-12 实测）：
- `pbroe_pb`：月末 PB，iFinD 补的 1,000 多只从 2010 年起，加上每次行情快照对全市场写的当月一行；
- `mkt_snap` 的 `pb_reported` 只有最近一次快照，没有历史；`market_cap` 有 2018 年起各季末快照；
- `fin_latest` 的 `equity_parent`（归母净资产）从 2018-12-31 起。

所以：月度点数 ≥ 12 的用 `pbroe_pb` 月度序列；否则用季末总市值 ÷ 当时已披露的最新归母净资产
（按法定披露截止日对齐：一季报 4/30、半年报 8/31、三季报 10/31、年报次年 4/30，避免用到未来数据），
净资产减去其他权益工具，口径与 wb 的 PB 一致；没取过这个科目的报告期用之前最近一次取到的数，
第一次取到之前的报告期，发过的公司不算（不知道当时的余额，不拿后来的顶）。
2026 年 12 月以前的总市值来自 iFinD，A+H、A+B 公司按各地股价分别计价，和 Wind 的“A 股价 × 总股本”不是一个口径：
筹码标的里的 A+H 公司只用 Wind 的；其他公司同一天两个来源差 2% 以上的也只用 Wind 的。当前值用 wb 个股主表的 PB（最近一次行情快照）。

分位 = 窗口内（含当前值）≤ 当前值的比例。默认近 5 年，可切全部；样本不足（月度 < 12、季度 < 4）不显示分位。
结果按文件大小和修改时间缓存，库一更新就重读。更新途中打不开时先给上次读到的结果，并在来源里写明。
打开失败又没有上次结果的（被 wb 占用、正在复制、版本过新）不抛错，返回原因给页面显示。
"""

from __future__ import annotations

import datetime as dt
import statistics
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


def common_equity(equity: list[tuple[dt.date, float]], other: dict[dt.date, float]) -> list[tuple[dt.date, float]]:
    """归母净资产减去其他权益工具。other：取过这个科目的报告期 → 这家公司的数（没发过是 0）。

    第一次取到之前的报告期：那次是 0 的当没发过，照用；不是 0 的不知道当时余额，这一期不要。"""
    days = sorted(other)
    if not days:
        return equity
    out = []
    for p, v in equity:
        known = [d for d in days if d <= p]
        if known:
            out.append((p, v - other[max(known)]))
        elif not other[days[0]]:
            out.append((p, v))
    return out


def same_basis(mcap: list[tuple[dt.date, float, str]], dual: bool = False) -> tuple[list[tuple[dt.date, float]], bool]:
    """每天一个总市值，优先 Wind。A+H 公司（dual），或同一天两个来源差 2% 以上的公司，只留 Wind 的。
    返回（序列，有没有舍弃）。"""
    wind = {d: v for d, v, s in mcap if s == "wind"}
    rest = {d: v for d, v, s in mcap if s != "wind"}
    drop = dual or any(abs(rest[d] / wind[d] - 1) > 0.02 for d in wind.keys() & rest.keys() if wind[d])
    return sorted((wind if drop else {**rest, **wind}).items()), drop and bool(rest)


def percentile(values: list[float], current: float) -> float:
    return sum(1 for v in values if v <= current) / len(values)


def summarize(
    series: list[tuple[dt.date, float]],
    freq: str,
    current: float | None,
    current_date: dt.date | None,
    years: int | None,
    cut: bool = False,
) -> dict[str, Any]:
    """cut：有一段历史因为口径不一致没有采用。这时剩下的点可能全挤在几周里，还要跨满四个季度才给分位。"""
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
        "median": statistics.median(vals) if vals else None,
    }
    if cut and len({(d.year, (d.month - 1) // 3) for d, _ in pts}) < 4:
        out["note"] = "口径不一致的历史没有采用，剩下的不足四个季度，不显示分位"
    elif len(pts) >= MIN_POINTS[freq] and cur is not None:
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
            "select trade_date, value, source from mkt_snap where code = ? and item = 'market_cap' and value is not null "
            "qualify row_number() over (partition by trade_date, source = 'wind' order by fetched_at desc) = 1",
            [code],
        ).fetchall()
        equity = con.execute(
            "select period, value from fin_latest where code = ? and item = 'equity_parent' and value is not null", [code]
        ).fetchall()
        other = con.execute(  # 少于 30 家有数的报告期当作没取过
            "select period, coalesce(max(value) filter (where code = ?), 0) from fin_latest where item = 'other_equity' "
            "and value is not null group by period having count(*) >= 30", [code]
        ).fetchall()
        # A+H 名单来自筹码标的；库里还没有这张表的按“两个来源同一天比”判断
        dual = bool(con.execute("select 1 from information_schema.tables where table_name = 'chip_universe'").fetchone()) and bool(
            con.execute("select 1 from chip_universe where code = ? and code not like '%.HK' and coalesce(hk_code, '') <> ''", [code]).fetchone())
    except Exception as e:  # noqa: BLE001
        return failed(f"查询财务数据库失败：{str(e)[:160]}")
    finally:
        con.close()
    cut = False
    if len(monthly) >= MIN_POINTS["M"]:
        freq, series = "M", [(d, float(v)) for d, v in monthly]
        src = "pbroe_pb 月末 PB（iFinD 补数 + 行情快照）"
    else:
        freq = "Q"
        caps, dropped = same_basis([(d, float(v), s) for d, v, s in mcap], dual)
        reported = [(p, float(v)) for p, v in equity]
        series = quarterly_pb(caps, common_equity(reported, {p: float(v) for p, v in other}))
        src = "季末总市值 ÷ 当时已披露的归母净资产（按法定披露截止日对齐）"
        if dropped:
            src += "；这家公司在 A 股以外也有股票，以前的总市值口径不同，没有采用"
        if len(series) < len(quarterly_pb(caps, reported)):
            src += "；这家公司有永续债等其他权益工具，早期的余额没取过，那一段没有采用"
            cut = True
        cut = cut or dropped
    hit = {"ok": True, "code": code, "freq": freq, "source": src, "raw": series, "cut": cut}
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
            "5y": summarize(series, freq, current, current_date, 5, hit["cut"]),
            "all": summarize(series, freq, current, current_date, None, hit["cut"]),
        },
    }
