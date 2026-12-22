"""策略结果文件 strategy.json 的约定，所有量化策略共用一份。

登记的目录下，每个策略一个子文件夹，算完把结果写到 `<策略>/导出/strategy.json`。表格有哪些列、
漏斗有几步、参数是什么都写在文件里，页面照着显示，所以加新策略不用改工作台。

- 比例一律是小数（0.1 表示 10%），总市值单位是亿元人民币；
- 算不出的数写 null，不写 0；
- `状态` 以“入选”或“候补”开头，候补后面写原因。入选就是现在的持仓；
- 节奏各策略共用：只用当期数据，每月更新一次，每年 4、8、10 月底正式调仓。`kind` 是“调仓”时名单就是新持仓；
  是“月度提示”时持仓不动，`changes` 列出如果现在调仓会换谁。`next_rebalance` 是下一个计划调仓日。
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
OUT_DIR, OUT_FILE = "导出", "strategy.json"
PREFIX = "quant."
INFO_FILE = "strategy.json"  # 数据集版本里：除名单外的内容；名单在 data.parquet

FMTS = ("text", "yi", "x", "x1", "pct", "spct", "int", "flag", "date", "pp")
TEXT_FMTS = ("text", "date")
KINDS = ("调仓", "月度提示")
MOVES = ("调出", "调入")

_ID = re.compile(r"[a-z][a-z0-9_]{0,30}")
_CODE = re.compile(r"\d{6}\.(SH|SZ|BJ)|\d{4,5}\.HK")
_TEXTS = ("id", "name", "summary", "generated_at", "data_date", "kind", "report_period", "rebalance_rule",
          "next_rebalance")
# 列表里每一项必须有的键
_LISTS: dict[str, tuple[str, ...]] = {
    "funnel": ("step", "count"),
    "params": ("key", "label", "value"),
    "columns": ("key", "label", "fmt", "tip"),
    "changes": ("code", "name", "动作", "原因"),
    "stability": ("参数", "原值", "改为", "入选", "相同"),
}
_NUMBERS = {"count", "入选", "相同"}
_TEXT_ITEMS = ("notes", "sources")


@dataclass
class Strategy:
    path: Path
    info: dict[str, Any] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def selected(self) -> int:
        return sum(str(r["状态"]).startswith("入选") for r in self.rows)


def find_files(folder: Path) -> list[Path]:
    """登记的可以是总目录，也可以直接是某个策略的文件夹。"""
    own = folder / OUT_DIR / OUT_FILE
    found = sorted(p for p in folder.glob(f"*/{OUT_DIR}/{OUT_FILE}") if p.is_file())
    return ([own] if own.is_file() else []) + found


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def parse_time(text: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(text)
    if t.tzinfo is None:
        raise ValueError("没有时区")
    return t


def _check_head(d: dict[str, Any]) -> list[str]:
    bad = [f"缺少 {k}，或不是文字" for k in _TEXTS if not isinstance(d.get(k), str) or not d[k].strip()]
    if bad:
        return bad
    if not _ID.fullmatch(d["id"]):
        bad.append(f"id“{d['id']}”不合法，只能用小写字母、数字和下划线")
    if d["kind"] not in KINDS:
        bad.append(f"kind 是“{d['kind']}”，应为{'或'.join(KINDS)}")
    for k in ("data_date", "next_rebalance"):
        try:
            dt.date.fromisoformat(d[k])
        except ValueError:
            bad.append(f"{k}“{d[k]}”不是日期")
    if not bad and d["next_rebalance"] <= d["data_date"]:
        bad.append(f"next_rebalance {d['next_rebalance']} 应晚于行情日 {d['data_date']}")
    try:
        parse_time(d["generated_at"])
    except ValueError:
        bad.append(f"generated_at“{d['generated_at']}”不是带时区的时间")
    prev = d.get("previous_rebalance")
    if prev is not None and not isinstance(prev, str):
        bad.append("previous_rebalance 应为日期或 null")
    return bad


def _check_lists(d: dict[str, Any]) -> list[str]:
    bad: list[str] = []
    for name, keys in _LISTS.items():
        items = d.get(name)
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            bad.append(f"{name} 应为列表，每项是键值")
            continue
        for i, x in enumerate(items, 1):
            for k in keys:
                v = x.get(k)
                if k in _NUMBERS:
                    ok = _is_num(v)
                elif k in ("value", "原值", "改为"):
                    ok = isinstance(v, str) or _is_num(v)
                else:
                    ok = isinstance(v, str)
                if not ok:
                    bad.append(f"{name} 第 {i} 项的 {k} 缺失或类型不对")
    for name in _TEXT_ITEMS:
        items = d.get(name)
        if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
            bad.append(f"{name} 应为文字列表")
    if not bad:
        cols = [c["key"] for c in d["columns"]]
        if len(cols) != len(set(cols)):
            bad.append("columns 里有重复的 key")
        bad += [f"列“{c['label']}”的 fmt“{c['fmt']}”不认识" for c in d["columns"] if c["fmt"] not in FMTS]
        bad += [f"{c['name']}的动作“{c['动作']}”应为{'或'.join(MOVES)}" for c in d["changes"] if c["动作"] not in MOVES]
        bad += [f"columns 缺少 {k}" for k in ("name", "状态") if k not in cols]
    return bad


def _check_rows(d: dict[str, Any]) -> list[str]:
    rows = d.get("rows")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return ["rows 应为列表，每行是键值"]
    bad: list[str] = []
    seen: set[str] = set()
    weight = 0.0
    for i, r in enumerate(rows, 1):
        code = r.get("code")
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            bad.append(f"第 {i} 行代码“{code}”不合法，应如 600000.SH")
            continue
        if code in seen:
            bad.append(f"{code} 重复")
        seen.add(code)
        for c in d["columns"]:
            k = c["key"]
            if k not in r:
                bad.append(f"{code} 缺少“{c['label']}”")
            elif r[k] is not None and not (isinstance(r[k], str) if c["fmt"] in TEXT_FMTS else _is_num(r[k])):
                bad.append(f"{code} 的“{c['label']}”类型不对：{r[k]}")
        if not r.get("name"):
            bad.append(f"{code} 没有名称")
        if not str(r.get("状态") or "").startswith(("入选", "候补")):
            bad.append(f"{code} 的状态“{r.get('状态')}”应以“入选”或“候补”开头")
        if _is_num(r.get("weight")):
            weight += r["weight"]
    if weight > 1.0001:
        bad.append(f"权重合计 {weight:.1%}，超过 100%")
    return bad


def read_strategy(path: Path) -> Strategy:
    s = Strategy(path)
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        s.issues = [f"读不出来：{e}"]
        return s
    if not isinstance(d, dict):
        s.issues = ["内容不是键值"]
        return s
    if d.get("schema_version") != SCHEMA_VERSION:
        s.issues = [f"schema_version 是 {d.get('schema_version')}，工作台认识的是 {SCHEMA_VERSION}"]
        return s
    s.issues = _check_head(d) + _check_lists(d)
    if not s.issues:
        s.issues = _check_rows(d)
    if s.issues:
        return s
    # 只留约定里的键：策略多写的内容不进数据集，免得接口返回没核对过的东西
    s.info = {k: d[k] for k in (*_TEXTS, *_TEXT_ITEMS)}
    s.info["previous_rebalance"] = d.get("previous_rebalance")
    for name, keys in _LISTS.items():
        s.info[name] = [{k: x[k] for k in keys} for x in d[name]]
    cols = ["code", *(c["key"] for c in d["columns"] if c["key"] != "code")]
    s.rows = [{k: r[k] for k in cols} for r in d["rows"]]
    return s


def compare(s: Strategy, prev: dict[str, Any] | None) -> list[str]:
    """要人确认的情况：比当前数据旧、和当前数据是同一份、一只都没选出来。"""
    out: list[str] = []
    if prev:
        new_t, old_t = parse_time(s.info["generated_at"]), parse_time(prev["generated_at"])
        if new_t == old_t:
            out.append(f"生成时间 {s.info['generated_at']} 和当前数据相同，策略可能还没重新运行")
        elif new_t < old_t:
            out.append(f"生成时间倒退：{prev['generated_at']} → {s.info['generated_at']}")
        if s.info["data_date"] < prev["data_date"]:
            out.append(f"行情日倒退：{prev['data_date']} → {s.info['data_date']}")
    if not s.selected:
        out.append("一只股票都没有入选，请确认策略的数据是否完整")
    return out
