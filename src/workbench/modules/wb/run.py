"""在单独的进程里运行 core：python -m workbench.modules.wb.run <文件夹> update|build|report [参数 JSON]

单独开进程有三个原因：core 的路径是模块级常量；占用的内存用完就还；取消时可以直接结束。
文件夹必须是 files.py 准备的副本，不是用户的原文件夹。report 只读数据库，用环境变量 WB_DB 指向用户的那份，不复制。
"""

from __future__ import annotations

import json
import os
import sys


def main(argv: list[str]) -> int:
    root, mode, *rest = argv
    if mode not in ("update", "build", "report"):
        raise SystemExit(f"不认识的方式：{mode}")
    os.environ["WB_ROOT"] = root
    from workbench.modules.wb.core import cli, paths

    paths.ensure_dirs()  # 只重新计算时 core 不会自己建日志等目录
    if mode == "report":
        return _report(json.loads(rest[0]))
    cli.main([mode])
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


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
