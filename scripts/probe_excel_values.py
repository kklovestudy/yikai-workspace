"""实测 Excel 错误值经 openpyxl / python-calamine 读出来是什么形态（技术设计 6.1、M0 契约）。

用法：
  python scripts/probe_excel_values.py sample out.xlsx      # 手造一份带错误值的小 Excel
  python scripts/probe_excel_values.py probe  out.xlsx      # 用两个库读它，打印对照表（Markdown）
  python scripts/probe_excel_values.py compare database01.xlsx   # 真实取数表：两个库逐格对比 + 耗时

手造样例直接按 Excel 保存时的 XML 写出：错误单元格是 t="e" 且带缓存值 <v>#N/A</v>，
公式文本单元格是 t="str"，未计算过的公式没有 <v>。这正是 Excel 存盘后的样子；
openpyxl 自己写公式时不会写缓存值，所以不用它来造样例。
只依赖标准库；probe / compare 需要装 openpyxl 和 python-calamine。兼容 Python 3.10。
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

SHEET = "errors"

# (用例名, 单元格 XML 的属性与内容)；r 属性在写出时补上
CASES: list[tuple[str, str]] = [
    ("数值 1.5", "<v>1.5</v>"),
    ("整数 0（EDB 占位）", "<v>0</v>"),
    ("日期 2026-12-18", 's="1"><v>46374</v>'),
    ("#N/A", 't="e"><f>NA()</f><v>#N/A</v>'),
    ("#DIV/0!", 't="e"><f>1/0</f><v>#DIV/0!</v>'),
    ("#VALUE!", 't="e"><f>"a"+1</f><v>#VALUE!</v>'),
    ("#NAME?（缺 Wind 插件）", 't="e"><f>_xll.WSD("000001.SH","close")</f><v>#NAME?</v>'),
    ("#REF!", 't="e"><f>#REF!+1</f><v>#REF!</v>'),
    ("#NUM!", 't="e"><f>SQRT(-1)</f><v>#NUM!</v>'),
    ("#NULL!", 't="e"><f>A1 B1</f><v>#NULL!</v>'),
    ("#GETTING_DATA", 't="e"><f>_xll.WSS("600519.SH","close")</f><v>#GETTING_DATA</v>'),
    ("公式文本 Loading...", 't="str"><f>_xll.WSS("600519.SH","pe")</f><v>Loading...</v>'),
    ("公式文本 Retrieving...", 't="str"><f>_xll.EDB("M0001")</f><v>Retrieving...</v>'),
    ("没有缓存值的公式", "><f>1+1</f>"),
    ("空字符串（共享字符串）", 't="s"><v>0</v>'),
    ("布尔 TRUE", 't="b"><v>1</v>'),
    ("文本 '000333（前导零）", 't="s"><v>1</v>'),
]
SHARED = ["", "000333"]


def _sheet_xml() -> str:
    header = (
        '<row r="1"><c r="A1" t="inlineStr"><is><t>case</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>value</t></is></c></row>'
    )
    rows = [header]
    for i, (name, body) in enumerate(CASES, start=2):
        if body.startswith("<"):
            cell = f'<c r="B{i}">{body}</c>'
        else:
            cell = f'<c r="B{i}" {body}</c>'
        rows.append(
            f'<row r="{i}"><c r="A{i}" t="inlineStr"><is><t>{escape(name)}</t></is></c>{cell}</row>'
        )
    # 再放一行完全空白的 B 列（只有 A 列），看“缺单元格”读出来是什么
    n = len(CASES) + 2
    rows.append(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>空白单元格</t></is></c></row>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(rows)}</sheetData></worksheet>"
    )


def make_sample(path: Path) -> Path:
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{SHEET}" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        "</Relationships>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
        '<borders count="1"><border/></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
        "</styleSheet>"
    )
    sst = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(SHARED)}" '
        f'uniqueCount="{len(SHARED)}">'
        + "".join(f"<si><t>{escape(s)}</t></si>" for s in SHARED)
        + "</sst>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/worksheets/sheet1.xml", _sheet_xml())
        z.writestr("xl/styles.xml", styles)
        z.writestr("xl/sharedStrings.xml", sst)
    return path


def _fmt(v) -> str:
    return f"{type(v).__name__}: {v!r}"


def read_openpyxl(path: Path, read_only: bool = True, data_only: bool = True) -> list:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=read_only, data_only=data_only)
    try:
        rows = list(wb[SHEET].iter_rows(min_row=2, values_only=True))
    finally:
        wb.close()
    return [r[1] if len(r) > 1 else None for r in rows]


def read_calamine(path: Path) -> list:
    from python_calamine import CalamineWorkbook

    wb = CalamineWorkbook.from_path(str(path))
    try:
        rows = wb.get_sheet_by_name(SHEET).to_python(skip_empty_area=False)
    finally:
        close = getattr(wb, "close", None)
        if close:
            close()
    return [r[1] if len(r) > 1 else None for r in rows[1:]]


def probe(path: Path) -> dict:
    names = [c[0] for c in CASES] + ["空白单元格"]
    res = {
        "openpyxl(read_only, data_only)": read_openpyxl(path, True, True),
        "openpyxl(data_only=False)": read_openpyxl(path, True, False),
        "calamine": read_calamine(path),
    }
    table = []
    for i, n in enumerate(names):
        table.append({"case": n, **{k: (v[i] if i < len(v) else "<缺行>") for k, v in res.items()}})
    return {"cases": table}


def print_probe(path: Path) -> None:
    import openpyxl

    try:
        from importlib.metadata import version

        calv = version("python-calamine")
    except Exception:  # noqa: BLE001
        calv = "?"
    data = probe(path)
    cols = [k for k in data["cases"][0] if k != "case"]
    print(
        f"openpyxl {openpyxl.__version__} · python-calamine {calv} · Python {sys.version.split()[0]}\n"
    )
    print("| 用例 | " + " | ".join(cols) + " |")
    print("| --- | " + " | ".join("---" for _ in cols) + " |")
    for row in data["cases"]:
        cells = [f"`{_fmt(row[c])}`".replace("|", "\\|") for c in cols]
        print(f"| {row['case']} | " + " | ".join(cells) + " |")


# ---------------------------------------------------------------- 真实取数表逐格对比
def _norm(v):
    if isinstance(v, dt.datetime):
        return ("date", v.replace(microsecond=0))
    if isinstance(v, dt.date):
        return ("date", dt.datetime(v.year, v.month, v.day))
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, (int, float)):
        return ("num", float(v))
    if v is None or v == "":
        return ("empty", None)
    return ("str", str(v))


def compare(path: Path) -> dict:
    import openpyxl
    from python_calamine import CalamineWorkbook

    t0 = time.perf_counter()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ox = {ws.title: list(ws.iter_rows(values_only=True)) for ws in wb.worksheets}
    wb.close()
    t1 = time.perf_counter()
    cw = CalamineWorkbook.from_path(str(path))
    # 注意：to_python 默认 skip_empty_area=True 会裁掉左上的空行空列，绝对列号会错位
    ca = {n: cw.get_sheet_by_name(n).to_python(skip_empty_area=False) for n in cw.sheet_names}
    t2 = time.perf_counter()
    out = {"openpyxl_s": round(t1 - t0, 2), "calamine_s": round(t2 - t1, 2), "sheets": {}}
    for name, rows in ox.items():
        crow = ca.get(name, [])
        kinds: dict[str, int] = {}
        diffs = []
        n = max(len(rows), len(crow))
        for i in range(n):
            a = rows[i] if i < len(rows) else ()
            b = crow[i] if i < len(crow) else []
            for j in range(max(len(a), len(b))):
                va = a[j] if j < len(a) else None
                vb = b[j] if j < len(b) else None
                na, nb = _norm(va), _norm(vb)
                key = f"{type(va).__name__}->{type(vb).__name__}"
                kinds[key] = kinds.get(key, 0) + 1
                same = na == nb or (
                    na[0] == nb[0] == "num" and abs(na[1] - nb[1]) <= 1e-9 * max(1, abs(na[1]))
                )
                if not same and len(diffs) < 5:
                    diffs.append(
                        {"cell": f"r{i + 1}c{j + 1}", "openpyxl": repr(va), "calamine": repr(vb)}
                    )
                if not same:
                    kinds["DIFF"] = kinds.get("DIFF", 0) + 1
        out["sheets"][name] = {"rows": [len(rows), len(crow)], "types": kinds, "diffs": diffs}
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in {"sample", "probe", "compare"}:
        print(__doc__)
        return 2
    cmd, p = argv[0], Path(argv[1])
    if cmd == "sample":
        make_sample(p)
        print(f"已写出 {p}")
    elif cmd == "probe":
        print_probe(p)
    else:
        print(json.dumps(compare(p), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
