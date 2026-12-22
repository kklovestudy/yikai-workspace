"""本地一键打包发行包（技术设计 10.2）。

在开发机仓库根目录运行：

    uv run python scripts/package_release.py            # 构建前端并打包
    uv run python scripts/package_release.py --skip-build  # 前端已构建过

合并到 main 后，.github/workflows/release.yml 也用它自动打标签、出包（--next-tag 算标签，--version 指定版本）。

产物：output/invest-workbench-<版本>.zip，解压后双击 start.bat 即可。
使用机不需要 Node.js、Git 或 gh；只需要 uv.exe（可放在 start.bat 旁边）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"

# 打进发行包的文件（相对仓库根目录）
TOP_FILES = ["pyproject.toml", "uv.lock", ".python-version", "start.bat", "start.sh", "README.md"]
TREES = ["src/workbench", "frontend/dist"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache"}


def run(cmd: list[str], cwd: Path) -> str:
    print("$", " ".join(cmd))
    exe = shutil.which(cmd[0]) or cmd[0]  # Windows 上 npm 是 npm.cmd
    # 中文 Windows 默认 GBK，npm / Vite 输出含 UTF-8 符号（✓），显式按 UTF-8 解码
    r = subprocess.run(
        [exe, *cmd[1:]],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return r.stdout.strip()


def version() -> str:
    try:
        return run(["git", "describe", "--tags", "--always", "--dirty"], ROOT)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def next_tag(existing: list[str], today: dt.date) -> str:
    """按日期编号：v2026.12.22，同一天再合并就是 v2026.12.22.2、.3。"""
    base = f"v{today:%Y.%m.%d}"
    used = [1 if t == base else int(t[len(base) + 1:]) for t in existing
            if t == base or (t.startswith(base + ".") and t[len(base) + 1:].isdigit())]
    return f"{base}.{max(used) + 1}" if used else base


def build_frontend() -> None:
    lock = FRONTEND / "package-lock.json"
    run(["npm", "ci" if lock.exists() else "install", "--no-audit", "--no-fund"], FRONTEND)
    run(["npm", "run", "build"], FRONTEND)


def iter_files(root: Path = ROOT):
    for name in TOP_FILES:
        p = root / name
        if not p.is_file():
            sys.exit(f"缺少 {name}")
        yield p
    for tree in TREES:
        base = root / tree
        if not base.is_dir():
            sys.exit(f"缺少 {tree}（前端没构建？去掉 --skip-build 重试）")
        for p in sorted(base.rglob("*")):
            if p.is_file() and not SKIP_PARTS.intersection(p.parts) and p.suffix != ".pyc":
                yield p


def build_zip(root: Path, out: Path, ver: str) -> tuple[Path, int]:
    name = f"invest-workbench-{ver}"
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{name}.zip"
    count = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in iter_files(root):
            z.write(p, f"{name}/{p.relative_to(root).as_posix()}")
            count += 1
        z.writestr(f"{name}/VERSION", ver + "\n")
    return target, count


def main() -> int:
    ap = argparse.ArgumentParser(description="打包个人投研工作台发行包")
    ap.add_argument("--skip-build", action="store_true", help="不重新构建前端")
    ap.add_argument("--out", type=Path, default=ROOT / "output")
    ap.add_argument("--version", help="版本号，默认取 git describe")
    ap.add_argument("--next-tag", action="store_true", help="只打印下一个版本标签")
    args = ap.parse_args()

    if args.next_tag:
        cn = dt.timezone(dt.timedelta(hours=8))
        tags = subprocess.run(["git", "tag"], cwd=ROOT, check=True, capture_output=True, text=True)
        print(next_tag(tags.stdout.split(), dt.datetime.now(cn).date()))
        return 0
    if not args.skip_build:
        build_frontend()
    target, count = build_zip(ROOT, args.out, args.version or version())
    size = target.stat().st_size / 1024 / 1024
    print(f"已生成 {target}（{count} 个文件，{size:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
