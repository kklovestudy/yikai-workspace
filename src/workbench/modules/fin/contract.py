"""财务工作台结果表契约（PRD 附录 B，技术设计 6.3）。

wb 每次生成《工作台.xlsx》时另外写出 `导出/工作台结果/`：每张结果表一个 Parquet，元信息是纯文本
meta.json（最后写，记有每张表的行数）。这里按列名读取和校验：

- 阻断：目录里没有 meta.json（wb 正在写出或还没加导出步骤）、meta.json 读不了、必需的表缺失、
  某张表的行数和 meta.json 记的不一致（写到一半）、缺必需列；
- 提示：筹码三张表没有（wb 那边筹码结构未建立时不输出），筹码功能显示“不在筹码样本”。
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

META_FILE = "meta.json"
# 数据集版本目录里的文件名
DATA_FILE = "data.parquet"
MASTER_DATASET = "ref.security_master"

# 表名 → (数据集 ID, 必需列, 是否必需)
TABLES: dict[str, tuple[str, tuple[str, ...], bool]] = {
    "个股主表": (
        "fin.stock_main",
        (
            "code",
            "name",
            "sw_l1",
            "market_cap",
            "PB",
            "动态PE",
            "E0",
            "E1",
            "E2",
            "E3",
            "L/E3_mid",
            "mode_mid",
            "叙事类型",
            "兑现率_中位数",
            "业绩波动率",
            "净现金/总市值",
            "预测股息率",
            "命中_PB",
            "命中_净现金",
            "命中_预测股息率",
            "命中_预测PE",
            "低估命中数",
            "条件_L/E3",
            "条件_兑现率",
            "条件_波动率",
            "兑现型_满足条件数",
            "兑现型_我的规则",
            "兑现型_模板规则",
        ),
        True,
    ),
    "季报跟踪": (
        "fin.quarterly",
        ("code", "period", "单季营收同比", "单季归母同比", "完成度", "外推/一致预期"),
        True,
    ),
    "兑现率明细": ("fin.realisation", ("code", "y", "e_q1", "act", "ratio"), True),
    "PB-ROE名单": (
        "fin.pbroe_list",
        ("类型", "组别", "code", "调仓日", "PB", "PB分位", "ROE_TTM"),
        True,
    ),
    "PB-ROE漏斗": ("fin.pbroe_funnel", ("调仓日", "类型", "样本池", "双低", "B组", "C组"), True),
    "财务序列": ("fin.fin_series", ("code", "频率", "period", "项目", "值"), True),
    "筹码主表": ("fin.chip_main", ("code", "name", "hk_code", "主导资金", "边际资金"), False),
    "筹码序列": ("fin.chip_series", ("code", "类别", "period", "占比"), False),
    "筹码明细": ("fin.chip_holders", ("code", "名次", "股东", "资金性质", "占总股本"), False),
}
META_DATASET = "fin.meta"
DATASET_LABELS = {
    "fin.stock_main": "个股主表",
    "fin.quarterly": "季报跟踪",
    "fin.realisation": "兑现率明细",
    "fin.pbroe_list": "PB-ROE名单",
    "fin.pbroe_funnel": "PB-ROE漏斗",
    "fin.fin_series": "财务序列",
    "fin.chip_main": "筹码主表",
    "fin.chip_series": "筹码序列",
    "fin.chip_holders": "筹码明细",
    "fin.meta": "财务结果元信息",
}


@dataclass
class Issue:
    level: str  # block / info
    table: str
    message: str

    def __str__(self) -> str:
        return f"{self.table}：{self.message}" if self.table else self.message


@dataclass
class Results:
    folder: Path
    meta: dict[str, Any]
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    @property
    def blocking(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "block"]

    @property
    def generated_at(self) -> str | None:
        return self.meta.get("generated_at")

    @property
    def data_date(self) -> str | None:
        return (self.meta.get("数据日期") or {}).get("行情快照日")


def read_meta(folder: Path) -> dict[str, Any] | None:
    f = folder / META_FILE
    if not f.is_file():
        return None
    data = json.loads(f.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("meta.json 不是键值对")
    return data


def read_results(folder: Path, load: bool = True) -> Results:
    """读一整份结果表；load=False 只校验 meta.json 和文件是否齐全（探测用）。"""
    res = Results(folder=folder, meta={})
    try:
        meta = read_meta(folder)
    except (OSError, ValueError, TypeError) as e:
        res.issues.append(Issue("block", "meta.json", f"读取失败：{e}"))
        return res
    if meta is None:
        res.issues.append(
            Issue(
                "block",
                "",
                "目录里没有 meta.json：wb 正在写出结果表（稍后重试），或 wb 还没有加上 Parquet 导出步骤",
            )
        )
        return res
    res.meta = meta
    counts = meta.get("tables") or {}
    for name, (_, cols, required) in TABLES.items():
        f = folder / f"{name}.parquet"
        if not f.is_file():
            if required:
                res.issues.append(Issue("block", name, "文件不存在"))
            else:
                res.issues.append(
                    Issue("info", name, "没有输出（wb 的筹码结构未建立），筹码相关内容不显示")
                )
            continue
        if not load:
            continue
        try:
            df = pd.read_parquet(f)
        except Exception as e:  # noqa: BLE001  pyarrow 的各种读错误都按“读取失败”阻断
            res.issues.append(Issue("block", name, f"读取失败：{e}"))
            continue
        want = counts.get(name)
        if want is not None and int(want) != len(df):
            res.issues.append(
                Issue(
                    "block",
                    name,
                    f"行数 {len(df)} 和 meta.json 记的 {want} 不一致，wb 可能正在写出，稍后重试",
                )
            )
            continue
        miss = [c for c in cols if c not in df.columns]
        if miss:
            res.issues.append(Issue("block", name, f"缺少列：{'、'.join(miss)}"))
            continue
        res.tables[name] = df
    return res


def _when(v: Any) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return t.astimezone()  # 没写时区的按本机时间


def _regressions(meta: dict, prev: dict) -> list[str]:
    """新读到的结果比当前数据更旧的地方，常见于从另一台电脑拷来旧的结果目录。"""
    out = []
    new_t, old_t = _when(meta.get("generated_at")), _when(prev.get("generated_at"))
    if new_t and old_t and new_t < old_t:
        out.append(f"结果表生成于 {meta['generated_at']}，比当前数据（{prev['generated_at']}）更旧，确认后会用旧结果覆盖")
    nd, od = meta.get("数据日期") or {}, prev.get("数据日期") or {}
    for k in ("行情快照日", "财务最新报告期"):
        new, old = _when(nd.get(k)), _when(od.get(k))
        if new and old and new < old:
            out.append(f"{k} {nd[k]} 比当前数据的 {od[k]} 更旧，请确认 wb 取数是否正常")
    return out


def quality_warnings(res: Results, prev_meta: dict | None, prev_rows: int | None) -> list[str]:
    """警告级（等待确认）：结果表和上次相同或更旧、个股数量变化过大。"""
    out: list[str] = []
    if prev_meta and prev_meta.get("generated_at") == res.generated_at:
        out.append(
            f"结果表生成时间 {res.generated_at} 与当前数据相同，wb 可能还没重新生成；确认后照样重新读取"
        )
    if prev_meta:
        out += _regressions(res.meta, prev_meta)
    main = res.tables.get("个股主表")
    if main is not None and prev_rows:
        chg = len(main) / prev_rows - 1
        if abs(chg) > 0.05:
            out.append(
                f"个股主表 {len(main)} 只，比上次 {prev_rows} 只变化 {chg:+.1%}，请确认 wb 取数是否完整"
            )
    if main is not None:
        n_mc = int(main["market_cap"].isna().sum())
        if len(main) and n_mc / len(main) > 0.05:
            out.append(f"个股主表有 {n_mc} 只没有总市值（超过 5%），行情快照可能没导入完整")
    return out
