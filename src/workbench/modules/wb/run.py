"""在单独的进程里运行 core：python -m workbench.modules.wb.run <文件夹> update|build|report|export|params|chip|pbroe [参数 JSON]

单独开进程有三个原因：core 的路径是模块级常量；占用的内存用完就还；取消时可以直接结束。
文件夹必须是 files.py 准备的副本，不是用户的原文件夹。report、export 和 params 只读数据库，用环境变量 WB_DB 指向用户的那份，不复制。
"""

from __future__ import annotations

import json
import os
import sys


def main(argv: list[str]) -> int:
    root, mode, *rest = argv
    if mode not in ("update", "build", "report", "export", "params", "chip", "pbroe"):
        raise SystemExit(f"不认识的方式：{mode}")
    os.environ["WB_ROOT"] = root
    from workbench.modules.wb.core import cli, paths

    paths.ensure_dirs()  # 只重新计算时 core 不会自己建日志等目录
    if mode in ("report", "export", "params"):
        return {"report": _report, "export": _export, "params": _params}[mode](json.loads(rest[0]))
    if mode == "chip":
        cli.main(["chip-update", "--no-build", "--max-seconds", str(json.loads(rest[0])["seconds"])])
    elif mode == "pbroe":
        return _pbroe(json.loads(rest[0]))
    else:
        cli.main([mode])
    return 0


def _pbroe(a: dict) -> int:
    """补 PB-ROE 历史。中途断网或到时间，已经补到的照样留下，下次接着补。"""
    import time

    from workbench.modules.wb.core import db, pbroe, pbroe_bootstrap
    from workbench.modules.wb.core.config import load_params

    with db.connect() as con:
        pbroe.ensure(con)

        def rows() -> int:
            return sum(con.execute(f"select count(*) from {t}").fetchone()[0] for t in ("pbroe_univ", "pbroe_pb", "pbroe_fin", "pbroe_cyc"))

        before = rows()
        try:
            st = pbroe_bootstrap.run(con, load_params(), progress=lambda t: print(t, flush=True), deadline=time.time() + a["seconds"])
            note = "没有补完：到时间了" if st.get("未完成") else ""
        except Exception as e:  # 断网、额度用完都会走到这里
            if rows() == before:
                raise SystemExit(f"没有补到数据：{e}") from e
            note = f"没有补完：{e}"
        print(f"新增 {rows() - before} 行", flush=True)
        if note:
            print(note, flush=True)
        return 0


def _report(a: dict) -> int:
    from workbench.modules.wb.core import db, report
    from workbench.modules.wb.core.config import load_params

    con, p = db.connect(read_only=True), load_params()
    if a["kind"] == "chain":
        out = report.chain_report(con, p, a["target"], title=a.get("title") or "")
    else:
        out = report.stock_report(con, p, a["target"])
    print(f"报告：{out.name}", flush=True)
    return 0


def _export(a: dict) -> int:
    from workbench.modules.wb.core import db, export

    out = export.run(db.connect(read_only=True), a["kind"], a.get("target") or "")
    print(f"已导出：{out.name}", flush=True)
    return 0


def _params(a: dict) -> int:
    """改副本里的参数表。公司可以填简称，这里换成代码。"""
    from workbench.modules.wb.core import config, db, export

    biz, names = {}, {}
    if a["biz"]:
        con = db.connect(read_only=True)
        for target, model in a["biz"].items():
            code = target if not model else export._resolve(con, target)  # 去掉的不用查，可能已经退市
            biz[code] = model
            row = con.execute("select name from security where code=?", [code]).fetchone()
            names[code] = row[0] if row else None
    config.edit_params(a["values"], biz, names)
    print("参数已改好，重新计算", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
