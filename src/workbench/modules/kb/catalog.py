"""知识库编目（技术设计 6.4，PRD 5“Obsidian 库编目”）：扫描各库根第一层的公司目录，只读
`公司主页.md` 和 `边际变化.md`，产出公司档案、边际变化、催化剂、待补清单四张表和一份扫描摘要。

- 只看库根第一层；硬排除 99_系统、90_模板、00_收件箱、行业_*、主题_* 和隐藏目录，排除清单可在
  工作区配置 kb.exclude 里增补；第一层目录名不是 `公司名_代码`、又不在排除清单里的，记入“已跳过目录”。
- 文件夹名和文件名先做 NFC 规范化再匹配（Mac 上中文文件名默认是 NFD）。
- 增量：按 路径 + 大小 + 修改时间 比对解析缓存，只重新解析变化的文件；全量重扫忽略缓存。
- 待补清单只看覆盖档位在 pending_levels 里的公司（默认 L1；没写 coverage_level 的存量主页按 L1）。
  没有公司主页、但有边际变化的目录归入“待确认（缺主页）”；两个文件都没有的目录按规范是 L2/L3，
  只在摘要里计数，不报待补。
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from workbench.modules.kb.parse import (
    CURRENCIES,
    RATINGS,
    infer_currency,
    is_overdue,
    iso_date,
    nfc,
    normalize_code,
    parse_folder,
    parse_marginal,
    parse_profile,
    parse_target,
    strip_md,
    text_value,
)

PROFILE_FILE = "公司主页.md"
MARGINAL_FILE = "边际变化.md"
DEFAULT_EXCLUDE = ("99_系统", "90_模板", "00_收件箱", "行业_*", "主题_*", ".*")
PARSER_VERSION = 5  # 解析规则变了就加一，旧缓存作废

GROUP_L1 = "L1 待补"
GROUP_NO_PROFILE = "待确认（缺主页）"
GROUP_DUP = "同一公司在多个库"


@dataclass
class KbSettings:
    exclude: list[str] = field(default_factory=list)  # 追加在默认排除清单之后
    stale_days: int = 90
    pending_levels: list[str] = field(default_factory=lambda: ["L1"])


@dataclass
class Vault:
    lib: str  # 工作区里的逻辑名去掉 obsidian: 前缀
    root: Path


@dataclass
class CatalogResult:
    companies: pd.DataFrame
    changes: pd.DataFrame
    catalysts: pd.DataFrame
    pending: pd.DataFrame
    summary: dict[str, Any]
    cache: dict[str, Any]
    parsed: int = 0
    reused: int = 0
    files: list[dict] = field(default_factory=list)  # 读过的笔记文件和它们的大小、修改时间


# ---------------------------------------------------------------- 目录
def _excluded(name: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def list_company_dirs(root: Path, extra_exclude: list[str] | None = None) -> tuple[list[tuple[str, Path]], list[str]]:
    """库根第一层：返回 ([(NFC 目录名, 路径)], 已跳过的目录名)。不进入更深层。"""
    patterns = [*DEFAULT_EXCLUDE, *(extra_exclude or [])]
    dirs: list[tuple[str, Path]] = []
    skipped: list[str] = []
    with os.scandir(root) as it:
        entries = sorted(it, key=lambda e: nfc(e.name))
    for e in entries:
        try:
            if not e.is_dir():
                continue
        except OSError:
            continue
        name = nfc(e.name)
        if _excluded(name, patterns):
            continue
        if parse_folder(name):
            dirs.append((name, Path(e.path)))
        else:
            skipped.append(name)
    return dirs, skipped


def _find(folder: Path, target: str) -> Path | None:
    """在公司目录里按 NFC 规范化后的文件名找固定文件。"""
    p = folder / target
    if p.is_file():
        return p
    try:
        for e in os.scandir(folder):
            if nfc(e.name) == target and e.is_file():
                return Path(e.path)
    except OSError:
        return None
    return None


def _rel(p: Path | None, root: Path) -> str:
    return p.relative_to(root).as_posix() if p else ""


def _stat(p: Path) -> tuple[int, int]:
    st = p.stat()
    return st.st_size, st.st_mtime_ns


def fingerprint(vaults: list[Vault], settings: KbSettings) -> str:
    """只看文件元信息的轻量指纹：第一层目录 + 两类文件的大小和修改时间。定时比对用它判断要不要重扫。"""
    h = hashlib.sha1()
    h.update(f"v{PARSER_VERSION}|{settings.stale_days}|{','.join(settings.exclude)}|{','.join(settings.pending_levels)}".encode())
    for v in sorted(vaults, key=lambda x: x.lib):
        h.update(f"#{v.lib}|{v.root}".encode())
        try:
            dirs, skipped = list_company_dirs(v.root, settings.exclude)
        except OSError as e:
            h.update(f"!{e}".encode())
            continue
        h.update(("|".join(skipped)).encode())
        for name, path in dirs:
            h.update(f"/{name}".encode())
            for fn in (PROFILE_FILE, MARGINAL_FILE):
                f = _find(path, fn)
                if f:
                    try:
                        size, mt = _stat(f)
                        h.update(f"{fn}:{size}:{mt}".encode())
                    except OSError:
                        h.update(f"{fn}:?".encode())
    h.update(dt.date.today().isoformat().encode())  # 过期判断按天变化
    return h.hexdigest()


# ---------------------------------------------------------------- 解析（带缓存）
def _parse_cached(path: Path, kind: str, cache: dict[str, Any], new_cache: dict[str, Any], counter: list[int]) -> dict[str, Any]:
    key = f"{kind}|{path}"
    size, mt = _stat(path)
    hit = cache.get(key)
    if hit and hit.get("size") == size and hit.get("mtime_ns") == mt and hit.get("v") == PARSER_VERSION:
        new_cache[key] = hit
        counter[1] += 1
        return hit["data"]
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if kind == "profile":
        p = parse_profile(text)
        data = {"attrs": {k: text_value(v) if not isinstance(v, (dt.date, dt.datetime)) else v.isoformat()
                          for k, v in p.attrs.items() if k != "tags"},
                "sections": p.sections, "catalysts": p.catalysts,
                "issues": [asdict(i) for i in p.issues], "is_company": p.is_company}
    else:
        attrs, entries, issues = parse_marginal(text)
        data = {"attrs": {k: text_value(v) for k, v in attrs.items() if k != "tags"},
                "entries": entries, "issues": [asdict(i) for i in issues]}
    new_cache[key] = {"size": size, "mtime_ns": mt, "v": PARSER_VERSION, "data": data}
    counter[0] += 1
    return data


# ---------------------------------------------------------------- 主流程
def scan(
    vaults: list[Vault],
    settings: KbSettings,
    master: pd.DataFrame | None,
    cache: dict[str, Any] | None = None,
    today: dt.date | None = None,
    log: Callable[[str, str], None] | None = None,
    check_cancel: Callable[[], None] | None = None,
) -> CatalogResult:
    today = today or dt.date.today()
    log = log or (lambda _m, _l="info": None)
    cache = cache or {}
    new_cache: dict[str, Any] = {}
    counter = [0, 0]  # 解析、沿用缓存
    codes: set[str] = set(master["code"]) if master is not None and len(master) else set()
    by_code = master.set_index("code") if master is not None and len(master) else None

    companies: list[dict] = []
    changes: list[dict] = []
    catalysts: list[dict] = []
    pending: list[dict] = []
    vault_summ: list[dict] = []
    files: list[dict] = []

    def add_pending(rec: dict, group: str, item: str, detail: str = "") -> None:
        pending.append({
            "vault": rec["vault"], "folder": rec["folder"], "company": rec.get("company") or "",
            "code": rec.get("code") or "", "group": group, "item": item, "detail": detail,
            "path": rec.get("path_profile") or rec.get("path_marginal") or rec["folder"],
        })

    def company_id(code: str | None) -> tuple[str | None, str | None]:
        if code and by_code is not None and code in by_code.index:
            r = by_code.loc[code]
            return str(r["company_id"]), str(r["name"])
        return None, None

    for v in vaults:
        vs = {"lib": v.lib, "root": str(v.root), "folders": 0, "profiles": 0, "marginals": 0,
              "no_profile": [], "skipped": [], "error": None}
        vault_summ.append(vs)
        if not v.root.is_dir():
            vs["error"] = "库根目录不存在或不可访问"
            log(f"[{v.lib}] 库根目录不存在：{v.root}", "warn")
            continue
        try:
            dirs, skipped = list_company_dirs(v.root, settings.exclude)
        except OSError as e:
            vs["error"] = f"列目录失败：{e.strerror or e}"
            log(f"[{v.lib}] 列目录失败：{e}", "warn")
            continue
        vs["skipped"] = skipped
        vs["folders"] = len(dirs)
        for name, folder in dirs:
            if check_cancel:
                check_cancel()
            fname, fcode_raw = parse_folder(name) or (name, "")
            fcode = normalize_code(fcode_raw, codes)
            pf, mf = _find(folder, PROFILE_FILE), _find(folder, MARGINAL_FILE)
            base = {"vault": v.lib, "folder": name, "company": fname, "code": fcode,
                    "path_profile": _rel(pf, v.root), "path_marginal": _rel(mf, v.root)}
            for kind, f in (("公司主页", pf), ("边际变化", mf)):
                if f:
                    try:
                        size, mt = _stat(f)
                    except OSError:
                        continue
                    files.append({"vault": v.lib, "folder": name, "company": fname, "code": fcode or "",
                                  "kind": kind, "path": _rel(f, v.root), "size": size, "mtime_ns": mt})
            try:
                prof = _parse_cached(pf, "profile", cache, new_cache, counter) if pf else None
                marg = _parse_cached(mf, "marginal", cache, new_cache, counter) if mf else None
            except OSError as e:
                add_pending(base, GROUP_L1, "文件读不出", f"{e.strerror or e}")
                continue
            if marg:
                vs["marginals"] += 1
            if not prof:
                if marg:
                    cid, _ = company_id(fcode)
                    rec = {**base, "company_id": cid}
                    add_pending(rec, GROUP_NO_PROFILE, "有边际变化但没有公司主页",
                                "缺主页无法判断覆盖档位；确认是 L1 就补公司主页，否则移走边际变化")
                    _collect_changes(changes, rec, marg, has_profile=False)
                else:
                    vs["no_profile"].append(name)
                continue
            if not prof["is_company"]:
                for i in prof["issues"]:
                    add_pending(base, GROUP_L1, i["item"], i["detail"])
                continue
            vs["profiles"] += 1
            rec = _company_record(base, prof, marg, fcode, codes, today)
            rec["company_id"], master_name = company_id(rec["code"])
            if not rec["company_id"] and rec["secondary_code"]:
                rec["company_id"], master_name = company_id(rec["secondary_code"])
            rec["matched"] = rec["company_id"] is not None
            rec["master_name"] = master_name or ""
            companies.append(rec)
            _collect_changes(changes, rec, marg, has_profile=True)
            for c in prof["catalysts"]:
                overdue = is_overdue(c["due"], c["status"], today)
                catalysts.append({
                    "vault": v.lib, "folder": name, "company": rec["company"], "code": rec["code"] or "",
                    "company_id": rec["company_id"] or "", "event": c["event"], "date_raw": c["date_raw"],
                    "start": c["start"] or "", "due": c["due"] or "", "type": c["type"], "status": c["status"],
                    "overdue": overdue, "path": rec["path_profile"],
                })
            rec["n_catalysts"] = len(prof["catalysts"])
            rec["n_overdue"] = sum(1 for c in catalysts if c["path"] == rec["path_profile"] and c["vault"] == v.lib and c["overdue"])
            if rec["coverage_level"] in settings.pending_levels:
                for item, detail in _company_issues(rec, prof, marg, fcode, settings, today):
                    add_pending(rec, GROUP_L1, item, detail)

    # 同一公司在多个库：按公司 ID（对不上主数据时按代码）
    seen: dict[str, set[str]] = {}
    for r in companies:
        k = r["company_id"] or r["code"] or r["folder"]
        seen.setdefault(k, set()).add(r["vault"])
    for r in companies:
        k = r["company_id"] or r["code"] or r["folder"]
        if len(seen[k]) > 1:
            add_pending(r, GROUP_DUP, "同一公司在多个库", "、".join(sorted(seen[k])))

    comp_df = pd.DataFrame(companies, columns=COMPANY_COLUMNS)
    chg_df = pd.DataFrame(changes, columns=CHANGE_COLUMNS)
    cat_df = pd.DataFrame(catalysts, columns=CATALYST_COLUMNS)
    pen_df = pd.DataFrame(pending, columns=PENDING_COLUMNS)
    summary = {
        "scanned_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "settings": asdict(settings),
        "vaults": vault_summ,
        **counts(comp_df, chg_df, cat_df, pen_df),
        "parsed": counter[0],
        "reused": counter[1],
    }
    return CatalogResult(comp_df, chg_df, cat_df, pen_df, summary, new_cache, counter[0], counter[1], files)


def counts(comp: pd.DataFrame, chg: pd.DataFrame, cat: pd.DataFrame, pen: pd.DataFrame) -> dict[str, int]:
    return {
        "companies": len(comp),
        "changes": len(chg),
        "catalysts": len(cat),
        "overdue": int(cat["overdue"].sum()) if len(cat) else 0,
        "pending_companies": int(pen[["vault", "folder"]].drop_duplicates().shape[0]) if len(pen) else 0,
        "pending_items": len(pen),
    }


COMPANY_COLUMNS = [
    "vault", "folder", "company", "master_name", "code", "ticker_raw", "folder_code", "secondary_code",
    "company_id", "matched", "industry", "coverage_level", "coverage_level_raw", "rating", "rating_raw",
    "rating_legacy", "target_raw", "target_low", "target_high", "target_mid", "target_is_range",
    "currency", "currency_inferred", "rating_date", "last_updated", "days_since_update", "evidence_status",
    "sections_json", "path_profile", "path_marginal", "n_changes", "latest_change_date",
    "latest_change_direction", "latest_change_direction_raw", "latest_change_title",
    "n_catalysts", "n_overdue",
]
CHANGE_COLUMNS = [
    "vault", "folder", "company", "code", "company_id", "has_profile", "event_id", "date", "seq", "title",
    "heading", "event", "direction", "direction_raw", "evidence", "revision", "followup",
    "followups_json", "format", "path",
]
CATALYST_COLUMNS = [
    "vault", "folder", "company", "code", "company_id", "event", "date_raw", "start", "due", "type",
    "status", "overdue", "path",
]
PENDING_COLUMNS = ["vault", "folder", "company", "code", "group", "item", "detail", "path"]


def _company_record(base: dict, prof: dict, marg: dict | None, fcode: str | None, codes: set[str], today: dt.date) -> dict:
    a = prof["attrs"]
    ticker_raw = a.get("ticker", "")
    tcode = normalize_code(ticker_raw, codes) if ticker_raw else None
    code = tcode or fcode
    tp = parse_target(a.get("target_price"))
    cur_raw = a.get("currency", "").upper()
    currency = cur_raw if cur_raw in CURRENCIES else (infer_currency(code) if tp["raw"] else cur_raw or infer_currency(code))
    last, _ = iso_date(a.get("last_updated"))
    rdate, _ = iso_date(a.get("rating_date"))
    level_raw = a.get("coverage_level", "")
    rating_raw = a.get("Stock Rating", "")
    entries = (marg or {}).get("entries") or []
    dated = [e for e in entries if e.get("date")]
    latest = max(dated, key=lambda e: e["date"]) if dated else (entries[0] if entries else None)
    return {
        **base,
        "company": a.get("company") or base["company"],
        "code": code,
        "ticker_raw": ticker_raw,
        "folder_code": fcode or "",
        "secondary_code": normalize_code(a.get("secondary_ticker", ""), codes) or "" if a.get("secondary_ticker") else "",
        "industry": a.get("industry", ""),
        "coverage_level": (level_raw or "L1").upper(),
        "coverage_level_raw": level_raw,
        "rating": rating_raw if rating_raw in RATINGS else "",
        "rating_raw": rating_raw,
        "rating_legacy": a.get("coverage_status", ""),
        "target_raw": tp["raw"],
        "target_low": tp["low"],
        "target_high": tp["high"],
        "target_mid": tp["mid"],
        "target_is_range": tp["is_range"],
        "currency": currency or "",
        "currency_inferred": bool(tp["raw"]) and cur_raw not in CURRENCIES,
        "rating_date": rdate or "",
        "last_updated": last or "",
        "days_since_update": (today - dt.date.fromisoformat(last)).days if last else None,
        "evidence_status": a.get("evidence_status", ""),
        "sections_json": json.dumps(prof["sections"], ensure_ascii=False),
        "n_changes": len(entries),
        "latest_change_date": (latest or {}).get("date") or "",
        "latest_change_direction": (latest or {}).get("direction") or "",
        "latest_change_direction_raw": strip_md(((latest or {}).get("direction_raw") or "").split("\n")[0])[:60],
        "latest_change_title": ((latest or {}).get("title") or strip_md((latest or {}).get("event") or "")[:60]),
    }


def _collect_changes(out: list[dict], rec: dict, marg: dict | None, has_profile: bool) -> None:
    if not marg:
        return
    key = rec.get("code") or rec["folder"]
    for e in marg["entries"]:
        out.append({
            "vault": rec["vault"], "folder": rec["folder"], "company": rec.get("company") or "",
            "code": rec.get("code") or "", "company_id": rec.get("company_id") or "",
            "has_profile": has_profile,
            "event_id": f"{key}:{e.get('date') or '?'}:{e['seq']}",
            "date": e.get("date") or "", "seq": e["seq"], "title": e.get("title") or "",
            "heading": e.get("heading") or "", "event": e.get("event") or "",
            "direction": e.get("direction") or "", "direction_raw": e.get("direction_raw") or "",
            "evidence": e.get("evidence") or "", "revision": e.get("revision") or "",
            "followup": e.get("followup") or "",
            "followups_json": json.dumps(e.get("followups") or [], ensure_ascii=False),
            "format": e.get("format") or "list", "path": rec.get("path_marginal") or "",
        })


def _company_issues(rec: dict, prof: dict, marg: dict | None, fcode: str | None, s: KbSettings, today: dt.date):
    a = prof["attrs"]
    for i in prof["issues"]:
        yield i["item"], i["detail"]
    if not marg:
        yield "缺边际变化", f"{rec['folder']}/ 下没有 {MARGINAL_FILE}"
    else:
        for i in marg["issues"]:
            yield i["item"], i["detail"]
    miss = [k for k in ("company", "ticker", "industry", "last_updated", "evidence_status") if not a.get(k)]
    if miss:
        yield "属性缺失", "、".join(miss)
    trio = {"Stock Rating": a.get("Stock Rating"), "target_price": a.get("target_price"), "rating_date": a.get("rating_date")}
    filled = [k for k, x in trio.items() if x]
    if 0 < len(filled) < 3:
        yield "评级三项不完整", f"缺 {'、'.join(k for k in trio if k not in filled)}（Stock Rating、target_price、rating_date 要一起填）"
    if rec["rating_raw"] and rec["rating_raw"] not in RATINGS:
        yield "评级取值不合法", f"Stock Rating: {rec['rating_raw']}（只认 Buy / Hold / Sell）"
    if rec["target_raw"] and rec["target_low"] is None:
        yield "目标价写法读不出", f"target_price: {rec['target_raw']}"
    cur = (a.get("currency") or "").upper()
    if cur and cur not in CURRENCIES:
        yield "币种取值不合法", f"currency: {a.get('currency')}（只认 CNY / HKD / USD）"
    elif rec["target_raw"] and not cur:
        yield "缺币种", f"有目标价但没填 currency，暂按代码推断为 {rec['currency'] or '—'}"
    for k in ("last_updated", "rating_date"):
        if a.get(k):
            _, ok = iso_date(a.get(k))
            if not ok:
                yield "日期写法不合法", f"{k}: {a.get(k)}（写成 YYYY-MM-DD）"
    d = rec["days_since_update"]
    if d is not None and d > s.stale_days:
        yield f"超过 {s.stale_days} 天未更新", f"last_updated {rec['last_updated']}，已 {d} 天"
    tcode = normalize_code(rec["ticker_raw"]) if rec["ticker_raw"] else None
    if tcode and fcode and tcode != fcode:
        yield "代码不一致", f"属性 ticker {rec['ticker_raw']}，文件夹 {rec['folder_code']}；按属性"
    if rec["ticker_raw"] and not tcode:
        yield "代码写法读不出", f"ticker: {rec['ticker_raw']}，按文件夹代码"
    if not rec.get("company_id") and rec["code"]:
        yield "未关联主数据", f"{rec['code']} 不在标的主数据里（港股只含筹码结构覆盖的南向标的）"
