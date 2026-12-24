"""计算量化策略名单：读财务数据库 → 按各策略的规则选股 → 每个策略写一个 quant.<id> 数据集。

- 数据只读登记的 finance.duckdb，加上工作区 `history/quant/<策略>/补充数据/` 里的几份文件；
- 哪个策略缺数据，哪个就不算、旧名单不动，任务转为等待确认并写明缺什么；全都算不了就阻断；
- 正式调仓的持仓在名单生效后才存进工作区，存下后不改写。没有调仓记录时不会自己开新仓，要人确认；
- 登记了“量化策略目录”的电脑，会把那里的调仓记录和补充数据搬进工作区，已经有的不覆盖。
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from workbench.calendar import expiry_notice
from workbench.modules.fin.contract import DATA_FILE
from workbench.modules.quant import cadence, fcf, pbroe, source
from workbench.modules.quant.contract import INFO_FILE, PREFIX, SCHEMA_VERSION, compare, validate
from workbench.modules.quant.source import DataMissing
from workbench.modules.quant.views import current_info
from workbench.utils.fileio import atomic_write_text

TASK_TYPE = "quant.compute"
STRATEGIES = (pbroe, fcf)
OLD_SOURCE = "quant_strategies"
OLD_FOLDERS = {pbroe.ID: "PB-ROE基本面选股", fcf.ID: "自由现金流指数"}
EXTRAS = {pbroe.ID: ["季末净资产_补.csv", "其他权益工具_补.csv"],
          fcf.ID: ["成交额_*.csv", "营业利润_*.csv", "剔除_*.csv", "官方样本_*.csv"]}


# ---------------------------------------------------------------- 从策略文件夹搬
def adopt(root: Path | None, ledger: cadence.Ledger, sid: str) -> list[str]:
    """把策略文件夹里的调仓记录和补充数据搬进工作区。已有的不覆盖；调仓记录只在工作区一份都没有时搬。"""
    if not root or not root.is_dir():
        return []
    src = root / OLD_FOLDERS[sid]
    if not src.is_dir():
        src = root if root.name == OLD_FOLDERS[sid] else src
    out = []
    if not ledger.dates():
        for p in sorted((src / "导出" / "历史").glob("????????.csv")):
            d = pd.read_csv(p, dtype={"code": str, "name": str}, encoding="utf-8-sig")
            if "类型" not in d or not (d["类型"] == cadence.REBALANCE).all() or d.empty:
                continue  # 月度提示不是持仓变动
            day = dt.datetime.strptime(p.stem, "%Y%m%d").date()
            if ledger.save(day, d.set_index("code")):
                out.append(f"{day} 的调仓记录（{len(d)} 只）")
    for pattern in EXTRAS[sid]:
        for p in sorted((src / "数据").glob(pattern)):
            to = ledger.extra / p.name
            if not to.exists():
                to.parent.mkdir(parents=True, exist_ok=True)
                tmp = to.with_suffix(".tmp")
                shutil.copyfile(p, tmp)
                tmp.replace(to)
                out.append(p.name)
    return out


# ---------------------------------------------------------------- 算一个策略
def _clean(v: Any) -> Any:
    if isinstance(v, (np.floating, float)):
        return None if not np.isfinite(v) else round(float(v), 6)
    return int(v) if isinstance(v, np.integer) else v


def run_one(mod, con, ledger: cadence.Ledger, now: dt.datetime) -> tuple[dict[str, Any], list[str]]:
    """返回（strategy.json 约定的内容，要人确认的事）。"""
    date = source.latest_day(con, mod.PRICE_ITEM)
    days = ledger.dates()
    if days and days[-1] > date:
        raise DataMissing(f"财务数据库的行情日是 {date}，早于上次调仓 {days[-1]}，手上的库可能是旧的")
    warnings: list[str] = []
    prev_day, prev = ledger.before(date)
    done = date in days  # 当天已经调过仓：重算时持仓以存下的记录为准
    kind = cadence.REBALANCE if done else cadence.kind(date, prev_day)
    if kind == cadence.REBALANCE:
        source.check_reports(con, date)
    current = ledger.at(date) if done else None if kind == cadence.REBALANCE else prev
    r = mod.compute(mod.load(con, date, ledger.extra), date, prev, current)
    if current is None and r["new"].empty:
        raise DataMissing("该正式调仓了，但一只股票都没选出来，多半是数据不全；持仓记录没有动")
    if not days:
        warnings.append("工作区里没有调仓记录，确认后这份名单会成为起始持仓。如果以前调过仓，先别确认：把原来工作区的 "
                        f"{cadence.FOLDER} 文件夹拷过来，或在数据中心登记“量化策略目录”，再算一次")
    if done and set(ledger.at(date).index) != set(r["new"].index):
        warnings.append(f"{date} 已经调过仓，按现在的数据重算会选出不同的股票。持仓仍以当天存下的为准")
    if not done:
        warnings += r["warnings"]

    t = r["rows"]
    keys = ["code", *(c[0] for c in r["columns"])]
    lost = current[~current.index.isin(t["code"])] if current is not None else cadence.empty_held()
    if len(lost):  # 行情里没有的老持仓也要看得见，数字留空
        t = pd.concat([pd.DataFrame({"code": lost.index, "name": lost["name"].values, "sw_l1": "未分类",
                                     "状态": "入选", "weight": lost["weight"].values}), t], ignore_index=True)
    t = t.reindex(columns=keys)
    t = t.iloc[np.argsort((t["状态"] != "入选").to_numpy(), kind="stable")]
    info = {
        "schema_version": SCHEMA_VERSION, "id": mod.ID, "name": mod.NAME, "summary": mod.SUMMARY,
        "generated_at": now.isoformat(timespec="seconds"), "data_date": date.isoformat(), "kind": kind,
        "report_period": r["report_period"], "previous_rebalance": prev_day.isoformat() if prev_day else None,
        "next_rebalance": cadence.next_day(date).isoformat(), "rebalance_rule": cadence.RULE,
        "changes": r["changes"] if prev_day else [], "funnel": r["funnel"], "params": r["params"], "notes": r["notes"],
        "sources": r["sources"],
        "columns": [dict(zip(("key", "label", "fmt", "tip"), c, strict=True)) for c in r["columns"]],
        "stability": [{k: _clean(v) for k, v in x.items()} for x in r["stability"]],
        "rows": [{k: _clean(v) for k, v in x.items()} for x in t.astype(object).to_dict("records")],
    }
    return info, warnings


# ---------------------------------------------------------------- 任务
def quant_compute(ctx) -> None:
    """任务中心「计算量化策略名单」。"""
    from workbench.tasks import TaskBlocked

    now = dt.datetime.now().astimezone()
    notice = expiry_notice(now.date())  # 调仓日按交易日历算，表快用完时要说
    if notice:
        ctx.log(notice, "warn")
    old_root = ctx.source_path(OLD_SOURCE)
    done, failed = [], []
    try:
        with source.connect(ctx.source_path("finance_db")) as con:
            for k, mod in enumerate(STRATEGIES):
                ctx.progress(5 + 60 * k / len(STRATEGIES), f"计算{mod.NAME}")
                ledger = cadence.Ledger(ctx.workspace, mod.ID)
                try:
                    if got := adopt(old_root, ledger, mod.ID):
                        ctx.log(f"{mod.NAME}：从量化策略目录搬进工作区：{'、'.join(got)}")
                    info, warns = run_one(mod, con, ledger, now)
                except (DataMissing, ValueError, OSError) as e:
                    failed.append(f"{mod.NAME}没有算，继续显示上一份名单：{e}")
                    for x in getattr(e, "details", []):
                        ctx.log(x, "warn")
                    continue
                s = validate(info)
                if s.issues:  # 自己算出来的也过一遍约定，免得页面读到半截数据
                    raise TaskBlocked(f"{mod.NAME}的结果有 {len(s.issues)} 处问题，没有写入", s.issues)
                done.append((s, warns))
                ctx.check_cancel()
    except DataMissing as e:
        raise TaskBlocked(str(e), e.details) from e
    if not done:
        raise TaskBlocked("缺数据，两个策略都没有算，当前名单不变", failed)

    for x in failed:  # 任务会停下等人确认，不会悄悄只更新一半
        ctx.warn(x)
    for s, warns in done:
        info = s.info
        prev = current_info(ctx.store, info["id"])
        warns = [*warns, *compare(s, prev)]
        sv = ctx.stage(PREFIX + info["id"])
        columns = ["code", *(c["key"] for c in info["columns"] if c["key"] != "code")]
        pd.DataFrame(s.rows, columns=columns).to_parquet(sv.path / DATA_FILE, index=False)
        atomic_write_text(sv.path / INFO_FILE, json.dumps(info, ensure_ascii=False, indent=2))
        ctx.finish(sv, rows=len(s.rows), data_date=info["data_date"], warnings=warns,
                   summary=f"{info['name']}：入选 {s.selected} 只，候补 {s.count('候补')} 只"
                           + (f"，观察 {n} 只" if (n := s.count("观察")) else ""),
                   extra={"label": info["name"], "source": {"logical_name": "finance_db"}, "columns": columns})
    ctx.set_summary("；".join([*(f"{s.info['name']} 行情 {s.info['data_date']}（{s.info['kind']}），入选 {s.selected} 只"
                                for s, _ in done), *failed, *([notice] if notice else [])]))
    ctx.progress(100, "完成")


def save_holdings(ctx) -> None:
    """名单生效后，把正式调仓的持仓存进工作区（TaskDef.after）。"""
    if not ctx.workspace:
        return
    for mod in STRATEGIES:
        info = current_info(ctx.store, mod.ID)
        if not info or info["kind"] != cadence.REBALANCE:
            continue
        ledger, day = cadence.Ledger(ctx.workspace, mod.ID), dt.date.fromisoformat(info["data_date"])
        if ledger.dates() and ledger.dates()[-1] >= day:
            continue
        t = pd.read_parquet(ctx.store.current_path(PREFIX + mod.ID) / DATA_FILE)
        held = t[t["状态"] == "入选"].set_index("code")
        try:
            if ledger.save(day, held):
                ctx.log(f"已存下{mod.NAME} {day} 的调仓记录：{len(held)} 只")
        except ValueError as e:  # 一个策略存不下，不耽误另一个
            ctx.log(f"{mod.NAME}：{e}", "warn")
