"""造一份量化策略结果。公司和数字都是编的，只为走通约定、接口和页面。"""

from __future__ import annotations

import copy
import json

BASE = {
    "schema_version": 1,
    "id": "pbroe",
    "name": "PB-ROE 样例",
    "summary": "样例策略，数字是编的。",
    "generated_at": "2026-12-05T18:00:00+08:00",
    "data_date": "2026-12-04",
    "kind": "月度提示",
    "report_period": "2026Q3",
    "previous_rebalance": "2026-10-30",
    "rebalance_rule": "每年三次",
    "next_rebalance": "2027-04-30",
    "changes": [{"code": "601398.SH", "name": "乙银行", "动作": "调出", "原因": "当前 ROE 7.0%，低于 9%"}],
    "funnel": [{"step": "全部股票", "count": 100}, {"step": "过了门槛", "count": 3}],
    "params": [{"key": "n_hold", "label": "目标持股数", "value": 2}],
    "notes": ["只用当期数据选股。"],
    "sources": ["编的"],
    "columns": [
        {"key": "name", "label": "股票", "fmt": "text", "tip": ""},
        {"key": "sw_l1", "label": "申万一级", "fmt": "text", "tip": ""},
        {"key": "状态", "label": "状态", "fmt": "text", "tip": "入选、候补或观察"},
        {"key": "weight", "label": "权重", "fmt": "pct", "tip": ""},
        {"key": "rank", "label": "名次", "fmt": "int", "tip": ""},
        {"key": "market_cap", "label": "总市值(亿)", "fmt": "yi", "tip": ""},
        {"key": "PB", "label": "PB", "fmt": "x", "tip": ""},
        {"key": "维持年数", "label": "要求ROE维持(年)", "fmt": "int", "tip": "只有高增长公司有"},
        {"key": "负债率", "label": "负债率", "fmt": "pct", "tip": "金融股不看"},
    ],
    "rows": [
        {"code": "600519.SH", "name": "甲公司", "sw_l1": "食品饮料", "状态": "入选", "weight": 0.5, "rank": 1,
         "market_cap": 200.0, "PB": 1.2, "维持年数": None, "负债率": 0.3, "多写的列": 1},
        {"code": "601398.SH", "name": "乙银行", "sw_l1": "银行", "状态": "入选", "weight": 0.5, "rank": 2,
         "market_cap": 900.0, "PB": 0.6, "维持年数": None, "负债率": None, "多写的列": 1},
        {"code": "000333.SZ", "name": "丙电器", "sw_l1": "家用电器", "状态": "候补：名次靠后", "weight": None, "rank": 3,
         "market_cap": 300.0, "PB": 1.5, "维持年数": None, "负债率": 0.6, "多写的列": 1},
        {"code": "300750.SZ", "name": "丁电池", "sw_l1": "电力设备", "状态": "观察：高增长", "weight": None, "rank": None,
         "market_cap": 500.0, "PB": 6.0, "维持年数": 7, "负债率": 0.5, "多写的列": 1},
    ],
    "stability": [{"参数": "目标持股数", "原值": 2, "改为": 3, "入选": 3, "相同": 2}],
}


def sample(**changes) -> dict:
    return {**copy.deepcopy(BASE), **changes}


def publish(store, data: dict | None = None) -> None:
    """不经过计算，直接写成生效的数据集，页面测试用。"""
    import pandas as pd

    from workbench.modules.fin.contract import DATA_FILE
    from workbench.modules.quant.contract import INFO_FILE, PREFIX, validate

    s = validate(data or sample())
    assert not s.issues, s.issues
    ds = PREFIX + s.info["id"]
    sv = store.begin(ds)
    pd.DataFrame(s.rows).to_parquet(sv.path / DATA_FILE, index=False)
    (sv.path / INFO_FILE).write_text(json.dumps(s.info, ensure_ascii=False), encoding="utf-8")
    store.finalize(sv, rows=len(s.rows), data_date=s.info["data_date"])
    store.publish(ds, sv.version)
