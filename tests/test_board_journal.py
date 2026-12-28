"""判断记录（K19）：按数据日一行存进工作区，只追加、不覆盖读不了的文件，等确认的那次不落盘。"""

import json

import pandas as pd
import pytest
from test_board_build import H, _register, _run, client, sample  # noqa: F401

from workbench.modules.board import journal


def _row(day, score, **extra):
    return {"数据日": day, "估值分": score, "万得全A": 6000.5, **extra}


def test_merge_keeps_latest_per_day_and_normalizes_excel_text():
    old = [{"数据日": "2026/12/25", "估值分": "70", "万得全A": "5900.5"}]
    new = [_row("2026-12-28", 72), _row("2026-12-25", 71), {"估值分": 1}]
    got = journal.merge(old, new)
    assert [(r["数据日"], r["估值分"]) for r in got] == [("2026-12-25", 71), ("2026-12-28", 72)]
    assert journal.merge(old)[0] == {"数据日": "2026-12-25", "估值分": 70, "万得全A": 5900.5}


def test_reads_records_from_original_dashboard(tmp_path):
    data = {"journal": [_row("2026-12-01", 60)], "other": 1}
    (tmp_path / "data.js").write_text("window.DASH_DATA=" + json.dumps(data, ensure_ascii=False) + ";\n", encoding="utf-8")
    records, problem = journal.previous(None, None, tmp_path / "database01.xlsx")
    assert problem is None and [r["数据日"] for r in records] == ["2026-12-01"]
    (tmp_path / "data.js").write_text("坏掉的文件", encoding="utf-8")
    assert journal.previous(None, None, tmp_path / "database01.xlsx") == ([], None)


def test_unreadable_history_is_reported_not_replaced(tmp_path):
    f = tmp_path / journal.FOLDER / journal.FILE
    f.parent.mkdir(parents=True)
    f.write_text("别的列\n1\n", encoding="utf-8")
    records, problem = journal.previous(tmp_path, None, tmp_path / "database01.xlsx")
    assert records == [] and "读不了" in problem
    with pytest.raises(ValueError, match="数据日"):
        journal.read_history(tmp_path)


def test_build_writes_journal_only_when_output_takes_effect(client, sample, tmp_path):  # noqa: F811
    f = tmp_path / "ws" / journal.FOLDER / journal.FILE
    _register(client, sample)
    assert _run(client)["status"] == "succeeded"
    rows = pd.read_csv(f, encoding="utf-8-sig")
    day = client.get("/api/board").json()["pages"][0]["data_date"]
    assert rows["数据日"].tolist() == [day]
    assert (tmp_path / "ws" / "history" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    page = client.get("/api/board/chips").json()["charts"]["meta"]
    assert [r["数据日"] for r in page["journal"]] == [day]
    brief = client.get("/api/board").json()["system"]
    assert brief["head"] == page["system"]["head"] and brief["data_date"] == day

    # 手工加一条更早的记录；数据日没变的第二次生成等确认，这之前文件不动
    old = pd.concat([pd.DataFrame([{"数据日": "2020-01-02", "估值分": 50}]), rows])
    old.to_csv(f, index=False, encoding="utf-8-sig")
    before = f.read_bytes()
    info = _run(client)
    assert info["status"] == "awaiting_confirm", info
    assert f.read_bytes() == before
    assert client.post(f"/api/tasks/runs/{info['id']}/confirm", headers=H).status_code == 200
    assert pd.read_csv(f, encoding="utf-8-sig")["数据日"].tolist() == ["2020-01-02", day]


def test_build_leaves_broken_history_alone(client, sample, tmp_path):  # noqa: F811
    f = tmp_path / "ws" / journal.FOLDER / journal.FILE
    f.parent.mkdir(parents=True)
    f.write_text("别的列\n1\n", encoding="utf-8")
    _register(client, sample)
    info = _run(client)
    assert info["status"] == "succeeded", info
    assert f.read_text(encoding="utf-8") == "别的列\n1\n"
