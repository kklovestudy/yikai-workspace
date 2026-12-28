"""看板取数表契约：合成样例通过，改表头、写错误值、删表、行数不足都阻断并指到表和单元格。"""

import pytest

from workbench.contracts.board_sample import build_sample
from workbench.contracts.board_xlsx import (
    PAGES,
    SHEETS,
    check_file,
    col_index,
    col_letters,
    is_blocking_value,
)


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build_sample(tmp_path_factory.mktemp("board") / "database01.xlsx")


def _report(tmp_path, mutate):
    return check_file(build_sample(tmp_path / "bad.xlsx", mutate=mutate))


def test_contract_shape():
    assert len(SHEETS) == 17
    assert {s.page for s in SHEETS} == set(PAGES)
    by_page = {p: [s.name for s in SHEETS if s.page == p] for p in PAGES}
    assert by_page["board.overview"] == [
        "万得全A",
        "万得偏股型基金指数",
        "A股风险指数",
        "剩余流动性与股市房市",
    ]
    assert set(by_page["board.topic"]) == {"白酒行业看板", "猪周期"}
    assert len(by_page["board.rotation"]) == 7
    assert len(by_page["board.style"]) == 4


def test_col_helpers():
    assert col_index("A") == 0 and col_index("Z") == 25 and col_index("AA") == 26
    assert col_letters(26) == "AA" and col_letters(0) == "A"


def test_sample_passes(sample):
    rep = check_file(sample)
    assert rep.ok, [str(i) for i in rep.blocking]
    # 多出来的「创业板指」只给提示
    assert [i.sheet for i in rep.issues] == ["创业板指", "筹码指标字典及变化"]
    assert all(s.last_date for s in rep.sheets)


def test_renamed_header_blocks(tmp_path):
    def m(wb):
        wb["红利资产择时"]["G5"] = "val_dividendyield"

    rep = _report(tmp_path, m)
    assert not rep.ok
    (i,) = rep.blocking
    assert i.sheet == "红利资产择时" and i.where == "G5"
    assert "val_dividendyield2_issuer" in i.message


def test_shifted_block_blocks(tmp_path):
    """有人在白酒看板 Q 列前插了一列：表头位置对不上就阻断，不按错位的列去读。"""

    def m(wb):
        wb["白酒行业看板"].insert_cols(17)

    rep = _report(tmp_path, m)
    assert any(i.sheet == "白酒行业看板" and i.where == "Q6" for i in rep.blocking)


@pytest.mark.parametrize(
    "value", ["#N/A", "#DIV/0!", "#VALUE!", "#NAME?", "Loading...", "Retrieving..."]
)
def test_error_value_in_key_column_blocks(tmp_path, value):
    def m(wb):
        wb["万得全A"]["B100"] = value

    rep = _report(tmp_path, m)
    (i,) = rep.blocking
    assert i.sheet == "万得全A" and i.where.startswith("B 列")
    assert f"B100={value}" in i.message


def test_error_value_outside_key_columns_ignored(tmp_path):
    def m(wb):
        wb["万得全A"]["F100"] = "#N/A"

    assert _report(tmp_path, m).ok


def test_sector_found_by_label_even_if_shifted(sample):
    rep = check_file(sample)
    chip = next(s for s in rep.sheets if s.sheet == "科创芯片")
    assert chip.rows["收盘价"] >= 100


def test_sector_missing_ema_header_blocks(tmp_path):
    def m(wb):
        wb["通信设备"]["D5"] = "EMA"

    rep = _report(tmp_path, m)
    assert any(i.sheet == "通信设备" and "EMA20" in i.message for i in rep.blocking)


def test_missing_sheet_blocks(tmp_path):
    def m(wb):
        del wb["猪周期"]

    rep = _report(tmp_path, m)
    assert [str(i) for i in rep.blocking] == ["「猪周期」：分表不存在"]


def test_too_few_rows_blocks(tmp_path):
    def m(wb):
        ws = wb["万得全A"]
        ws.delete_rows(500, ws.max_row)

    rep = _report(tmp_path, m)
    assert any("少于下限 1300" in i.message for i in rep.blocking)


def test_empty_key_column_blocks(tmp_path):
    def m(wb):
        ws = wb["猪周期"]
        for r in range(3, ws.max_row + 1):
            ws.cell(row=r, column=3).value = None  # cell(value=None) 不会清空

    rep = _report(tmp_path, m)
    assert any(i.where.startswith("C 列") and "整列没有数值" in i.message for i in rep.blocking)


def test_matrix_error_blocks(tmp_path):
    def m(wb):
        wb["industry rotate-EMA20"]["D3"] = "#N/A"

    rep = _report(tmp_path, m)
    assert any(i.sheet == "industry rotate-EMA20" and "D3=#N/A" in i.message for i in rep.blocking)


def test_is_blocking_value():
    assert is_blocking_value("#N/A") and is_blocking_value(" #name? ")
    assert is_blocking_value("超出提取限额")
    assert not is_blocking_value("") and not is_blocking_value(0) and not is_blocking_value(None)
    assert not is_blocking_value("中证白酒")
