"""本地一键打包发行包（技术设计 10.2）。

在开发机仓库根目录运行：

    uv run python scripts/package_release.py            # 构建前端并打包
    uv run python scripts/package_release.py --skip-build  # 前端已构建过

产物：output/invest-workbench-<版本>.zip，解压后双击 start.bat 即可。
使用机不需要 Node.js、Git 或 gh；只需要 uv.exe（可放在 start.bat 旁边）。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"

# 打进发行包的文件（相对仓库根目录）
TOP_FILES = ["pyproject.toml", "uv.lock", ".python-version", "start.bat", "start.sh"]
TREES = ["src/workbench", "frontend/dist"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache"}


def run(cmd: list[str], cwd: Path) -> str:
    print("$", " ".join(cmd))
    exe = shutil.which(cmd[0]) or cmd[0]  # Windows 上 npm 是 npm.cmd
    r = subprocess.run([exe, *cmd[1:]], cwd=cwd, check=True, capture_output=True, text=True)
    return r.stdout.strip()


def version() -> str:
    try:
        return run(["git", "describe", "--tags", "--always", "--dirty"], ROOT)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def build_frontend() -> None:
    lock = FRONTEND / "package-lock.json"
    run(["npm", "ci" if lock.exists() else "install", "--no-audit", "--no-fund"], FRONTEND)
    run(["npm", "run", "build"], FRONTEND)


def iter_files():
    for name in TOP_FILES:
        p = ROOT / name
        if not p.is_file():
            sys.exit(f"缺少 {name}")
        yield p
    for tree in TREES:
        base = ROOT / tree
        if not base.is_dir():
            sys.exit(f"缺少 {tree}（前端没构建？去掉 --skip-build 重试）")
        for p in sorted(base.rglob("*")):
            if p.is_file() and not SKIP_PARTS.intersection(p.parts) and p.suffix != ".pyc":
                yield p


def main() -> int:
    ap = argparse.ArgumentParser(description="打包个人投研工作台发行包")
    ap.add_argument("--skip-build", action="store_true", help="不重新构建前端")
    ap.add_argument("--out", type=Path, default=ROOT / "output")
    args = ap.parse_args()

    if not args.skip_build:
        build_frontend()
    ver = version()
    name = f"invest-workbench-{ver}"
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"{name}.zip"
    count = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in iter_files():
            z.write(p, f"{name}/{p.relative_to(ROOT).as_posix()}")
            count += 1
        z.writestr(f"{name}/VERSION", ver + "\n")
    size = target.stat().st_size / 1024 / 1024
    print(f"已生成 {target}（{count} 个文件，{size:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
