"""看板取数表（database01.xlsx）上游契约，M1 开工前冻结（技术设计 6.1、6.2）。

来源：2026-12-20 从主力机上的真实 database01.xlsx（18 张分表）和 engine.py 的读取逻辑整理。
看板取数表沿用 engine.py 按绝对列号读取，所以契约是“分表名 + 各数据块表头单元格的位置和内容”，
读取前先核对，对不上就阻断；数据块的关键列里出现 Excel 错误值或 Wind 未取完的字样也阻断。

- 17 张分表分属 4 个看板分页（PRD 7）；「创业板指」页已在取数表里，但二期泡沫识别才用，不在 17 张里。
- 板块偏离度 5 张表 engine.py 按列名找列（科创芯片整体右移一列），契约同样按表头文字在前 14 行里找。
- 行数下限沿用 engine.py 现有的自检阈值，避免契约比原程序更松或更严。

本模块只依赖标准库，校验对象是 {分表名: 行列表}（openpyxl values_only 的形态），兼容 Python 3.10。
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

Level = Literal["block", "warn", "info"]

# 阻断级字样：Excel 错误值（openpyxl data_only 读出来是同名字符串，见 docs/tech 附录实测）
# 以及 Wind 插件未取完、超限额时写在单元格里的文本
ERROR_VALUES = (
    "#N/A",
    "#DIV/0!",
    "#VALUE!",
    "#NAME?",
    "#REF!",
    "#NUM!",
    "#NULL!",
    "#GETTING_DATA",
    "#SPILL!",
    "#CALC!",
)
WIND_PENDING = re.compile(r"fetching|loading|retrieving|超出.*限额|提取.*限额|数据提取量", re.IGNORECASE)


def is_blocking_value(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    s = v.strip()
    return s.upper() in ERROR_VALUES or bool(WIND_PENDING.search(s))


# ---------------------------------------------------------------- 契约结构
def col_index(letters: str) -> int:
    """'A' → 0，'AA' → 26。"""
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def col_letters(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


_CELL = re.compile(r"^([A-Z]+)(\d+)$")


def parse_cell(ref: str) -> tuple[int, int]:
    """'B5' → (行下标 4, 列下标 1)。"""
    m = _CELL.match(ref)
    if not m:
        raise ValueError(f"单元格写法不对：{ref}")
    return int(m.group(2)) - 1, col_index(m.group(1))


@dataclass(frozen=True)
class Anchor:
    """表头单元格：位置和内容都要对上（去掉两端空白后完全相等）。expect 为 None 表示必须是日期。"""

    cell: str
    expect: str | None


@dataclass(frozen=True)
class Block:
    """一个横排的数据块：日期列 + 若干关键数值列，从 first_row（Excel 行号）开始。"""

    name: str
    date_col: str
    value_cols: tuple[str, ...]
    first_row: int
    min_rows: int = 1


@dataclass(frozen=True)
class SheetContract:
    name: str
    page: str  # 看板分页数据集 ID
    group: str  # 分组（大势 / 行业轮动 / 板块偏离度 / 宏观 EDB / 专题）
    anchors: tuple[Anchor, ...] = ()
    blocks: tuple[Block, ...] = ()
    # 板块表：表头行在前 14 行里按文字找，必须同时含这些列；数据块从表头下一行起
    header_labels: tuple[str, ...] = ()
    labels_somewhere: tuple[str, ...] = ()  # 前 14 行里要出现的标签（证券代码、证券简称）
    min_rows: int = 0  # 板块表的数据行下限
    # 行业轮动两张表：第 1 行 C 列起是日期列，A 列代码
    matrix: bool = False
    note: str = ""


PAGES: dict[str, str] = {
    "board.overview": "总览与大势",
    "board.rotation": "行业轮动",
    "board.style": "风格与大类",
    "board.topic": "行业专题",
}


def _macro(name: str, page: str, indicators: tuple[str, ...], min_rows: int = 100, extra=()):
    cols = tuple(col_letters(2 + i) for i in range(len(indicators)))
    anchors = (Anchor("B2", "指标名称"),) + tuple(
        Anchor(f"{c}2", ind) for c, ind in zip(cols, indicators)
    )
    return SheetContract(
        name=name,
        page=page,
        group="宏观 EDB",
        anchors=anchors + tuple(extra[0]) if extra else anchors,
        blocks=(Block("EDB 指标", "B", cols, 3, min_rows),) + (tuple(extra[1]) if extra else ()),
        note="r1 为 Wind EDB 标记，r2 指标名称，r3 起数据；EDB 占位 0 视为缺失，不算错误",
    )


def _sector(name: str) -> SheetContract:
    return SheetContract(
        name=name,
        page="board.rotation",
        group="板块偏离度",
        header_labels=("Date", "close", "EMA20"),
        labels_somewhere=("证券代码", "证券简称"),
        min_rows=100,
        note="按表头文字找列；EMA20 缺值时 engine.py 现算兜底，所以关键列只有 Date、close",
    )


_STYLE_ODDS = (
    (
        Anchor("J3", "日期"),
        Anchor("K3", "国证成长"),
        Anchor("L3", "国证价值"),
        Anchor("J4", "Date"),
        Anchor("K4", "399370.SZ"),
        Anchor("L4", "399371.SZ"),
        Anchor("O3", "日期"),
        Anchor("P3", "科创创业50"),
        Anchor("Q3", "中证红利全收益"),
        Anchor("O4", "Date"),
        Anchor("P4", "931643.CSI"),
        Anchor("Q4", "H00922.CSI"),
    ),
    (
        Block("风格赔率 · 国证成长 vs 国证价值", "J", ("K", "L"), 5, 300),
        Block("风格赔率 · 科创创业50 vs 中证红利全收益", "O", ("P", "Q"), 5, 300),
    ),
)

SHEETS: tuple[SheetContract, ...] = (
    # ---- 大势（2）
    SheetContract(
        "万得全A",
        "board.overview",
        "大势",
        anchors=(Anchor("A1", "Date"), Anchor("B1", "close")),
        blocks=(Block("收盘价", "A", ("B",), 2, 1300),),
    ),
    SheetContract(
        "万得偏股型基金指数",
        "board.overview",
        "大势",
        anchors=(Anchor("A1", "Date"), Anchor("E1", "close")),
        blocks=(Block("收盘价", "A", ("E",), 2, 800),),
    ),
    # ---- 行业轮动（2）
    SheetContract(
        "industry rotate-close",
        "board.rotation",
        "行业轮动",
        anchors=(Anchor("A1", "index code"), Anchor("B1", "index name"), Anchor("C1", None)),
        matrix=True,
        note="第 1 行 C 列起是日期（新日期在左），A 列指数代码；表尾空占位行忽略",
    ),
    SheetContract(
        "industry rotate-EMA20",
        "board.rotation",
        "行业轮动",
        anchors=(Anchor("A1", "index code"), Anchor("B1", "index name"), Anchor("C1", None)),
        matrix=True,
        note="与 close 表按代码对齐，日期列取两表交集",
    ),
    # ---- 板块偏离度（5）
    *(_sector(n) for n in ("通信设备", "科创半导体材料设备", "科创创业50", "科创芯片", "中证白酒")),
    # ---- 宏观 EDB（5）
    _macro("A股风险指数", "board.overview", ("A股ERP", "万得全A指数:收盘价")),
    _macro(
        "A股风格",
        "board.style",
        (
            "沪深300指数:与万得全A指数:收盘价:比值",
            "创业板指数:与万得全A指数:收盘价:比值",
            "中证2000指数:与万得全A指数:收盘价:比值",
        ),
        extra=_STYLE_ODDS,
    ),
    _macro(
        "中国大类资产价格走势",
        "board.style",
        (
            "中国:房屋销售价格指数:新建商品住宅:70个大中城市:同比:月:平均",
            "中国:房屋销售价格指数:二手住宅:70个大中城市:同比:月:平均",
            "万得全A指数:收盘价",
            "期货收盘价(活跃合约)国债期货:30年期",
        ),
    ),
    _macro(
        "剩余流动性与股市房市",
        "board.overview",
        (
            "万得全A指数:收盘价",
            "中国:M2:同比:季:最后一条:与GDP:现价:初步核算:当季同比:差值",
            "中国:商品房销售额:累计同比:季:最后一条",
        ),
    ),
    _macro(
        "黄金与美债实际利率",
        "board.style",
        ("期货收盘价(连续):COMEX黄金", "美国:国债实际收益率:10年"),
    ),
    # ---- 专题（3）
    SheetContract(
        "红利资产择时",
        "board.style",
        "专题",
        anchors=(
            Anchor("B4", "日期"),
            Anchor("C4", "中证红利全收益"),
            Anchor("D4", "中国:国债收益率:10年"),
            Anchor("B5", "Date"),
            Anchor("C5", "H00922.CSI"),
            Anchor("D5", "M0325687"),
            Anchor("F4", "日期"),
            Anchor("G4", "发布方股息率(近12个月)"),
            Anchor("F5", "Date"),
            Anchor("G5", "val_dividendyield2_issuer"),
        ),
        blocks=(
            Block("中证红利全收益与 10 年国债", "B", ("C", "D"), 6, 60),
            Block("中证红利股息率", "F", ("G",), 6, 60),
        ),
        note="收益差 = 股息率 − 10 年国债收益率，两块按行对齐",
    ),
    SheetContract(
        "白酒行业看板",
        "board.topic",
        "专题",
        anchors=(
            Anchor("B2", "板块"),
            Anchor("C2", "股票代码"),
            Anchor("D2", "公司名称"),
            Anchor("E2", "总市值（亿元）"),
            Anchor("F2", "归母净利润"),
            Anchor("H2", "PE估值"),
            Anchor("F3", "26E"),
            Anchor("G3", "27E"),
            Anchor("Q6", "日期"),
            Anchor("R6", "收盘价"),
            Anchor("S6", "发布方市盈率PE(TTM)"),
            Anchor("Q7", "Date"),
            Anchor("U2", "指标名称"),
            Anchor("V2", "飞天茅台批价/出厂价"),
            Anchor("W2", "贵州茅台PE/沪深300市盈率"),
            Anchor("AA2", "白酒-2012~2016"),
        ),
        blocks=(
            Block("图1 申万白酒Ⅱ PE(TTM)", "Q", ("R", "S"), 8, 100),
            Block("图2 批价/出厂价与相对 PE", "U", ("W",), 5, 100),
            Block("图3 刻舟求剑 2012~2016", "Z", ("AA",), 3, 200),
        ),
        note="表1 盈利预测在 B4:L15（12 家）；图2 的 V 列批价比值本来就稀疏，不作关键列",
    ),
    SheetContract(
        "猪周期",
        "board.topic",
        "专题",
        anchors=(
            Anchor("B2", "指标名称"),
            Anchor("C2", "中国:CPI:食品烟酒:畜肉类:猪肉:当月同比"),
            Anchor("D2", "中国:存栏数:能繁母猪:同比"),
        ),
        blocks=(Block("猪肉 CPI 与能繁母猪", "B", ("C", "D"), 3, 24),),
        note="能繁母猪季频发布，未公布月份为 0，视为缺失",
    ),
)

# 取数表里已有、但 MVP 看板不读的分表
KNOWN_EXTRA_SHEETS = {
    "创业板指": "二期泡沫识别（LPPLS）使用，不新增看板分页",
    "筹码指标字典及变化": "筹码与周期各指标的说明和变更记录，看板不读取",
}

# 八段、投资体系和风格判定读的分表。缺表或有错误值只提醒（原有 4 个分页照常生成），不阻断
CHIPS_SHEETS = (
    "筹码面",
    "八段论标注",
    "三因素标注",
    "风格复盘标注",
    "资金属性-季度",
    "资金属性-个股",
    "参数设置",
    "历史存档",
)

SHEET_BY_NAME = {s.name: s for s in SHEETS}
assert len(SHEETS) == 17, "看板取数表契约应为 17 张分表"


# ---------------------------------------------------------------- 校验
@dataclass
class Issue:
    level: Level
    sheet: str
    where: str
    message: str

    def __str__(self) -> str:  # 给日志和任务中心用的一句话
        loc = f"「{self.sheet}」{self.where}" if self.where else f"「{self.sheet}」"
        return f"{loc}：{self.message}"


@dataclass
class SheetReport:
    sheet: str
    page: str
    rows: dict[str, int] = field(default_factory=dict)  # 数据块 → 有效行数
    last_date: str | None = None


@dataclass
class ContractReport:
    issues: list[Issue] = field(default_factory=list)
    sheets: list[SheetReport] = field(default_factory=list)

    @property
    def blocking(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "block"]

    @property
    def ok(self) -> bool:
        return not self.blocking


def _cell(rows: list, r: int, c: int) -> Any:
    if r >= len(rows):
        return None
    row = rows[r]
    return row[c] if c < len(row) else None


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _is_date(v: Any) -> bool:
    return isinstance(v, (dt.datetime, dt.date))


def _as_date(v: dt.date) -> dt.date:
    return v.date() if isinstance(v, dt.datetime) else v


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _scan_block(
    rows: list, sheet: str, name: str, dcol: int, vcols: list[int], r0: int, out: ContractReport
) -> tuple[int, str | None]:
    """逐行扫描数据块：统计有效行数、找阻断级字样、检查关键列是否整列为空。"""
    n = 0
    last: dt.date | None = None
    numeric = dict.fromkeys(vcols, 0)
    bad: dict[int, list[str]] = {}
    for r in range(r0, len(rows)):
        d = _cell(rows, r, dcol)
        for c in (dcol, *vcols):
            v = _cell(rows, r, c)
            if is_blocking_value(v):
                bad.setdefault(c, []).append(f"{col_letters(c)}{r + 1}={_text(v)}")
        if not _is_date(d):
            continue
        n += 1
        # EDB 表里有未来季度的占位行（engine.py 读取时跳过），不算进“最新数据日期”
        if (last is None or d > last) and _as_date(d) <= dt.date.today():
            last = d
        for c in vcols:
            if _is_num(_cell(rows, r, c)):
                numeric[c] += 1
    for c, cells in bad.items():
        more = f" 等 {len(cells)} 处" if len(cells) > 3 else ""
        out.issues.append(
            Issue(
                "block",
                sheet,
                f"{col_letters(c)} 列（{name}）",
                f"有错误值或 Wind 未取完：{'、'.join(cells[:3])}{more}",
            )
        )
    if n:
        for c, k in numeric.items():
            if k == 0:
                out.issues.append(
                    Issue("block", sheet, f"{col_letters(c)} 列（{name}）", "关键列整列没有数值")
                )
    return n, (last.isoformat()[:10] if last else None)


def check_sheet(sc: SheetContract, rows: list, out: ContractReport) -> None:
    rep = SheetReport(sc.name, sc.page)
    out.sheets.append(rep)
    for a in sc.anchors:
        r, c = parse_cell(a.cell)
        v = _cell(rows, r, c)
        if a.expect is None:
            if not _is_date(v):
                out.issues.append(
                    Issue("block", sc.name, a.cell, f"应为日期，实际是 {_text(v) or '空'}")
                )
        elif _text(v) != a.expect:
            out.issues.append(
                Issue(
                    "block",
                    sc.name,
                    a.cell,
                    f"表头应为「{a.expect}」，实际是「{_text(v) or '空'}」",
                )
            )
    lasts: list[str] = []
    for b in sc.blocks:
        n, last = _scan_block(
            rows,
            sc.name,
            b.name,
            col_index(b.date_col),
            [col_index(c) for c in b.value_cols],
            b.first_row - 1,
            out,
        )
        rep.rows[b.name] = n
        if last:
            lasts.append(last)
        if n < b.min_rows:
            out.issues.append(
                Issue("block", sc.name, b.name, f"有效数据行 {n}，少于下限 {b.min_rows}")
            )
    if sc.header_labels:
        _check_sector(sc, rows, rep, out, lasts)
    if sc.matrix:
        _check_matrix(sc, rows, rep, out)
    rep.last_date = max(lasts) if lasts else rep.last_date


def _check_sector(sc, rows, rep, out, lasts) -> None:
    head = rows[:14]
    flat = {_text(v) for r in head for v in r}
    for lb in sc.labels_somewhere:
        if lb not in flat:
            out.issues.append(Issue("block", sc.name, "前 14 行", f"没有找到「{lb}」"))
    # 代码和简称也是公式取的数：没取完时整页会挂着“Fetching...”当名字，半导体那张还会让风格判定算不出
    for r, row in enumerate(head):
        for c, v in enumerate(row[:-1]):
            if _text(v) in sc.labels_somewhere and is_blocking_value(row[c + 1]):
                where = f"{col_letters(c + 1)}{r + 1}"
                out.issues.append(Issue("block", sc.name, where, f"{_text(v)}还没取到数"))
    hi = None
    for i, r in enumerate(head):
        labels = [_text(v) for v in r]
        low = [x.lower() for x in labels]
        if all(lb.lower() in low for lb in sc.header_labels):
            hi = i
            cols = {lb: low.index(lb.lower()) for lb in sc.header_labels}
            break
    if hi is None:
        out.issues.append(
            Issue(
                "block",
                sc.name,
                "前 14 行",
                f"没有找到同时含 {'、'.join(sc.header_labels)} 的表头行",
            )
        )
        return
    n, last = _scan_block(rows, sc.name, "收盘价", cols["Date"], [cols["close"]], hi + 1, out)
    rep.rows["收盘价"] = n
    if last:
        lasts.append(last)
    if n < sc.min_rows:
        out.issues.append(
            Issue("block", sc.name, "收盘价", f"有效数据行 {n}，少于下限 {sc.min_rows}")
        )


def _check_matrix(sc, rows, rep, out) -> None:
    hdr = rows[0] if rows else ()
    dcols = [j for j in range(2, len(hdr)) if _is_date(hdr[j])]
    codes = 0
    bad: list[str] = []
    for r in range(1, len(rows)):
        if not _text(_cell(rows, r, 0)):
            continue
        codes += 1
        for j in dcols:
            v = _cell(rows, r, j)
            if is_blocking_value(v):
                bad.append(f"{col_letters(j)}{r + 1}={_text(v)}")
    rep.rows["指数"] = codes
    if dcols:
        rep.last_date = max(hdr[j] for j in dcols).isoformat()[:10]
    if bad:
        more = f" 等 {len(bad)} 处" if len(bad) > 3 else ""
        out.issues.append(
            Issue("block", sc.name, "数据区", f"有错误值或 Wind 未取完：{'、'.join(bad[:3])}{more}")
        )
    if codes == 0:
        out.issues.append(Issue("block", sc.name, "A 列", "没有指数代码行"))


def _check_chips_sheet(name: str, rows: list | None, out: ContractReport) -> None:
    if rows is None:
        out.issues.append(Issue("warn", name, "", "分表不存在，筹码与周期或风格判定会缺内容"))
        return
    bad = [
        f"{col_letters(c)}{r + 1}={_text(v)}"
        for r, row in enumerate(rows)
        for c, v in enumerate(row)
        if is_blocking_value(v)
    ]
    if bad:
        more = f" 等 {len(bad)} 处" if len(bad) > 3 else ""
        out.issues.append(
            Issue("warn", name, "数据区", f"有错误值或 Wind 未取完：{'、'.join(bad[:3])}{more}")
        )


def check_workbook(sheets: dict[str, list]) -> ContractReport:
    """sheets：{分表名: 行列表}，每行是单元格值的元组（openpyxl iter_rows(values_only=True)）。"""
    out = ContractReport()
    for sc in SHEETS:
        rows = sheets.get(sc.name)
        if rows is None:
            out.issues.append(Issue("block", sc.name, "", "分表不存在"))
            continue
        check_sheet(sc, list(rows), out)
    for name in CHIPS_SHEETS:
        _check_chips_sheet(name, sheets.get(name), out)
    for name in sheets:
        if name in SHEET_BY_NAME or name in CHIPS_SHEETS:
            continue
        why = KNOWN_EXTRA_SHEETS.get(name, "契约里没有这张表，看板不会读取")
        out.issues.append(Issue("info", name, "", why))
    return out


def load_rows(path: Path) -> dict[str, list]:
    """用 openpyxl 只读、取缓存值的方式整份读出（与 engine.py 读法一致）。"""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return {ws.title: list(ws.iter_rows(values_only=True)) for ws in wb.worksheets}
    finally:
        wb.close()


def check_file(path: Path) -> ContractReport:
    return check_workbook(load_rows(path))
