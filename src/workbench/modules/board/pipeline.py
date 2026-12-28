"""看板构建管道（技术设计 6.1、6.2）：占用检测 → 整份读取 → 契约校验 → engine.py 计算 →
拆成分页数据集（4 个分页，取数表带「筹码面」时多一个“筹码与周期”，投资体系和判断记录也在里面）写暂存版本 → 校验通过即生效（警告级等待确认）。

- 读取只做一次：openpyxl（read_only、data_only）整份读出行列表，契约校验和 engine.py 共用；
  python-calamine 虽然快（主力机实测 0.11 秒对 1.0 秒），但把错误值和空单元格都读成空字符串，
  engine.py 里按 None 判断的逻辑（如 dropna、`d is None`）会变，口径就不再是原样，所以不用；
- 阻断级：文件被 Excel 占用、契约不符（表头、错误值、Wind 未取完、行数不足）、engine.py 自检失败；
- 警告级：数据日期早于当前看板（可能选错了文件）或与它相同（确认后用这次重算的结果替换）、板块 EMA20 现算兜底与表内口径不一致、
  筹码分表缺失或有错误值、投资体系与八段算不出来（这时不写新的筹码分页，原来的保留）。
"""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path
from typing import Any

from workbench.calendar import expiry_notice, is_trading_day
from workbench.modules.board import engine, journal
from workbench.modules.board.pages import CHIPS_PAGE, PageOutput, split_payload
from workbench.modules.board.signals import compute as compute_signals

TASK_TYPE = "board.build"
ENGINE_VERSION = "engine.py 2026-12-28"


class _Sheet:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def iter_rows(
        self,
        values_only: bool = True,
        min_row: int = 1,
        min_col: int = 1,
        max_col: int | None = None,
    ):
        rows = self._rows[min_row - 1 :]
        if min_col == 1 and max_col is None:
            return iter(rows)
        # 和 openpyxl 一样：指定了列范围时，短行用 None 补齐
        width = None if max_col is None else max_col - min_col + 1
        cut = (tuple(r[min_col - 1 : max_col]) for r in rows)
        return (r if width is None else r + (None,) * (width - len(r)) for r in cut)


class RowsWorkbook:
    """把 {分表名: 行列表} 包成 engine.py 认得的工作簿：wb[名].iter_rows(values_only=True)。"""

    def __init__(self, sheets: dict[str, list]) -> None:
        self._sheets = sheets

    def __getitem__(self, name: str) -> _Sheet:
        if name not in self._sheets:
            raise KeyError(f"取数表里没有分表「{name}」")
        return _Sheet(self._sheets[name])

    @property
    def sheetnames(self) -> list[str]:
        return list(self._sheets)

    def close(self) -> None:
        pass


def run_engine(sheets: dict[str, list], source_name: str, log=None, records=None) -> dict:
    """在内存里的行列表上跑 engine.build()。engine 的日志转给 log 回调。
    records 是以前的判断记录；给了就按原脚本的做法加上本次这条。"""
    engine.set_logger(log)
    try:
        payload = engine.build(RowsWorkbook(sheets), source_name=source_name)
        if records is not None:
            engine.add_journal(payload, records)
        return payload
    finally:
        engine.set_logger(None)


def build_pages(payload: dict) -> dict[str, PageOutput]:
    return split_payload(payload, signals=compute_signals(payload))


def board_build(ctx) -> None:
    """任务中心「生成A股看板」。"""
    from workbench.contracts.board_xlsx import check_workbook, load_rows
    from workbench.sources.excel import check_excel_busy
    from workbench.tasks import TaskBlocked

    path: Path | None = ctx.source_path("board_xlsx")
    if not path or not path.is_file():
        raise TaskBlocked("本机没有登记看板取数表，或文件不存在")
    today = dt.date.today()
    ctx.log(f"今天 {today}（{'交易日' if is_trading_day(today) else '非交易日'}）")
    notice = expiry_notice(today)
    if notice:
        ctx.log(notice, "warn")

    ctx.progress(3, "检查文件是否被 Excel 占用")
    busy = check_excel_busy(path)
    if busy.busy:
        raise TaskBlocked(busy.detail)
    if busy.detail:
        ctx.log(busy.detail, "warn")
    ctx.check_cancel()

    stat = path.stat()
    ctx.progress(8, f"读取 {path.name}（openpyxl 只读，取缓存值）")
    t0 = time.perf_counter()
    sheets = load_rows(path)
    ctx.log(f"整份读取 {len(sheets)} 张分表，用时 {time.perf_counter() - t0:.2f} 秒")
    ctx.check_cancel()

    ctx.progress(30, "核对 17 张分表的表头与关键列")
    rep = check_workbook(sheets)
    for i in rep.issues:
        if i.level == "info":
            ctx.log(str(i))
    if rep.blocking:
        raise TaskBlocked(
            f"看板取数表有 {len(rep.blocking)} 处不符合契约，没有生成看板，当前看板不变",
            [str(i) for i in rep.blocking],
        )
    ctx.check_cancel()

    ctx.progress(40, "计算指标（engine.py 原口径）")
    notes: list[str] = []

    def elog(msg: str) -> None:
        ctx.log(msg)
        if "注意：与表内口径存在差异" in msg:
            notes.append(f"板块 EMA20 兜底：{msg.strip()}")
        elif msg.startswith("[筹码] 计算失败"):
            notes.append(msg.strip())

    records, problem = journal.previous(ctx.workspace, ctx.store, path)
    if problem:
        ctx.log(problem, "warn")
    try:
        payload = run_engine(sheets, path.name, elog, records)
    except (ValueError, KeyError) as e:
        raise TaskBlocked(f"engine.py 自检没通过：{e}") from e
    del sheets
    ctx.check_cancel()

    ctx.progress(75, "拆成分页数据集")
    pages = build_pages(payload)
    asof = payload["summary"]["asof"]
    warnings: list[str] = []
    store = ctx.store
    cur = store.info("board.overview").manifest if store and store.current_version("board.overview") else None
    if cur and cur.data_date and asof < cur.data_date:
        warnings.append(
            f"数据日期 {asof} 早于当前看板的 {cur.data_date}，可能选到了旧的取数表；确认后会用旧数据覆盖当前看板"
        )
    elif cur and cur.data_date == asof:
        warnings.append(
            f"数据日期 {asof} 与当前看板相同，取数表可能还没在 Wind 里刷新并保存；确认后用这次重算的结果替换"
        )
    warnings += notes
    warnings += [str(i) for i in rep.issues if i.level == "warn"]
    if CHIPS_PAGE not in pages:
        warnings.append("这次没算出投资体系、八段和风格判定，原来的内容保留（原因见任务日志）")
    elif "regime" not in pages[CHIPS_PAGE].meta:
        warnings.append("这次算不出风格判定（缺「参数设置」的行业分类或「历史存档」的季末点位），风格页不显示判定")

    source = {
        "logical_name": "board_xlsx",
        "file": path.name,
        "size": stat.st_size,
        "modified_at": dt.datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
    }
    sheet_dates = {s.sheet: s.last_date for s in rep.sheets}
    for k, (pid, out) in enumerate(pages.items()):
        sv = ctx.stage(pid)
        out.write(sv.path)
        last_dates = {
            s.sheet: sheet_dates.get(s.sheet) for s in rep.sheets if s.page == pid
        }
        ctx.finish(
            sv,
            rows=out.rows,
            data_date=asof,
            summary=f"{out.charts_doc()['label']}：{len(out.series)} 条序列",
            warnings=warnings if pid == "board.overview" else [],
            extra=_extra(out, source, last_dates),
        )
        ctx.progress(78 + 4 * (k + 1), f"写入 {pid}")
    ctx.set_summary(
        f"{len(pages)} 个分页已生成 · 数据截至 {asof}"
        + (f" · {len(warnings)} 条警告待确认" if warnings else "")
        + (f" · {notice}" if notice else "")
    )
    ctx.progress(100, "完成")


def _extra(out: PageOutput, source: dict, last_dates: dict) -> dict[str, Any]:
    return {
        "label": out.charts_doc()["label"],
        "source": source,
        "sheets": last_dates,
        "engine": ENGINE_VERSION,
        "series": len(out.series),
        "fields": {
            "series_id": "序列 ID（如 anchor.close、macro.<分表>.<序号>）",
            "freq": "频率 D / W / M / Q",
            "i": "序列内位置",
            "date": "日期（YYYY-MM-DD；猪周期为 YYYY-MM）",
            "value": "数值，空值为缺失",
        },
    }
