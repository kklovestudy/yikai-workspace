"""Wind Excel 插件取数表：生成 + 导入。日常更新的唯一数据入口。

取数表《Wind取数表.xlsx》（工作台根目录），也可以拆成“-日常”“-财报”两份，各取数页结构相同：
    第 2 行 C2：日期参数（截止日期 / 交易日期 / 报告期）——改这一个格子即可取任意历史时点
    第 3 行：指标中文名（给人看）
    第 4 行：Wind 字段代码（WSS 公式引用它；若某列刷新报错，用 Wind 函数向导查到正确代码替换这一格即可）
    第 5 行：导入键（程序识别用，勿改）
    个别列用第 2 行放自己的参数：成交额的天数、历史年末列（导入键 hist: 开头）的报告期
    第 6 行起：A 列代码、B 列名称、C 列起为 WSS 批量公式（只写在第 6 行，Wind 自动向下填充）

公式直接写成 =WSS(代码区域, 字段格, "参数", ...)（不带任何外部链接前缀），
Excel 加载 Wind 插件后自动识别；参数写法与《【华源邹佩轩】DCF反算终局模板.xlsx》一致。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from contextlib import closing
from pathlib import Path

import openpyxl
import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import db, paths
from .config import AMOUNT_DAYS, HIST_ITEMS, ITEM_BY_KEY, ITEMS, MKT_ITEMS

TEMPLATE_FILE = paths.TEMPLATE_FILE
FIRST_ROW = 6
EXTRA_ROWS = 0
IMPORT_RULES = 2  # 导入能认的列变了就加 1

FILL_HEAD = PatternFill("solid", fgColor="1F3864")
FILL_PARAM = PatternFill("solid", fgColor="FFF2CC")
FILL_CODE = PatternFill("solid", fgColor="EDEDED")
FILL_KEY = PatternFill("solid", fgColor="F2F2F2")
THIN = Side(style="thin", color="BFBFBF")


# ================================================================ 列定义
def _cons_cols():
    cols = []
    for k in (1, 2, 3):
        cols.append((f"cons:np_mean:{k}", f"一致预期归母净利润 E{k}（亿元）", "west_netprofit1",
                     ['"unit=100000000"', f'"year="&($F$2+{k})', '"tradeDate="&TEXT($C$2,"yyyymmdd")',
                      '"westPeriod=90"', '"currencyType=Cur=CNY"']))
    for k in (1, 2, 3):
        cols.append((f"cons:np_std:{k}", f"预测净利润标准差 E{k}（亿元）", "west_stdnetprofit1",
                     ['"unit=100000000"', f'"year="&($F$2+{k})', '"tradeDate="&TEXT($C$2,"yyyymmdd")',
                      '"westPeriod=90"', '"currencyType=Cur=CNY"']))
    return cols


def _mkt_cols(wind_override):
    td = '"tradeDate="&TEXT($C$2,"yyyymmdd")'
    cols = [("info:name", "证券简称", "sec_name", [td]),
            ("info:sw_l1", "申万一级行业", wind_override.get("sw_l1", "industry_sw_2021"), [td, '"industryType=1"'])]
    for key, cn, unit, _, _, _, wcode, money in MKT_ITEMS:
        wcode = wind_override.get(key, wcode)
        if key == "amount_6m":           # 列里是 N 日合计（万元），天数放在本列第 2 行，导入时换算成日均（亿元）
            cols.append(("mkt:amount_nd", "近N个交易日成交额合计（万元；N 见本列第 2 行）", wcode,
                         ['"unit=10000"', '"days="&(1-{c}$2)', td, '"UnitMask=1"']))
            continue
        if key == "market_cap":
            opts = ['"unit=100000000"', td, '"currencyType=Cur=CNY"', '"UnitMask=1"']
        elif money:                      # 总股本：单位 亿股
            opts = ['"unit=100000000"', td, '"UnitMask=1"']
        elif key == "close":
            opts = [td, '"priceAdj=U"', '"currencyType=Cur=CNY"']
        else:
            opts = [td]
        cols.append((f"mkt:{key}", f"{cn}（{unit}）", wcode, opts))
    return cols


def _fin_cols():
    rd = '"rptDate="&TEXT($C$2,"yyyymmdd")'
    cols = []
    for it in ITEMS:
        if not it.wind:
            continue
        if it.unit == "亿元":   # 金额：与 Wind 插件标准写法一致，单位亿元
            opts = ['"unit=100000000"', '"yearBas=FY"', '"rptBas=YTD"', rd, '"rptType=1"',
                    '"currencyType=Cur=CNY"', '"UnitMask=1"']
        else:                   # 每股股利（元）等非金额字段
            opts = [rd, '"rptType=1"', '"currencyType=Cur=CNY"']
        cols.append((f"fin:{it.key}", f"{it.cn}（{it.unit}）", it.wind, opts))
    return cols


def _hist_cols():
    """历史年末列。公式和《财务》页一样，只是报告期取本列第 2 行。"""
    opts = {key: o for key, _, _, o in _fin_cols()}
    return [(f"hist:{item}:{y}", f"{ITEM_BY_KEY[item].cn} {y} 年末（{ITEM_BY_KEY[item].unit}）", ITEM_BY_KEY[item].wind,
             [o.replace("$C$2", "{c}$2") for o in opts[f"fin:{item}"]]) for item, years in HIST_ITEMS for y in years]


def _amount_days(path: Path) -> int:
    """成交额的天数：重建时沿用旧表里填的，没有才用默认值。"""
    if path.exists():
        with closing(openpyxl.load_workbook(path, read_only=True)) as wb:
            rows = list(wb["行情"].iter_rows(min_row=2, max_row=5, values_only=True)) if "行情" in wb.sheetnames else []
        if len(rows) == 4 and "mkt:amount_nd" in rows[3]:
            n = rows[0][rows[3].index("mkt:amount_nd")]
            if isinstance(n, (int, float)) and n >= 1:
                return int(n)
    return AMOUNT_DAYS


def missing_columns(path: Path, params) -> list[str]:
    """手上的取数表还没有的列（程序新增指标后靠它触发重建）。"""
    want = {"行情": _mkt_cols(getattr(params, "wind_override", {})), "财务": _fin_cols(),
            "财务-年报": _hist_cols()}
    out = []
    with closing(openpyxl.load_workbook(path, read_only=True)) as wb:
        for title, cols in want.items():
            if title in wb.sheetnames:
                row = next(wb[title].iter_rows(min_row=5, max_row=5, values_only=True), ())
                out += [cn for key, cn, _, _ in cols if key not in row]
    return out


SHEETS = [
    ("一致预期", "截止日期", "Wind 一致预期（领先预测，90 天）——邹佩轩模板同口径。每次更新都刷新；每年 3 月底务必刷新一次（兑现率要用）。"),
    ("行情", "交易日期", "总市值、PB、股息率、股本、收盘价、行业。每次更新都刷新。"),
    ("财务", "报告期", "三张表关键科目（合并报表，报告期累计值）。C2 默认=按法定披露截止日推算的最新报告期；财报季提前取数可手工改。"),
    ("财务-年报", "报告期", "上一年年报（每年 1-4 月年报陆续披露期间，与《财务》页的一季报互补）。"),
]

DAILY_PAGES, FIN_PAGES = ("一致预期", "行情"), ("财务", "财务-年报")


def _pages(path: Path) -> tuple[str, ...]:
    """这份取数表有哪几页：拆开的两份各管一半，其他文件名都是完整的一份。"""
    return {paths.TEMPLATE_DAILY.name: DAILY_PAGES, paths.TEMPLATE_FIN.name: FIN_PAGES}.get(path.name, DAILY_PAGES + FIN_PAGES)


# 最新已过法定披露截止日的报告期：10/31 后=三季报，8/31 后=中报，4/30 后=一季报，否则=上年三季报
LATEST_RPT_FORMULA = ('=IF(TODAY()>=DATE(YEAR(TODAY()),10,31),DATE(YEAR(TODAY()),9,30),'
                      'IF(TODAY()>=DATE(YEAR(TODAY()),8,31),DATE(YEAR(TODAY()),6,30),'
                      'IF(TODAY()>=DATE(YEAR(TODAY()),4,30),DATE(YEAR(TODAY()),3,31),DATE(YEAR(TODAY())-1,9,30))))')


def _wss(code_range, field_cell, opts, n):
    args = [code_range, field_cell] + opts + ['"ShowCodes=N"', '"ShowParams=N"', f'"cols=1;rows={n}"']
    return "=WSS(" + ",".join(args) + ")"


def make_template(con, carrier: Path | None, params, asof: dt.date | None = None, out: Path = TEMPLATE_FILE) -> Path:
    """生成 Wind 取数表（全新工作簿，不含外部链接；carrier 参数已不再使用，仅为兼容保留）。"""
    asof = asof or dt.date.today() - dt.timedelta(days=1)
    secs = con.execute("select code, name from security where coalesce(active, true) order by code").df()
    n = len(secs)
    last = FIRST_ROW + n - 1
    code_rng = f"$A${FIRST_ROW}:$A${last}"

    days = _amount_days(out)
    wb = openpyxl.Workbook()
    keep = wb.active
    latest_rpt = _latest_report_period(asof)
    pages = _pages(out)
    for title, date_label, note in SHEETS:
        if title not in pages:
            continue
        ws = wb.create_sheet(title)
        cols = {"一致预期": _cons_cols(), "行情": _mkt_cols(getattr(params, "wind_override", {})),
                "财务": _fin_cols(), "财务-年报": _fin_cols() + _hist_cols()}[title]
        ws["A1"] = f"{title}｜{note}"
        ws["A1"].font = Font(bold=True, size=12, color="1F3864")
        ws["A2"] = "参数"
        ws["B2"] = date_label
        ws["C2"] = {"一致预期": "=WORKDAY(TODAY(),-1)", "行情": "=WORKDAY(TODAY(),-1)", "财务": LATEST_RPT_FORMULA,
                    "财务-年报": "=DATE(YEAR(TODAY())-1,12,31)"}[title]
        ws["C2"].number_format = "yyyy-mm-dd"
        ws["C2"].fill = FILL_PARAM
        ws["C2"].font = Font(bold=True, color="0000CC")
        ws["D2"] = "← 默认自动取（最近工作日/最新报告期）；要取历史时点就直接改成具体日期。改完在 Wind 插件里刷新，出数后保存关闭"
        ws["D2"].font = Font(italic=True, color="7F7F7F")
        if title == "一致预期":
            ws["E2"] = "基准年E0"
            ws["F2"] = '=IF(MONTH(C2)>=5,YEAR(C2)-1,YEAR(C2)-2)'
            ws["F2"].fill = FILL_PARAM
            ws["D2"] = "← 截止日期；E1/E2/E3 = 基准年+1/+2/+3（5月起基准年切到上一年）"
        ws["A3"], ws["B3"] = "代码", "名称"
        ws["A4"], ws["B4"] = "Wind字段→", ""
        ws["A5"], ws["B5"] = "导入键(勿改)", ""
        for j, (key, cn, field, opts) in enumerate(cols, start=3):
            c = get_column_letter(j)
            ws[f"{c}3"] = cn
            ws[f"{c}4"] = field
            ws[f"{c}5"] = key
            ws[f"{c}{FIRST_ROW}"] = _wss(code_rng, f"{c}$4", [o.replace("{c}", c) for o in opts], n)
            if key == "mkt:amount_nd" or key.startswith("hist:"):
                ws[f"{c}2"] = days if key == "mkt:amount_nd" else dt.date(int(key.split(":")[2]), 12, 31)
                ws[f"{c}2"].fill = FILL_PARAM
                ws[f"{c}2"].font = Font(bold=True, color="0000CC")
            ws.column_dimensions[c].width = 16
            ws[f"{c}4"].fill = FILL_CODE
            ws[f"{c}5"].fill = FILL_KEY
            ws[f"{c}5"].font = Font(size=8, color="A6A6A6")
        for j in range(1, len(cols) + 3):
            h = ws.cell(3, j)
            h.fill = FILL_HEAD
            h.font = Font(bold=True, color="FFFFFF")
            h.alignment = Alignment(wrap_text=True, vertical="center")
        ws.row_dimensions[3].height = 42
        ws.column_dimensions["A"].width = 12
        ws.column_dimensions["B"].width = 12
        for i, (code, name) in enumerate(secs.itertuples(index=False), start=FIRST_ROW):
            ws.cell(i, 1, code)
            ws.cell(i, 2, name)
        ws.freeze_panes = f"C{FIRST_ROW}"
    wb.remove(keep)

    if "行情" in pages:
        _universe_sheet(wb)
    _guide_sheet(wb, pages, n)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def _universe_sheet(wb) -> None:
    cs = wb.create_sheet("全A代码表")
    cs["A1"] = "全A代码表｜Wind 板块成分（全部A股）。刷新后，更新程序会据此识别新股/退市，并自动重建本取数表。"
    cs["A1"].font = Font(bold=True, size=12, color="1F3864")
    cs["A2"], cs["B2"] = "参数", "日期"
    cs["C2"] = "=WORKDAY(TODAY(),-1)"
    cs["C2"].number_format = "yyyy-mm-dd"
    cs["C2"].fill = FILL_PARAM
    cs["A3"] = "板块ID→"
    cs["B3"] = "a001010100000000"
    cs["B3"].fill = FILL_CODE
    cs["C3"] = "← Wind“全部A股”板块代码；若刷新报错，用 Wind 函数向导 WSET→板块成分 查到正确 sectorid 替换"
    cs["C3"].font = Font(italic=True, color="7F7F7F")
    cs["A5"] = '=WSET("sectorconstituent","date="&TEXT($C$2,"yyyy-mm-dd")&";sectorid="&$B$3)'
    cs.column_dimensions["A"].width = 14
    cs.column_dimensions["B"].width = 14
    cs.column_dimensions["C"].width = 14


def _guide_sheet(wb, pages: tuple[str, ...], n: int) -> None:
    dates = {DAILY_PAGES: "2. 《一致预期》《行情》的 C2 是日期参数（黄色格），默认取最近工作日。每次更新数据前刷新这一份。",
             FIN_PAGES: "2. 两页的 C2 是报告期（黄色格），默认取最新报告期。4 月底、8 月底、10 月底财报披露完后刷新；1-4 月年报陆续披露时也可以刷新。平时不用打开。",
             }.get(pages, "2. 三张表的 C2 是日期参数（黄色格）。日常：《一致预期》《行情》填最近交易日；《财务》填最新报告期。")
    guide = wb.create_sheet("使用说明", 0)
    lines = [
        "Wind 取数表 · 使用说明",
        "",
        "1. 在装有 Wind 终端的电脑上用 Excel 打开本文件（Wind 插件需已登录）。",
        dates,
        "3. 点 Wind 插件的“刷新”（或 Ctrl+Alt+F9 全部重算），等所有单元格出数后，保存并关闭。",
        "4. 在投研工作台“财务筛选”点“更新财务数据”：读取本文件，以快照形式写入数据库并重新计算。",
        "",
        "补历史数据：把 C2 改成历史日期/历史报告期 → 刷新 → 保存 → 点“更新财务数据”，可重复多次，每次都会作为一条新快照入库。",
        "若某一列刷新后全是错误：说明该列第 4 行的 Wind 字段代码不对，用 Wind 函数向导搜索该中文指标名，把正确代码填进第 4 行即可。",
        "代码列表：按数据库里的在市证券生成。《全A代码表》刷新后，更新程序会发现新股/退市并自动重建本表（下次打开即包含新股）。",
        *(["《财务-年报》：每年 1-4 月年报陆续披露时与《财务》（一季报）一起刷新；其余时间刷新也无妨（重复数据会自动覆盖）。"] if "财务-年报" in pages else []),
        "",
        f"本表生成时间：{dt.datetime.now():%Y-%m-%d %H:%M}；证券数：{n}",
    ]
    for i, t in enumerate(lines, 1):
        guide.cell(i, 1, t)
    guide["A1"].font = Font(bold=True, size=14, color="1F3864")
    guide.column_dimensions["A"].width = 140


def _has_col(con, table, col):
    return bool(con.execute("select count(*) from information_schema.columns where table_name=? and column_name=?",
                            [table, col]).fetchone()[0])


def _latest_report_period(d: dt.date) -> dt.date:
    """按法定披露截止日推断“最新已披露完毕”的报告期。"""
    y = d.year
    cands = [(dt.date(y, 10, 31), dt.date(y, 9, 30)), (dt.date(y, 8, 31), dt.date(y, 6, 30)),
             (dt.date(y, 4, 30), dt.date(y, 3, 31))]
    for deadline, period in cands:
        if d >= deadline:
            return period
    return dt.date(y - 1, 9, 30)


# ================================================================ 导入
def file_hash(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _to_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, (int, float)) and 20000 < v < 80000:  # Excel 序列号
        return (dt.datetime(1899, 12, 30) + dt.timedelta(days=float(v))).date()
    if isinstance(v, str):
        s = v.strip().replace("/", "-")
        m = re.match(r"(\d{4})-?(\d{1,2})-?(\d{1,2})", s)
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
    return None


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def _auto_scale_money(s: pd.Series) -> pd.Series:
    """金额列：若看起来是“元”（中位数绝对值 > 10 万），换算成亿元。"""
    med = s.abs().median()
    return s / 1e8 if pd.notna(med) and med > 1e5 else s


def import_workbench_template(con, path: Path, source_file: str) -> dict:
    """导入《Wind取数表.xlsx》（任何一张表都可以单独导入；空表/未刷新的表自动跳过）。"""
    with closing(openpyxl.load_workbook(path, data_only=True, read_only=True)) as wb:
        return _import_template(con, wb, source_file)


def _import_template(con, wb, source_file: str) -> dict:
    now = dt.datetime.now()
    out = {}
    for title in ("一致预期", "行情", "财务", "财务-年报"):
        if title not in wb.sheetnames:
            continue
        ws = wb[title]
        rows = list(ws.iter_rows(min_row=1, values_only=True))
        if len(rows) < FIRST_ROW:
            continue
        d = _to_date(rows[1][2])
        keys = rows[4]
        data = pd.DataFrame(rows[FIRST_ROW - 1:], columns=[f"c{i}" for i in range(len(keys))])
        data = data[data["c0"].astype(str).str.match(r"^\d{6}\.(SH|SZ|BJ)$", na=False)]
        codes = data["c0"].astype(str)
        if d is None or data.empty:
            continue
        recs, info = [], {}
        if title == "一致预期":
            base = rows[1][5]
            try:
                base = int(base)
            except (TypeError, ValueError):
                base = d.year - 1 if d.month >= 5 else d.year - 2
        for j, key in enumerate(keys):
            if not key or ":" not in str(key):
                continue
            kind, *rest = str(key).split(":")
            col = data[f"c{j}"]
            if kind == "info":
                info[rest[0]] = col.astype(str).where(col.notna() & ~col.astype(str).str.startswith("#"))
                continue
            v = _num(col)
            if v.notna().sum() == 0:
                continue
            if kind == "cons":
                item, k = rest[0], int(rest[1])
                recs.append(pd.DataFrame({"code": codes, "asof_date": d, "fiscal_year": base + k, "item": item,
                                          "value": v, "source": "wind_west90", "source_file": source_file,
                                          "imported_at": now}))
            elif kind == "mkt":
                item = rest[0]
                if item == "amount_nd":
                    n = pd.to_numeric(rows[1][j], errors="coerce")
                    if not n >= 1:
                        out["成交额"] = "《行情》页成交额列第 2 行不是天数，这一列没有导入"
                        continue
                    item, v = "amount_6m", v / n / 1e4
                    if not _amount_ok(v, data, keys):
                        out["成交额"] = "《行情》页成交额和总市值对不上，请检查单位（应为万元）和第 2 行的天数，这一列没有导入"
                        continue
                if item in ("market_cap",):
                    v = _auto_scale_money(v)
                if item == "total_shares":
                    med = v.abs().median()
                    v = v / 1e8 if pd.notna(med) and med > 1e4 else v
                recs.append(pd.DataFrame({"code": codes, "trade_date": d, "item": item, "value": v,
                                          "source": "wind", "fetched_at": now}))
            elif kind == "fin":
                item = rest[0]
                it = next((x for x in ITEMS if x.key == item), None)
                if it and it.unit == "亿元":
                    v = _auto_scale_money(v)
                recs.append(pd.DataFrame({"code": codes, "period": d, "item": item, "value": v,
                                          "source": "wind", "fetched_at": now}))
            elif kind == "hist":
                item, period = rest[0], _to_date(rows[1][j])
                if period is None:
                    out["历史年末"] = f"《{title}》页“{rows[2][j]}”第 2 行不是日期，这一列没有导入"
                    continue
                if period == d:          # 和本页报告期相同，以跟 C2 走的那一列为准
                    continue
                recs.append(pd.DataFrame({"code": codes, "period": period, "item": item, "value": _auto_scale_money(v),
                                          "source": "wind", "fetched_at": now}))
        if not recs and not any(x.notna().any() for x in info.values()):
            out[title] = "未刷新（无数值），跳过"
            continue
        df = pd.concat(recs).dropna(subset=["value"]) if recs else pd.DataFrame()
        if title == "一致预期":
            n = db.upsert_df(con, "cons_snap", df, ["code", "asof_date", "fiscal_year", "item", "source"])
            cover = df[df["item"] == "np_mean"]["code"].nunique() if n else 0
            out[title] = f"截止 {d}，E1-E3={base + 1}-{base + 3}，覆盖 {cover} 只，{n} 条"
        elif title == "行情":
            n = db.upsert_df(con, "mkt_snap", df, ["code", "trade_date", "item", "source"])
            if info.get("name") is not None:
                sec = pd.DataFrame({"code": codes, "name": info.get("name"), "sw_l1": info.get("sw_l1")})
                _merge_security(con, sec.dropna(subset=["name"]))
            out[title] = f"交易日 {d}，{n} 条"
        else:
            df = df.drop_duplicates(["code", "period", "item"], keep="first")  # 两列填了同一个报告期时不重复入库
            n = db.upsert_df(con, "fin_fact", df, ["code", "period", "item", "source"])
            out[title] = f"报告期 {d}，{df['item'].nunique() if n else 0} 个科目，{n} 条"
    # 全A代码表 → 在市证券
    if "全A代码表" in wb.sheetnames:
        codes = set()
        for r in wb["全A代码表"].iter_rows(min_row=4, values_only=True):
            for v in r or ():
                if v and re.match(r"^\d{6}\.(SH|SZ|BJ)$", str(v).strip()):
                    codes.add(str(v).strip())
        if len(codes) > 3000:   # 刷新成功才更新在市标记
            old = {r[0] for r in con.execute("select code from security where coalesce(active,true)").fetchall()}
            new, gone = codes - old, old - codes
            con.register("_c", pd.DataFrame({"code": sorted(codes)}))
            con.execute("update security set active = (code in (select code from _c))")
            con.execute("insert into security (code, active, updated_at) select code, true, current_timestamp "
                        "from _c where code not in (select code from security)")
            con.unregister("_c")
            out["全A代码表"] = f"在市 {len(codes)} 只；新增 {len(new)}，退市/剔除 {len(gone)}"
            out["_universe_changed"] = bool(new or gone)
    return out


def _amount_ok(amount: pd.Series, data: pd.DataFrame, keys) -> bool:
    """日均成交额 ÷ 总市值的中位数应在 0.01%~50%。单位错会差一万倍，天数错会差几十倍以上；没有总市值时不判断。"""
    if "mkt:market_cap" not in keys:
        return True
    cap = _auto_scale_money(_num(data[f"c{list(keys).index('mkt:market_cap')}"]))
    med = (amount / cap.where(cap > 0)).median()
    return pd.isna(med) or 1e-4 <= med <= 0.5


def _merge_security(con, sec: pd.DataFrame):
    con.register("_s", sec)
    con.execute("""
        update security t set name = s.name, sw_l1 = coalesce(s.sw_l1, t.sw_l1),
               is_st = s.name like '%ST%', updated_at = current_timestamp
        from _s s where t.code = s.code""")
    con.execute("""
        insert into security (code, name, sw_l1, is_st, updated_at, active)
        select s.code, s.name, s.sw_l1, s.name like '%ST%', current_timestamp, true
        from _s s where s.code not in (select code from security)""")
    con.unregister("_s")


# ---------------------------------------------------------------- 邹佩轩模板 / 通用 Wind 导出
_HDR_RE = re.compile(r"\[(\S+?)\]\s*([^\[\n]+)")
_PERIOD_WORDS = {"一季": (3, 31), "中报": (6, 30), "半年": (6, 30), "三季": (9, 30), "年报": (12, 31)}


def _parse_header(text: str) -> dict:
    """解析 Wind 导出表头：'营业总收入\\n[报告期]2026三季\\n[单位]亿元' → {name, 报告期, 单位, ...}"""
    text = str(text or "")
    out = {"name": text.split("\n")[0].split("[")[0].strip()}
    for k, v in _HDR_RE.findall(text):
        out[k] = v.strip()
    return out


def _parse_period(s: str):
    if not s:
        return None
    d = _to_date(s)
    if d:
        return d
    m = re.match(r"(\d{4})\s*(一季|中报|半年|三季|年报)", s)
    if m:
        mm, dd = _PERIOD_WORDS[m[2]]
        return dt.date(int(m[1]), mm, dd)
    return None


def _unit_scale(u: str) -> float:
    u = (u or "").strip()
    if u.startswith("亿"):
        return 1.0
    if u.startswith("万"):
        return 1e-4
    if u.startswith("元") or u == "":
        return 1e-8
    return 1.0


CN_TO_ITEM = {it.cn: it.key for it in ITEMS}
CN_TO_ITEM.update({"营业收入": "revenue", "归属母公司股东的净利润": "net_profit_parent",
                   "归属于母公司股东的净利润": "net_profit_parent", "扣除非经常性损益后的净利润": "np_deducted",
                   "经营活动产生的现金流量净额": "operating_cash_flow", "归属母公司股东的权益": "equity_parent",
                   "固定资产": "fixed_assets_total", "在建工程": "cip", "应收票据及应收账款": None})
CN_TO_MKT = {"总市值": "market_cap", "总市值2": "market_cap", "股息率": "dy_ttm", "股息率(近12个月)": "dy_ttm",
             "总股本": "total_shares", "收盘价": "close", "市净率PB(LF)": "pb_reported", "市净率PB(MRQ)": "pb_reported"}


def import_wind_export(con, path: Path, source_file: str) -> dict:
    """导入任意 Wind 导出/插件表：识别含“[报表年度]/[报告期]/[交易日期]/[截止日期]”参数的表头。
    支持：邹佩轩模板《全部A股-万得90天前瞻预测》、Wind 数据浏览器导出的财务/行情表。"""
    with closing(openpyxl.load_workbook(path, data_only=True, read_only=True)) as wb:
        return _import_export(con, wb, source_file)


def _import_export(con, wb, source_file: str) -> dict:
    now = dt.datetime.now()
    out = {}
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(min_row=1, max_row=8000, values_only=True))
        # 找代码列：第一行中出现“代码/Code/证券代码”的行，且下面是 6 位代码
        hdr_row, code_col = None, None
        for i, r in enumerate(rows[:10]):
            for j, v in enumerate(r or ()):
                if str(v).strip() in ("代码", "Code", "证券代码", "Wind代码"):
                    hdr_row, code_col = i, j
                    break
            if hdr_row is not None:
                break
        if hdr_row is None:
            continue
        # 参数表头可能在代码表头同一行，也可能在上一行（邹佩轩模板：第 2 行中文+参数，第 3 行字段代码）
        cand_rows = [hdr_row] + ([hdr_row - 1] if hdr_row > 0 else [])
        body = [r for r in rows[hdr_row + 1:] if r and len(r) > code_col and
                re.match(r"^\d{6}\.(SH|SZ|BJ)$", str(r[code_col] or "").strip())]
        if not body:
            continue
        codes = pd.Series([str(r[code_col]).strip() for r in body])
        cons, mkt, fin = [], [], []
        ncol = max(len(r) for r in body)
        for j in range(ncol):
            if j == code_col:
                continue
            meta = {}
            for ri in cand_rows:
                t = rows[ri][j] if j < len(rows[ri]) else None
                if t and "[" in str(t):
                    meta = _parse_header(t)
                    break
                if t and not meta:
                    meta = {"name": str(t).split("\n")[0].strip()}
            name = meta.get("name", "")
            if not name:
                continue
            v = pd.to_numeric(pd.Series([r[j] if j < len(r) else None for r in body]), errors="coerce")
            if v.notna().sum() == 0:
                continue
            unit = _unit_scale(meta.get("单位", "")) if "单位" in meta else None
            if name.startswith("预测净利润平均值") or name.startswith("预测净利润标准差"):
                yr = int(re.sub(r"\D", "", meta.get("报表年度", "0")) or 0)
                asof = _to_date(meta.get("截止日期") or meta.get("交易日期"))
                if not yr or not asof:
                    continue
                item = "np_mean" if "平均值" in name else "np_std"
                vv = v * (unit if unit is not None else 1.0)
                cons.append(pd.DataFrame({"code": codes, "asof_date": asof, "fiscal_year": yr, "item": item,
                                          "value": vv, "source": "wind_west90", "source_file": source_file,
                                          "imported_at": now}))
            elif name in CN_TO_MKT:
                d = _to_date(meta.get("交易日期") or meta.get("截止日期") or meta.get("日期"))
                if not d:
                    continue
                key = CN_TO_MKT[name]
                vv = v * unit if (unit is not None and key == "market_cap") else v
                if key == "market_cap" and unit is None:
                    vv = _auto_scale_money(v)
                mkt.append(pd.DataFrame({"code": codes, "trade_date": d, "item": key, "value": vv,
                                         "source": "wind", "fetched_at": now}))
            elif CN_TO_ITEM.get(name):
                p = _parse_period(meta.get("报告期", ""))
                if not p:
                    continue
                key = CN_TO_ITEM[name]
                vv = v * unit if unit is not None else _auto_scale_money(v)
                fin.append(pd.DataFrame({"code": codes, "period": p, "item": key, "value": vv,
                                         "source": "wind", "fetched_at": now}))
        res = []
        if cons:
            df = pd.concat(cons).dropna(subset=["value"])
            n = db.upsert_df(con, "cons_snap", df, ["code", "asof_date", "fiscal_year", "item", "source"])
            res.append(f"一致预期 {n} 条（截止 {sorted(set(df['asof_date']))}，年度 {sorted(set(df['fiscal_year']))}）")
        if mkt:
            df = pd.concat(mkt).dropna(subset=["value"])
            res.append(f"行情 {db.upsert_df(con, 'mkt_snap', df, ['code', 'trade_date', 'item', 'source'])} 条")
        if fin:
            df = pd.concat(fin).dropna(subset=["value"])
            res.append(f"财务 {db.upsert_df(con, 'fin_fact', df, ['code', 'period', 'item', 'source'])} 条"
                       f"（报告期 {sorted(set(str(x) for x in df['period']))}）")
        if res:
            out[ws.title] = "；".join(res)
    return out
