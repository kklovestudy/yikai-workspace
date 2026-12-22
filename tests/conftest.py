import pytest
import response_check


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """每个测试用独立的本机环境目录，不碰真实的 %LOCALAPPDATA%。"""
    home = tmp_path / "envhome"
    monkeypatch.setenv("WORKBENCH_HOME", str(home))
    monkeypatch.delenv("WORKBENCH_DEV", raising=False)
    return home


@pytest.fixture(autouse=True)
def checked_responses(monkeypatch):
    """接口返回和前端类型用的模型逐次核对，见 response_check.py。"""
    response_check.install(monkeypatch)
