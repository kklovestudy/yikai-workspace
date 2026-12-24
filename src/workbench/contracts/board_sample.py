"""看板取数表的最小合成样例：结构与真实 database01.xlsx 一致（表名、表头位置和文字、数据块位置），
数值是固定种子的随机游走，不含任何 Wind 数据。契约测试和 M1 管道开发都用它。

    python -m workbench.contracts.board_sample out.xlsx

mutate 回调可以在保存前改动工作簿，用来造阻断级样例（改表头、写错误值、删表）。
"""

from __future__ import annotations

import datetime as dt
import random
import sys
from collections.abc import Callable
from pathlib import Path

from workbench.contracts.board_xlsx import (
    CHIPS_SHEETS,
    KNOWN_EXTRA_SHEETS,
    SHEETS,
    SheetContract,
    col_index,
    col_letters,
    parse_cell,
)

SECTOR_CODES = {
    "通信设备": ("931160.CSI", "B"),
    "科创半导体材料设备": ("950125.CSI", "B"),
    "科创创业50": ("931643.CSI", "B"),
    "科创芯片": ("000685.SH", "C"),  # 真实表整体右移一列
    "中证白酒": ("399997.SZ", "B"),
}
INDUSTRY = [
    ("930781.CSI", "中证影视"),
    ("399997.SZ", "中证白酒"),
    ("000932.SH", "800消费"),
    ("930697.CSI", "家用电器"),
    ("931454.CSI", "港股通消费"),
]


def trading_days(n: int, start: dt.date = dt.date(2015, 1, 5)) -> list[dt.datetime]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(dt.datetime(d.year, d.month, d.day))
        d += dt.timedelta(days=1)
    return out


def _walk(rng: random.Random, n: int, start: float = 100.0) -> list[float]:
    v, out = start, []
    for _ in range(n):
        v *= 1 + rng.gauss(0, 0.01)
        out.append(round(v, 4))
    return out


def _put(ws, ref: str, value) -> None:
    r, c = parse_cell(ref)
    ws.cell(row=r + 1, column=c + 1, value=value)


def _fill_sheet(ws, sc: SheetContract, rng: random.Random) -> None:
    for a in sc.anchors:
        _put(ws, a.cell, a.expect if a.expect is not None else dt.datetime(2026, 12, 18))
    for b in sc.blocks:
        # ERP 之摆要 242 个以上的样本才算得出来
        n = 800 if sc.name == "A股风险指数" else b.min_rows + 20
        days = trading_days(n)
        dc = col_index(b.date_col) + 1
        series = {c: _walk(rng, n, 50 + 50 * rng.random()) for c in b.value_cols}
        for i, d in enumerate(days):
            row = b.first_row + i
            ws.cell(row=row, column=dc, value=d)
            for c, vals in series.items():
                ws.cell(row=row, column=col_index(c) + 1, value=vals[i])
    if sc.header_labels:
        _fill_sector(ws, sc, rng)
    if sc.matrix:
        _fill_matrix(ws, rng)
    if sc.name == "白酒行业看板":
        # 表1 盈利预测：12 家公司（B 列板块分组只写在每组第一行）
        for i in range(12):
            r = 4 + i
            if i in (0, 3, 8):
                ws.cell(row=r, column=2, value=["高端酒", "次高端", "地产酒"][(0, 3, 8).index(i)])
            ws.cell(row=r, column=3, value=f"60{i:04d}.SH")
            ws.cell(row=r, column=4, value=f"样例酒企{i + 1}")
            for c in range(5, 13):
                ws.cell(row=r, column=c, value=round(rng.uniform(1, 100), 2))


def _fill_sector(ws, sc: SheetContract, rng: random.Random) -> None:
    code, first = SECTOR_CODES[sc.name]
    c0 = col_index(first) + 1
    ws.cell(row=1, column=c0, value="开始日期")
    ws.cell(row=1, column=c0 + 1, value=dt.datetime(2025, 1, 1))
    ws.cell(row=2, column=c0, value="截止日期")
    ws.cell(row=2, column=c0 + 1, value="当前日期")
    ws.cell(row=3, column=c0, value="证券代码")
    ws.cell(row=3, column=c0 + 1, value=code)
    ws.cell(row=4, column=c0, value="证券简称")
    ws.cell(row=4, column=c0 + 1, value=sc.name)
    hdr_row = 6 if first == "C" else 5
    if first == "C":
        ws.cell(row=5, column=c0, value="日期")
        ws.cell(row=5, column=c0 + 1, value="收盘价")
    hdr = ["Date", "close", "EMA20", f"{sc.name}收盘价对数价格", "ln(ema20)", "均线偏离度"]
    for k, h in enumerate(hdr):
        ws.cell(row=hdr_row, column=c0 + k, value=h)
    n = sc.min_rows + 20
    closes = _walk(rng, n, 1000)
    ema = closes[0]
    for i, d in enumerate(trading_days(n, dt.date(2025, 1, 2))):
        ema = (closes[i] * 2 + ema * 19) / 21
        r = hdr_row + 1 + i
        ws.cell(row=r, column=c0, value=d)
        ws.cell(row=r, column=c0 + 1, value=closes[i])
        ws.cell(row=r, column=c0 + 2, value=round(ema, 4))


def _fill_matrix(ws, rng: random.Random) -> None:
    ws.cell(row=1, column=1, value="index code")
    ws.cell(row=1, column=2, value="index name")
    days = list(reversed(trading_days(6, dt.date(2026, 12, 11))))  # 新日期在左
    for j, d in enumerate(days):
        ws.cell(row=1, column=3 + j, value=d)
    for i, (code, name) in enumerate(INDUSTRY):
        ws.cell(row=2 + i, column=1, value=code)
        ws.cell(row=2 + i, column=2, value=name)
        for j in range(len(days)):
            ws.cell(row=2 + i, column=3 + j, value=round(rng.uniform(800, 1200), 2))


# ---------------------------------------------------------------- 筹码与周期各表
MONTHLY = (
    "M1(货币):同比",
    "M2(货币和准货币):同比",
    "社会融资规模存量:期末同比",
    "超额存款准备金率(超储率):金融机构",
    "商业银行:人民币超额备付金率",
    "沪市:A股:新增账户数:当月值",
    "金融机构:人民币存款余额:住户",
    "沪市:股票:市价总值",
    "深交所:上市公司市价总值:期末值",
    "首发金额:A股",
    "高管增减持:净增减持金额",
    "股票总成交金额:当月值",
    "BCI:企业利润前瞻指数",
    "PPI:当月同比",
    "银行结售汇:以美元计价:差额:银行代客",
    "银行代客涉外收付款:以美元计价:收支差额:经常项目:货物贸易",
    "货币当局:资产:国外资产:外汇",
    "民间固定资产投资:累计同比",
    "QFII及RQFII渠道净流入",
)
DAILY = (
    "DR007",
    "中债国债到期收益率:10年",
    "沪深两市:融资融券余额",
    "新成立基金份额:偏股型基金",
    "美国:国债收益率:10年",
    "中间价:美元兑人民币",
    "美国:美元指数",
    "纳斯达克综合指数",
    "港股通:累计净买入额(人民币)",
)
GROUPS = ("科技成长", "周期资源", "消费医药", "金融红利")


def _quarter_ends(first: int, last: int) -> list[dt.datetime]:
    md = ((3, 31), (6, 30), (9, 30), (12, 31))
    return [dt.datetime(y, m, d) for y in range(first, last + 1) for m, d in md]


def _edb(ws, names: tuple[str, ...], days: list[dt.datetime], rng: random.Random) -> None:
    cols = [_walk(rng, len(days), 5 + 90 * rng.random()) for _ in names]
    ws.append(["样例数据"])
    ws.append([None, "指标名称", *names])
    for i, d in enumerate(days):
        ws.append([None, d, *(c[i] for c in cols)])


def _fill_chips(wb, rng: random.Random) -> None:
    sheets = {name: wb.create_sheet(name) for name in CHIPS_SHEETS}
    months = [
        dt.datetime(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)
        for y in range(2008, 2027)
        for m in range(1, 13)
    ]
    _edb(sheets["筹码-月度"], MONTHLY, months[:-1], rng)
    # 海外传导要对 2000、2007、2026 三次美债高点，日度表从 1999 年起
    _edb(sheets["筹码-日度"], DAILY, trading_days(7100, dt.date(1999, 10, 1)), rng)

    ws = sheets["八段论标注"]
    ws.append(["样例阶段标注"])
    ws.append(["当前阶段人工结论", None])
    ws.append([])
    ws.append(["周期", "阶段", "起始日", "结束日", "依据", "是否已确认"])
    ws.append(["样例周期", "I", dt.datetime(2016, 1, 4), dt.datetime(2017, 1, 4), "样例", "待确认"])
    ws.append(["样例周期", "II", dt.datetime(2017, 1, 4), None, "样例", "待确认"])
    ws = sheets["三因素标注"]
    ws.append(["样例三因素标注"])
    ws.append(["区域", "起始", "结束", "风险溢价指数", "社会流动性", "A股利润增速", "市场状态"])
    ws.append([1, dt.datetime(2016, 1, 1), dt.datetime(2018, 1, 1), "好", "坏", "坏", "趋势下跌"])
    ws = sheets["风格复盘标注"]
    ws.append(["样例风格标注"])
    ws.append(["当前风格人工结论", None])
    ws.append([])
    ws.append(["类型", "名称", "起始", "结束", "说明", "来源"])
    ws.append(["阶段", "样例阶段", dt.datetime(2016, 1, 1), dt.datetime(2019, 12, 31), "样例", "样例"])
    ws.append(["美元拐点", "样例拐点", dt.datetime(2017, 1, 3), None, "样例", "样例"])

    periods = _quarter_ends(2023, 2025)
    ws = sheets["资金属性-季度"]
    ws.append(["样例资金属性"])
    ws.append(
        ["报告期", "类别", "范围", "固定样本数", "占比均值%", "上升家数", "下降家数", "扩散度", "重仓家数"]
    )
    for cat in ("保险", "公募", "ETF", "外资"):
        for scope in ("全部", *GROUPS):
            for p in periods:
                up, dn = rng.randint(1, 40), rng.randint(1, 40)
                diff = round((up - dn) / 2, 2)
                ws.append([p, cat, scope, 200, round(rng.random(), 4), up, dn, diff,
                           rng.randint(1, 50), 200, up, dn])
    ws = sheets["资金属性-个股"]
    ws.append(["样例个股属性"])
    ws.append(
        ["代码", "名称", "申万一级", "市值(亿)", "主导资金", "主导占比", "边际资金", "边际方向", "边际变动"]
    )
    for i in range(8):
        ws.append([f"60{i:04d}.SH", f"样例公司{i + 1}", "银行" if i % 2 else "电子",
                   100 + i, "公募", 0.1, "外资", "增持" if i % 3 else "减持", 0.01])

    quarters = _quarter_ends(2015, 2019)  # 不能早于万得全A 样例的起点
    ws = sheets["行业指数-季度"]
    ws.append(["样例行业指数"])
    ws.append(["代码", "行业", "主线大类", *quarters])
    for i in range(12):
        ws.append([f"80{i:04d}", f"样例行业{i + 1}", GROUPS[i % 4], *_walk(rng, len(quarters), 1000)])


def build_sample(path: Path, mutate: Callable | None = None, seed: int = 20261220) -> Path:
    import openpyxl

    rng = random.Random(seed)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sc in SHEETS:
        _fill_sheet(wb.create_sheet(sc.name), sc, rng)
    for name in KNOWN_EXTRA_SHEETS:
        ws = wb.create_sheet(name)
        ws["A1"], ws["B1"] = "开始日期", dt.datetime(2010, 1, 1)
        ws["A3"], ws["B3"] = "证券代码", "399006.SZ"
    _fill_chips(wb, rng)
    if mutate:
        mutate(wb)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


__all__ = ["build_sample", "col_letters", "trading_days"]

if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "board_sample.xlsx")
    print(f"已写出 {build_sample(out)}")
