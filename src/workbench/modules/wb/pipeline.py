"""财务数据的任务（技术设计 6.3）。

- fin.update 更新财务数据：Wind 取数表 → 写进 finance.duckdb → 计算 → 网页数据。用户点按钮才运行；
- fin.chip 更新筹码数据、fin.pbroe 补 PB-ROE 历史：联网取数后写进 finance.duckdb，写法和 fin.update 一样；
- fin.build 从数据库生成财务结果：只有 finance.duckdb 也能算出网页数据，不改原文件。

都在副本上运行 core。要改数据库时，结果通过检查后才备份并替换原文件，见 files.py。
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import zipfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import duckdb
import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

from workbench.modules.fin import dbguard
from workbench.modules.fin.contract import META_FILE, Results, quality_warnings, read_results
from workbench.modules.fin.pipeline import ingest, prev_state
from workbench.modules.wb import files, params
from workbench.sources.excel import check_excel_busy
from workbench.utils.fileio import atomic_write_text

UPDATE, BUILD, REPORT = "fin.update", "fin.build", "fin.report"
RESULTS = Path("导出") / "工作台结果"
PARAMS = Path("_系统") / "配置" / "参数设置.xlsx"
DB = Path("_系统") / "数据" / "finance.duckdb"
WIND = "Wind取数表.xlsx"
# 拆成两份时的文件名（和 core/paths.py 一致）
WIND_DAILY, WIND_FIN = "Wind取数表-日常.xlsx", "Wind取数表-财报.xlsx"
BOOK = "工作台.xlsx"
INBOX = "收件箱"
# 工作区里的参数副本：换电脑时随工作区走，不用再单独复制参数表
WS_PARAMS = Path("config") / "财务参数.xlsx"
PARAMS_BEFORE = Path("config") / "财务参数_上一版.xlsx"
# 报告和导出放在工作区，换电脑时跟着走
REPORTS, EXPORTS = "reports", "exports"
EXPORT_KINDS = ("个股", "财务截面", "一致预期", "行情", "全部指标", "筹码结构",
                "Wind取数表-日常", "Wind取数表-财报")
# 补历史一次最多跑这么久：到时间先存下已经补到的，再点一次接着补
FETCH_SECONDS = 20 * 60
PARAMS_WAIT = 10.0  # 参数表被别的程序开着时等多久
STEPS = {"①": 15, "②": 45, "③": 48, "④": 52, "PB-ROE选股": 55, "投研工作台结果表": 80}  # 日志行的开头 → 进度
NO_WIND = "没有找到 Wind 取数表，请把它（一份，或者日常、财报两份）复制到这台电脑，在数据中心登记"


@dataclass(frozen=True)
class Layout:
    """用户手上的文件。root 是原来的“财务工作台”文件夹；数据库单独放在别处时没有。"""

    db: Path
    root: Path | None

    @property
    def params(self) -> Path | None:
        p = self.root / PARAMS if self.root else None
        return p if p and p.is_file() else None


def layout_of(db: Path) -> Layout:
    root = db.parents[2] if len(db.parents) > 2 else None
    return Layout(db, root if root and root / DB == db else None)


def _blocked(msg: str, details: list[str] | None = None) -> Exception:
    from workbench.tasks import TaskBlocked

    return TaskBlocked(msg, details)


def _database(ctx) -> Layout:
    db = ctx.source_path("finance_db")
    if not db or not db.is_file():
        raise _blocked("本机没有登记财务数据库，或文件不存在")
    try:
        files.recover(db, lambda t: ctx.log(t, "warn"))
    except (files.RecoveryError, OSError) as e:
        raise _blocked(str(e)) from e
    guard = dbguard.check(ctx.workspace, db)
    if guard["status"] == "older":
        raise _blocked(f"{guard['message']}。确认要用手上这份，先到首页点“以手上这份为准”")
    if guard["status"] == "unknown":
        raise _blocked(guard["message"])
    return layout_of(db)


def _find_wind(source_path, lay: Layout) -> list[Path]:
    """登记的优先；没登记就到财务工作台文件夹里找，拆开的两份优先于原来的一份。"""
    here = [lay.root / n for n in (WIND_DAILY, WIND, WIND_FIN)] if lay.root else []
    main = source_path("wind_xlsx") or next((p for p in here[:2] if p.is_file()), None)
    fin = source_path("wind_fin_xlsx") or next(iter(here[2:]), None)
    return list(dict.fromkeys(p for p in (main, fin) if p and p.is_file()))


def _wind_name(p: Path, paired: bool) -> str:
    """按里面有哪些页认出是哪一份，改过文件名也认得。"""
    with closing(openpyxl.load_workbook(p, read_only=True)) as book:
        pages = set(book.sheetnames)
    fin, daily = bool(pages & {"财务", "财务-年报"}), bool(pages & {"一致预期", "行情"})
    if fin and not daily:
        return WIND_FIN
    return WIND_DAILY if not fin and (paired or "日常" in p.name) else WIND


def lack_wind(source_path) -> str | None:
    """点“更新财务数据”时先查取数表在不在。"""
    db = source_path("finance_db")
    return NO_WIND if db and not _find_wind(source_path, layout_of(db)) else None


def _wind(ctx, lay: Layout) -> dict[Path, str]:
    """要读的取数表 → 在副本文件夹里的名字。"""
    found = _find_wind(ctx.source_path, lay)
    if not found:
        raise _blocked(NO_WIND)
    try:
        names = {p: _wind_name(p, len(found) > 1) for p in found}
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, InvalidFileException) as e:
        raise _blocked(f"取数表打不开：{e}") from e
    if len(set(names.values())) < len(names):
        raise _blocked("登记的两份取数表是同一种，请在数据中心核对：一份日常，一份财报", [str(p) for p in found])
    for key in ("wind_xlsx", "wind_fin_xlsx"):
        p = ctx.source_path(key)
        if p and p not in names:
            ctx.log(f"登记的 {p.name} 找不到，这次没有读它", "warn")
    return names


def _check_closed(paths: list[Path]) -> None:
    for p in paths:
        if p.is_file():
            busy = check_excel_busy(p)
            if busy.busy:
                raise _blocked(f"{p.name}：{busy.detail}")


def _copy_db(lay: Layout, root: Path) -> dict[Path, files.Sig]:
    """复制数据库，返回原文件（含 .wal，没有时记 None）的签名，替换前核对有没有别人写过。"""
    sigs = {lay.db: files.copy_stable(lay.db, root / DB)}
    wal = files.wal_of(lay.db)
    sigs[wal] = files.signature(wal)
    if sigs[wal]:  # 上次没有正常关闭时，最后的改动还在 .wal 里
        sigs[wal] = files.copy_stable(wal, files.wal_of(root / DB))
    return sigs


def _fold_wal(db: Path) -> None:
    """替换时只搬数据库文件：副本里要是还有 .wal，先并回去。"""
    wal = files.wal_of(db)
    if not wal.is_file():
        return
    try:
        con = duckdb.connect(str(db))
        try:
            con.execute("checkpoint")
        finally:
            con.close()
    except duckdb.Error as e:
        raise _blocked(f"算好的数据库没有保存完整，当前数据不变：{str(e)[:200]}") from e
    if wal.is_file():
        raise _blocked("算好的数据库没有保存完整（.wal 还在），当前数据不变")


def _copy_params(ctx, lay: Layout, root: Path) -> None:
    """参数优先用财务工作台里的《参数设置.xlsx》，并在工作区留一份；没有就用工作区那份。"""
    (root / PARAMS).parent.mkdir(parents=True, exist_ok=True)
    keep = ctx.workspace / WS_PARAMS
    if lay.params:
        shutil.copy2(lay.params, root / PARAMS)
        if not keep.is_file() or keep.read_bytes() != lay.params.read_bytes():
            keep.parent.mkdir(parents=True, exist_ok=True)
            tmp = keep.with_name(f".{keep.name}.tmp")
            shutil.copyfile(lay.params, tmp)
            os.replace(tmp, keep)
    elif keep.is_file():
        shutil.copy2(keep, root / PARAMS)
        ctx.log(f"参数用工作区里的副本：{WS_PARAMS.as_posix()}")
    else:
        ctx.log("没有找到参数表，折现率、筛选阈值等用默认值", "warn")


def _command(root: Path, mode: str, args: dict | None = None) -> list[str]:
    extra = [json.dumps(args, ensure_ascii=False)] if args else []
    return [sys.executable, "-m", "workbench.modules.wb.run", str(root), mode, *extra]


def _run_core(ctx, root: Path, mode: str, args: dict | None = None, db: Path | None = None, partial: bool = False) -> list[str]:
    """运行 core，把它的输出转成任务日志。出错、取消都会结束那个进程。

    db：只读的功能直接读这份数据库。partial：联网取数允许缺几项，不当成失败。
    """
    src = str(Path(__file__).resolve().parents[3])
    path = os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH")) if p)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": path}
    env.pop("WB_DB", None)
    if db:
        env["WB_DB"] = str(db)
    proc = subprocess.Popen(
        _command(root, mode, args),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        env=env,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert proc.stdout is not None
    out: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            out.put(line.rstrip())
        out.put(None)

    reader = threading.Thread(target=pump, name="wb-output", daemon=True)
    reader.start()
    lines: list[str] = []
    try:
        while True:
            ctx.check_cancel()
            try:
                line = out.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                break
            if not line.strip():
                continue
            text = line.strip().replace(str(root), "").strip()
            lines.append(text)
            ctx.log(text, "warn" if "⚠" in text else "info")
            step = next((v for k, v in STEPS.items() if text.startswith(k)), None)
            if step:
                ctx.progress(step, text)
        code = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join(5)
        proc.stdout.close()
    if code:
        raise _blocked("计算没有完成，当前数据不变", lines[-3:])
    bad = [t for t in lines if "⚠" in t or "取数表里还没有数值" in t]
    if bad and not partial:
        raise _blocked("计算中有步骤没有成功，当前数据不变", bad)
    return lines


def _results(ctx, root: Path, book: Path | None) -> Results:
    """按契约核对算出的结果；顺手把 meta.json 里的工作簿路径从副本改成真实位置。"""
    f = root / RESULTS / META_FILE
    if f.is_file():
        meta = json.loads(f.read_text(encoding="utf-8"))
        meta["workbook"] = str(book) if book else None
        atomic_write_text(f, json.dumps(meta, ensure_ascii=False, indent=2))
    res = read_results(root / RESULTS)
    if res.blocking:
        raise _blocked("算出的结果不完整，当前数据不变", [str(i) for i in res.blocking])
    for i in res.issues:
        ctx.log(str(i), "warn")
    err = (res.meta.get("PB-ROE") or {}).get("错误")
    if err and str(err).startswith("计算出错"):
        raise _blocked("PB-ROE 选股没有算出来，当前数据不变", [str(err)])
    return res


def _source(lay: Layout, db: Path, res: Results) -> dict:
    return {
        "logical_name": "finance_db",
        "folder": str(lay.db),
        "fingerprint": dbguard.fingerprint(db),
        "generated_at": res.generated_at,
        "host": res.meta.get("host"),
    }


def fin_build(ctx) -> None:
    """任务中心「从数据库生成财务结果」。不改用户的任何文件。"""
    from workbench.workspace import runtime_dir

    lay = _database(ctx)
    base = runtime_dir(ctx.workspace_id) / "cache" / "fin-build"
    root = base / ctx.run_id
    shutil.rmtree(base, ignore_errors=True)  # 上次被强行结束时留下的副本；同组任务不会同时跑
    base.mkdir(parents=True, exist_ok=True)
    short = files.need_space(base, int(lay.db.stat().st_size * 1.3) + 200_000_000)
    if short:
        raise _blocked(short)
    try:
        ctx.progress(3, "复制财务数据库")
        _copy_db(lay, root)
        _copy_params(ctx, lay, root)
        fp = dbguard.fingerprint(root / DB)
        ctx.progress(10, "计算，通常两三分钟，配置低的电脑更久")
        lines = _run_core(ctx, root, "build")
        if any("新一期调仓已建档" in t for t in lines):
            ctx.log("新一期 PB-ROE 调仓只算进了网页，没有写回数据库；点“更新财务数据”才会正式存档", "warn")
        res = _results(ctx, root, None)
        source = {**_source(lay, root / DB, res), "fingerprint": fp}
        ingest(ctx, res, source, quality_warnings(res, *prev_state(ctx.store)))
        _keep_book(ctx, root / BOOK)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _produce(ctx, mode: str, args: dict, made: str, dest: str, what: str) -> None:
    """只读数据库生成一个文件，放进工作区。"""
    from workbench.workspace import runtime_dir

    lay = _database(ctx)
    base = runtime_dir(ctx.workspace_id) / "cache" / f"fin-{mode}"
    shutil.rmtree(base, ignore_errors=True)  # 同组任务不会同时跑
    root = base / ctx.run_id
    try:
        _copy_params(ctx, lay, root)
        ctx.progress(15, what)
        ctx.check_cancel()
        _run_core(ctx, root, mode, args, lay.db)
        out = next((p for p in (root / made).iterdir() if p.is_file()), None)
        if not out:
            raise _blocked("没有生成文件，看日志")
        files.replace(out, ctx.workspace / dest / out.name, 0)
        ctx.set_summary(out.stem)
        ctx.progress(100, "完成")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _keep_book(ctx, book: Path) -> None:
    """这次算出的《工作台.xlsx》在工作区留一份，内容和网页一致。"""
    try:
        files.replace(book, ctx.workspace / EXPORTS / BOOK, 0)
    except OSError as e:
        ctx.log(f"{EXPORTS}/{BOOK} 没有更新，可能正在 Excel 里打开：{e}", "warn")


def fin_report(ctx) -> None:
    """生成个股或产业链报告，存进工作区 reports/，同一天重复生成会覆盖。"""
    args = {k: str(ctx.params.get(k) or "").strip() for k in ("kind", "target", "title")}
    if args["kind"] not in ("stock", "chain") or not args["target"]:
        raise _blocked("请填写股票，或行业、公司分组")
    _produce(ctx, "report", args, "报告", REPORTS, "计算并生成报告")


def fin_export(ctx) -> None:
    """把数据库里的数据导成 Excel，存进工作区 exports/。"""
    args = {k: str(ctx.params.get(k) or "").strip() for k in ("kind", "target")}
    if args["kind"] not in EXPORT_KINDS:
        raise _blocked(f"不认识的导出类型：{args['kind']}")
    if args["kind"] == "个股" and not args["target"]:
        raise _blocked("请填写股票")
    _produce(ctx, "export", args, "导出", EXPORTS, "读取数据库并写 Excel")


def fin_params(ctx) -> None:
    """改参数并重新计算。先改副本，算完、检查通过后才替换《参数设置.xlsx》，上一版留在工作区。

    数据检查有疑问时直接停下、不进“等待确认”：那样参数表已经写了，取消网页数据也收不回来。
    """
    from workbench.workspace import runtime_dir

    lay = _database(ctx)
    keep = ctx.workspace / WS_PARAMS
    live = lay.params or keep
    try:
        values, biz = params.check(live, ctx.params.get("values") or {}, ctx.params.get("biz") or {})
    except params.ParamError as e:
        raise _blocked("参数没有保存", e.args[0]) from e
    _check_closed([live, keep])
    base = runtime_dir(ctx.workspace_id) / "cache" / "fin-build"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    short = files.need_space(base, int(lay.db.stat().st_size * 1.3) + 200_000_000)
    if short:
        raise _blocked(short)
    root = base / ctx.run_id
    try:
        ctx.progress(3, "复制财务数据库")
        _copy_db(lay, root)
        _copy_params(ctx, lay, root)
        before = files.signature(live)
        _run_core(ctx, root, "params", {"values": values, "biz": biz})
        fp = dbguard.fingerprint(root / DB)
        ctx.progress(10, "按新参数计算")
        _run_core(ctx, root, "build")
        res = _results(ctx, root, None)
        doubts = quality_warnings(res, *prev_state(ctx.store))
        if doubts and not ctx.params.get("ignore_checks"):
            raise _blocked("数据检查有疑问，参数没有保存。确认没问题，勾选“忽略数据检查的疑问”再保存", doubts)
        for d in doubts:
            ctx.log(f"已按要求忽略：{d}", "warn")
        source = {**_source(lay, root / DB, res), "fingerprint": fp}
        ingest(ctx, res, source, [])
        _check_closed([live, keep])
        if files.signature(live) != before:
            raise _blocked(f"计算期间 {live.name} 又被改过，没有覆盖它，请重新保存")
        ctx.commit()
        try:
            if live.is_file():
                files.replace(live, ctx.workspace / PARAMS_BEFORE, PARAMS_WAIT)
            files.replace(root / PARAMS, live, PARAMS_WAIT)
            if live != keep:
                files.replace(root / PARAMS, keep, PARAMS_WAIT)
        except OSError as e:
            raise _blocked(f"参数没有保存：{e}。可能有别的程序正开着参数表") from e
        ctx.log(f"参数已保存；上一版在工作区 {PARAMS_BEFORE.as_posix()}")
        _keep_book(ctx, root / BOOK)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _items(lay: Layout, root: Path, wind: dict[Path, str], sent: dict[Path, files.Sig]) -> list[files.Item]:
    """要替换的文件，数据库排第一：它最可能正被别的程序开着，换不了就什么都还没动。"""
    out = []
    if files.wal_of(lay.db).is_file():
        out.append(files.Item(files.wal_of(lay.db), None))
    out.append(files.Item(lay.db, root / DB))
    for p, name in wind.items():
        if files.signature(root / name) != sent[root / name]:  # 证券列表有变化时会重建
            out.append(files.Item(p, root / name))
    if not lay.root:
        return out
    if lay.params and files.signature(root / PARAMS) != sent[root / PARAMS]:  # 补了新参数
        out.append(files.Item(lay.params, root / PARAMS))
    out.append(files.Item(lay.root / BOOK, root / BOOK))
    # 结果表目录没有 meta.json 时，读取方知道正在写，所以先删它、最后写它
    live = lay.root / RESULTS
    names = {p.name for p in (root / RESULTS).glob("*.parquet")}
    if (live / META_FILE).is_file():
        out.append(files.Item(live / META_FILE, None))
    out += [files.Item(p, None) for p in sorted(live.glob("*.parquet")) if p.name not in names]
    out += [files.Item(live / n, root / RESULTS / n) for n in sorted(names)]
    out.append(files.Item(live / META_FILE, root / RESULTS / META_FILE))
    for sub in ("已入库", "更新日志"):
        for p in sorted((root / "_系统" / sub).glob("*")):
            dst = lay.root / "_系统" / sub / p.name
            if p.is_file() and not dst.exists():
                out.append(files.Item(dst, p))
    for p in sorted((lay.root / INBOX).glob("*.xls*")):  # 已入库的从收件箱移走，“已入库”里有一份
        if root / INBOX / p.name in sent and not (root / INBOX / p.name).exists():
            out.append(files.Item(p, None))
    return out


def fin_update(ctx) -> None:
    """任务中心和财务筛选页「更新财务数据」。"""
    _write(ctx, "update")


def fin_chip(ctx) -> None:
    """筹码结构页「更新筹码数据」：iFinD 和港交所。"""
    _write(ctx, "chip")


def fin_pbroe(ctx) -> None:
    """PB-ROE双低页「补历史数据」：iFinD。"""
    _write(ctx, "pbroe")


def _write(ctx, mode: str) -> None:
    """改数据库的三个任务共用：副本上取数和计算 → 核对 → 备份 → 替换原文件。"""
    lay = _database(ctx)
    if mode == "update":
        _check_closed(_find_wind(ctx.source_path, lay))  # Excel 占着时打不开，先查
    wind = _wind(ctx, lay) if mode == "update" else {}
    books = [*wind, *([lay.root / BOOK, lay.root / PARAMS] if lay.root else [])]
    inbox = []
    if lay.root and wind:
        inbox = [p for p in sorted((lay.root / INBOX).glob("*.xls*")) if not p.name.startswith("~$")]
    _check_closed([*books, *inbox])

    base = files.base_dir(lay.db)
    work = base / "进行中"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    short = files.need_space(work, int(lay.db.stat().st_size * 2.4) + 300_000_000)
    if short:
        raise _blocked(short)
    root = work / ctx.run_id
    try:
        ctx.progress(3, "复制财务数据库")
        live = _copy_db(lay, root)
        for p, name in wind.items():
            live[p] = files.copy_stable(p, root / name)
        _copy_params(ctx, lay, root)
        for p in inbox:
            live[p] = files.copy_stable(p, root / INBOX / p.name)
        if lay.params:
            live[lay.params] = files.signature(lay.params)
        copies = [*(root / n for n in wind.values()), root / PARAMS, *(root / INBOX / p.name for p in inbox)]
        sent = {p: files.signature(p) for p in copies}
        if mode == "update":
            ctx.progress(10, "入库和计算，通常一两分钟")
            lines = _run_core(ctx, root, "update")
        else:
            ctx.progress(10, "联网取数")
            lines = _run_core(ctx, root, mode, {"seconds": FETCH_SECONDS}, partial=True)
            ctx.progress(55, "重新计算")
            _run_core(ctx, root, "build")
        _fold_wal(root / DB)
        res = _results(ctx, root, lay.root / BOOK if lay.root else None)
        doubts = quality_warnings(res, *prev_state(ctx.store))
        if doubts and not ctx.params.get("force"):
            raise _blocked(
                "数据检查有疑问，数据库和网页都没有改动。核对取数表后重跑；确认没问题，到任务中心点“忽略检查运行”",
                doubts,
            )
        for d in doubts:
            ctx.log(f"已按要求忽略：{d}", "warn")
        ingest(ctx, res, _source(lay, root / DB, res), [])

        ctx.check_cancel()
        ctx.progress(94, "备份并替换数据库")
        _check_closed([*books, *inbox])
        moved = [p.name for p, s in live.items() if files.signature(p) != s]
        if moved:
            raise _blocked(f"更新期间 {'、'.join(moved)} 又被改过，没有覆盖它，请重新运行")
        backup = base / "备份" / ctx.run_id
        ctx.commit()  # 从这里起不能取消：磁盘换了、网页却按“已取消”丢掉，两边就对不上了
        try:
            files.publish(_items(lay, root, wind, sent), backup)
        except files.RecoveryError as e:
            raise _blocked(str(e)) from e
        except OSError as e:
            raise _blocked(
                f"替换文件没有成功，已恢复成更新前的样子：{e}。可能有别的程序正开着数据库或 Excel"
            ) from e
        ctx.log(f"更新前的文件已备份到 {backup}")
        # 副本里的工作簿已经搬到原位置了（数据库单独放时还在副本里）
        _keep_book(ctx, lay.root / BOOK if lay.root else root / BOOK)
        files.prune(lay.db)
        if mode != "update":
            missing = [t for t in lines if "⚠" in t or t.startswith("没有补完")]
            ctx.set_summary("已更新" + (f"，但有 {len(missing)} 处没有取到，可以再点一次：{missing[0].lstrip('⚠ ')}" if missing else ""))
            ctx.progress(100, "完成")
            return
        notes = [t for t in lines if "未刷新" in t]
        if notes:
            ctx.log("取数表里有分表没有刷新，这部分沿用旧数据", "warn")
        same = any("内容与上次导入完全相同" in t for t in lines)
        dates = res.meta.get("数据日期") or {}
        ctx.set_summary(
            f"行情 {dates.get('行情快照日')} · 一致预期 {dates.get('一致预期日期')} · 财报 {dates.get('财务最新报告期')}"
            + (" · 取数表和上次相同，只重新计算" if same else "")
            + (" · 有分表没有刷新，看日志" if notes else "")
        )
        ctx.progress(100, "完成")
    finally:
        shutil.rmtree(root, ignore_errors=True)
