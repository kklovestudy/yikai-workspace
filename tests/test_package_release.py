import datetime as dt
import importlib.util
import zipfile
from pathlib import Path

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


def test_next_tag():
    pr, d = _load(), dt.date(2026, 12, 22)
    assert pr.next_tag([], d) == "v2026.12.22"
    assert pr.next_tag(["v2026.12.21", "v0.1.0"], d) == "v2026.12.22"
    assert pr.next_tag(["v2026.12.22"], d) == "v2026.12.22.2"
    # 删过中间的版本也不重号；10 比 9 大，不按文字排序
    assert pr.next_tag(["v2026.12.22", "v2026.12.22.9", "v2026.12.22.10"], d) == "v2026.12.22.11"
