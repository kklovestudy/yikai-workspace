import pytest


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """每个测试用独立的本机环境目录，不碰真实的 %LOCALAPPDATA%。"""
    home = tmp_path / "envhome"
    monkeypatch.setenv("WORKBENCH_HOME", str(home))
    monkeypatch.delenv("WORKBENCH_DEV", raising=False)
    return home
