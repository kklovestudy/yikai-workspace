"""数据集版本目录：暂存 → 生效、指针原子切换、回滚上一份、警告级确认/取消、超期与残留清理。"""

import json
from datetime import timedelta

import pytest

from workbench.datasets import DatasetError, DatasetNotFound, DatasetStore
from workbench.datasets.store import CURRENT, MANIFEST, STAGING, version_key


@pytest.fixture
def events():
    return []


@pytest.fixture
def store(tmp_path, events):
    return DatasetStore(tmp_path / "snapshots", on_change=lambda *a: events.append(a))


def _write(store, ds="board.overview", text="v", **fields):
    sv = store.begin(ds)
    (sv.path / "data.txt").write_text(text, encoding="utf-8")
    store.finalize(sv, rows=1, **fields)
    return sv


def _read(store, ds="board.overview"):
    return (store.current_path(ds) / "data.txt").read_text(encoding="utf-8")


def test_layout_and_publish(store, events):
    sv = _write(store, text="一")
    d = store.root / "board.overview"
    assert sv.path == d / STAGING / sv.version
    assert store.current_version("board.overview") is None  # 没生效前读不到
    store.publish("board.overview", sv.version)
    assert (d / sv.version / MANIFEST).is_file()
    assert not (d / STAGING / sv.version).exists()
    cur = json.loads((d / CURRENT).read_text(encoding="utf-8"))
    assert cur["version"] == sv.version and cur["previous"] is None
    assert _read(store) == "一"
    assert events == [("published", "board.overview", sv.version)]
    m = store.manifest("board.overview", sv.version)
    assert m.files == ["data.txt"] and m.rows == 1 and m.host


def test_versions_unique_within_same_second(store):
    a, b = store.begin("board.overview"), store.begin("board.overview")
    assert a.version != b.version
    assert version_key(b.version) > version_key(a.version)


def test_rollback_previous_and_keep(store):
    vs = []
    for t in "一二三四":
        sv = _write(store, text=t)
        store.publish("board.overview", sv.version)
        vs.append(sv.version)
    # 默认保留 3 份：最早的已清理
    assert store.versions("board.overview") == list(reversed(vs[1:]))
    assert store.rollback("board.overview") == vs[2]
    assert _read(store) == "三"
    info = store.info("board.overview")
    assert info.current == vs[2] and info.can_rollback
    assert store.rollback("board.overview") == vs[1]
    assert not store.info("board.overview").can_rollback
    with pytest.raises(DatasetError, match="没有更早的版本"):
        store.rollback("board.overview")
    # 回滚后再生效新版本：新版本成为当前，旧的当前版本不会被误删
    sv = _write(store, text="五")
    store.publish("board.overview", sv.version)
    assert _read(store) == "五"
    assert len(store.versions("board.overview")) == 3


def test_rollback_errors(store):
    with pytest.raises(DatasetNotFound):
        store.rollback("board.none")
    _write(store)  # 只有暂存，没有生效
    with pytest.raises(DatasetError, match="还没有生效"):
        store.rollback("board.overview")


def test_warning_stays_staged_until_confirm(store):
    ok = _write(store, text="旧")
    store.publish("board.overview", ok.version)
    sv = _write(store, text="新", warnings=["贵州茅台 PE 为空"])
    info = store.info("board.overview")
    assert info.current == ok.version
    (st,) = info.staged
    assert st.version == sv.version and st.quality == "warning"
    assert st.warnings == ["贵州茅台 PE 为空"]
    assert _read(store) == "旧"
    # 确认 = 直接生效暂存的那一份，不重跑
    store.publish("board.overview", sv.version)
    assert _read(store) == "新"
    assert store.info("board.overview").staged == []


def test_discard_keeps_current(store, events):
    ok = _write(store, text="旧")
    store.publish("board.overview", ok.version)
    sv = _write(store, text="新", warnings=["w"])
    store.discard("board.overview", sv.version)
    assert not (store.root / "board.overview" / STAGING / sv.version).exists()
    assert _read(store) == "旧"
    assert events[-1] == ("discarded", "board.overview", sv.version)


def test_publish_requires_finished_staging(store):
    sv = store.begin("board.overview")  # 没写 manifest
    with pytest.raises(DatasetError):
        store.publish("board.overview", sv.version)


def test_bad_ids_rejected(store):
    for bad in ("../x", "board", "Board.x", "board.x/../y", "board.x\\y"):
        with pytest.raises(DatasetError):
            store.begin(bad)


def test_current_pointing_to_missing_dir_is_ignored(store):
    d = store.root / "fin.stock_main"
    d.mkdir(parents=True)
    (d / CURRENT).write_text('{"version": "20261219_184201"}', encoding="utf-8")
    assert store.current_version("fin.stock_main") is None
    assert not store.has_current("fin")
    (d / "20261219_184201").mkdir()
    assert store.has_current("fin") and not store.has_current("board")


def test_sweep_expired_and_leftovers(store):
    ok = _write(store)
    store.publish("board.overview", ok.version)
    pending = _write(store, warnings=["w"])
    half = store.begin("board.overview")  # 上次中断：没写完
    broken = store.root / "board.overview" / "20200101_000000"  # 没有 manifest 的版本目录
    broken.mkdir()
    removed = store.sweep(startup=True)
    assert any("上次没写完" in r for r in removed)
    assert not half.path.exists() and not broken.exists()
    assert pending.path.exists()  # 没超期的待确认版本保留
    store.staging_ttl = timedelta(seconds=-1)
    removed = store.sweep()
    assert any("未确认" in r for r in removed)
    assert not pending.path.exists()
    assert store.current_version("board.overview") == ok.version


def test_list(store):
    assert store.list() == []
    sv = _write(store, ds="demo.sample")
    store.publish("demo.sample", sv.version)
    (store.root / "not_a_dataset").mkdir()
    infos = store.list()
    assert [i.id for i in infos] == ["demo.sample"]
    assert infos[0].manifest.version == sv.version
