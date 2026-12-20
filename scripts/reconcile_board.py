"""A股看板对账：同一份 database01.xlsx，原 engine.py（旧看板）对新管道（4 个分页数据集）。

用法（在本机仓库根目录）：
    uv run python scripts/reconcile_board.py --xlsx <database01.xlsx> --legacy <原 engine.py> [--out 报告.md]

做了什么：
1. 新管道：openpyxl 整份读一次 → 17 表契约校验（列出阻断/提示）→ 仓库里的 engine.py →
   拆成 4 个分页 → 写盘再读回（装了 pyarrow 才写 parquet；没装就在内存里还原，口径相同）→
   to_legacy() 还原成旧版 data.js 的结构；
2. 旧看板：importlib 加载原 engine.py，指向同一份 xlsx 调 build()；
3. 逐个 key、逐个序列比较：数值相对误差 ≤0.01% 或绝对误差 ≤0.0001 算一致，分位类（pct/分位）≤0.1pp；
   字符串、日期、长度必须完全一致；
4. 单列交易日历差异：原 engine.py 把调休补班的周末当交易日，新版按交易所日历。只影响
   「今天要不要刷新」的判断，不影响看板数据。

真实数据和报告只留在本机，不进仓库。脚本兼容 Python 3.10（不依赖 FastAPI 等服务端依赖）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import math
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from workbench.calendar import is_trading_day
from workbench.contracts.board_xlsx import check_workbook, load_rows
from workbench.modules.board import pages as pg
from workbench.modules.board.pipeline import build_pages, run_engine

REL_TOL = 1e-4  # 0.01%
ABS_TOL = 1e-4
PCT_TOL = 0.1  # 分位 0.1pp
PCT_KEYS = ("pct", "percentile", "分位")


# ---------------------------------------------------------------- 比较
class Diff:
    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []
        self.compared = 0
        self.max_rel = 0.0

    def add(self, path: str, msg: str) -> None:
        self.items.append((path, msg))


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _num_eq(a: float, b: float, path: str, d: Diff) -> bool:
    if isinstance(a, float) and math.isnan(a):
        return isinstance(b, float) and math.isnan(b)
    if a == b:
        return True
    tol = PCT_TOL if any(k in path.lower() for k in PCT_KEYS) else None
    err = abs(a - b)
    rel = err / max(abs(a), abs(b))
    d.max_rel = max(d.max_rel, rel)
    if tol is not None:
        return err <= tol
    return rel <= REL_TOL or err <= ABS_TOL


def compare(a, b, path: str, d: Diff) -> None:
    if _is_num(a) and _is_num(b):
        d.compared += 1
        if not _num_eq(float(a), float(b), path, d):
            d.add(path, f"旧 {a!r} / 新 {b!r}")
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() | b.keys():
            if k not in a:
                d.add(f"{path}.{k}", "新管道多出")
            elif k not in b:
                d.add(f"{path}.{k}", "新管道缺少")
            else:
                compare(a[k], b[k], f"{path}.{k}", d)
        return
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            d.add(path, f"长度 旧 {len(a)} / 新 {len(b)}")
            return
        bad_before = len(d.items)
        for i, (x, y) in enumerate(zip(a, b)):
            compare(x, y, f"{path}[{i}]", d)
            if len(d.items) - bad_before > 5:  # 同一序列只列前几处
                d.add(path, "……这一序列还有更多差异，略")
                break
        return
    d.compared += 1
    if a != b:
        d.add(path, f"旧 {a!r} / 新 {b!r}")


# ---------------------------------------------------------------- 两边各跑一遍
def run_new(xlsx: Path) -> tuple[dict, dict, list[str]]:
    notes: list[str] = []
    t0 = time.perf_counter()
    sheets = load_rows(xlsx)
    notes.append(f"整份读取 {len(sheets)} 张分表：{time.perf_counter() - t0:.2f} 秒")
    rep = check_workbook(sheets)
    notes.append(
        f"契约校验：阻断 {len(rep.blocking)} 处，提示 {len(rep.issues) - len(rep.blocking)} 处"
    )
    notes += [f"  - {i}" for i in rep.issues]
    if rep.blocking:
        notes.append("契约校验没通过：任务中心会阻断，这里仍继续算，方便看差异")
    t0 = time.perf_counter()
    payload = run_engine(sheets, xlsx.name)
    notes.append(f"engine 计算：{time.perf_counter() - t0:.2f} 秒")
    outs = build_pages(payload)
    try:
        import pyarrow  # noqa: F401

        with tempfile.TemporaryDirectory() as tmp:
            pages = {}
            for pid, out in outs.items():
                out.write(Path(tmp) / pid)
                pages[pid] = pg.read_page(Path(tmp) / pid)
        notes.append("分页：写 parquet 再读回")
    except ImportError:
        pages = {pid: _in_memory(out) for pid, out in outs.items()}
        notes.append("分页：没装 pyarrow，在内存里还原（不经 parquet）")
    sig = outs["board.overview"].signals or {}
    return pg.to_legacy(pages), {"payload": payload, "signals": sig}, notes


def _in_memory(out: pg.PageOutput) -> dict:
    series = {}
    for sid, freq, dates, values in out.series:
        vals = [
            None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)
            for v in values
        ]
        series[sid] = {"freq": freq, "dates": [str(x) for x in dates], "values": vals}
    return {"series": series, "tables": out.tables, "charts": out.charts_doc()}


def run_legacy(xlsx: Path, engine_path: Path) -> tuple[dict, object]:
    spec = importlib.util.spec_from_file_location("legacy_engine", engine_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tmp = Path(tempfile.mkdtemp(prefix="board_legacy_"))
    mod.XLSX, mod.DASH_DIR, mod.LOG = xlsx, tmp, tmp / "refresh.log"
    return mod.build(), mod


def calendar_diff(mod) -> list[str]:
    out = []
    d = dt.date(2025, 1, 1)
    while d <= dt.date(2027, 12, 31):
        old = bool(mod.is_trading_day(d)) if hasattr(mod, "is_trading_day") else None
        new = is_trading_day(d)
        if old is not None and old != new:
            out.append(
                f"{d}（{'一二三四五六日'[d.weekday()]}）旧 {'开市' if old else '休市'} / 新 {'开市' if new else '休市'}"
            )
        d += dt.timedelta(days=1)
    return out


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--xlsx", required=True, type=Path)
    ap.add_argument("--legacy", required=True, type=Path, help="原 engine.py 路径")
    ap.add_argument("--out", type=Path, help="报告写到这里（Markdown）；不给就只打印")
    a = ap.parse_args()

    t0 = time.perf_counter()
    new, extra, notes = run_new(a.xlsx)
    t_new = time.perf_counter() - t0
    t0 = time.perf_counter()
    old, mod = run_legacy(a.xlsx, a.legacy)
    t_old = time.perf_counter() - t0

    d = Diff()
    keys = [k for k in old if k != "_meta"]
    per_key = {}
    for k in keys:
        before = len(d.items)
        compare(old.get(k), new.get(k), k, d)
        per_key[k] = len(d.items) - before
    extra_keys = sorted(set(new) - set(old) - {"_meta"})
    cal = calendar_diff(mod)

    asof = extra["payload"]["summary"]["asof"]
    lines = [
        "# A股看板对账报告",
        "",
        f"- 数据源：{a.xlsx.name}（修改于 {dt.datetime.fromtimestamp(a.xlsx.stat().st_mtime):%Y-%m-%d %H:%M}）",
        f"- 数据截至：{asof}",
        f"- 用时：新管道 {t_new:.1f} 秒，原 engine.py {t_old:.1f} 秒",
        f"- 比较了 {d.compared} 个值，{len(keys)} 个顶层 key；不一致 {len(d.items)} 处；最大相对误差 {d.max_rel:.2e}",
        f"- 结论：{'一致' if not d.items else '有差异，见下'}",
        "",
        "## 新管道过程",
        *[f"- {n}" if not n.startswith("  ") else n for n in notes],
        "",
        "## 逐个 key",
        "| key | 差异数 |",
        "|---|---|",
        *[f"| {k} | {n} |" for k, n in per_key.items()],
    ]
    if extra_keys:
        lines += ["", f"新管道多出的 key：{', '.join(extra_keys)}"]
    if d.items:
        lines += ["", "## 差异明细（最多 200 条）", *[f"- `{p}`：{m}" for p, m in d.items[:200]]]
    sig = extra["signals"]
    if sig:
        th = sig.get("thermo", {})
        lines += [
            "",
            "## 首页关键信号（新管道算的，可对照旧看板页面上的数字）",
            f"- 市场综合温度：{th.get('value')}",
        ]
    lines += ["", "## 交易日历差异（不影响看板数据）"]
    lines += [f"- {c}" for c in cal] if cal else ["- 2025–2027 没有差异"]
    report = "\n".join(lines) + "\n"
    if a.out:
        a.out.write_text(report, encoding="utf-8")
        print(f"报告已写到 {a.out}")
    print(report)
    return 0 if not d.items else 1


if __name__ == "__main__":
    raise SystemExit(main())
