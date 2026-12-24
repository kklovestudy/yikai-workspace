"""行情取数管道（技术设计 6.5）：任务 mkt.fetch。

范围 = 自选池（workspace.yaml 的 mkt.watchlist）∪ 研究知识库覆盖池（kb.pending_levels 档位，默认 L1，
A+H 两个代码都取）；“临时拉取”只取传入的代码。

每次运行：
1. 按市场算应取数日（A 股 15:05、港股 16:15 之后算当天，见 timing.py）；
2. 日线：每只证券从本地最新日期的下一天补到应取数日（新证券回补 backfill_years 年），
   东方财富 → 腾讯 → 新浪自动换源，记录来源；当天没取到新日期按停牌或休市记，不报错；
   之后按交易日历找出中间缺的日子补取，见 gaps.py；
3. 当日估值：东方财富主源（PE-TTM、PB-MRQ），失败的用腾讯兜底并标为换源；
4. 除权事件：东方财富数据中心，每次整份重取（方案会更正）；取不到的证券保留旧事件，核对日期不前进；
5. 汇率：外汇交易中心中间价补到今天；整段取不到时用新浪即期价兜底并打标；
6. 新旧数据按 (代码, 日期) 合并后整份写新版本；取数失败的证券保留旧数据，摘要里列出，
   并记在日线 manifest 的 extra.failed（中间价没取到记 extra.fx_failed），由定时检查补取（schedule.py）。
   抽几只和另一家来源交叉核对，多数对不上就停下等确认，见 xcheck.py；
   全部来源都失败、一行新数据都没有时任务失败（旧数据不动）。
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import pandas as pd

from workbench.calendar import expiry_notice
from workbench.modules.mkt import gaps
from workbench.modules.mkt.codes import CodeError, Sec, parse
from workbench.modules.mkt.sources import Snap, Sources
from workbench.modules.mkt.timing import CAL, now_cn, target_date
from workbench.modules.mkt.xcheck import COLS as XCHECK_COLS
from workbench.modules.mkt.xcheck import KEEP_DAYS, compare, sample, verdict

log = logging.getLogger(__name__)
TASK_TYPE = "mkt.fetch"
DATA_FILE = "data.parquet"
QUOTE, VALUATION, FX, CORP = "mkt.daily_quote", "mkt.valuation", "mkt.fx", "mkt.corp_action"
DATASETS = {QUOTE: "日行情（不复权）", VALUATION: "当日估值（PE-TTM、PB-MRQ）", FX: "汇率（1 外币兑人民币）",
            CORP: "除权事件（分红送转、配股）"}
QUOTE_COLS = ["code", "date", "open", "high", "low", "close", "volume", "amount", "currency", "source", "fetched_at"]
VAL_COLS = ["code", "date", "price", "prev_close", "pe_ttm", "pb_mrq", "mcap", "currency", "source", "primary",
            "intraday", "fetched_at"]
CORP_COLS = ["code", "ex_date", "kind", "share_ratio", "cash", "rights_price", "text", "source", "fetched_at"]
FX_COLS = ["pair", "date", "rate", "source", "kind", "fetched_at"]
XCHECK = "mkt.xcheck"  # 行情源交叉核对，见 xcheck.py


def read_table(store, ds: str, cols: list[str]) -> pd.DataFrame:
    p = store.current_path(ds) if store else None
    if p and (p / DATA_FILE).is_file():
        try:
            return pd.read_parquet(p / DATA_FILE)
        except Exception:
            log.warning("%s 读不出，当作没有数据", ds, exc_info=True)
    return pd.DataFrame(columns=cols)


def read_snapshot(path: str) -> pd.DataFrame:
    """读版本目录里的表，文件没变就用上次读的。调用方不要原地修改返回的表。"""
    st = Path(path).stat()
    return _read_cached(path, st.st_size, st.st_mtime_ns)


@lru_cache(maxsize=8)
def _read_cached(path: str, size: int, mtime_ns: int) -> pd.DataFrame:
    return pd.read_parquet(path)


def _mkt_config(workspace: Path | None):
    from workbench.workspace import MktConfig, load_workspace

    if not workspace:
        return MktConfig()
    try:
        return load_workspace(workspace).mkt
    except Exception:  # noqa: BLE001
        return MktConfig()


def kb_coverage(store, workspace: Path | None) -> list[str]:
    """研究知识库里待补档位（默认 L1）的公司代码，加上标的主数据里对应的 A / H 另一个代码。"""
    from workbench.modules.kb.pipeline import settings_from

    p = store.current_path("kb.company_profile") if store else None
    if not p:
        return []
    try:
        comp = read_snapshot(str(p / DATA_FILE))
    except Exception:  # noqa: BLE001
        return []
    levels = set(settings_from(workspace).pending_levels)
    codes = [c for c, lv in zip(comp["code"], comp["coverage_level"], strict=False)
             if isinstance(c, str) and c and lv in levels]
    mp = store.current_path("ref.security_master")
    if mp and codes:
        try:
            m = read_snapshot(str(mp / DATA_FILE))
            pairs = m[m["company_id"].isin(codes) | m["code"].isin(codes)]
            codes += [c for c in pairs["code"].tolist() if c]
            codes += [c for c in pairs["hk_code"].tolist() if isinstance(c, str) and c]
        except Exception:
            log.warning("标的主数据读不出，覆盖池只用知识库里的代码", exc_info=True)
    return codes


def universe(store, workspace: Path | None) -> dict[str, list[str]]:
    """代码 → 来自哪些池。"""
    cfg = _mkt_config(workspace)
    out: dict[str, list[str]] = {}

    def add(code: str, why: str) -> None:
        try:
            c = parse(code).code
        except CodeError:
            return
        out.setdefault(c, [])
        if why not in out[c]:
            out[c].append(why)

    for c in cfg.watchlist:
        add(c, "自选")
    if cfg.include_kb:
        for c in kb_coverage(store, workspace):
            add(c, "覆盖池")
    return out


def _merge(old: pd.DataFrame, new: list[dict], keys: list[str], cols: list[str]) -> pd.DataFrame:
    if not new:
        return old[cols] if len(old) else pd.DataFrame(columns=cols)
    nd = pd.DataFrame(new)
    for c in cols:
        if c not in nd:
            nd[c] = None
    both = pd.concat([old[cols], nd[cols]], ignore_index=True) if len(old) else nd[cols]
    both = both.drop_duplicates(keys, keep="last")
    return both.sort_values(keys).reset_index(drop=True)


def _merge_valuation(old: pd.DataFrame, new: list[dict]) -> pd.DataFrame:
    """同一只同一天只留一条：收盘后的胜过盘中的，再是主源胜过备用源，最后才看先后。"""
    if not new:
        return _merge(old, new, ["code", "date"], VAL_COLS)
    both = pd.concat([old[VAL_COLS], pd.DataFrame(new).reindex(columns=VAL_COLS)], ignore_index=True) \
        if len(old) else pd.DataFrame(new).reindex(columns=VAL_COLS)
    rank = both["intraday"].eq(False) * 2 + both["primary"].eq(True) * 1
    both = both.assign(_r=rank).sort_values("_r", kind="stable").drop(columns="_r")
    both = both.drop_duplicates(["code", "date"], keep="last")
    return both.sort_values(["code", "date"]).reset_index(drop=True)


def _fetch_corp(ctx, sources: Sources, secs: list[Sec], fetched_at: str, pull: bool) -> dict:
    """取这批证券的除权事件并和旧表合并。取到的整份替换，没取到的和不在这次范围里的保留旧记录。"""
    store = ctx.store
    old = read_table(store, CORP, CORP_COLS)
    m = store.info(CORP).manifest if store.current_version(CORP) else None
    was = {k: dict((m.extra.get(k) if m else None) or {}) for k in ("checked", "failed")}
    got, failed = sources.corp_actions(secs)
    for why in sorted(set(failed.values())):
        ctx.log(f"除权事件取数失败：{why}", "warn")
    ok = {s.code for s in secs} - set(failed)
    new = pd.DataFrame([{**asdict(a), "fetched_at": fetched_at} for a in got], columns=CORP_COLS)
    keep = old[~old["code"].isin(ok)]
    table = pd.concat([x for x in (keep, new) if len(x)], ignore_index=True) if len(keep) or len(new) else new
    table = table.sort_values(["code", "ex_date", "kind", "text"]).reset_index(drop=True)
    checked = was["checked"] | dict.fromkeys(ok, fetched_at[:10])
    owed = ({c: e for c, e in was["failed"].items() if c not in ok} if pull else {}) | failed
    cols = [c for c in CORP_COLS if c != "fetched_at"]
    same = len(table) == len(old) and table[cols].astype(str).equals(old[cols].astype(str))
    return {"table": table, "checked": checked, "failed": owed, "failed_now": failed,
            "changed": bool(ok or m) and not (same and checked == was["checked"] and set(owed) == set(was["failed"]))}


def make_sources() -> Sources:
    """按本机 env.yaml 的代理设置建来源；测试里替换这个函数即可离线跑。"""
    from workbench.env import load_env
    from workbench.modules.mkt.sources import Http

    try:
        proxy = load_env().proxy
    except Exception:  # noqa: BLE001
        proxy = None
    return Sources(Http(proxy=proxy or None))


def _cross_check(ctx, sources: Sources, secs: list[Sec], targets: dict, bars: pd.DataFrame, em: dict) -> list[dict]:
    """抽样核对，返回逐项结果。em 是这次东财的快照 {代码: 字段}。核对本身失败不影响取数。"""
    picked = sample(secs, max(targets.values()))
    try:
        tx = {s.code: s for s in sources.snaps_backup(picked)}
    except Exception as e:  # noqa: BLE001
        ctx.log(f"交叉核对取数失败：{str(e)[:160]}", "warn")
        return []
    last = bars[bars["code"].isin([s.code for s in picked])].sort_values("date").groupby("code").tail(1)
    bar = {r.code: (r.date, float(r.close), r.source) for r in last.itertuples(index=False)}
    out = []
    for s in picked:
        main = em.get(s.code)
        out += compare(s.code, bar.get(s.code), Snap(**main) if main and main["primary"] else None, tx.get(s.code),
                       targets[s.market].isoformat())
    return out


def mkt_fetch(ctx, sources: Sources | None = None) -> None:
    """任务中心「行情与汇率取数」。params: codes（临时拉取，逗号分隔或列表）、fx（是否取汇率，默认是）。"""
    from workbench.tasks import TaskBlocked

    store = ctx.store
    cfg = _mkt_config(ctx.workspace)
    sources = sources or make_sources()
    raw = ctx.params.get("codes")
    pull = bool(raw)
    if pull:
        want = {}
        for c in (raw.split(",") if isinstance(raw, str) else raw):
            try:
                want[parse(c).code] = ["临时拉取"]
            except CodeError as e:
                raise TaskBlocked(str(e)) from e
    else:
        want = universe(store, ctx.workspace)
    do_fx = str(ctx.params.get("fx", "1")).lower() not in ("0", "false", "no")
    if not want and not do_fx:
        raise TaskBlocked("没有要取数的证券：在行情设置里加自选股，或先扫描研究知识库")

    now = now_cn()
    fetched_at = now.strftime("%Y-%m-%d %H:%M:%S")
    targets = {m: target_date(m, now) for m in ("A", "HK")}
    notices = [n for n in (expiry_notice(now.date(), CAL[m]) for m in targets) if n]
    for n in notices:
        ctx.log(n, "warn")
    notice = "".join(f" · {n}" for n in notices)
    secs: list[Sec] = [parse(c) for c in sorted(want)]
    ctx.log(f"本次 {len(secs)} 只证券；应取数日 A 股 {targets['A']}、港股 {targets['HK']}")

    # ---------------- 日线
    q_old = read_table(store, QUOTE, QUOTE_COLS)
    last = q_old.groupby("code")["date"].max().to_dict() if len(q_old) else {}
    new_bars: list[dict] = []
    failed: dict[str, str] = {}
    no_new: list[str] = []
    used: dict[str, int] = {}
    for i, s in enumerate(secs):
        ctx.check_cancel()
        end = targets[s.market]
        start = (dt.date.fromisoformat(last[s.code]) + dt.timedelta(days=1)) if s.code in last else \
            dt.date(end.year - cfg.backfill_years, end.month, min(end.day, 28))
        if start > end:
            continue
        bars, errs = sources.bars(s, start, end)
        if bars:
            for bar in bars:
                new_bars.append({**asdict(bar), "currency": s.currency, "fetched_at": fetched_at})
            used[bars[0].source] = used.get(bars[0].source, 0) + 1
            if errs:
                ctx.log(f"{s.code} 换源到 {bars[0].source}（{'；'.join(errs)}）", "warn")
        elif errs and all("没有返回" in e for e in errs):
            no_new.append(s.code)  # 停牌、休市或临时停市
        else:
            failed[s.code] = "；".join(errs)
            ctx.log(f"{s.code} 日线取数失败：{failed[s.code]}", "warn")
        ctx.progress(5 + 60 * (i + 1) / max(1, len(secs)), f"日线 {s.code}")

    # ---------------- 日线中间的缺口
    pm = store.info(QUOTE).manifest if store.current_version(QUOTE) else None
    was_no_bar = (pm.extra.get("no_bar") if pm else None) or {}
    was_gaps = (pm.extra.get("gaps") if pm else None) or {}
    no_bar = {c: list(v) for c, v in was_no_bar.items()}
    have = q_old.groupby("code")["date"].apply(list).to_dict() if len(q_old) else {}
    todo = [(s, a, b) for s in secs for a, b in gaps.find(s.code, have.get(s.code, []), no_bar.get(s.code, []))]
    left: dict[str, list[list[str]]] = {}  # 这次没补上的
    filled = 0
    for i, (s, a, b) in enumerate(todo):
        ctx.check_cancel()
        if i >= gaps.MAX_REQUESTS:
            left.setdefault(s.code, []).append([a, b])
            continue
        ctx.progress(65, f"补缺口 {s.code}")
        bars, errs = sources.bars(s, dt.date.fromisoformat(a), dt.date.fromisoformat(b))
        if not bars and not all("没有返回" in e for e in errs):
            left.setdefault(s.code, []).append([a, b])
            ctx.log(f"{s.code} {a}～{b} 缺口补取失败：{'；'.join(errs)}", "warn")
            continue
        new_bars += [{**asdict(x), "currency": s.currency, "fetched_at": fetched_at} for x in bars]
        filled += len(bars)
        rest = [[x, y] for x, y in gaps.find(s.code, sorted({*have[s.code], *(x.date for x in bars)}),
                                             no_bar.get(s.code, [])) if a <= x and y <= b]
        if bars and errs and not all("没有返回" in e for e in errs):
            # 前面的来源出错、备源只回了一部分：剩下的日子不能当成停牌记下来，下次再试
            left.setdefault(s.code, []).extend(rest)
            if rest:
                ctx.log(f"{s.code} {a}～{b} 缺口只补回一部分（{bars[0].source}）：{'；'.join(errs)}", "warn")
        elif gaps.settled(b, now.date()):
            no_bar.setdefault(s.code, []).extend(rest)
    if todo:
        ctx.log(f"日线中间缺 {len(todo)} 段，补回 {filled} 行")
    if pull:  # 临时拉取只更新拉取的那几只
        left = {**{c: v for c, v in was_gaps.items() if c not in want}, **left}
    no_bar = {c: v for c, v in no_bar.items() if v}
    left = {c: v for c, v in left.items() if v}
    gaps_changed = no_bar != was_no_bar or left != was_gaps

    # ---------------- 当日估值
    new_vals: list[dict] = []
    got: dict[str, dict] = {}
    val_fail: list[str] = []
    if secs:
        ctx.progress(70, "当日估值（东方财富主源）")
        try:
            for sn in sources.snaps_primary(secs):
                got[sn.code] = asdict(sn)
        except Exception as e:  # noqa: BLE001
            ctx.log(f"估值主源失败：{str(e)[:160]}", "warn")
        miss = [s for s in secs if s.code not in got or got[s.code]["price"] is None or not got[s.code]["date"]]
        if miss:
            try:
                for sn in sources.snaps_backup(miss):
                    if sn.price is not None:
                        got[sn.code] = asdict(sn)
                ctx.log(f"{len(miss)} 只估值改用腾讯（换源打标，不参与分位）", "warn")
            except Exception as e:  # noqa: BLE001
                ctx.log(f"估值备用源失败：{str(e)[:160]}", "warn")
        for s in secs:
            r = got.get(s.code)
            if not r or r["price"] is None or not r["date"]:
                val_fail.append(s.code)
                continue
            r["intraday"] = r["date"] > targets[s.market].isoformat()
            new_vals.append({**r, "currency": s.currency, "fetched_at": fetched_at})

    # ---------------- 除权事件
    corp_note = ""
    corp = None
    if secs:
        ctx.progress(78, "除权事件（东方财富数据中心）")
        corp = _fetch_corp(ctx, sources, secs, fetched_at, pull)
        if corp["failed_now"]:
            corp_note = f"{len(corp['failed_now'])} 只的除权数据没核对到，沿用上次的"

    # ---------------- 汇率
    new_fx: list[dict] = []
    fx_note = ""
    fx_old = read_table(store, FX, FX_COLS)
    if do_fx:
        ctx.progress(85, "汇率（外汇交易中心中间价）")
        today = now.date()
        mid = fx_old[fx_old["kind"] == "中间价"] if len(fx_old) else fx_old
        fx_last = mid["date"].max() if len(mid) else None
        start = dt.date.fromisoformat(fx_last) + dt.timedelta(days=1) if fx_last else \
            dt.date(today.year - cfg.backfill_years, today.month, min(today.day, 28))
        if start <= today:
            try:
                pts = sources.fx_history(start, today)
                new_fx += [{**asdict(p), "fetched_at": fetched_at} for p in pts]
            except Exception as e:  # noqa: BLE001
                fx_note = f"中间价取数失败（{str(e)[:120]}）"
                ctx.log(fx_note, "warn")
                try:
                    spot = sources.fx_spot()
                    new_fx += [{**asdict(p), "fetched_at": fetched_at} for p in spot]
                    fx_note += "，已用新浪即期价兜底" if spot else ""
                except Exception as e2:  # noqa: BLE001
                    ctx.log(f"即期汇率也失败：{str(e2)[:120]}", "warn")

    # ---------------- 交叉核对（临时拉取不做）
    checks: list[dict] = []
    x_note = ""
    if secs and not pull and (new_bars or new_vals):
        ctx.progress(90, "和另一家行情源交叉核对")
        em = {c: {k: v for k, v in r.items() if k in Snap.__dataclass_fields__} for c, r in got.items()}
        checks = _cross_check(ctx, sources, secs, targets, _merge(q_old, new_bars, ["code", "date"], QUOTE_COLS), em)
        v = verdict(checks)
        if v["level"] == "stop":
            ctx.warn(f"行情源交叉核对多数对不上，可能是接口变了：{v['text']}。确认无误再生效，否则放弃这次取数")
        elif v["level"] == "warn":
            ctx.log(f"交叉核对：{v['text']}", "warn")
        x_note = "今天没有做交叉核对（没有可比的数据）" if v["level"] == "none" else f"交叉核对：{v['text']}"

    # 失败标记：哪些证券的日线还欠着，定时检查据此补取。临时拉取只更新拉取的那几只
    prev_failed = (pm.extra.get("failed") if pm else None) or {}
    owed = {**{c: e for c, e in prev_failed.items() if c not in want}, **failed} if pull else failed
    owed_changed = set(owed) != set(prev_failed) or gaps_changed
    # 中间价没取到也记一笔，行情齐了定时检查照样补取。这次没取汇率就沿用上次的
    prev_fx_failed = str((pm.extra.get("fx_failed") if pm else "") or "")
    fx_failed = fx_note if do_fx else prev_fx_failed
    if bool(fx_failed) != bool(prev_fx_failed) and (want or len(q_old)):
        owed_changed = True

    if not new_bars and not new_vals and not new_fx:
        if failed or val_fail or fx_note:
            raise TaskBlocked(
                "行情与汇率都没有取到，保留上次数据",
                [f"{c}：{e}" for c, e in list(failed.items())[:20]] + ([fx_note] if fx_note else []),
            )
        if not owed_changed and not (corp and corp["changed"]):
            ctx.set_summary(f"没有新数据（已是最新：A 股 {targets['A']}、港股 {targets['HK']}）" + notice)
            ctx.progress(100, "没有新数据")
            return

    ctx.progress(92, "写入数据集")
    source_extra = {"targets": {k: v.isoformat() for k, v in targets.items()}, "pull": pull,
                    "universe": dict(want)}
    if pull:  # 临时拉取不算一次日常取数：沿用上次日常取数的应取数日和范围，定时检查照常判断
        source_extra.update(targets=(pm.extra.get("targets") if pm else None) or {},
                            universe=(pm.extra.get("universe") if pm else None) or {},
                            pulled=list(want))
    if new_bars or owed_changed:  # 没有新日线、只是失败标记变了，也要写一版，否则会反复补取
        q = _merge(q_old, new_bars, ["code", "date"], QUOTE_COLS)
        sv = ctx.stage(QUOTE)
        q.to_parquet(sv.path / DATA_FILE, index=False)
        ctx.finish(sv, rows=len(q), data_date=q["date"].max() if len(q) else None,
                   summary=f"{q['code'].nunique()} 只证券日线，本次新增 {len(new_bars):,} 行",
                   extra={"label": DATASETS[QUOTE], **source_extra, "failed": owed, "gaps": left, "no_bar": no_bar, "sources": used,
                          "fx_failed": fx_failed, "columns": QUOTE_COLS})
    if new_vals:
        v_old = read_table(store, VALUATION, VAL_COLS)
        v = _merge_valuation(v_old, new_vals)
        sv = ctx.stage(VALUATION)
        v.to_parquet(sv.path / DATA_FILE, index=False)
        n_backup = sum(1 for r in new_vals if not r["primary"])
        ctx.finish(sv, rows=len(v), data_date=max(r["date"] for r in new_vals),
                   summary=f"当日估值 {len(new_vals)} 只" + (f"（{n_backup} 只换源）" if n_backup else ""),
                   extra={"label": DATASETS[VALUATION], **source_extra, "failed": val_fail,
                          "columns": VAL_COLS})
    if corp and corp["changed"]:
        sv = ctx.stage(CORP)
        corp["table"].to_parquet(sv.path / DATA_FILE, index=False)
        ctx.finish(sv, rows=len(corp["table"]), data_date=max(corp["checked"].values(), default=None),
                   summary=f"{len(corp['checked'])} 只证券的除权事件",
                   extra={"label": DATASETS[CORP], "checked": corp["checked"], "failed": corp["failed"],
                          "columns": CORP_COLS})
    if new_fx:
        f = _merge(fx_old, new_fx, ["pair", "date", "kind"], FX_COLS)
        sv = ctx.stage(FX)
        f.to_parquet(sv.path / DATA_FILE, index=False)
        ctx.finish(sv, rows=len(f), data_date=f["date"].max(),
                   summary=f"HKD/CNY、USD/CNY 截至 {f['date'].max()}" + (f"；{fx_note}" if fx_note else ""),
                   extra={"label": DATASETS[FX], "note": fx_note, "columns": FX_COLS})

    if checks:
        x = _merge(read_table(store, XCHECK, XCHECK_COLS), checks, ["date", "code", "field"], XCHECK_COLS)
        x = x[x["date"] >= (now.date() - dt.timedelta(days=KEEP_DAYS)).isoformat()]
        sv = ctx.stage(XCHECK)
        x.to_parquet(sv.path / DATA_FILE, index=False)
        ctx.finish(sv, rows=len(x), data_date=x["date"].max(), summary=x_note,
                   extra={"label": "行情源交叉核对", "columns": XCHECK_COLS})
    parts = [f"日线新增 {len(new_bars):,} 行（{len(secs)} 只）"]
    if no_new:
        parts.append(f"{len(no_new)} 只没有新日期（停牌或休市）")
    if failed:
        parts.append(f"{len(failed)} 只取数失败、保留旧数据：" + "、".join(list(failed)[:8]))
    if filled:
        parts.append(f"补回中间缺的 {filled} 行")
    if left:
        parts.append(f"{len(left)} 只日线中间缺数没补上，下次再试：" + "、".join(list(left)[:8]))
    if val_fail:
        parts.append(f"{len(val_fail)} 只没有当日估值")
    if corp_note:
        parts.append(corp_note)
    if new_fx:
        parts.append("汇率已更新" + (f"（{fx_note}）" if fx_note else ""))
    elif fx_note:
        parts.append(fx_note)
    if x_note:
        parts.append(x_note)
    ctx.set_summary(" · ".join(parts) + notice)
    ctx.progress(100, "完成")
