import datetime as dt
import hashlib
import importlib.util
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "package_release", ROOT / "scripts/package_release.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_zip(tmp_path):
    pr = _load()
    root = tmp_path / "repo"
    for name in pr.TOP_FILES:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x", encoding="utf-8")
    (root / "src/workbench/__pycache__").mkdir(parents=True)
    (root / "src/workbench/__init__.py").write_text("", encoding="utf-8")
    (root / "src/workbench/__pycache__/x.pyc").write_bytes(b"x")
    (root / "frontend/dist/assets").mkdir(parents=True)
    (root / "frontend/dist/index.html").write_text("<head></head>", encoding="utf-8")

    target, _ = pr.build_zip(root, tmp_path / "out", "v0.1.0")
    names = zipfile.ZipFile(target).namelist()
    base = "invest-workbench-v0.1.0/"
    for must in ("start.bat", "README.md", "uv.lock", "VERSION", "frontend/dist/index.html"):
        assert base + must in names, must
    assert not any("__pycache__" in n for n in names)
    assert zipfile.ZipFile(target).read(base + "VERSION").decode() == "v0.1.0\n"


def test_build_zip_带上离线依赖(tmp_path):
    pr = _load()
    root, bundle = tmp_path / "repo", tmp_path / "bundle"
    for name in [*pr.TOP_FILES, "src/workbench/__init__.py", "frontend/dist/index.html"]:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x", encoding="utf-8")
    for name in ("uv.exe", "python/python.exe", "wheels/requirements.txt", "wheels/a.whl"):
        (bundle / name).parent.mkdir(parents=True, exist_ok=True)
        (bundle / name).write_bytes(b"x")
    target, _ = pr.build_zip(root, tmp_path / "out", "v1", bundle)
    names = zipfile.ZipFile(target).namelist()
    for must in ("uv.exe", "python/python.exe", "wheels/requirements.txt", "wheels/a.whl"):
        assert f"invest-workbench-v1/{must}" in names, must


def test_download_校验不一致就停下(tmp_path):
    pr = _load()
    src = tmp_path / "src.bin"
    src.write_bytes(b"data")
    target = tmp_path / "cache" / "x.bin"
    good = hashlib.sha256(b"data").hexdigest()
    assert pr.download(src.as_uri(), good, target).read_bytes() == b"data"
    with pytest.raises(SystemExit):
        pr.download(src.as_uri(), "0" * 64, target)
    assert not target.exists()


def test_pinned_names():
    text = "a-b==1.0 \\\n    --hash=sha256:00\nc==2 \\\n    --hash=sha256:11\n"
    assert _load().pinned_names(text) == ["a-b", "c"]


def test_start_bat_只用英文():
    # 部分 Windows 版本的 cmd 会把 UTF-8 中文解析错
    assert (ROOT / "start.bat").read_bytes().isascii()


def test_next_tag():
    pr, d = _load(), dt.date(2026, 12, 22)
    assert pr.next_tag([], d) == "v2026.12.22"
    assert pr.next_tag(["v2026.12.21", "v0.1.0"], d) == "v2026.12.22"
    assert pr.next_tag(["v2026.12.22"], d) == "v2026.12.22.2"
    # 删过中间的版本也不重号；10 比 9 大，不按文字排序
    assert pr.next_tag(["v2026.12.22", "v2026.12.22.9", "v2026.12.22.10"], d) == "v2026.12.22.11"


def test_英文系统的控制台也能打包(tmp_path):
    code = (
        "import importlib.util as u; s = u.spec_from_file_location('p', 'scripts/package_release.py');"
        "p = u.module_from_spec(s); s.loader.exec_module(p); p.build_frontend = lambda: print('中文');"
        "p.build_bundle = lambda cache: None; p.build_zip = lambda *a: (p.ROOT / 'start.bat', 1);"
        "p.sys.argv = ['x', '--version', 'v1']; p.main()"
    )
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    r = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, check=False
    )
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")


def test_numeric_version():
    pr = _load()
    assert pr.numeric_version("v2026.12.24") == "2026.12.24"
    assert pr.numeric_version("v2026.12.24.2") == "2026.12.24.2"
    assert pr.numeric_version("v0.1.0-3-gabc-dirty") == "0.0.0.0"
    assert pr.numeric_version("ci") == "0.0.0.0"


def test_安装程序和启动脚本对得上():
    """图标参数不一致，程序就不认得安装程序建的图标；--install-only 丢了，安装会卡在启动工作台上。"""
    from workbench import shortcut

    iss = (ROOT / "scripts/installer/workbench.iss").read_text(encoding="utf-8-sig")
    assert iss.count(f'Parameters: "{shortcut.ARGS}"') == 3
    assert "--install-only" in iss
    bat = (ROOT / "start.bat").read_text(encoding="ascii")
    assert 'if "%~1"=="--install-only" exit /b 0' in bat


def test_安装程序文件名各处一致():
    """文件名写在四个地方，漏改一处，发布那一步会找不到文件。"""
    prefix = "Investment-Research-Workbench-Setup-"
    for path, expect in (
        ("scripts/installer/workbench.iss", f"OutputBaseFilename={prefix}{{#AppVersion}}"),
        ("scripts/package_release.py", f'out / f"{prefix}{{name}}.exe"'),
        (".github/workflows/release.yml", f"output/{prefix}${{tag#v}}.exe#"),
        (".github/workflows/ci.yml", f"output/{prefix}0.0.1.exe"),
    ):
        assert expect in (ROOT / path).read_text(encoding="utf-8-sig"), path

