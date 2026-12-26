"""本地一键打包发行包（技术设计 10.2）。

在开发机仓库根目录运行：

    uv run python scripts/package_release.py            # 构建前端并打包
    uv run python scripts/package_release.py --skip-build  # 前端已构建过

合并到 main 后，.github/workflows/release.yml 也用它自动打标签、出包（--next-tag 算标签，--version 指定版本）。

加 --installer（只能在装了 Inno Setup 的 Windows 上）再从同一个 zip 做安装程序
Investment-Research-Workbench-Setup-<版本>.exe，脚本在 scripts/installer/workbench.iss。

产物：output/invest-workbench-<版本>.zip，解压后双击 start.bat 即可，全程不联网：
uv.exe、Python 和 Windows 版依赖（wheels/）都在包里。使用机不需要 Node.js、Git 或 gh。
打包这一步要联网，在 Windows 和 Linux 上都能跑，需要 uv。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"

# 打进发行包的文件（相对仓库根目录）
TOP_FILES = ["pyproject.toml", "uv.lock", ".python-version", "start.bat", "start.sh", "README.md"]
TREES = ["src/workbench", "frontend/dist"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache"}

# 随包带的 uv 和 Python：升级时改网址，同时换成发布页上的 SHA-256
GH = "https://github.com/astral-sh"
UV_URL = f"{GH}/uv/releases/download/0.11.32/uv-x86_64-pc-windows-msvc.zip"
UV_SHA256 = "acfde570451cfdb8689fa159a138ee805ba4e241c466432750302c86254b0984"
PYTHON_URL = (
    f"{GH}/python-build-standalone/releases/download/20260718/"
    "cpython-3.12.13%2B20260718-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
)
PYTHON_SHA256 = "0d422a1439ec308e03f47df551bc30f5994727c456e414b026d202bcda9b7c1c"
# 安装程序的中文界面文字：Inno Setup 仓库里的翻译，默认安装不带
LANG_URL = (
    "https://raw.githubusercontent.com/jrsoftware/issrc/is-6_7_1/"
    "Files/Languages/Unofficial/ChineseSimplified.isl"
)
LANG_SHA256 = "7d544b9bb1d142cfa11f2e5d3cc8abe2e55f8e066c5124e3772675aa236e1278"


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


def download(url: str, sha256: str, target: Path) -> Path:
    """下载并核对 SHA-256；已下载过且一致就直接用。"""
    def digest() -> str:
        return hashlib.sha256(target.read_bytes()).hexdigest()

    if target.is_file() and digest() == sha256:
        return target
    print("下载", url)
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=120) as r, target.open("wb") as f:
        shutil.copyfileobj(r, f)
    if digest() != sha256:
        target.unlink()
        sys.exit(f"下载的文件校验不一致，已删除：{url}")
    return target


def pinned_names(requirements: str) -> list[str]:
    return [ln.split("==")[0] for ln in requirements.splitlines() if "==" in ln[:80] and ln[0].isalnum()]


def build_bundle(cache: Path) -> Path:
    """准备离线安装要用的 uv.exe、python/、wheels/，返回所在目录（每次重建，避免混进旧依赖）。"""
    uv_zip = download(UV_URL, UV_SHA256, cache / "uv.zip")
    py_tgz = download(PYTHON_URL, PYTHON_SHA256, cache / "python.tar.gz")
    bundle = cache / "bundle"
    if bundle.exists():
        shutil.rmtree(bundle)
    wheels = bundle / "wheels"
    wheels.mkdir(parents=True)
    with zipfile.ZipFile(uv_zip) as z:
        z.extract("uv.exe", bundle)
    with tarfile.open(py_tgz) as t:
        t.extractall(bundle, filter="data")  # 压缩包里顶层就是 python/

    # 版本以 uv.lock 为准，再按 Windows 过滤平台条件（pip 只会按当前系统判断，不能直接用）
    locked, req = cache / "locked.txt", wheels / "requirements.txt"
    run(["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-header",
         "-o", str(locked)], ROOT)
    run(["uv", "pip", "compile", str(locked), "--no-deps", "--generate-hashes", "--no-header",
         "--no-annotate", "--python-platform", "x86_64-pc-windows-msvc",
         "--python-version", "3.12", "-o", str(req)], ROOT)
    run(["uvx", "pip", "download", "--no-deps", "--require-hashes", "--only-binary", ":all:",
         "--platform", "win_amd64", "--python-version", "3.12", "--implementation", "cp",
         "--abi", "cp312", "--abi", "abi3", "--abi", "none",
         "-d", str(wheels), "-r", str(req)], ROOT)
    text = req.read_text(encoding="utf-8")
    want, got = len(pinned_names(text)), len(list(wheels.glob("*.whl")))
    if not want or want != got:
        sys.exit(f"依赖没有下载齐：锁定 {want} 个，实际 {got} 个")
    # start.bat 靠比较这个文件判断要不要重装，所以把 Python 版本也写进去
    req.write_text(f"# {PYTHON_URL.rsplit('/', 1)[1]}\n{text}", encoding="utf-8", newline="\n")
    return bundle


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


def build_zip(root: Path, out: Path, ver: str, bundle: Path | None = None) -> tuple[Path, int]:
    name = f"invest-workbench-{ver}"
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{name}.zip"
    count = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in iter_files(root):
            z.write(p, f"{name}/{p.relative_to(root).as_posix()}")
            count += 1
        for p in sorted(bundle.rglob("*")) if bundle else []:
            if p.is_file():
                z.write(p, f"{name}/{p.relative_to(bundle).as_posix()}")
                count += 1
        z.writestr(f"{name}/VERSION", ver + "\n")
    return target, count


def numeric_version(ver: str) -> str:
    """exe 属性里的版本号只能是数字：v2026.12.24.2 → 2026.12.24.2，认不出的记 0。"""
    m = re.fullmatch(r"v?(\d+(?:\.\d+){0,3})", ver)
    return m[1] if m else "0.0.0.0"


def find_iscc() -> str:
    candidates = [os.environ.get("ISCC"), shutil.which("ISCC")]
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if base := os.environ.get(var):
            sub = "Programs/" if var == "LOCALAPPDATA" else ""
            candidates += [f"{base}/{sub}Inno Setup {n}/ISCC.exe" for n in (6, 7)]
    found = next((c for c in candidates if c and Path(c).is_file()), None)
    return found or sys.exit("没有找到 Inno Setup 的 ISCC.exe（只能在装了它的 Windows 上做安装程序）")


def build_installer(zip_file: Path, out: Path, ver: str, cache: Path) -> Path:
    """从刚打好的 zip 解出文件再编译，安装程序和 zip 的内容一定相同。"""
    iscc = find_iscc()
    lang = download(LANG_URL, LANG_SHA256, cache / "ChineseSimplified.isl")
    stage = cache / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    with zipfile.ZipFile(zip_file) as z:
        z.extractall(stage)
    name = ver.removeprefix("v")
    # 不用 run()：编译出错时要在日志里看到 ISCC 自己的报错
    subprocess.run([iscc, "/Qp", f"/DAppVersion={name}", f"/DNumVersion={numeric_version(ver)}",
                    f"/DStage={stage / zip_file.stem}", f"/DOutDir={out.resolve()}", f"/DLangFile={lang}",
                    str(ROOT / "scripts/installer/workbench.iss")], cwd=ROOT, check=True)
    return out / f"Investment-Research-Workbench-Setup-{name}.exe"


def main() -> int:
    ap = argparse.ArgumentParser(description="打包个人投研工作台发行包")
    ap.add_argument("--skip-build", action="store_true", help="不重新构建前端")
    ap.add_argument("--out", type=Path, default=ROOT / "output")
    ap.add_argument("--version", help="版本号，默认取 git describe")
    ap.add_argument("--next-tag", action="store_true", help="只打印下一个版本标签")
    ap.add_argument("--installer", action="store_true", help="同时做 Windows 安装程序（要装 Inno Setup）")
    args = ap.parse_args()
    # 英文 Windows（如 CI）的控制台编码显示不了中文，换成问号，不要因此中断
    sys.stdout.reconfigure(errors="replace")

    if args.next_tag:
        cn = dt.timezone(dt.timedelta(hours=8))
        tags = subprocess.run(["git", "tag"], cwd=ROOT, check=True, capture_output=True, text=True)
        print(next_tag(tags.stdout.split(), dt.datetime.now(cn).date()))
        return 0
    if not args.skip_build:
        build_frontend()
    ver, cache = args.version or version(), ROOT / "output" / ".cache"
    target, count = build_zip(ROOT, args.out, ver, build_bundle(cache))
    size = target.stat().st_size / 1024 / 1024
    print(f"已生成 {target}（{count} 个文件，{size:.1f} MB）")
    if args.installer:
        setup = build_installer(target, args.out, ver, cache)
        print(f"已生成 {setup}（{setup.stat().st_size / 1024 / 1024:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
