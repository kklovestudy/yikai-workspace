"""行情与汇率端到端核对：在临时工作区里用真实数据源跑一遍，不碰正式工作区。

用法（在本机仓库根目录，联网）：
    uv run python scripts/reconcile_mkt.py [--codes 600519.SH,0700.HK,...] [--out 报告.md]

做了什么（技术设计 6.5、6.7，附录 E）：
1. 新建临时工作区和临时本机环境目录；从本机正式 env.yaml 读出财务结果目录、财务数据库、各 Obsidian 库的
   路径，登记进临时工作区（都只读）；
2. 依次跑「读取财务结果」「扫描研究知识库」「行情与汇率取数」（自选池 = --codes，再并入 L1 覆盖池），记用时；
3. 交叉核对：
   - 日线：每只抽最近 20 个交易日，东方财富对腾讯逐日比收盘价（相对误差 ≤ 0.01% 算一致）；
   - A 股收盘对财务数据库 mkt_snap 同一快照日的收盘价；
   - 汇率：中间价对新浪即期（只看量级，相差应在 1% 内）；
   - 港股：A+H 公司的 EPS 换算与 A/H 溢价，评级表里有现价的港股数；
4. 再跑一次取数，确认增量（不重复回补）。
报告打印到屏幕，--out 另存 Markdown；真实数据只留在本机。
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
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_CODES = "600519.SH,600887.SH,000858.SZ,600600.SH,0168.HK,2319.HK,0700.HK"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default=DEFAULT_CODES)
    ap.add_argument("--out")
    ap.add_argument("--wb-results", help="财务工作台结果表目录（正式 env.yaml 里没登记时手动给）")
    a = ap.parse_args()

    from workbench.env import load_env

    real_env = load_env()  # 先读正式 env.yaml，再切到临时环境目录
    tmp = Path(tempfile.mkdtemp(prefix="wb-mkt-verify-"))
    os.environ["WORKBENCH_HOME"] = str(tmp / "home")
    lines: list[str] = [f"# 行情与汇率端到端核对（{dt.datetime.now():%Y-%m-%d %H:%M}）", "", f"临时目录：{tmp}", ""]
    say = lambda s="": (print(s), lines.append(s))

    from fastapi.testclient import TestClient

    from workbench.server import create_app

    port, token = 18780, "v" * 32
    hdr = {"X-Workbench-Token": token}
    app = create_app(port=port, token=token, kb_watch=False)
    with TestClient(app, base_url=f"http://127.0.0.1:{port}") as c:
        def run(task: str, params: dict | None = None) -> dict:
            t0 = time.perf_counter()
            rid = c.post(f"/api/tasks/{task}/run", json={"params": params or {}}, headers=hdr).json()["id"]
            while True:
                info = c.get(f"/api/tasks/runs/{rid}").json()
                if info["status"] not in ("queued", "running"):
                    break
                time.sleep(0.3)
            say(f"- `{task}`：{info['status']}，{time.perf_counter() - t0:.1f} 秒 · {info['summary'] or info['message']}")
            for d in info.get("details") or []:
                say(f"  - {d}")
            return info

        c.post("/api/wizard/workspace", json={"mode": "create", "path": str(tmp / "ws"), "name": "核对"}, headers=hdr)
        src = real_env.sources
        src = dict(src)
        if a.wb_results:
            src["wb_results"] = a.wb_results
        paths = {k: v for k, v in src.items() if k in ("wb_results", "finance_db") and v}
        if paths:
            c.put("/api/env/sources", json=paths, headers=hdr)
        for k, v in src.items():
            if k.startswith("obsidian:") and v:
                c.post("/api/wizard/obsidian", json={"name": k.split(":", 1)[1], "path": v}, headers=hdr)
        say("## 运行")
        say(f"登记的真实数据源（只读）：{', '.join(sorted(paths) + [k for k in src if k.startswith('obsidian:')]) or '无'}")
        if "wb_results" in paths:
            run("fin.import")
        if any(k.startswith("obsidian:") for k in src):
            run("kb.scan")
        codes = [x.strip() for x in a.codes.split(",") if x.strip()]
        c.put("/api/mkt/settings", json={"watchlist": codes, "auto": False, "include_kb": True, "backfill_years": 3},
              headers=hdr)
        first = run("mkt.fetch")
        second = run("mkt.fetch")

        st = c.get("/api/mkt/status").json()
        say()
        say("## 取数结果")
        say(f"范围 {len(st['rows'])} 只；数据集：")
        for ds, m in st["datasets"].items():
            if m:
                say(f"- {ds}：{m['rows']} 行，截至 {m['data_date']}，{m['summary']}")
        say("| 代码 | 来自 | 最新日期 | 收盘 | PE-TTM | PB-MRQ | 日线来源 | 估值主源 |")
        say("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for r in st["rows"]:
            say(f"| {r['code']} | {'、'.join(r['pools'])} | {r['date']} | {r['close']} | {r['pe_ttm']} | {r['pb_mrq']} "
                f"| {r['source']} | {r['val_primary']} |")
        for p, f in st["fx"].items():
            say(f"- {p}：{f['rate']}（{f['kind']}，{f['date']}，{f['source']}）")

        # ---------------- 交叉核对
        from workbench.modules.mkt.codes import parse
        from workbench.modules.mkt.pipeline import make_sources

        srcs = make_sources()
        say()
        say("## 交叉核对")
        end = dt.date.today()
        start = end - dt.timedelta(days=40)
        worst = 0.0
        n = 0
        for code in [r["code"] for r in st["rows"]][:12]:
            s = parse(code)
            try:
                tc = {b.date: b.close for b in srcs.bars_tencent(s, start, end)}
            except Exception as e:  # noqa: BLE001
                say(f"- {code}：腾讯取数失败 {e}")
                continue
            # 东方财富优先；取不到时 A 股改用新浪（新浪不支持港股）
            other, name = {}, ""
            for label, fn in (("东财", srcs.bars_eastmoney), ("新浪", srcs.bars_sina)):
                if label == "新浪" and code.endswith(".HK"):
                    continue
                try:
                    other = {b.date: b.close for b in fn(s, start, end)}
                    name = label
                    break
                except Exception as e:  # noqa: BLE001
                    say(f"- {code}：{label}取数失败 {e}")
            if not other:
                continue
            common = sorted(set(other) & set(tc))[-20:]
            diffs = [abs(other[d] / tc[d] - 1) for d in common if tc[d]]
            n += len(diffs)
            mx = max(diffs) if diffs else float("nan")
            worst = max(worst, mx if diffs else 0)
            say(f"- {code}：{name}对腾讯 {len(common)} 个交易日，最大相对差 {mx:.6%}")
        say(f"- 日线合计 {n} 个值，最大相对差 {worst:.6%}（≤ 0.01% 算一致）")

        db = src.get("finance_db")
        if db and Path(db).is_file():
            try:
                import duckdb

                con = duckdb.connect(db, read_only=True)
                d = con.execute("select max(trade_date) from mkt_snap where item='close'").fetchone()[0]
                snap = dict(con.execute(
                    "select code, value from mkt_snap where item='close' and trade_date=? "
                    "qualify row_number() over (partition by code order by fetched_at desc)=1", [d]).fetchall())
                con.close()
                from workbench.modules.mkt.views import MktData

                md = MktData(app.state.tasks.store())
                for r in st["rows"]:
                    if r["code"].endswith(".HK") or r["code"] not in snap:
                        continue
                    ours, od = md.close_on(r["code"], d.isoformat())
                    ok = ours is not None and od == d.isoformat() and abs(ours / snap[r["code"]] - 1) <= 1e-4
                    say(f"- {r['code']} {d}：行情 {ours} 对财务数据库 {snap[r['code']]} → {'一致' if ok else '不一致'}")
            except Exception as e:  # noqa: BLE001
                say(f"- 财务数据库核对跳过：{e}")

        try:
            spot = {p.pair: p.rate for p in srcs.fx_spot()}
            for p, f in st["fx"].items():
                if p in spot:
                    say(f"- {p}：中间价 {f['rate']} 对即期 {spot[p]}，相差 {abs(f['rate'] / spot[p] - 1):.3%}")
        except Exception as e:  # noqa: BLE001
            say(f"- 即期汇率核对跳过：{e}")

        say()
        say("## 港股估值换算")
        for r in st["rows"]:
            if not r["code"].endswith(".HK"):
                continue
            q = c.get(f"/api/stocks/{r['code']}/quote").json()
            h = q.get("hk") or {}
            if h.get("ok"):
                say(f"- {r['code']}：PE({h['e1_year']}E) {h['pe_e1']:.1f}；{h['process']}")
                if h.get("ah"):
                    say(f"  - A/H 溢价 {h['ah']['premium']:.1%}：{h['ah']['process']}")
            else:
                say(f"- {r['code']}：{h.get('reason')}")
        rat = c.get("/api/kb/ratings")
        if rat.status_code == 200:
            rows = rat.json()["rows"]
            hk = [x for x in rows if (x["code"] or "").endswith(".HK")]
            say(f"- 评级表 {len(rows)} 家，有现价 {sum(1 for x in rows if x['price'] is not None)} 家；"
                f"港股 {len(hk)} 家，有现价 {sum(1 for x in hk if x['price'] is not None)} 家，"
                f"算出空间 {sum(1 for x in rows if x['upside'] is not None)} 家")
        say()
        say(f"第二次取数：{second['summary']}（应只补缺的日子，不重复回补）")
        ok = first["status"] == "succeeded" and second["status"] == "succeeded"
    if a.out:
        Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
