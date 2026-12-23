"""标的主数据 ref.security_master（技术设计 6.7）：不维护大码表，每次读取财务结果后自动合并。

- A 股代码、简称、申万一级取个股主表；
- 港股代码和 A+H 关系取筹码主表的 hk_code（A+H 公司一行，code 是 A 股代码）；
- 公司 ID：A 股和 A+H 用 A 股代码，纯港股用港股代码；
- 拼音首字母和全拼由 pypinyin 生成，供全局搜索（代码、简称、拼音首字母）。
"""

from __future__ import annotations

import re

import pandas as pd

COLUMNS = ("code", "name", "market", "sw_l1", "company_id", "a_code", "hk_code", "py", "py_full")


def _text(v: object) -> str:
    """新股当天只有代码，简称和行业是空值（读出来是 NaN），按空字符串处理。"""
    return v if isinstance(v, str) else ""


def _pinyin(name: str) -> tuple[str, str]:
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:  # 没装 pypinyin 时只能按代码和简称搜
        return "", ""
    if not name:
        return "", ""
    init = "".join(lazy_pinyin(name, style=Style.FIRST_LETTER, errors=lambda x: x))
    full = "".join(lazy_pinyin(name, errors=lambda x: x))
    clean = lambda s: re.sub(r"[^0-9a-z]", "", s.lower())
    return clean(init), clean(full)


def build_master(stock_main: pd.DataFrame, chip_main: pd.DataFrame | None) -> pd.DataFrame:
    rows: dict[str, dict] = {}
    hk_of: dict[str, str] = {}
    if chip_main is not None and len(chip_main):
        for r in chip_main.itertuples(index=False):
            code, hk = r.code, r.hk_code
            if isinstance(hk, str) and hk and hk != code:
                hk_of[code] = hk
    for r in stock_main[["code", "name", "sw_l1"]].itertuples(index=False):
        rows[r.code] = {
            "code": r.code,
            "name": _text(r.name),
            "market": "A",
            "sw_l1": _text(r.sw_l1),
            "company_id": r.code,
            "a_code": r.code,
            "hk_code": hk_of.get(r.code, ""),
        }
    if chip_main is not None and len(chip_main):
        for r in chip_main.itertuples(index=False):
            code, hk, name = r.code, r.hk_code, r.name
            if code.endswith(".HK"):  # 纯港股
                rows.setdefault(
                    code,
                    {
                        "code": code,
                        "name": _text(name),
                        "market": "HK",
                        "sw_l1": _text(r.sw_l1),
                        "company_id": code,
                        "a_code": "",
                        "hk_code": code,
                    },
                )
            elif isinstance(hk, str) and hk and hk not in rows:  # A+H 的 H 股
                rows[hk] = {
                    "code": hk,
                    "name": _text(name),
                    "market": "HK",
                    "sw_l1": _text(r.sw_l1),
                    "company_id": code,
                    "a_code": code,
                    "hk_code": hk,
                }
    df = pd.DataFrame(list(rows.values()))
    if df.empty:
        return pd.DataFrame(columns=list(COLUMNS))
    py = [_pinyin(n) for n in df["name"]]
    df["py"] = [a for a, _ in py]
    df["py_full"] = [b for _, b in py]
    return df[list(COLUMNS)].reset_index(drop=True)


def search(master: pd.DataFrame, q: str, limit: int = 20) -> list[dict]:
    """代码（含不带后缀）、简称、拼音首字母、全拼；精确命中在前。"""
    q = (q or "").strip()
    if not q or master is None or master.empty:
        return []
    ql = q.lower()
    code = master["code"].str.lower()
    bare = code.str.split(".").str[0]
    name = master["name"]
    score = pd.Series(0, index=master.index)
    score = score.where(~((code == ql) | (bare == ql)), 100)
    score = score.where(~((score == 0) & (name == q)), 90)
    score = score.where(~((score == 0) & (code.str.startswith(ql) | bare.str.startswith(ql))), 70)
    score = score.where(~((score == 0) & master["py"].str.startswith(ql)), 60)
    score = score.where(~((score == 0) & name.str.contains(q, regex=False)), 50)
    score = score.where(~((score == 0) & master["py_full"].str.startswith(ql)), 40)
    hit = master[score > 0].assign(_s=score[score > 0])
    hit = hit.sort_values(["_s", "code"], ascending=[False, True]).head(limit)
    return hit.drop(columns="_s").to_dict("records")
