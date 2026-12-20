import pytest

from workbench import env as env_mod
from workbench.utils import fileio


def test_drive_only_gets_backslash():
    assert str(fileio.user_path("D:")).replace("/", "\\").endswith("D:\\")
    assert str(fileio.user_path(' "D:" ')).replace("/", "\\").endswith("D:\\")


def test_quotes_and_spaces_stripped(tmp_path):
    assert fileio.user_path(f'  "{tmp_path}"  ') == tmp_path


def test_atomic_write_retries_on_windows(tmp_path, monkeypatch):
    calls = []
    real = fileio.os.replace

    def flaky(src, dst):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "被占用")
        real(src, dst)

    monkeypatch.setattr(fileio.os, "replace", flaky)
    monkeypatch.setattr(fileio.os, "name", "nt")
    fileio.atomic_write_text(tmp_path / "a.yaml", "x: 1\n")
    assert (tmp_path / "a.yaml").read_text(encoding="utf-8") == "x: 1\n"
    assert len(calls) == 3


def test_bad_env_yaml_message(isolated_env):
    isolated_env.mkdir(parents=True)
    (isolated_env / "env.yaml").write_text("port: [1, 2\n", encoding="utf-8")
    with pytest.raises(env_mod.EnvError, match="env.yaml 格式有误"):
        env_mod.load_env()
