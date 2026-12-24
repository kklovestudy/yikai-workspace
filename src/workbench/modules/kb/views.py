"""研究知识库的查询视图：评级表（加现价和空间）、公司档案、催化剂、后续验证点、待补清单。

现价：优先取行情取数（技术设计 6.5）的最新收盘，A 股、港股都有；行情里没有的 A 股退回财务数据库
`mkt_snap` 最近一个快照日的收盘价（只读打开、查完关闭、按天缓存）。每行写明价格日期和来源。
空间只在目标价币种与现价币种相同时计算（PRD 数据对象：A+H 公司的空间只按评级所挂代码的现价算，
不跨币种比）；目标价是区间时按中值算。评级日之后有送转、拆股、配股的，
先把目标价折算到现价的口径（target_adj，笔记原值 target_mid 不变）；折算不了的不计算，见 mkt/corp.py。
"""

from __future__ import annotations

import datetime as dt
import json
import math
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from workbench.modules.kb.pipeline import DATA_FILE, META_FILE

_price_cache: dict[tuple[str, str, int], tuple[str | None, dict[str, float], str | None]] = {}
_price_lock = threading.Lock()


class NoKb(Exception):
    pass


@lru_cache(maxsize=16)
def _read(path: str) -> pd.DataFrame:
    return pd.read_parquet(path)


@lru_cache(maxsize=4)
def _read_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


class KbData:
    def __init__(self, store) -> None:
        self.store = store

    def _path(self, ds: str) -> Path | None:
        p = self.store.current_path(ds) if self.store else None
        return p if p and p.is_dir() else None

    def table(self, ds: str) -> pd.DataFrame:
        p = self._path(ds)
        if not p:
            raise NoKb("还没有扫描研究知识库：到任务中心运行「扫描研究知识库」，或在研究知识库页点“扫描”")
        return _read(str(p / DATA_FILE))

    def meta(self) -> dict:
        p = self._path("kb.meta")
        if not p:
            raise NoKb("还没有扫描研究知识库：到任务中心运行「扫描研究知识库」，或在研究知识库页点“扫描”")
        return _read_json(str(p / META_FILE))


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def records(df: pd.DataFrame, cols: list[str] | None = None) -> list[dict]:
    d = df[cols] if cols else df
    return [{k: _clean(v) for k, v in r.items()} for r in d.to_dict("records")]


# ---------------------------------------------------------------- 现价
def latest_close(db_path: Path | None) -> tuple[str | None, dict[str, float], str | None]:
    """返回 (快照日, {代码: 收盘价}, 不可用原因)。"""
    if not db_path:
        return None, {}, "此电脑没有登记财务数据库，A 股现价暂缺"
    try:
        mt = db_path.stat().st_mtime_ns
    except OSError:
        return None, {}, "财务数据库文件不存在"
    key = (str(db_path), dt.date.today().isoformat(), mt)
    with _price_lock:
        if key in _price_cache:
            return _price_cache[key]
    try:
        import duckdb
    except ImportError:
        return None, {}, "工作台没有安装 duckdb"
    try:
        con = duckdb.connect(str(db_path), read_only=True)
    except Exception as e:  # noqa: BLE001  被 wb 占用、版本不兼容时不弹错，现价显示“-”
        return None, {}, f"财务数据库暂不可用（{str(e)[:80]}）"
    try:
        d = con.execute("select max(trade_date) from mkt_snap where item = 'close'").fetchone()[0]
        rows = con.execute(
            "select code, value from mkt_snap where item = 'close' and trade_date = ? "
            "qualify row_number() over (partition by code order by fetched_at desc) = 1",
            [d],
        ).fetchall() if d else []
    except Exception as e:  # noqa: BLE001
        return None, {}, f"查询现价失败（{str(e)[:80]}）"
    finally:
        con.close()
    out = (d.isoformat() if d else None, {c: float(v) for c, v in rows if v is not None}, None)
    with _price_lock:
        _price_cache.clear()
        _price_cache[key] = out
    return out


def price_currency(code: str | None) -> str | None:
    from workbench.modules.mkt.currency import price_currency as pc

    return pc(code)


# ---------------------------------------------------------------- 视图
RATING_COLS = [
    "vault", "folder", "company", "code", "company_id", "matched", "industry", "coverage_level",
    "rating", "rating_raw", "rating_legacy", "target_raw", "target_mid", "target_is_range", "currency",
    "currency_inferred", "rating_date", "last_updated", "days_since_update", "evidence_status",
    "latest_change_date", "latest_change_direction", "latest_change_direction_raw", "latest_change_title",
    "n_changes", "n_catalysts", "n_overdue", "path_profile", "secondary_code",
]


def a_code_of(r: dict) -> str:
    """评级行对应的 A 股代码（财务筛选只有 A 股）：代码本身是 A 股就用它，港股取第二代码里的 A 股。"""
    for c in (r.get("code"), r.get("secondary_code")):
        if c and not str(c).upper().endswith(".HK"):
            return str(c)
    return ""


def coverage_map(data: KbData) -> dict[str, dict]:
    """财务筛选用：{代码: 覆盖摘要}，A 股代码、港股代码、公司 ID 都能查到。同一公司多个库时取有评级的那份。"""
    comp = data.table("kb.company_profile")
    out: dict[str, dict] = {}
    for r in records(comp, [c for c in RATING_COLS if c in comp.columns]):
        brief = {k: r.get(k) for k in ("company", "code", "vault", "coverage_level", "rating", "rating_raw",
                                       "target_raw", "currency", "rating_date", "latest_change_date",
                                       "latest_change_direction", "latest_change_title")}
        for k in {r.get("code"), r.get("secondary_code"), r.get("company_id")}:
            if not k:
                continue
            if k not in out or (not out[k].get("rating") and brief.get("rating")):
                out[k] = brief
    return out


def ratings(data: KbData, db_path: Path | None, only: pd.DataFrame | None = None) -> dict:
    """现价优先取行情取数的最新收盘（A 股、港股都有）；行情里没有的 A 股退回财务数据库快照。
    only：只算这几行（公司档案页只要一家，不必把全库的空间和除权折算都算一遍）。"""
    from workbench.modules.mkt.currency import upside
    from workbench.modules.mkt.views import MktData

    comp = data.table("kb.company_profile") if only is None else only
    md = MktData(data.store)
    mkt, checked = md.latest_closes(), md.corp_checked()
    need_db = any((c or "") and not (c or "").endswith(".HK") and c not in mkt for c in comp["code"].tolist())
    pdate, prices, reason = latest_close(db_path) if need_db else (None, {}, None)
    rows = records(comp, RATING_COLS)
    dates = set()
    for r in rows:
        code = r["code"] or ""
        m = mkt.get(code)
        if m:
            px, r["price_date"], r["price_source"] = m["price"], m["date"], f"行情取数（{m['source']}）"
        elif code in prices:
            px, r["price_date"], r["price_source"] = prices[code], pdate, "财务数据库快照"
        else:
            px, r["price_date"], r["price_source"] = None, None, None
        if r["price_date"]:
            dates.add(r["price_date"])
        r["price"] = px
        r["price_currency"] = price_currency(code) if px is not None else None
        r["target_adj"], r["target_factor"], r["target_blocked"] = r["target_mid"], 1.0, False
        notes = []
        if r["target_mid"] is not None and r["price_date"]:
            adj = md.adjust(code, r["rating_date"] or r["last_updated"] or "", r["price_date"])
            if adj.blocked:
                r["target_adj"], r["target_blocked"] = None, True
                notes = [adj.blocked]
            elif adj.events:
                r["target_adj"], r["target_factor"] = r["target_mid"] / adj.factor, adj.factor
                notes.append(f"目标价 {r['target_mid']:g} 按除权折算为 {r['target_adj']:.2f}：{adj.note}")
            if not adj.blocked and adj.cash:
                notes.append(f"评级日以来每股派现合计 {adj.cash:g} 元（税前），没有从目标价里扣")
            if m and not adj.blocked and checked.get(code, "") < r["price_date"]:
                notes.append(f"除权数据只核对到 {checked[code]}" if code in checked else
                             "除权数据还没有核对过，涨跌停以内的小比例送转可能没有折算")
        r["upside"], r["upside_note"] = upside(r["target_adj"], r["currency"], px, r["price_currency"],
                                               bool(r["target_is_range"]))
        if r["target_blocked"]:
            r["upside_note"] = notes[0]
        elif r["upside"] is not None:
            r["upside_note"] = "；".join([*filter(None, [r["upside_note"]]), *notes])
        if px is None:
            r["upside_note"] = "没有现价：加入自选或扫描覆盖池后运行“行情与汇率取数”"
    if not mkt and not prices and reason:
        reason = reason + "；行情取数也还没有数据"
    elif mkt:
        reason = None
    return {"rows": rows, "price_date": max(dates) if dates else pdate, "price_reason": reason,
            "meta": _meta_brief(data)}


def _meta_brief(data: KbData) -> dict:
    m = data.meta()
    return {k: m.get(k) for k in ("scanned_at", "today", "companies", "changes", "catalysts", "overdue",
                                  "pending_companies", "pending_items", "settings")} | {
        "vaults": [{k: v.get(k) for k in ("lib", "root", "folders", "profiles", "marginals", "error")}
                   for v in m.get("vaults", [])]
    }


def catalysts(data: KbData) -> dict:
    c = data.table("kb.catalysts").copy()
    roots = {v["lib"]: Path(v["root"]).name for v in data.meta().get("vaults", [])}
    c["vault_dir"] = c["vault"].map(roots).fillna("")
    c["_k"] = c["start"].where(c["start"] != "", "9999")
    c = c.sort_values(["_k", "company"]).drop(columns="_k")
    return {"rows": records(c), "meta": _meta_brief(data)}


def followups(data: KbData) -> dict:
    ch = data.table("kb.marginal_change")
    rows = []
    roots = {v["lib"]: Path(v["root"]).name for v in data.meta().get("vaults", [])}
    for r in records(ch, ["vault", "folder", "company", "code", "date", "title", "event_id", "followups_json", "path"]):
        r["vault_dir"] = roots.get(r["vault"], "")
        for i, f in enumerate(json.loads(r.pop("followups_json") or "[]")):
            rows.append({**r, "n": i + 1, "point": f})
    rows.sort(key=lambda x: (x["date"] or "", -x["n"]), reverse=True)
    return {"rows": rows, "meta": _meta_brief(data)}


def pending(data: KbData) -> dict:
    p = data.table("kb.pending")
    m = data.meta()
    return {
        "rows": records(p),
        "no_profile": [{"lib": v["lib"], "folders": v.get("no_profile", [])} for v in m.get("vaults", [])],
        "skipped": [{"lib": v["lib"], "folders": v.get("skipped", [])} for v in m.get("vaults", [])],
        "meta": _meta_brief(data),
    }


def company(data: KbData, code: str, company_id: str | None, db_path: Path | None) -> dict:
    """个股页“研究”标签 / 知识库公司档案。按代码、公司 ID、第二代码匹配，同一公司在多个库时都返回。"""
    code = code.strip().upper()
    comp = data.table("kb.company_profile")
    keys = {code} | ({company_id} if company_id else set())
    hit = comp[comp["code"].isin(keys) | comp["company_id"].isin(keys) | comp["secondary_code"].isin(keys)]
    ch = data.table("kb.marginal_change")
    ch_hit = ch[ch["code"].isin(keys) | ch["company_id"].isin(keys)]
    cat = data.table("kb.catalysts")
    pen = data.table("kb.pending")
    rated = {r["path_profile"] + "|" + r["vault"]: r for r in ratings(data, db_path, hit)["rows"]}
    roots = {v["lib"]: v["root"] for v in data.meta().get("vaults", [])}
    profiles = []
    for r in records(hit):
        k = (r["vault"], r["folder"])
        sections = json.loads(r.pop("sections_json") or "[]")  # 先取出来，不把原文串也带进返回里
        prof = {**r, "sections": sections}
        q = rated.get(r["path_profile"] + "|" + r["vault"]) or {}
        prof.update({x: q.get(x) for x in ("price", "price_currency", "price_date", "price_source", "upside",
                                           "upside_note", "target_adj", "target_factor", "target_blocked")})
        from workbench.modules.mkt.currency import anchor_note

        prof["anchor_note"] = anchor_note(r["code"], code)
        prof["vault_dir"] = Path(roots.get(r["vault"], "")).name
        prof["catalysts"] = records(cat[(cat["vault"] == k[0]) & (cat["folder"] == k[1])])
        prof["pending"] = records(pen[(pen["vault"] == k[0]) & (pen["folder"] == k[1])], ["group", "item", "detail"])
        profiles.append(prof)
    timeline = []
    for r in records(ch_hit):
        r["followups"] = json.loads(r.pop("followups_json") or "[]")
        r["vault_dir"] = Path(roots.get(r["vault"], "")).name
        timeline.append(r)
    timeline.sort(key=lambda x: (x["date"] or "", -x["seq"]), reverse=True)
    orphan = [] if profiles else records(pen[pen["code"].isin(keys)], ["vault", "folder", "group", "item", "detail"])
    return {"code": code, "profiles": profiles, "timeline": timeline, "orphan_pending": orphan,
            "meta": _meta_brief(data)}


def search(data: KbData, q: str, limit: int = 8) -> list[dict]:
    try:
        comp = data.table("kb.company_profile")
    except NoKb:
        return []
    ql = q.strip().upper()
    m = comp[comp["company"].str.contains(q.strip(), regex=False, na=False)
             | comp["code"].fillna("").str.upper().str.startswith(ql)]
    return records(m.head(limit), ["company", "code", "vault", "industry", "rating"])
