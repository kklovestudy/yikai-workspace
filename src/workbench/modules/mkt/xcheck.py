"""行情源交叉核对：东财、腾讯都是非官方接口，字段随时可能改。每天抽几只，用另一家同一天的数对一遍。

- 每天按日期轮换抽 SIZE 只，几天就把取数范围轮一遍；腾讯实时行情一次请求就够；
- 收盘价：刚存的日线对另一家的收盘；PE-TTM、PB-MRQ：东财对腾讯。只比同一天的，来源相同的不比；
- 个别不符：任务摘要、数据中心、首页提示；一半以上的股票收盘价不符，或者 PE、PB 抽到的全部不符（各至少 3 只）：
  多半是接口变了，停下等人工确认。PE、PB 在财报季本来就可能有几只对不上，所以要全部不符才停。
"""

from __future__ import annotations

import datetime as dt

from workbench.modules.mkt.codes import Sec
from workbench.modules.mkt.sources import Snap

SIZE = 8
PRICE_TOL, RATIO_TOL = 0.002, 0.05  # PE、PB 两家随财报更新的时点可能不同，放宽到 5%
KEEP_DAYS = 90
COLS = ["date", "code", "field", "main", "main_source", "other", "other_source", "diff", "ok"]


def sample(secs: list[Sec], day: dt.date) -> list[Sec]:
    """按日期轮换的固定抽样：同一天重跑抽到同一批。"""
    if len(secs) <= SIZE:
        return list(secs)
    start = day.toordinal() * SIZE % len(secs)
    return [secs[(start + i) % len(secs)] for i in range(SIZE)]


def compare(code: str, bar: tuple[str, float, str] | None, em: Snap | None, tx: Snap | None, day: str) -> list[dict]:
    """bar 是最新日线 (日期, 收盘, 来源)；em、tx 是东财、腾讯的实时快照；day 是应取数日。"""
    out = []

    def add(field: str, a: float | None, sa: str, b: float | None, sb: str, tol: float) -> None:
        if a and b and a > 0 and b > 0:
            diff = b / a - 1
            out.append({"date": day, "code": code, "field": field, "main": a, "main_source": sa, "other": b,
                        "other_source": sb, "diff": diff, "ok": abs(diff) <= tol or (field == "收盘价" and abs(b - a) < 0.006)})

    em, tx = (s if s and s.date == day else None for s in (em, tx))
    if bar and bar[0] == day:
        other = em if bar[2] == "tencent" else tx
        if other:
            add("收盘价", bar[1], bar[2], other.price, other.source, PRICE_TOL)
    if em and tx:
        add("PE-TTM", em.pe_ttm, em.source, tx.pe_ttm, tx.source, RATIO_TOL)
        add("PB-MRQ", em.pb_mrq, em.source, tx.pb_mrq, tx.source, RATIO_TOL)
    return out


def verdict(rows: list[dict]) -> dict:
    """{level: ok / warn / stop / none, codes, bad: [行], text}。"""
    codes, bad = {r["code"] for r in rows}, [r for r in rows if not r["ok"]]
    broken = False
    for name, share in (("收盘价", 0.5), ("PE-TTM", 1.0), ("PB-MRQ", 1.0)):  # 不符达到这个比例算接口变了
        mine = [r for r in rows if r["field"] == name]
        n = sum(not r["ok"] for r in mine)
        broken = broken or (n >= 3 and n >= share * len(mine))
    level = "none" if not rows else "stop" if broken else "warn" if bad else "ok"
    text = "没有可比的数据" if not rows else f"抽查 {len(codes)} 只，两家来源一致" if not bad else (
        f"抽查 {len(codes)} 只，{len({r['code'] for r in bad})} 只两家来源对不上：" + "；".join(
            f"{r['code']} {r['field']} {r['main_source']} {r['main']:g}、{r['other_source']} {r['other']:g}" for r in bad[:6]))
    return {"level": level, "codes": len(codes), "bad": bad, "text": text}
