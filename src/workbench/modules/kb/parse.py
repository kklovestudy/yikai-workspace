"""Obsidian 公司一页纸（公司主页.md）和边际变化（边际变化.md）的解析（PRD 附录 A，技术设计 6.4）。

只做纯函数：输入文本，输出字典和问题清单，不碰文件系统。真实库里的写法比契约宽：
- 二级标题前可能带“一、”“1.”编号，“下一次更新问题”常写成“下一次更新需回答的问题”；
- 字段行常写成 `- **事件：** …` 或 `- **影响方向**：…`，冒号全角半角都有；
- 边际变化标题常带后缀：`## 2026-11-06（资料日期 2026-11-03）`、`## 2026-11-09｜评级下调`；
- 少数边际变化用表格记录（资料日期 | 事件 | 影响方向 | …），按表格读出，同时在待补清单提示不是契约写法。
不符合契约的地方都进问题清单，由编目层汇总成待补清单；能读出来的内容照常显示。
"""

from __future__ import annotations

import datetime as dt
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import yaml

RATINGS = ("Buy", "Hold", "Sell")
CURRENCIES = ("CNY", "HKD", "USD")
DIRECTIONS = ("正面", "中性", "负面")

# 8 节正文：键、显示名、识别关键词（按顺序尝试，命中第一个）
SECTIONS: list[tuple[str, str, tuple[str, ...]]] = [
    ("scope", "资料范围与日期", ("资料范围",)),
    ("view", "当前认识", ("当前认识",)),
    ("evidence", "关键证据与口径", ("关键证据",)),
    ("change", "观点变化与分歧", ("观点变化", "分歧")),
    ("valuation", "估值记录", ("估值记录", "估值")),
    ("catalyst", "催化剂与预期跟踪", ("催化剂",)),
    ("questions", "下一次更新问题", ("下一次更新", "更新问题")),
    ("entry", "研究入口", ("研究入口",)),
    ("log", "页面更新记录", ("页面更新记录", "更新记录")),
]
SECTION_LABEL = {k: label for k, label, _ in SECTIONS}
# 第 8 节可以合并成一个标题，也可以拆成“研究入口”“页面更新记录”两个，任一存在都算有
REQUIRED_SECTIONS = ("scope", "view", "evidence", "change", "valuation", "catalyst", "questions")

FIELDS = ("事件", "影响方向", "证据", "对原有逻辑的修正", "后续验证点")
FIELD_KEYS = {"事件": "event", "影响方向": "direction_raw", "证据": "evidence",
              "对原有逻辑的修正": "revision", "后续验证点": "followup"}
# 字段名的别写：常见简写照常认；旧模板（边际方向、事件内容、信息来源）也认，但提示改成契约写法
FIELD_ALIASES = {"验证点": "后续验证点", "证伪/验证点": "后续验证点", "修正": "对原有逻辑的修正",
                 "对旧判断的修正": "对原有逻辑的修正"}
LEGACY_ALIASES = {"事件内容": "事件", "边际方向": "影响方向", "信息来源": "证据", "来源": "证据"}
_ALL_LABELS = sorted({*FIELDS, *FIELD_ALIASES, *LEGACY_ALIASES}, key=len, reverse=True)

_FM = re.compile(r"\A\ufeff?---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_H2 = re.compile(r"^##\s+(.+?)\s*#*\s*$")
_H23 = re.compile(r"^(#{2,3})\s+(.+?)\s*#*\s*$")
_NUM_PREFIX = re.compile(r"^(?:[一二三四五六七八九十]+[、.．]|\d+[.、．)]|第[一二三四五六七八九十]+[节部分]\s*)\s*")
_DATE = re.compile(r"(\d{4})([-/.])(\d{1,2})\2(\d{1,2})(?!\d)")  # 分隔符前后一致，2027-03/04 不算日
_DATE_HEAD = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_DATE_HEAD_COMPACT = re.compile(r"^[\[【]?(\d{4})(\d{2})(\d{2})[\]】]?(?!\d)")  # 旧模板：### [20261106] 标题
_YM = re.compile(r"(\d{4})[-/.](\d{1,2})(?:/(\d{1,2}))?(?![-/.\d])")
_CN_DATE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?")
_CN_YEAR = re.compile(r"(\d{4})\s*年")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FIELD_LINE = re.compile(
    r"^[-*+]\s+\**\s*(" + "|".join(map(re.escape, _ALL_LABELS)) + r")\s*\**\s*[：:]\s*\**\s*(.*?)\s*$"
)
_RANGE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(?:[-–—~～至]|to)\s*([0-9]+(?:\.[0-9]+)?)\s*$")
_FOLDER = re.compile(r"^(?P<name>.+)_(?P<code>[0-9]{4,6}(?:\.[A-Za-z]{2})?)$")
# “未”多半表示还没有结果（未公布、未验证），但“未达预期”“未中标”本身就是结果。
# 认不准的仍算待核查（多提醒一次，好过悄悄漏掉）；前面带“尚、仍、还、暂”的一律是还没有结果。
_PENDING_WORDS = re.compile(
    r"待|尚无|暂无|跟踪中|观察|(?:尚|仍|还|暂)未"
    r"|未(?!达|及预期|超预期|如期|能如期|中标|中选|通过|获批|获通过)"
)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


@dataclass
class Issue:
    item: str  # 待补清单的“缺什么”，短
    detail: str = ""


@dataclass
class Profile:
    attrs: dict[str, Any]
    sections: list[dict[str, str]]  # [{key, title, md}]，按原文顺序；未识别的标题 key=""
    catalysts: list[dict[str, Any]]
    issues: list[Issue] = field(default_factory=list)
    is_company: bool = True


# ---------------------------------------------------------------- 通用
def split_frontmatter(text: str) -> tuple[dict[str, Any], str, str | None]:
    """返回 (属性, 正文, 错误)。属性 YAML 写错时不抛，正文照常返回。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    m = _FM.match(text)
    if not m:
        return {}, text, "没有文件属性（frontmatter）"
    body = text[m.end():]
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        return {}, body, f"文件属性不是合法 YAML：{str(e).splitlines()[0]}"
    if not isinstance(data, dict):
        return {}, body, "文件属性不是键值对"
    return {str(k): v for k, v in data.items()}, body, None


def text_value(v: Any) -> str:
    """属性值转成显示用字符串；YAML 会把 2026-11-06 读成 date、35.00 读成 float。"""
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float):
        if not math.isfinite(v):  # YAML 的 .nan、.inf
            return str(v)
        return f"{v:g}" if v != int(v) else f"{v:.2f}".rstrip("0").rstrip(".")
    if isinstance(v, (list, tuple)):
        return "、".join(text_value(x) for x in v)
    return str(v).strip()


def iso_date(v: Any) -> tuple[str | None, bool]:
    """(YYYY-MM-DD 或 None, 写法是否合法)。空值算合法（缺失另外判断）。"""
    if v is None or v == "":
        return None, True
    if isinstance(v, dt.datetime):
        return v.date().isoformat(), True
    if isinstance(v, dt.date):
        return v.isoformat(), True
    s = str(v).strip()
    if _ISO.match(s):
        try:
            dt.date.fromisoformat(s)
            return s, True
        except ValueError:
            return None, False
    m = _DATE.search(s)
    if m:
        try:
            return dt.date(int(m[1]), int(m[3]), int(m[4])).isoformat(), False
        except ValueError:
            pass
    return None, False


def parse_target(v: Any) -> dict[str, Any]:
    """目标价：数字或区间（30-35、30–35、30~35，中间可有空格）。区间的空间按中值算。"""
    raw = text_value(v)
    out: dict[str, Any] = {"raw": raw, "low": None, "high": None, "mid": None, "is_range": False, "ok": True}
    if not raw:
        return out
    s = raw.replace(",", "").replace("，", "")
    m = _RANGE.match(s)
    try:
        lo, hi = (float(m[1]), float(m[2])) if m else (float(s), float(s))
    except ValueError:
        out["ok"] = False
        return out
    if not all(math.isfinite(x) and x > 0 for x in (lo, hi)):  # nan、inf、0 和负数都不是目标价
        out["ok"] = False
        return out
    out.update(low=min(lo, hi), high=max(lo, hi), mid=(lo + hi) / 2, is_range=bool(m))
    return out


def normalize_code(raw: str, master_codes: set[str] | None = None) -> str | None:
    """Wind 写法：A 股 600887.SH，港股 4 位补零 0700.HK。缺后缀时按标的主数据补全，再按号段推断。"""
    s = nfc(str(raw or "")).strip().upper().replace(" ", "")
    if not s:
        return None
    m = re.match(r"^(?:HK)?0*(\d{1,5})\.HK$", s) or re.match(r"^HK0*(\d{1,5})$", s)
    if m:
        return m[1].zfill(4) + ".HK"
    m = re.match(r"^(\d{6})\.(SH|SZ|BJ)$", s)
    if m:
        return s
    m = re.match(r"^(SH|SZ|BJ)(\d{6})$", s)
    if m:
        return f"{m[2]}.{m[1]}"
    if re.match(r"^\d{6}$", s):
        if master_codes:
            for suf in ("SH", "SZ", "BJ"):
                if f"{s}.{suf}" in master_codes:
                    return f"{s}.{suf}"
        if s[0] == "6":
            return f"{s}.SH"
        if s[0] in "03":
            return f"{s}.SZ"
        if s[0] in "489":
            return f"{s}.BJ"
        return None
    if re.match(r"^\d{1,5}$", s):
        return s.lstrip("0").zfill(4) + ".HK"
    return None


def parse_folder(name: str) -> tuple[str, str] | None:
    """公司目录名 `公司名_代码` → (公司名, 代码原文)；不符合写法返回 None。"""
    m = _FOLDER.match(nfc(name))
    return (m["name"], m["code"]) if m else None


def infer_currency(code: str | None) -> str | None:
    if not code:
        return None
    return "HKD" if code.endswith(".HK") else "CNY"


# ---------------------------------------------------------------- 正文
def _section_key(title: str) -> str:
    t = _NUM_PREFIX.sub("", nfc(title)).strip()
    for key, _, words in SECTIONS:
        if any(w in t for w in words):
            return key
    return ""


def _is_fence(line: str) -> bool:
    """代码围栏的开头或结尾。同一行里又收尾的（```x```）是行内代码，不能当成进入代码块。"""
    s = line.strip()
    return s.startswith("```") and "`" not in s.lstrip("`")


def split_sections(body: str) -> tuple[str, list[dict[str, str]]]:
    """按二级标题切分。返回 (一级标题与第一个二级标题之间的引言, 各节)。"""
    intro: list[str] = []
    out: list[dict[str, str]] = []
    cur: dict[str, Any] | None = None
    fence = False
    for line in body.split("\n"):
        if _is_fence(line):
            fence = not fence
        m = None if fence else _H2.match(line)
        if m:
            if cur:
                cur["md"] = "\n".join(cur.pop("lines")).strip()
                out.append(cur)
            title = m.group(1).strip()
            cur = {"key": _section_key(title), "title": title, "lines": []}
        elif cur is None:
            if not line.startswith("# "):  # 一级标题本身不要
                intro.append(line)
        else:
            cur["lines"].append(line)
    if cur:
        cur["md"] = "\n".join(cur.pop("lines")).strip()
        out.append(cur)
    return "\n".join(intro).strip(), out


def md_tables(md: str) -> list[list[dict[str, str]]]:
    """取出正文里的 Markdown 表格，每张表为 [{表头: 单元格}]。"""
    tables: list[list[dict[str, str]]] = []
    lines = md.split("\n")
    i = 0
    while i < len(lines) - 1:
        a, b = lines[i].strip(), lines[i + 1].strip()
        if a.startswith("|") and re.match(r"^\|?\s*:?-{2,}", b):
            head = _cells(a)
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                cells = _cells(lines[j].strip())
                rows.append({h: (cells[k] if k < len(cells) else "") for k, h in enumerate(head)})
                j += 1
            tables.append(rows)
            i = j
        else:
            i += 1
    return tables


def _cells(line: str) -> list[str]:
    s = line.strip()
    s = s.removeprefix("|")
    s = s.removesuffix("|")
    return [strip_md(c) for c in re.split(r"(?<!\\)\|", s)]


def strip_md(s: str) -> str:
    """去掉行内强调、双链方括号，留纯文本（用于表格单元格和短字段）。"""
    s = s.strip()
    s = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", s)
    s = re.sub(r"\[\[([^\]]+)\]\]", r"\1", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    return s.strip()


def _col(row: dict[str, str], *names: str) -> str:
    for k, v in row.items():
        if any(n in k for n in names):
            return v
    return ""


def parse_when(text: str) -> tuple[str | None, str | None]:
    """催化剂“日期”列是自由文本：返回 (起始日, 截止日)，取文中最先出现的日期写法。
    2026-11-20 → 当天；2026-10 / 2026 年 10 月 → 月初到月末；2027-03/04 → 3 月初到 4 月末；2027 年 → 全年。
    “预计 2026-10（去年同期 2025-10-27）”取 2026-10。读不出日期返回 (None, None)，不判过期。"""
    s = text or ""
    cands: list[tuple[int, int, str, str]] = []  # (位置, 越具体越小, 起, 止)
    for m in _DATE.finditer(s):
        try:
            d = dt.date(int(m[1]), int(m[3]), int(m[4])).isoformat()
            cands.append((m.start(), 0, d, d))
        except ValueError:
            pass
    for m in _CN_DATE.finditer(s):
        y, mo = int(m[1]), int(m[2])
        if not 1 <= mo <= 12:
            continue
        if m[3]:
            try:
                d = dt.date(y, mo, int(m[3])).isoformat()
                cands.append((m.start(), 0, d, d))
                continue
            except ValueError:
                pass
        cands.append((m.start(), 1, dt.date(y, mo, 1).isoformat(), _month_end(y, mo).isoformat()))
    for m in _YM.finditer(s):
        y, mo = int(m[1]), int(m[2])
        mo2 = int(m[3]) if m[3] else mo
        if 1 <= mo <= 12 and 1 <= mo2 <= 12 and mo2 >= mo:
            cands.append((m.start(), 1, dt.date(y, mo, 1).isoformat(), _month_end(y, mo2).isoformat()))
    for m in re.finditer(r"(20\d{2})\s*(?:年\s*)?([QH])\s*([1-4])", s, re.IGNORECASE):
        y, kind, n = int(m[1]), m[2].upper(), int(m[3])
        if kind == "H" and n > 2:
            continue
        first, last = ((n - 1) * 3 + 1, n * 3) if kind == "Q" else ((n - 1) * 6 + 1, n * 6)
        cands.append((m.start(), 1, dt.date(y, first, 1).isoformat(), _month_end(y, last).isoformat()))
    if not cands:
        for m in [*_CN_YEAR.finditer(s), *re.finditer(r"(?<!\d)(20\d{2})(?!\d)", s)]:
            y = int(m[1])
            cands.append((m.start(), 2, dt.date(y, 1, 1).isoformat(), dt.date(y, 12, 31).isoformat()))
    if not cands:
        return None, None
    _, _, a, b = min(cands)
    return a, b


def _month_end(y: int, m: int) -> dt.date:
    nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def is_overdue(due: str | None, status: str, today: dt.date) -> bool:
    """过了截止日仍没有验证结果，或验证状态里自己写了“过期”的，标为待核查。"""
    if "过期" in (status or "") and not is_resolved(status.replace("已过期", "")):
        return True
    return bool(due and due < today.isoformat() and not is_resolved(status))


def is_resolved(status: str) -> bool:
    """验证状态里有“待/未/观察”等字样或为空，算还没有验证结果。"""
    s = (status or "").strip()
    return bool(s) and not _PENDING_WORDS.search(s)


def parse_catalysts(md: str, today: dt.date) -> list[dict[str, Any]]:
    """催化剂与预期跟踪节：取表头含“事件”和“日期”的表。过了截止日仍没有结果的标为待核查。"""
    out = []
    for rows in md_tables(md):
        if not rows or not any("事件" in h for h in rows[0]) or not any("日期" in h for h in rows[0]):
            continue
        for r in rows:
            event = _col(r, "事件")
            if not event:
                continue
            when = _col(r, "日期")
            start, due = parse_when(when)
            status = _col(r, "验证状态", "状态", "结果")
            overdue = is_overdue(due, status, today)
            out.append({
                "event": event, "date_raw": when, "start": start, "due": due,
                "type": _col(r, "类型"), "status": status, "overdue": overdue,
            })
    return out


# ---------------------------------------------------------------- 公司主页
def parse_profile(text: str, today: dt.date | None = None) -> Profile:
    today = today or dt.date.today()
    attrs, body, err = split_frontmatter(nfc(text))
    issues: list[Issue] = []
    if err:
        issues.append(Issue("文件属性读不出", err))
    if attrs and str(attrs.get("type", "")).strip() != "company":
        return Profile(attrs, [], [], [Issue("type 不是 company", f"type: {text_value(attrs.get('type'))}，未读取")], False)
    intro, secs = split_sections(body)
    # 第 1 节可以写成页首引用块：> 资料范围与日期：…
    if not any(s["key"] == "scope" for s in secs):
        quote = [ln for ln in intro.split("\n") if ln.startswith(">")]
        scope = [ln for ln in quote if "资料范围" in ln]
        if scope:
            secs.insert(0, {"key": "scope", "title": "资料范围与日期", "md": "\n".join(scope)})
    intro_rest = "\n".join(ln for ln in intro.split("\n") if "资料范围" not in ln).strip()
    if intro_rest:
        secs.insert(0, {"key": "intro", "title": "", "md": intro_rest})
    keys = {s["key"] for s in secs}
    missing = [SECTION_LABEL[k] for k in REQUIRED_SECTIONS if k not in keys]
    if not ({"entry", "log"} & keys):
        missing.append("研究入口与页面更新记录")
    if missing:
        issues.append(Issue("正文缺章节", "、".join(missing)))
    cat_md = "\n\n".join(s["md"] for s in secs if s["key"] == "catalyst")
    return Profile(attrs, secs, parse_catalysts(cat_md, today), issues)


# ---------------------------------------------------------------- 边际变化
def _direction(raw: str) -> str | None:
    """只认 正面 / 中性 / 负面；允许后面跟括号说明或句号（如“正面（股东回报）。”）。"""
    s = strip_md(raw).strip().rstrip("。.；;")
    for d in DIRECTIONS:
        if s == d or re.match(rf"^{d}\s*[（(，,：:；;。]", s):
            return d
    return None


def _split_points(text: str) -> list[str]:
    """后续验证点：多行列表拆成条目，单行按分号拆。"""
    items = []
    for ln in text.split("\n"):
        t = re.sub(r"^\s*(?:[-*+]|\d+[.、)]|- \[[ xX]\])\s*", "", ln).strip()
        if t:
            items.append(strip_md(t))
    if len(items) == 1 and "；" in items[0]:
        items = [x.strip() for x in items[0].split("；") if x.strip()]
    return items


def _entry_from_block(heading: str, lines: list[str]) -> dict[str, Any] | None:
    fields: dict[str, list[str]] = {}
    cur: str | None = None
    legacy = False
    for ln in lines:
        m = _FIELD_LINE.match(ln)  # 顶格的字段行
        if m:
            label = m.group(1)
            legacy = legacy or label in LEGACY_ALIASES
            cur = FIELD_ALIASES.get(label) or LEGACY_ALIASES.get(label) or label
            if cur in fields:  # 同一字段写了两次（如“修正”和“对原有逻辑的修正”）就接在后面
                fields[cur].append(m.group(2))
                continue
            fields[cur] = [m.group(2)] if m.group(2) else []
        elif cur is not None:
            fields[cur].append(ln)
    if not fields:
        return None
    vals = {FIELD_KEYS[k]: "\n".join(v).strip() for k, v in fields.items()}
    e = {k: vals.get(k, "") for k in FIELD_KEYS.values()}
    e["heading"] = heading
    e["direction"] = _direction(e["direction_raw"].split("\n")[0]) if e["direction_raw"] else None
    e["followups"] = _split_points(e["followup"]) if e["followup"] else []
    e["missing_fields"] = [k for k in FIELDS if k not in fields]
    e["legacy"] = legacy
    return e


def _head_date(heading: str) -> str | None:
    m = _DATE_HEAD.match(strip_md(heading)) or _DATE_HEAD_COMPACT.match(strip_md(heading))
    if not m:
        return None
    try:
        return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    except ValueError:
        return None


def _head_title(heading: str) -> str:
    """标题里日期之后的部分：`2026-11-09｜评级下调` → 评级下调。"""
    s = strip_md(heading)
    s = _DATE_HEAD.sub("", s, count=1) if _DATE_HEAD.match(s) else _DATE_HEAD_COMPACT.sub("", s, count=1)
    return s.lstrip(" ｜|-—:：").strip()


def parse_marginal(text: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[Issue]]:
    """返回 (属性, 条目, 问题)。条目按原文顺序，同一天多条按出现顺序编号。"""
    attrs, body, err = split_frontmatter(nfc(text))
    issues: list[Issue] = []
    if err:
        issues.append(Issue("边际变化文件属性读不出", err))
    elif str(attrs.get("type", "")).strip() not in ("marginal-change", ""):
        issues.append(Issue("边际变化 type 不是 marginal-change", f"type: {text_value(attrs.get('type'))}"))
    entries: list[dict[str, Any]] = []
    blocks: list[tuple[str, list[str]]] = []
    cur: tuple[str, list[str]] | None = None
    fence = False
    for ln in body.split("\n"):
        if _is_fence(ln):
            fence = not fence
        m = None if fence else _H23.match(ln)
        if m:
            cur = (m.group(2).strip(), [])
            blocks.append(cur)
        elif cur is not None:
            cur[1].append(ln)
    for head, lines in blocks:
        if strip_md(head).startswith("附录"):
            continue
        e = _entry_from_block(head, lines)
        if e is None:
            continue
        e["date"] = _head_date(head)
        e["title"] = _head_title(head) if e["date"] else strip_md(head)
        e["format"] = "list"
        entries.append(e)
    if not entries:  # 表格写法：资料日期 | 事件 | 影响方向 | 证据 | 修正 | 验证点
        for rows in md_tables(body):
            if not rows or not any("事件" in h for h in rows[0]) or not any("影响" in h for h in rows[0]):
                continue
            for r in rows:
                when = _col(r, "日期")
                d, ok = iso_date(when)
                follow = _col(r, "验证点")
                entries.append({
                    "heading": when, "date": d if ok else None, "title": "",
                    "event": _col(r, "事件"), "direction_raw": _col(r, "影响"),
                    "direction": _direction(_col(r, "影响")), "evidence": _col(r, "证据"),
                    "revision": _col(r, "修正"), "followup": follow,
                    "followups": _split_points(follow) if follow else [],
                    "missing_fields": [], "format": "table", "legacy": False,
                })
        if entries:
            issues.append(Issue("边际变化用表格记录", f"{len(entries)} 条按表格读出；契约写法是每条一个日期二级标题加 5 行字段"))
    seen: dict[str, int] = {}
    for e in entries:
        k = e["date"] or "?"
        seen[k] = seen.get(k, 0) + 1
        e["seq"] = seen[k]
    bad_dir = [e for e in entries if e["direction"] is None]
    if bad_dir:
        ex = "、".join(dict.fromkeys(strip_md(e["direction_raw"].split("\n")[0])[:16] or "（空）" for e in bad_dir[:3]))
        issues.append(Issue("影响方向不规范", f"{len(bad_dir)} 条不是 正面/中性/负面，如：{ex}"))
    no_date = [e for e in entries if not e["date"]]
    if no_date:
        ex = "、".join(strip_md(e["heading"])[:20] for e in no_date[:3])
        issues.append(Issue("边际变化日期不完整", f"{len(no_date)} 条标题没有完整的 YYYY-MM-DD，如：{ex}"))
    legacy = [e for e in entries if e.get("legacy")]
    if legacy:
        issues.append(Issue("边际变化是旧模板写法", f"{len(legacy)} 条用了 边际方向 / 事件内容 / 信息来源，契约写法是 影响方向 / 事件 / 证据"))
    miss = [e for e in entries if e["missing_fields"] and e["format"] == "list"]
    if miss:
        names = sorted({f for e in miss for f in e["missing_fields"]}, key=FIELDS.index)
        issues.append(Issue("边际变化缺字段", f"{len(miss)} 条缺 {'、'.join(names)}"))
    return attrs, entries, issues
