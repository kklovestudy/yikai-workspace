"""页面冒烟测试用的后端：临时目录里建一个工作区，用合成样本把各任务真实跑一遍，再提供页面。

    uv run python tests/e2e_server.py --port 18771            # 有数据
    uv run python tests/e2e_server.py --port 18772 --empty    # 只有空工作区

不联网、不读真实数据源：行情来自 tests/fixtures/mkt，其余来自各测试的合成样本。
由 frontend/playwright.config.ts 启动；需要先构建前端。
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

TOKEN = "e" * 32
H = {"X-Workbench-Token": TOKEN}


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _vault(root: Path) -> Path:
    """一家有完整档案的公司，代码和财务、行情样本里的茅台一致，个股页能一次看到全部区块。"""
    from test_kb import MARGINAL, PROFILE

    (root / ".obsidian").mkdir(parents=True)
    d = root / "甲公司_600519.SH"
    _write(d / "公司主页.md", PROFILE.replace("600001.SH", "600519.SH"))
    _write(d / "边际变化.md", MARGINAL.replace("600001.SH", "600519.SH"))
    _write(root / "丁公司_600002.SH" / "公司主页.md", PROFILE.replace("600001.SH", "600002.SH"))
    return root


def prepare(tmp: Path, port: int, empty: bool) -> None:
    from fastapi.testclient import TestClient

    from workbench.server import create_app

    app = create_app(port=port, token=TOKEN, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{port}", headers=H) as c:

        def ok(r):
            if r.status_code >= 400:
                raise SystemExit(f"准备样本失败：{r.request.url} {r.status_code} {r.text}")
            return r.json()

        def run(task: str) -> None:
            rid = ok(c.post(f"/api/tasks/{task}/run", json={"params": {}}))["id"]
            end = time.monotonic() + 90
            while time.monotonic() < end:
                info = ok(c.get(f"/api/tasks/runs/{rid}"))
                if info["status"] not in ("queued", "running"):
                    break
                time.sleep(0.05)
            if info["status"] != "succeeded":
                raise SystemExit(f"准备样本失败：{task} {info['status']} {info['error']} {info['warnings']}")

        ok(c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp / "ws"), "name": "冒烟测试"}))
        if empty:
            return

        import test_mkt
        from fin_sample import write_duckdb, write_results
        from quant_sample import write_strategy

        from workbench.contracts.board_sample import build_sample
        from workbench.modules.mkt import pipeline, sources, timing

        pipeline.make_sources = lambda: sources.Sources(test_mkt.FakeHttp())
        pipeline.now_cn = lambda: dt.datetime(2026, 12, 21, 17, 0, tzinfo=timing.TZ)
        ok(c.put("/api/env/sources", json={
            "board_xlsx": str(build_sample(tmp / "database01.xlsx")),
            "wb_results": str(write_results(tmp / "results")),
            "finance_db": str(write_duckdb(tmp / "finance.duckdb")),
            "quant_strategies": str(write_strategy(tmp / "量化策略")),
        }))
        ok(c.post("/api/wizard/obsidian", json={"name": "食饮", "path": str(_vault(tmp / "食饮库"))}))
        ok(c.put("/api/mkt/settings", json={"watchlist": ["600519.SH", "0700.HK"], "auto": False}))
        for task in ("board.build", "fin.import", "quant.import", "kb.scan", "mkt.fetch"):
            run(task)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--empty", action="store_true")
    a = ap.parse_args()
    import uvicorn

    with tempfile.TemporaryDirectory(prefix="wb-e2e-", ignore_cleanup_errors=True) as d:
        tmp = Path(d)
        os.environ["WORKBENCH_HOME"] = str(tmp / "home")  # 不碰本机真实的环境目录
        prepare(tmp, a.port, a.empty)

        from workbench.server import create_app

        app = create_app(port=a.port, token=TOKEN, kb_watch=False)
        uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
