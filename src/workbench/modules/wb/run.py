"""在单独的进程里运行 core：python -m workbench.modules.wb.run <文件夹> update|build

单独开进程有三个原因：core 的路径是模块级常量；占用的内存用完就还；取消时可以直接结束。
文件夹必须是 files.py 准备的副本，不是用户的原文件夹。
"""

from __future__ import annotations

import os
import sys


def main(argv: list[str]) -> int:
    root, mode = argv
    if mode not in ("update", "build"):
        raise SystemExit(f"不认识的方式：{mode}")
    os.environ["WB_ROOT"] = root
    from workbench.modules.wb.core import cli, paths

    paths.ensure_dirs()  # 只重新计算时 core 不会自己建日志等目录
    cli.main([mode])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
