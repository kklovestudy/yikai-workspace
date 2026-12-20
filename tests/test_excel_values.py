"""把 M0 实测的 Excel 错误值读取形态固定成测试（技术设计 6.1 / 附录 A）。

结论：openpyxl（data_only）把错误值读成同名字符串，可以据此阻断；
python-calamine 0.11 把所有错误值读成空字符串 ""，和真正的空单元格分不出来，
所以看板取数表不能单靠 calamine 做阻断级检测。库升级后行为变了，这里会第一时间报出来。
"""

import datetime as dt
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _probe_mod():
    spec = importlib.util.spec_from_file_location("probe", ROOT / "scripts/probe_excel_values.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    mod = _probe_mod()
    p = mod.make_sample(tmp_path_factory.mktemp("xl") / "errors.xlsx")
    with pytest.warns(UserWarning):  # 手造样例没有默认样式，openpyxl 会提示，不影响结果
        table = mod.probe(p)["cases"]
    return {row["case"]: row for row in table}


ERRORS = [
    "#N/A",
    "#DIV/0!",
    "#VALUE!",
    "#NAME?（缺 Wind 插件）",
    "#REF!",
    "#NUM!",
    "#NULL!",
    "#GETTING_DATA",
]
OX = "openpyxl(read_only, data_only)"


@pytest.mark.parametrize("case", ERRORS)
def test_openpyxl_returns_error_text(results, case):
    v = results[case][OX]
    assert isinstance(v, str) and v == case.split("（")[0]


@pytest.mark.parametrize("case", ERRORS)
def test_calamine_loses_error_values(results, case):
    assert results[case]["calamine"] == ""


def test_wind_pending_text_survives_both(results):
    for case in ("公式文本 Loading...", "公式文本 Retrieving..."):
        assert results[case][OX] == results[case]["calamine"] == case.split(" ")[1]


def test_uncalculated_formula_and_blank(results):
    assert results["没有缓存值的公式"][OX] is None
    assert results["空白单元格"][OX] is None
    assert results["没有缓存值的公式"]["calamine"] == results["空白单元格"]["calamine"] == ""


def test_types_differ_between_readers(results):
    d = results["日期 2026-12-18"]
    assert d[OX] == dt.datetime(2026, 12, 18)
    assert type(d["calamine"]) is dt.date  # calamine 给 date，不是 datetime
    z = results["整数 0（EDB 占位）"]
    assert z[OX] == 0 and isinstance(z[OX], int)
    assert isinstance(z["calamine"], float)
    assert results["文本 '000333（前导零）"]["calamine"] == "000333"
