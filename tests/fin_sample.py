"""造一份最小的 wb 结果表目录（PRD 附录 B 的列），和一个只含估值相关表的 finance.duckdb。

真实数据不进仓库；这里的数字只为走通契约、视图排序、个股页和 PB 分位。
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd

D = dt.date


def _main() -> pd.DataFrame:
    rows = [
        # code, name, sw_l1, mcap, PB, 动态PE, 净现金/总市值, 预测股息率, 低估命中数, L/E3_mid, mode, 叙事, 我的, 模板, 满足, 纳入, st
        (
            "600519.SH",
            "贵州茅台",
            "食品饮料",
            18000.0,
            7.0,
            20.0,
            0.05,
            0.035,
            0,
            1.6,
            "geo",
            "温和成长",
            0,
            0,
            1,
            1,
            0,
        ),
        (
            "601398.SH",
            "工商银行",
            "银行",
            29000.0,
            0.7,
            6.5,
            np.nan,
            0.05,
            3,
            0.7,
            "geo",
            "下滑叙事",
            0,
            0,
            2,
            1,
            0,
        ),
        (
            "000333.SZ",
            "美的集团",
            "家用电器",
            5600.0,
            3.2,
            13.0,
            0.31,
            0.045,
            3,
            1.0,
            "geo",
            "平台叙事",
            1,
            1,
            3,
            1,
            0,
        ),
        (
            "600000.SH",
            "浦发银行",
            "银行",
            3000.0,
            0.5,
            7.0,
            np.nan,
            0.03,
            2,
            0.95,
            "geo",
            "平台叙事",
            0,
            1,
            2,
            1,
            0,
        ),
        (
            "000004.SZ",
            "ST国华",
            "计算机",
            20.0,
            5.0,
            np.nan,
            0.01,
            np.nan,
            0,
            np.nan,
            "lin",
            "亏损/特殊",
            0,
            0,
            0,
            0,
            1,
        ),
        (
            "688001.SH",
            "华兴源创",
            "机械设备",
            100.0,
            2.0,
            np.nan,
            0.4,
            np.nan,
            1,
            np.nan,
            "",
            "",
            0,
            0,
            0,
            1,
            0,
        ),
    ]
    df = pd.DataFrame(
        rows,
        columns=[
            "code",
            "name",
            "sw_l1",
            "market_cap",
            "PB",
            "动态PE",
            "净现金/总市值",
            "预测股息率",
            "低估命中数",
            "L/E3_mid",
            "mode_mid",
            "叙事类型",
            "兑现型_我的规则",
            "兑现型_模板规则",
            "兑现型_满足条件数",
            "纳入筛选",
            "is_st",
        ],
    )
    df["预测PE"] = df["动态PE"]
    for c in ("E0", "E1", "E2", "E3"):
        df[c] = df["market_cap"] / 20
    df["兑现率_中位数"] = 0.95
    df["业绩波动率"] = 0.1
    df["命中_PB"] = (df["PB"] < 1).astype("int8")
    df["命中_净现金"] = (df["净现金/总市值"] >= 0.3).astype("int8")
    df["命中_预测股息率"] = (df["预测股息率"] >= 0.04).astype("int8")
    df["命中_预测PE"] = df["动态PE"].between(8, 15).astype("int8")
    for c in ("条件_L/E3", "条件_兑现率", "条件_波动率"):
        df[c] = np.int8(1)
    return df


def write_results(
    folder: Path, generated_at: str = "2026-12-09T21:15:00+08:00", chip: bool = True
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    main = _main()
    q = pd.DataFrame(
        {
            "code": ["600519.SH", "601398.SH", "000333.SZ", "600000.SH"],
            "period": [D(2026, 9, 30), D(2026, 9, 30), D(2026, 6, 30), D(2026, 9, 30)],
            "单季营收同比": [0.1, 0.02, 0.08, -0.03],
            "单季归母同比": [0.12, 0.01, 0.1, -0.2],
            "完成度": [0.75, 0.76, 0.5, 0.6],
            "外推/一致预期": [0.98, 1.0, 1.1, 0.8],
        }
    )
    real = pd.DataFrame(
        [
            (
                c,
                y,
                D(y, 3, 31),
                100.0,
                100.0 * (0.9 + 0.02 * (y - 2018)),
                0.9 + 0.02 * (y - 2018),
                "wind_west90",
            )
            for c in ("600519.SH", "000333.SZ")
            for y in range(2018, 2026)
        ],
        columns=["code", "y", "asof_date", "e_q1", "act", "ratio", "source"],
    )
    pb = pd.DataFrame(
        [
            (
                "调仓（已建档）",
                "B 双低+ROE回升",
                "保留",
                "000333.SZ",
                "美的集团",
                "家用电器",
                5000.0,
                3.0,
                0.1,
                0.2,
                D(2026, 10, 31),
                D(2026, 10, 31),
            ),
            (
                "调仓（已建档）",
                "C 双低+ROE下滑",
                "新进",
                "600519.SH",
                "贵州茅台",
                "食品饮料",
                17000.0,
                6.8,
                0.2,
                0.3,
                D(2026, 10, 31),
                D(2026, 10, 31),
            ),
            (
                "调仓（已建档）",
                "C 双低+ROE下滑",
                "新进",
                "000333.SZ",
                "美的集团",
                "家用电器",
                4800.0,
                2.9,
                0.08,
                0.21,
                D(2026, 8, 31),
                D(2026, 8, 31),
            ),
            (
                "实时监测（非调仓日）",
                "B 双低+ROE回升",
                "本期已入选（B组）",
                "000333.SZ",
                "美的集团",
                "家用电器",
                5600.0,
                3.2,
                0.12,
                0.2,
                D(2026, 12, 31),
                D(2026, 12, 31),
            ),
        ],
        columns=[
            "类型",
            "组别",
            "变动",
            "code",
            "name",
            "sw_l1",
            "总市值",
            "PB",
            "PB分位",
            "ROE_TTM",
            "调仓日",
            "取值月",
        ],
    )
    fun = pd.DataFrame(
        {
            "调仓日": [D(2026, 10, 31), D(2026, 8, 31)],
            "类型": ["调仓", "调仓"],
            "样本池": [54, 52],
            "双低": [27, 25],
            "B组": [6, 5],
            "C组": [21, 20],
        }
    )
    fs_rows = []
    for c in ("600519.SH", "000333.SZ"):
        for y in range(2018, 2026):
            fs_rows += [
                (c, "年", D(y, 12, 31), "营业总收入", 100.0 + y - 2018),
                (c, "年", D(y, 12, 31), "归母净利润", 50.0 + y - 2018),
                (c, "年", D(y, 12, 31), "毛利率", 0.9),
            ]
        for k in range(16):
            p = (pd.Timestamp("2022-03-31") + pd.offsets.QuarterEnd(k)).date()
            fs_rows.append((c, "季", p, "单季营收", 25.0 + k))
    fs = pd.DataFrame(fs_rows, columns=["code", "频率", "period", "项目", "值"])
    tables = {
        "个股主表": main,
        "季报跟踪": q,
        "兑现率明细": real,
        "PB-ROE名单": pb,
        "PB-ROE漏斗": fun,
        "财务序列": fs,
    }
    if chip:
        tables["筹码主表"] = pd.DataFrame(
            {
                "code": ["601398.SH", "0700.HK"],
                "name": ["工商银行", "腾讯控股"],
                "类型": ["A+H", "港股"],
                "sw_l1": ["银行", "传媒"],
                "hk_code": ["1398.HK", "0700.HK"],
                "主导资金": ["南向", "境外/港资（推定）"],
                "主导占比": [0.1, 0.12],
                "边际资金": ["外资", "无明显变动"],
                "边际方向": ["增持", None],
            }
        )
        tables["筹码序列"] = pd.DataFrame(
            {
                "code": ["601398.SH"] * 2,
                "类别": ["南向", "南向"],
                "period": [D(2026, 6, 30), D(2026, 9, 30)],
                "占比": [0.099, 0.1],
            }
        )
        tables["筹码明细"] = pd.DataFrame(
            {
                "code": ["601398.SH"],
                "名次": [1],
                "股东": ["中央汇金"],
                "资金性质": ["国家队"],
                "占总股本": [0.35],
            }
        )
    for name, df in tables.items():
        df.to_parquet(folder / f"{name}.parquet", index=False)
    meta = {
        "schema_version": 1,
        "generated_at": generated_at,
        "host": "test",
        "数据日期": {
            "行情快照日": "2026-12-04",
            "一致预期日期": "2026-12-04",
            "财务最新报告期": "2026-09-30",
        },
        "基准年": 2025,
        "E1~E3年份": [2026, 2027, 2028],
        "PB-ROE": {"最近建档调仓日": "2026-10-31", "参数": {"分位阈值": 0.3}},
        "参数": {"pb_max": 1.0, "netcash_min": 0.3, "fdy_min": 0.04, "fpe_min": 8, "fpe_max": 15},
        "tables": {k: len(v) for k, v in tables.items()},
    }
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return folder


def write_duckdb(path: Path) -> Path:
    """pbroe_pb（茅台 24 个月）+ mkt_snap 季末市值 + fin_latest 归母净资产（美的走季度兜底）。"""
    import duckdb

    con = duckdb.connect(str(path))
    con.execute(
        "create table pbroe_pb (code varchar, month_end date, snap_date date, pb double, mv double, "
        "source varchar, fetched_at timestamp)"
    )
    con.execute(
        "create table mkt_snap (code varchar, trade_date date, item varchar, value double, source varchar, "
        "fetched_at timestamp)"
    )
    con.execute(
        "create table fin_latest (code varchar, period date, item varchar, value double, source varchar)"
    )
    months = pd.date_range("2024-12-31", periods=24, freq="ME")
    for i, m in enumerate(months):
        con.execute(
            "insert into pbroe_pb values ('600519.SH', ?, ?, ?, 0, 'ifind', now())",
            [m.date(), m.date(), 5.0 + i * 0.1],
        )
    qs = [
        D(2025, 3, 31),
        D(2025, 6, 30),
        D(2025, 9, 30),
        D(2025, 12, 31),
        D(2026, 3, 31),
        D(2026, 6, 30),
        D(2026, 9, 30),
    ]
    for i, d in enumerate(qs):
        con.execute(
            "insert into mkt_snap values ('000333.SZ', ?, 'market_cap', ?, 'wind', now())",
            [d, 4000.0 + 100 * i],
        )
    for p, v in (
        (D(2024, 12, 31), 1000.0),
        (D(2025, 3, 31), 1050.0),
        (D(2025, 6, 30), 1100.0),
        (D(2025, 9, 30), 1150.0),
        (D(2025, 12, 31), 1200.0),
        (D(2026, 3, 31), 1250.0),
        (D(2026, 6, 30), 1300.0),
    ):
        con.execute(
            "insert into fin_latest values ('000333.SZ', ?, 'equity_parent', ?, 'wind')", [p, v]
        )
    con.close()
    return path
