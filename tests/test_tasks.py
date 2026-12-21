"""任务框架：执行、同组互斥排队、取消、警告级确认/取消、JSON Lines 历史、重启恢复、接口与 SSE。"""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from workbench.events import EventBus
from workbench.server import create_app
from workbench.tasks import TaskBlocked, TaskConflict, TaskDef, TaskManager
from workbench.workspace import create_workspace

PORT = 18799
TOKEN = "test-token"
BASE = f"http://127.0.0.1:{PORT}"
H = {"X-Workbench-Token": TOKEN}


class Gate:
    """让测试控制任务什么时候往下走。"""

    def __init__(self):
        self.started = threading.Event()
        self.go = threading.Event()


def make_registry(gates):
    def gated(name):
        def run(ctx):
            g = gates[name]
            g.started.set()
            while not g.go.wait(0.01):
                ctx.check_cancel()
            ctx.log(f"{name} 完成")

        return run

    def write(ctx):
        sv = ctx.stage("demo.sample")
        (sv.path / "data.txt").write_text(str(ctx.params.get("value", "x")), encoding="utf-8")
        ctx.progress(50, "写好了")
        ctx.finish(sv, rows=1, warnings=["异常 0 值"] if ctx.params.get("warn") else [])

    def blocked(ctx):
        raise TaskBlocked("取数表不符合契约", ["「万得全A」B1：表头应为「close」"])

    def boom(ctx):
        ctx.stage("demo.sample")
        raise RuntimeError("读到一半出错")

    return {
        "a1": TaskDef("a1", "A1", "g", gated("a1")),
        "a2": TaskDef("a2", "A2", "g", gated("a2")),
        "b1": TaskDef("b1", "B1", "other", gated("b1")),
        "write": TaskDef("write", "写数据集", "w", write, params={"warn": "", "value": ""}),
        "blocked": TaskDef("blocked", "阻断", "x", blocked),
        "boom": TaskDef("boom", "出错", "x", boom),
        "needs": TaskDef("needs", "要数据源", "x", blocked, requires=("board_xlsx",)),
    }


@pytest.fixture
def gates():
    return {k: Gate() for k in ("a1", "a2", "b1")}


@pytest.fixture
def ws(tmp_path):
    p = tmp_path / "ws"
    cfg = create_workspace(p, "测试").config
    return p, cfg.workspace_id


@pytest.fixture
def bus():
    return EventBus()


def make_mgr(ws, bus, registry, logs):
    return TaskManager(
        bus,
        registry,
        workspace=lambda: ws,
        logs_dir=lambda wid: logs,
        source_ok=lambda name: name != "board_xlsx",
    )


@pytest.fixture
def mgr(ws, bus, gates, tmp_path):
    m = make_mgr(ws, bus, make_registry(gates), tmp_path / "logs")
    yield m
    for g in gates.values():
        g.go.set()
    m.shutdown(5)


def wait_status(mgr, run_id, *status, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = mgr.get(run_id)
        if r.status in status:
            return r
        time.sleep(0.01)
    raise AssertionError(f"{run_id} 停在 {mgr.get(run_id).status}，期望 {status}")


def test_same_group_queues_other_group_parallel(mgr, gates):
    r1 = mgr.start("a1")
    assert gates["a1"].started.wait(2)
    r2 = mgr.start("a2")
    r3 = mgr.start("b1")
    assert gates["b1"].started.wait(2)  # 不同组并行
    time.sleep(0.1)
    assert mgr.get(r2.id).status == "queued"  # 同组排队
    assert not gates["a2"].started.is_set()
    gates["a1"].go.set()
    wait_status(mgr, r1.id, "succeeded")
    assert gates["a2"].started.wait(2)
    gates["a2"].go.set()
    gates["b1"].go.set()
    wait_status(mgr, r2.id, "succeeded")
    wait_status(mgr, r3.id, "succeeded")


def test_same_task_not_twice(mgr, gates):
    mgr.start("a1")
    with pytest.raises(TaskConflict, match="还在排队或运行"):
        mgr.start("a1")


def test_cancel_running_and_queued(mgr, gates):
    r1 = mgr.start("a1")
    assert gates["a1"].started.wait(2)
    r2 = mgr.start("a2")
    mgr.cancel(r2.id)
    assert wait_status(mgr, r2.id, "cancelled").message == "排队时已取消"
    mgr.cancel(r1.id)
    r = wait_status(mgr, r1.id, "cancelled")
    assert r.cancel_requested and r.finished_at
    # 取消后同一任务可以再触发
    gates["a1"].go.set()
    r3 = mgr.start("a1")
    wait_status(mgr, r3.id, "succeeded")


def test_write_publishes_and_history(mgr, tmp_path):
    r = mgr.start("write", {"value": "一"})
    r = wait_status(mgr, r.id, "succeeded")
    (d,) = r.datasets
    assert d.published and d.dataset_id == "demo.sample"
    store = mgr.store()
    assert (store.current_path("demo.sample") / "data.txt").read_text(encoding="utf-8") == "一"
    files = list((tmp_path / "logs").glob("tasks-*.jsonl"))
    assert len(files) == 1
    rec = json.loads(files[0].read_text(encoding="utf-8").splitlines()[-1])
    assert rec["id"] == r.id and rec["status"] == "succeeded"
    lines = mgr.log_lines(r.id)
    assert any("生效" in x["text"] for x in lines)
    assert (tmp_path / "logs" / "runs" / f"{r.id}.log").is_file()


def test_warning_waits_then_confirm_without_rerun(mgr):
    r0 = wait_status(mgr, mgr.start("write", {"value": "旧"}).id, "succeeded")
    r = mgr.start("write", {"value": "新", "warn": True})
    r = wait_status(mgr, r.id, "awaiting_confirm")
    assert r.warnings == ["demo.sample：异常 0 值"] and r.expires_at
    store = mgr.store()
    assert (store.current_path("demo.sample") / "data.txt").read_text(encoding="utf-8") == "旧"
    with pytest.raises(TaskConflict, match="等待确认"):
        mgr.start("write")
    r = mgr.confirm(r.id)
    assert r.status == "succeeded"
    assert (store.current_path("demo.sample") / "data.txt").read_text(encoding="utf-8") == "新"
    assert store.rollback("demo.sample") == r0.datasets[0].version


def test_warning_cancel_discards(mgr):
    wait_status(mgr, mgr.start("write", {"value": "旧"}).id, "succeeded")
    r = wait_status(mgr, mgr.start("write", {"value": "新", "warn": True}).id, "awaiting_confirm")
    r = mgr.cancel(r.id)
    assert r.status == "cancelled"
    store = mgr.store()
    assert store.info("demo.sample").staged == []
    assert (store.current_path("demo.sample") / "data.txt").read_text(encoding="utf-8") == "旧"


def test_awaiting_recovered_after_restart(ws, bus, gates, tmp_path):
    reg = make_registry(gates)
    m1 = make_mgr(ws, bus, reg, tmp_path / "logs")
    r = wait_status(m1, m1.start("write", {"value": "新", "warn": True}).id, "awaiting_confirm")
    # 模拟重启：新的管理器从暂存版本恢复
    m2 = make_mgr(ws, bus, reg, tmp_path / "logs")
    m2.store()
    rr = m2.get(r.id)
    assert rr.status == "awaiting_confirm" and rr.trigger == "recovered"
    assert rr.warnings == ["demo.sample：异常 0 值"]
    m2.confirm(r.id)
    assert m2.store().current_version("demo.sample") == r.datasets[0].version


def test_expired_confirmation_is_discarded(mgr):
    r = wait_status(mgr, mgr.start("write", {"warn": True}).id, "awaiting_confirm")
    with mgr._lock:
        mgr._runs[r.id].info.expires_at = "2000-01-01T00:00:00+00:00"
    mgr.types()  # 列表查询时顺带清理
    r = mgr.get(r.id)
    assert r.status == "cancelled" and "期限" in r.message
    assert mgr.store().info("demo.sample").staged == []


def test_blocked_and_failure_leave_no_staging(mgr):
    r = wait_status(mgr, mgr.start("blocked").id, "failed")
    assert r.error == "取数表不符合契约" and r.details == ["「万得全A」B1：表头应为「close」"]
    r = wait_status(mgr, mgr.start("boom").id, "failed")
    assert "读到一半出错" in r.error
    st = mgr.store()
    assert st.info("demo.sample").staged == [] and st.current_version("demo.sample") is None


def test_requires_and_params(mgr):
    types = {t.type: t for t in mgr.types()}
    assert "board_xlsx" in types["needs"].disabled_reason
    with pytest.raises(TaskConflict):
        mgr.start("needs")
    with pytest.raises(Exception, match="不认识的参数"):
        mgr.start("a1", {"x": 1})


def test_no_workspace(bus, gates, tmp_path):
    m = TaskManager(bus, make_registry(gates), workspace=lambda: None, logs_dir=lambda w: tmp_path)
    assert m.store() is None
    with pytest.raises(TaskConflict, match="工作区"):
        m.start("a1")
    assert all(t.disabled_reason for t in m.types())


def test_shutdown_cancels_running(mgr, gates):
    r = mgr.start("a1")
    assert gates["a1"].started.wait(2)
    assert mgr.shutdown(5)
    assert mgr.get(r.id).status == "cancelled"
    with pytest.raises(TaskConflict, match="正在退出"):
        mgr.start("a2")


# ---------------------------------------------------------------- 接口
@pytest.fixture
def client(tmp_path, monkeypatch, gates):
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(d))
    app = create_app(port=PORT, token=TOKEN, registry=make_registry(gates))
    app.state.sse_heartbeat = 0.05
    c = TestClient(app, base_url=BASE)
    r = c.post(
        "/api/wizard/workspace",
        json={"path": str(tmp_path / "ws"), "name": "t", "mode": "create"},
        headers=H,
    )
    assert r.status_code == 200, r.text
    yield c
    for g in gates.values():
        g.go.set()
    app.state.tasks.shutdown(5)


def test_api_flow(client):
    assert client.get("/api/datasets").json() == []
    r = client.post("/api/tasks/write/run", json={"params": {"value": "1"}})
    assert r.status_code == 403  # 写操作要令牌
    r = client.post("/api/tasks/write/run", json={"params": {"value": "1"}}, headers=H)
    assert r.status_code == 202
    tasks = client.app.state.tasks
    wait_status(tasks, r.json()["id"], "succeeded")
    run2 = client.post("/api/tasks/write/run", json={"params": {"value": "2"}}, headers=H).json()
    wait_status(tasks, run2["id"], "succeeded")

    ov = client.get("/api/tasks").json()
    assert {t["type"] for t in ov["types"]} >= {"write", "a1"}
    assert [x["id"] for x in ov["runs"]][:2] == [run2["id"], r.json()["id"]]
    assert client.get(f"/api/tasks/runs/{run2['id']}/log").json()

    (ds,) = client.get("/api/datasets").json()
    assert ds["id"] == "demo.sample" and ds["can_rollback"]
    r = client.post("/api/datasets/demo.sample/rollback", headers=H)
    assert r.status_code == 200 and r.json()["current"] != ds["current"]
    assert client.post("/api/datasets/demo.sample/rollback", headers=H).status_code == 409
    assert client.post("/api/datasets/board.none/rollback", headers=H).status_code == 404
    assert client.post("/api/datasets/..%2Fx/rollback", headers=H).status_code in (400, 404)

    assert client.post("/api/tasks/nope/run", headers=H).status_code == 404
    assert client.post("/api/tasks/runs/nope/cancel", headers=H).status_code == 404
    assert client.post(f"/api/tasks/runs/{run2['id']}/confirm", headers=H).status_code == 409


def test_api_confirm(client):
    tasks = client.app.state.tasks
    run = client.post("/api/tasks/write/run", json={"params": {"warn": True}}, headers=H).json()
    run = wait_status(tasks, run["id"], "awaiting_confirm").model_dump()
    (ds,) = client.get("/api/datasets").json()
    assert ds["current"] is None and ds["staged"][0]["warnings"] == ["异常 0 值"]
    r = client.post(f"/api/tasks/runs/{run['id']}/confirm", headers=H)
    assert r.status_code == 200 and r.json()["status"] == "succeeded"
    assert (
        client.get("/api/datasets/demo.sample").json()["current"] == run["datasets"][0]["version"]
    )


def test_sse_stream(client):
    bus = client.app.state.bus
    with client.stream("GET", "/api/events") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        lines = resp.iter_lines()
        got = []
        for line in lines:
            got.append(line)
            if line == "event: ready":
                # 连上之后触发一个任务，应该收到 run / log / dataset 事件
                threading.Thread(
                    target=lambda: client.post("/api/tasks/write/run", json={}, headers=H)
                ).start()
            if line == "event: dataset":
                break
        text = "\n".join(got)
        assert "event: run" in text and "event: log" in text
        bus.close()


def test_sse_needs_local_host(client):
    assert client.get("/api/events", headers={"Host": "evil.example"}).status_code == 403


# ---------------------------------------------------------------- 内置任务
def test_builtin_contract_check(ws, bus, tmp_path):
    from workbench.contracts.board_sample import build_sample
    from workbench.tasks.builtin import REGISTRY

    xlsx = build_sample(tmp_path / "database01.xlsx")
    m = TaskManager(
        bus,
        REGISTRY,
        workspace=lambda: ws,
        logs_dir=lambda w: tmp_path / "logs",
        source_path=lambda name: xlsx,
        source_ok=lambda name: True,
    )
    r = wait_status(m, m.start("board.contract_check").id, "succeeded", "failed", timeout=20)
    assert r.status == "succeeded", (r.error, r.details)
    assert "17 张分表结构符合契约" in r.summary
    assert any("创业板指" in x["text"] for x in m.log_lines(r.id))

    def bad(wb):
        wb["万得全A"]["B50"] = "#N/A"

    build_sample(xlsx, mutate=bad)
    r = wait_status(m, m.start("board.contract_check").id, "succeeded", "failed", timeout=20)
    assert r.status == "failed" and any("B50=#N/A" in d for d in r.details)


def test_builtin_demo(ws, bus, tmp_path):
    from workbench.tasks.builtin import REGISTRY

    m = TaskManager(bus, REGISTRY, workspace=lambda: ws, logs_dir=lambda w: tmp_path / "logs")
    r = wait_status(m, m.start("demo.sample", {"delay": 0}).id, "succeeded", "failed")
    assert r.status == "succeeded", r.error
    r = wait_status(m, m.start("demo.sample", {"delay": 0, "warn": True}).id, "awaiting_confirm")
    assert "异常 0 值" in r.warnings[0]
    import pandas as pd

    df = pd.read_parquet(m.store().current_path("demo.sample") / "data.parquet")
    assert len(df) == 30


def test_restart_recovery_over_http_without_touching_datasets(tmp_path, monkeypatch, gates):
    """本机验收发现：重启后直接 GET /api/tasks 要能看到等待确认的运行，不能等先访问 /api/datasets。"""
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    monkeypatch.setenv("WORKBENCH_FRONTEND_DIST", str(d))
    reg = make_registry(gates)
    app1 = create_app(port=PORT, token=TOKEN, registry=reg)
    with TestClient(app1, base_url=BASE) as c1:
        body = {"path": str(tmp_path / "ws"), "name": "t", "mode": "create"}
        assert c1.post("/api/wizard/workspace", json=body, headers=H).status_code == 200
        run = c1.post("/api/tasks/write/run", json={"params": {"warn": True}}, headers=H).json()
        wait_status(app1.state.tasks, run["id"], "awaiting_confirm")

    for get_first in ("/api/tasks", f"/api/tasks/runs/{run['id']}"):
        app2 = create_app(port=PORT, token=TOKEN, registry=reg)
        with TestClient(app2, base_url=BASE) as c2:
            r = c2.get(get_first)
            assert r.status_code == 200
            runs = r.json()["runs"] if get_first == "/api/tasks" else [r.json()]
            rec = next(x for x in runs if x["id"] == run["id"])
            assert rec["status"] == "awaiting_confirm" and rec["trigger"] == "recovered"

    app3 = create_app(port=PORT, token=TOKEN, registry=reg)
    with TestClient(app3, base_url=BASE) as c3:
        r = c3.post(f"/api/tasks/runs/{run['id']}/cancel", headers=H)
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert c3.get("/api/datasets").json()[0]["staged"] == []


# ---------------------------------------------------------------- 多表整批生效
def _batch_mgr(ws, bus, tmp_path):
    def batch(ctx):
        for ds in ("demo.a", "demo.b", "demo.c"):
            sv = ctx.stage(ds)
            (sv.path / "data.txt").write_text(ctx.params["value"], encoding="utf-8")
            ctx.finish(sv, rows=1, warnings=["看一眼"] if ctx.params.get("warn") else [])

    reg = {"batch": TaskDef("batch", "三张表", "g", batch, params={"value": "", "warn": ""})}
    return make_mgr(ws, bus, reg, tmp_path / "logs")


def _values(m):
    st = m.store()
    return [(st.current_path(ds) / "data.txt").read_text(encoding="utf-8") if st.current_path(ds) else None
            for ds in ("demo.a", "demo.b", "demo.c")]


def _break_publish_of(monkeypatch, dataset_id):
    from workbench.datasets import DatasetStore

    real = DatasetStore.publish

    def publish(self, ds, *a, **kw):
        if ds == dataset_id:
            raise OSError("文件被占用")
        return real(self, ds, *a, **kw)

    monkeypatch.setattr(DatasetStore, "publish", publish)


def test_publish_failure_restores_whole_batch(ws, bus, tmp_path, monkeypatch):
    m = _batch_mgr(ws, bus, tmp_path)
    # 先跑满保留份数，再整批失败：旧版本也不能因为清理而丢
    for v in ("v1", "v2", "v3"):
        wait_status(m, m.start("batch", {"value": v}).id, "succeeded")
    before = [m.store().versions(ds) for ds in ("demo.a", "demo.b", "demo.c")]
    with monkeypatch.context() as mp:
        _break_publish_of(mp, "demo.c")
        r = wait_status(m, m.start("batch", {"value": "v4"}).id, "failed")
    assert _values(m) == ["v3", "v3", "v3"]
    assert [m.store().versions(ds) for ds in ("demo.a", "demo.b", "demo.c")] == before
    assert not any(m.store().staged(ds) for ds in ("demo.a", "demo.b", "demo.c"))
    assert "生效失败" in r.message and not any(d.published for d in r.datasets)
    wait_status(m, m.start("batch", {"value": "v5"}).id, "succeeded")
    assert _values(m) == ["v5", "v5", "v5"]
    assert all(len(m.store().versions(ds)) == 3 for ds in ("demo.a", "demo.b", "demo.c"))


def test_first_publish_failure_leaves_no_current(ws, bus, tmp_path, monkeypatch):
    m = _batch_mgr(ws, bus, tmp_path)
    _break_publish_of(monkeypatch, "demo.b")
    wait_status(m, m.start("batch", {"value": "v1"}).id, "failed")
    assert _values(m) == [None, None, None]


def test_confirm_failure_restores_batch_and_can_retry(ws, bus, tmp_path, monkeypatch):
    from workbench.tasks import TaskError

    m = _batch_mgr(ws, bus, tmp_path)
    wait_status(m, m.start("batch", {"value": "v1"}).id, "succeeded")
    run = wait_status(m, m.start("batch", {"value": "v2", "warn": "1"}).id, "awaiting_confirm")
    with monkeypatch.context() as mp:
        _break_publish_of(mp, "demo.c")
        with pytest.raises(TaskError):
            m.confirm(run.id)
    assert _values(m) == ["v1", "v1", "v1"]
    assert m.confirm(run.id).status == "succeeded"
    assert _values(m) == ["v2", "v2", "v2"]


def test_publish_switch_failure_keeps_version_staged(tmp_path, monkeypatch):
    """改名成功、切换 current.json 失败时，新版本不能留在正式目录里冒充最新一份。"""
    from workbench.datasets import DatasetStore

    st = DatasetStore(tmp_path / "s")
    sv = st.begin("demo.a")
    st.finalize(sv)

    def bad(*a, **kw):
        raise OSError("磁盘满")

    monkeypatch.setattr(st, "_switch", bad)
    with pytest.raises(OSError):
        st.publish("demo.a", sv.version)
    assert st.versions("demo.a") == [] and st.staged("demo.a") == [sv.version]


# ---------------------------------------------------------------- 生效后的收尾步骤
def test_after_runs_once_published(ws, bus, tmp_path):
    seen = []

    def write(ctx):
        sv = ctx.stage("demo.a")
        ctx.finish(sv, rows=1, warnings=["看一眼"] if ctx.params.get("warn") else [])

    def boom(ctx):
        raise RuntimeError("出错")

    after = lambda ctx: seen.append(ctx.store.current_version("demo.a"))
    m = make_mgr(ws, bus, {
        "w": TaskDef("w", "写", "g", write, params={"warn": ""}, after=after),
        "boom": TaskDef("boom", "出错", "g", boom, after=after),
    }, tmp_path / "logs")
    r = wait_status(m, m.start("w").id, "succeeded")
    assert seen == [r.datasets[0].version]
    wait_status(m, m.start("boom").id, "failed")
    r = wait_status(m, m.start("w", {"warn": "1"}).id, "awaiting_confirm")
    assert len(seen) == 1  # 还没生效，不收尾
    m.confirm(r.id)
    assert seen[1:] == [r.datasets[0].version]
