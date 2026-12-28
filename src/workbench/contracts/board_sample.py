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


# ---------------------------------------------------------------- 筹码面、标注和参数各表
# 「筹码面」按指标名找列；这里用 engine.py 认得的名字
MONTHLY = (
    "M1(货币):同比",
    "M2(货币和准货币):同比",
    "社会融资规模存量:期末同比",
    "超额存款准备金率(超储率):金融机构",
    "商业银行:人民币超额备付金率",
    "沪市:A股:新增账户数:当月值",
    "金融机构:人民币存款余额:住户",
    "首发金额:A股",
    "高管增减持:净增减持金额",
    "股票总成交金额:当月值",
    "深交所:股票总市值",
    "BCI:企业利润前瞻指数",
    "PPI:当月同比",
    "银行结售汇:以美元计价:差额:银行代客",
    "银行代客结汇金额:货物贸易",
    "货币当局:资产:国外资产:外汇",
    "民间固定资产投资:累计同比",
    "QFII及RQFII渠道净流入",
)
DAILY = (
    "DR007",
    "沪深两市:融资融券余额",
    "新成立基金份额:偏股型基金",
    "美国:国债收益率:10年",
    "中国:国债收益率:10年",
    "美国:美元指数",
    "纳斯达克综合指数",
    "中间价:美元兑人民币",
    "港股通:累计买入成交净额(港币)",
)
GROUPS = ("科技成长", "周期资源", "消费医药", "金融红利")
SW_INDUSTRIES = [f"样例行业{i + 1}" for i in range(12)]


def _quarter_ends(first: int, last: int) -> list[dt.datetime]:
    md = ((3, 31), (6, 30), (9, 30), (12, 31))
    return [dt.datetime(y, m, d) for y in range(first, last + 1) for m, d in md]


def _table(ws, col: int, header: tuple, rows: list) -> None:
    """并排小表：第 3 行是表头，数据从第 4 行起（参数设置、历史存档的写法）。"""
    for k, h in enumerate(header):
        ws.cell(row=3, column=col + k, value=h)
    for i, row in enumerate(rows):
        for k, v in enumerate(row):
            ws.cell(row=4 + i, column=col + k, value=v)


def _fill_chip_sheet(ws, rng: random.Random) -> None:
    months = [
        dt.datetime(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)
        for y in range(2008, 2027)
        for m in range(1, 13)
    ][:-1]
    # 海外传导要对 2000、2007、2026 三次美债高点，日度数据从 1999 年起
    days = trading_days(7100, dt.date(1999, 10, 1))
    pe = tuple(f"市盈率:申万行业指数:{n}" for n in SW_INDUSTRIES)
    blocks = ((1, "Wind 函数", MONTHLY, months), (len(MONTHLY) + 3, "Wind 函数", DAILY, days),
              (len(MONTHLY) + len(DAILY) + 5, "Wind 函数", pe, months))
    for col, tag, names, dates in blocks:
        cols = [_walk(rng, len(dates), 5 + 90 * rng.random()) for _ in names]
        ws.cell(row=1, column=col, value=tag)
        ws.cell(row=2, column=col, value="指标名称")
        for k, name in enumerate(names):
            ws.cell(row=2, column=col + 1 + k, value=name)
        for i, d in enumerate(dates):
            ws.cell(row=3 + i, column=col, value=d)
            for k, vals in enumerate(cols):
                ws.cell(row=3 + i, column=col + 1 + k, value=vals[i])


def _fill_params(ws, rng: random.Random) -> None:
    ws["A1"] = "样例参数"
    capped = dt.datetime(2026, 12, 18)
    _table(ws, 1, ("行业", "大类", "总市值", "日期"), [
        (n, GROUPS[i % 4], rng.randint(1000, 90000), capped if i == 0 else None)
        for i, n in enumerate(SW_INDUSTRIES)
    ])
    _table(ws, 6, ("主题指数", "大类"), [
        (name, "消费医药" if i % 2 else "科技成长") for i, (_, name) in enumerate(INDUSTRY)
    ])
    _table(ws, 9, ("代码", "名称", "类别", "备注", "股息率%", "市净率", "估值日期"), [
        (f"60{i:04d}.SH", f"样例公司{i + 1}", "银行" if i % 2 else "公用事业", "样例",
         round(rng.uniform(3, 7), 2), round(rng.uniform(0.5, 2), 2), capped)
        for i in range(4)
    ])
    _table(ws, 17, ("起始", "截止", "万得全A", "600000.SH", "600001.SH"), [
        (dt.datetime(2015, 6, 12), dt.datetime(2016, 1, 28), -48.6, -20.1, 3.2),
        (dt.datetime(2018, 1, 26), dt.datetime(2019, 1, 3), -33.3, -5.4, -12.0),
    ])


def _fill_archive(ws, rng: random.Random) -> None:
    ws["A1"] = "样例存档"
    quarters = _quarter_ends(2015, 2019)  # 不能早于万得全A 样例的起点
    walks = [_walk(rng, len(quarters), 1000) for _ in SW_INDUSTRIES]
    _table(ws, 1, ("季末日期", *SW_INDUSTRIES),
           [(q, *(w[i] for w in walks)) for i, q in enumerate(quarters)])


def _fill_chips(wb, rng: random.Random) -> None:
    sheets = {name: wb.create_sheet(name) for name in CHIPS_SHEETS}
    _fill_chip_sheet(sheets["筹码面"], rng)
    _fill_params(sheets["参数设置"], rng)
    _fill_archive(sheets["历史存档"], rng)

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
        ws.append([f"60{i:04d}.SH", f"样例公司{i + 1}", "样例行业1" if i % 2 else "样例行业2",
                   100 + i, "公募", 0.1, "外资", "增持" if i % 3 else "减持", 0.01])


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
