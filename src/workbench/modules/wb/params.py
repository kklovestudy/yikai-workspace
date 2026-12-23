"""网页改参数：读出《参数设置.xlsx》现在的取值，保存前核对。定义见 core/param_defs.py。"""

from __future__ import annotations

import itertools
import math
from pathlib import Path
from typing import Any

import openpyxl

from workbench.modules.wb.core.param_defs import BIZ_DEFAULT, BIZ_MODELS, PARAM_DEFAULTS

DEFAULTS = {k: v for _, k, v, _, _ in PARAM_DEFAULTS}
NAMES = {k: cn for _, k, _, cn, _ in PARAM_DEFAULTS}
WHOLE = {"N", "rate_years", "my_years", "my_min_years", "my_vol_years", "backfill_from", "rev_min_months",
         "rev_start_year", "rev_cycle_years", "rev_cycle_min_firms", "chip_quarters"}
SIGNED = {"g", "netcash_min", "rev_roe_up_min"}  # 可以是负数
# 每组必须从小到大
ORDER = [("r_low", "r_mid", "r_high"), ("nt_0", "nt_1", "nt_2", "nt_3", "nt_4"), ("tpl_pe_min", "tpl_pe_max"),
         ("tpl_le3_min", "tpl_le3_max"), ("my_le3_min", "my_le3_max"), ("fpe_min", "fpe_max"), ("rate_low_cv", "rate_high_cv")]


class ParamError(Exception):
    """args[0] 是问题清单。"""


def kind_of(key: str) -> str:
    v = DEFAULTS[key]
    if v in ("是", "否"):
        return "bool"
    return "text" if isinstance(v, str) else "number"


def read(path: Path) -> tuple[dict[str, Any], list[dict]]:
    """现在的取值和商业模式。没有文件时是默认值，和计算程序一致。"""
    values = dict(DEFAULTS)
    if not path.is_file():
        return values, [{"code": c, "name": n, "model": m} for c, n, m in BIZ_DEFAULT]
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        if "参数" in wb.sheetnames:
            for r in wb["参数"].iter_rows(min_row=2, max_col=3, values_only=True):
                if len(r) > 2 and r[1] in values and r[2] not in (None, ""):
                    values[str(r[1])] = r[2]
        biz = []
        if "商业模式" in wb.sheetnames:
            for r in wb["商业模式"].iter_rows(min_row=2, max_col=3, values_only=True):
                if len(r) > 2 and r[0] and r[2]:
                    biz.append({"code": str(r[0]).strip().upper(), "name": str(r[1] or ""), "model": str(r[2]).strip()})
        return values, biz
    finally:
        wb.close()


def _number(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _clean(key: str, v: Any) -> tuple[Any, str]:
    """(整理后的值, 问题)。"""
    s = str(v).strip()
    if key == "base_year":
        if s == "自动":
            return s, ""
        return (int(s), "") if s.isdigit() and 2000 <= int(s) <= 2100 else (None, "填“自动”或年份")
    kind = kind_of(key)
    if kind == "bool":
        return (s, "") if s in ("是", "否") else (None, "只能填“是”或“否”")
    if kind == "text":
        return (s, "") if s else (None, "不能留空")
    x = _number(s)
    if x is None:
        return None, "要填数字"
    if x < 0 and key not in SIGNED:
        return None, "不能是负数"
    if key in WHOLE:
        return (int(x), "") if x == int(x) and x >= 1 else (None, "要填正整数")
    return (int(x) if x == int(x) else x), ""


def check(path: Path, values: dict, biz: dict) -> tuple[dict, dict]:
    """核对要改的内容，返回整理后的 (取值, 商业模式)。有问题时一次列全。"""
    if not values and not biz:
        raise ParamError(["没有要改的内容"])
    bad, out = [], {}
    for k, v in values.items():
        if k not in DEFAULTS:
            bad.append(f"没有这个参数：{k}")
            continue
        out[k], err = _clean(k, v)
        if err:
            bad.append(f"{NAMES[k]}：{err}")
    models = {str(c).strip().upper() if not m else str(c).strip(): str(m or "").strip() for c, m in biz.items()}
    bad += [f"{c or '（没有填公司）'}：没有“{m}”这种商业模式" for c, m in models.items() if m and m not in BIZ_MODELS]
    if "" in models:
        bad.append("商业模式：没有填公司")
    if not bad:
        now = {**read(path)[0], **out}
        for keys in ORDER:
            nums = [_number(now[k]) for k in keys]
            if any(a is None or b is None or a > b for a, b in itertools.pairwise(nums)):
                bad.append("要从小到大：" + "、".join(f"{NAMES[k]} {now[k]}" for k in keys))
        low, g = _number(now["r_low"]), _number(now["g"])
        if low is None or g is None or low <= g:
            bad.append("折现率-低 要大于永续增长率 g")
        if (_number(now["N"]) or 0) > 30:
            bad.append("过渡年数 N 不超过 30")
        if not (_number(now["e_haircut"]) or 0) > 0:
            bad.append("一致预期统一折扣要大于 0")
    if bad:
        raise ParamError(bad)
    return out, models
