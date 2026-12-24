"""命令入口。日常只用到：update（更新数据）、build（刷新工作台）、report（个股/产业链报告）、export（导出）。

本模块不 import 任何 iFinD 代码：日常更新只来自 Wind Excel 插件刷新后的取数表与收件箱中的 Wind 导出文件。
"""
from __future__ import annotations

import argparse
import datetime as dt
import shutil
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")

from . import db, paths, wind  # noqa: E402
from .config import load_params  # noqa: E402


def _p(*a):
    print(*a, flush=True)


def _locked(path: Path) -> bool:
    """Excel 正在打开该文件时会生成 ~$ 锁文件。"""
    return (path.parent / ("~$" + path.name)).exists()


def import_file(con, path: Path, kind_hint: str = "") -> tuple[str, dict]:
    template = kind_hint == "template" or "Wind取数表" in path.name
    # 取数表的登记带上导入规则的版本：原程序或旧版本导入过的同一份表，新版本认得更多列，要再读一次（重复数据会覆盖）
    h = wind.file_hash(path) + (f"#{wind.IMPORT_RULES}" if template else "")
    if con.execute("select count(*) from file_log where file_hash=?", [h]).fetchone()[0]:
        return "跳过（内容与上次导入完全相同）", {}
    if template:
        res = wind.import_workbench_template(con, path, path.name)
        kind = "Wind取数表"
    else:
        res = wind.import_wind_export(con, path, path.name)
        kind = "Wind导出"
    shown = {k: v for k, v in res.items() if not k.startswith("_")}
    status = "；".join(f"{k}：{v}" for k, v in shown.items()) or (
        "取数表里还没有数值——请先在 Wind 插件中刷新、等出数后保存，再运行本程序" if kind == "Wind取数表"
        else "未识别到可导入的数据（需要含“代码”列和 Wind 参数表头的表）")
    if shown:
        con.execute("insert or replace into file_log values (?,?,?,?,?)", [h, path.name, kind, status, dt.datetime.now()])
        db.log(con, kind, path.name, 0, message=status)
    return status, res


def _book_notes(done: list[tuple[str, str, dict]]) -> list[tuple[str, str]]:
    """每份取数表的导入结果。拆成两份时，只刷新其中一份是正常的，另一份写明沿用库里的数据。

    日常那份没有出数、财报那份也没有新数据时，保留“还没有数值”这句，外面靠它停下来。
    """
    if len(done) < 2:
        return [(n, s) for n, s, _ in done]

    def state(status: str, res: dict) -> str:
        if status.startswith("跳过"):
            return "same"
        pages = [str(v) for k, v in res.items() if not k.startswith("_")]
        return "new" if any("未刷新" not in v for v in pages) else "blank"

    states = [state(s, r) for _, s, r in done]
    if "new" not in states:
        if states[0] == "blank":
            return [(done[0][0], "取数表里还没有数值——请先在 Wind 插件中刷新、等出数后保存，再运行本程序")]
        return [(n, s if st == "same" else "还没有出数，沿用库里已有的数据") for (n, s, _), st in zip(done, states)]
    text = {"same": "和上次相同，不用再读", "blank": "还没有出数，沿用库里已有的数据"}
    return [(n, text.get(st, s)) for (n, s, _), st in zip(done, states)]


def cmd_update(args):
    paths.ensure_dirs()
    p = load_params()
    with db.connect() as con:
        log = [f"# 更新日志 {dt.datetime.now():%Y-%m-%d %H:%M}", ""]
        universe_changed = False

        # 1) Wind 取数表
        books = [t for t in paths.TEMPLATES if t.exists()]
        _p("① 读取 Wind 取数表 …")
        if not books:
            _p("   未找到取数表，先生成一份：", wind.TEMPLATE_FILE)
        done = []
        for tpl in books:
            if _locked(tpl):
                _p(f"   ⚠ {tpl.name} 正在 Excel 中打开，请保存并关闭后再运行。")
                log.append(f"- ⚠ {tpl.name} 正在 Excel 中打开，本次未读取")
                continue
            status, res = import_file(con, tpl, "template")
            universe_changed |= bool(res.get("_universe_changed"))
            done.append((tpl.stem, status, res))
            if res:
                snap = paths.ARCHIVE / f"{dt.date.today():%Y%m%d}_{tpl.stem}_{dt.datetime.now():%H%M}.xlsx"
                shutil.copy2(tpl, snap)   # 留一份当天快照，便于追溯
        for name, status in _book_notes(done):
            _p("  ", status if len(done) == 1 else f"{name}：{status}")
            log.append(f"- **{name}**：{status}")

        # 2) 收件箱
        files = [f for f in sorted(paths.INBOX.glob("*.xls*")) if not f.name.startswith("~$")]
        _p(f"② 收件箱：{len(files)} 个文件")
        for f in files:
            if _locked(f):
                _p(f"   ⚠ {f.name} 正在 Excel 中打开，跳过")
                continue
            status, res = import_file(con, f)
            _p(f"   {f.name}：{status}")
            log.append(f"- **{f.name}**：{status}")
            if res or "跳过" in status:
                dst = paths.ARCHIVE / f"{dt.date.today():%Y%m%d}_{f.name}"
                shutil.move(str(f), str(dst))

        # 3) 新股/退市、或有新列 → 重建取数表
        for tpl in books or [wind.TEMPLATE_FILE]:
            if _locked(tpl):
                continue
            added = wind.missing_columns(tpl, p) if tpl.exists() else []
            if universe_changed or not tpl.exists() or args.rebuild_template or added:
                why = "、".join((["证券列表有变化"] if universe_changed else []) + [f"加入{c}" for c in added]) or "按要求"
                _p(f"③ {why}，重建 {tpl.stem} …")
                wind.make_template(con, None, p, out=tpl)
                log.append(f"- 已重建 {tpl.stem}（{why}）")

        # 4) 工作台
        _p("④ 生成工作台 …")
        r = _build(con, p)
        if r.get("rev"):
            log.append(f"PB-ROE选股（消费）：最近建档调仓日 {r['rev'][0]}，B组 {r['rev'][1]} 只，C组 {r['rev'][2]} 只")
        log += _rev_log(r)
        log += ["", f"工作台：低估命中≥2 项 {r['low']} 只；兑现型（我的规则）{r['real']} 只；兑现型（模板规则）{r['tpl']} 只",
                f"行情截至 {r['meta']['mkt_date']}；一致预期截至 {r['meta']['cons_date']}"]
        log += ["", "## 数据新鲜度", _status_md(con)]
        out = paths.LOGS / f"更新日志_{dt.datetime.now():%Y%m%d_%H%M}.md"
        out.write_text("\n".join(log), encoding="utf-8")
        _p(f"完成。工作台：{paths.WORKBENCH}\n更新日志：{out}")
        _march_reminder()


def _rev_log(r) -> list[str]:
    """本次有新建档的调仓期 → 更新日志里写“新进 / 剔除 / 保留”对比；屏幕上也提示。"""
    new = r.get("rev_new") or []
    if not new:
        return []
    out = [""]
    if r.get("rev_initial"):
        out.append(f"- PB-ROE选股：首次建档，按当时可得数据回溯 {len(new)} 期（{new[0]} ~ {new[-1]}）")
    else:
        _p(f"★ PB-ROE选股：新一期调仓已建档 {', '.join(str(x) for x in new)}｜{r.get('rev_summary', '')}")
    out += ["", r.get("rev_text", "")]
    return out


def _march_reminder():
    t = dt.date.today()
    if t.month == 3 and t.day >= 20 or t.month == 4 and t.day <= 10:
        _p("\n★ 提醒：现在是 Q1 末，请确保刷新并导入一次《一致预期》——这是明年计算“兑现率”的基准。")


def _build(con, p):
    from . import pbroe, workbook
    try:
        msg = pbroe.sync_live(con, p)
        _p("   PB-ROE选股：" + msg)
    except Exception as e:
        _p(f"   ⚠ PB-ROE选股月度 PB 写入失败（不影响工作台）：{e}")
    if paths.WORKBENCH.exists() and _locked(paths.WORKBENCH):
        alt = paths.OUTPUT / f"工作台_{dt.datetime.now():%H%M%S}.xlsx"
        _p(f"   ⚠ 工作台.xlsx 正在打开，本次另存为 {alt.name}")
        return _pq_note(workbook.build(con, p, alt))
    return _pq_note(workbook.build(con, p))


def _pq_note(r):
    """屏幕上提示 Parquet 结果表（给个人投研工作台）是否写出；失败不影响工作台.xlsx。"""
    pq = r.get("parquet") or {}
    if "error" in pq:
        _p(f"   ⚠ 投研工作台结果表（导出/工作台结果）未写出：{pq['error']}")
    elif pq:
        _p(f"   投研工作台结果表：已写出 {len(pq)} 张（导出/工作台结果）")
    return r


def cmd_build(args):
    p = load_params()
    with db.connect() as con:
        r = _build(con, p)
        _p(f"工作台已刷新：低估命中≥2 项 {r['low']}；兑现型（我的规则）{r['real']}；（模板规则）{r['tpl']}")
        extra = _rev_log(r)
        if extra:
            out = paths.LOGS / f"更新日志_{dt.datetime.now():%Y%m%d_%H%M}_PB-ROE建档.md"
            out.write_text("\n".join([f"# PB-ROE选股建档 {dt.datetime.now():%Y-%m-%d %H:%M}"] + extra), encoding="utf-8")
            _p(f"建档记录：{out}")


def cmd_template(args):
    p = load_params()
    with db.connect() as con:
        for tpl in [t for t in paths.TEMPLATES if t.exists()] or [wind.TEMPLATE_FILE]:
            _p("已生成：", wind.make_template(con, None, p, out=tpl))


def _status_md(con) -> str:
    rows = con.execute("""
        select '行情快照' as 数据, max(trade_date)::varchar as 最新, count(distinct trade_date) as 期数 from mkt_snap where item='market_cap'
        union all select '一致预期(90天领先)', max(asof_date)::varchar, count(distinct asof_date) from cons_snap where source='wind_west90'
        union all select '一致预期(旧库季末)', max(asof_date)::varchar, count(distinct asof_date) from cons_snap where source='wind_legacy'
        union all select '财务报告期', max(period)::varchar, count(distinct period) from fin_fact""").fetchall()
    lines = ["| 数据 | 最新 | 期数 |", "|---|---|---|"] + [f"| {a} | {b} | {c} |" for a, b, c in rows]
    return "\n".join(lines)


def cmd_status(args):
    import duckdb
    import platform
    con = db.connect(read_only=True)
    _p(f"运行环境：Python {platform.python_version()}｜DuckDB {duckdb.__version__}\n")
    _p(_status_md(con))
    _p("\n最近 10 次导入：")
    for r in con.execute("select logged_at, kind, detail, message from ingest_log order by logged_at desc limit 10").fetchall():
        _p(f"  {r[0]:%Y-%m-%d %H:%M}  {r[1]}  {r[2]}  {str(r[3])[:120]}")


def cmd_pbroe_seed(args):
    """【一次性】PB-ROE选股历史补数（iFinD）。可断点续跑。"""
    import time
    from . import pbroe_bootstrap
    p = load_params()
    with db.connect() as con:
        deadline = time.time() + args.max_seconds if getattr(args, "max_seconds", 0) else None
        _p("PB-ROE选股：用 iFinD 一次性补历史（证券池快照 → 月末PB/总市值 → 季度归母净利/净资产）…")
        st = pbroe_bootstrap.run(con, p, progress=_p, deadline=deadline)
        _p(f"完成：{st}" + ("（时间到，未补完，再运行一次会接着补）" if st.get("未完成") else ""))
        if not st.get("未完成") and not getattr(args, "no_build", False):
            _p("刷新工作台 …")
            r = _build(con, p)
            if r.get("rev"):
                _p(f"PB-ROE选股：最近建档调仓日 {r['rev'][0]}，B组 {r['rev'][1]} 只，C组 {r['rev'][2]} 只")
            extra = _rev_log(r)
            if extra:
                out = paths.LOGS / f"更新日志_{dt.datetime.now():%Y%m%d_%H%M}_PB-ROE建档.md"
                out.write_text("\n".join([f"# PB-ROE选股建档 {dt.datetime.now():%Y-%m-%d %H:%M}"] + extra), encoding="utf-8")
                _p(f"建档记录：{out}")


def cmd_chip(args):
    """筹码结构更新（iFinD + 港交所）。可重复运行：只补缺失的报告期 / 股票。"""
    from . import chip
    p = load_params()
    with db.connect() as con:
        _p("筹码结构：港交所南向持股 → 标的池 → 前十大流通股东（iFinD）→ 重算结构 …")
        import time
        limit = getattr(args, "max_seconds", 0)
        st = chip.update(con, p, progress=_p, periods=getattr(args, "quarters", 0) or None,
                         deadline=time.time() + limit if limit else None)
        _p(f"完成：{st}")
        if not getattr(args, "no_build", False):
            _p("刷新工作台 …")
            _build(con, p)


def cmd_report(args):
    from . import report
    p = load_params()
    con = db.connect(read_only=True)
    if args.chain:
        out = report.chain_report(con, p, args.target, title=args.title)
    else:
        out = report.stock_report(con, p, args.target)
    _p("报告已生成：", out)


def cmd_export(args):
    from . import export
    con = db.connect(read_only=True)
    out = export.run(con, args.what, args.target, args.start)
    _p("已导出：", out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="工作台")
    sub = ap.add_subparsers(dest="cmd")
    u = sub.add_parser("update", help="读取 Wind 取数表与收件箱 → 入库 → 生成工作台")
    u.add_argument("--rebuild-template", action="store_true")
    u.set_defaults(fn=cmd_update)
    sub.add_parser("build", help="只重新计算并生成工作台").set_defaults(fn=cmd_build)
    sub.add_parser("template", help="重建 Wind 取数表").set_defaults(fn=cmd_template)
    sub.add_parser("status", help="数据新鲜度").set_defaults(fn=cmd_status)
    ps = sub.add_parser("pbroe-seed", help="【一次性】PB-ROE选股历史补数（iFinD），可断点续跑")
    ps.add_argument("--max-seconds", type=int, default=0)
    ps.add_argument("--no-build", action="store_true")
    ps.set_defaults(fn=cmd_pbroe_seed)
    ch = sub.add_parser("chip-update", help="筹码结构更新（iFinD + 港交所），可重复运行补缺")
    ch.add_argument("--quarters", type=int, default=0)
    ch.add_argument("--max-seconds", type=int, default=0)
    ch.add_argument("--no-build", action="store_true")
    ch.set_defaults(fn=cmd_chip)
    r = sub.add_parser("report", help="个股/产业链 HTML 报告")
    r.add_argument("target", help="股票代码或简称；产业链模式下为逗号分隔的代码/简称，或申万一级行业名")
    r.add_argument("--chain", action="store_true")
    r.add_argument("--title", default="")
    r.set_defaults(fn=cmd_report)
    e = sub.add_parser("export", help="导出数据到 Excel")
    e.add_argument("what", choices=["个股", "财务截面", "一致预期", "行情", "全部指标", "筹码结构"])
    e.add_argument("target", nargs="?", default="")
    e.add_argument("--start", default="2018-01-01")
    e.set_defaults(fn=cmd_export)
    a = ap.parse_args(argv)
    if not getattr(a, "fn", None):
        ap.error("要写明做什么")
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
