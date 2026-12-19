import shutil
import uuid

import pytest

from workbench.env import EnvConfig, load_env, save_env
from workbench.workspace import (
    WorkspaceError,
    create_workspace,
    is_valid_logical_name,
    load_workspace,
)


def test_env_roundtrip(isolated_env):
    assert load_env().port == 18765
    save_env(EnvConfig(workspace="D:/投研工作区", sources={"board_xlsx": "D:/a.xlsx", "x": ""}))
    cfg = load_env()
    assert cfg.workspace == "D:/投研工作区"
    assert cfg.sources == {"board_xlsx": "D:/a.xlsx"}  # 空值不落盘
    assert (isolated_env / "env.yaml").read_text(encoding="utf-8").startswith("#")


def test_create_workspace_layout(tmp_path, isolated_env):
    ws = tmp_path / "我的工作区"
    res = create_workspace(ws, "测试")
    uuid.UUID(res.config.workspace_id)
    for sub in ("workspace.yaml", ".gitignore", "config/pools", "files", "snapshots"):
        assert (ws / sub).exists(), sub
    gi = (ws / ".gitignore").read_text(encoding="utf-8")
    assert "files/" in gi and "snapshots/" in gi
    assert set(res.config.sources) == {"board_xlsx", "wb_results", "finance_db"}
    # 本机环境目录按 workspace_id 隔离
    rt = isolated_env / "workspaces" / res.config.workspace_id
    assert (rt / "cache").is_dir() and (rt / "logs").is_dir()
    assert load_workspace(ws).workspace_id == res.config.workspace_id


@pytest.mark.skipif(shutil.which("git") is None, reason="本机没有 git")
def test_create_workspace_git_init(tmp_path):
    ws = tmp_path / "w"
    res = create_workspace(ws)
    assert (ws / ".git").is_dir()
    assert "修改历史" in res.git


def test_create_workspace_without_git(tmp_path, monkeypatch):
    monkeypatch.setattr("workbench.workspace.shutil.which", lambda _: None)
    res = create_workspace(tmp_path / "w")
    assert "未检测到 Git" in res.git
    assert not (tmp_path / "w" / ".git").exists()


def test_create_refuses_non_empty(tmp_path):
    (tmp_path / "w").mkdir()
    (tmp_path / "w" / "别的东西.txt").write_text("x", encoding="utf-8")
    with pytest.raises(WorkspaceError, match="不是空文件夹"):
        create_workspace(tmp_path / "w")


def test_create_refuses_existing_workspace(tmp_path):
    create_workspace(tmp_path / "w")
    with pytest.raises(WorkspaceError, match="已经是一个工作区"):
        create_workspace(tmp_path / "w")


def test_load_non_workspace(tmp_path):
    with pytest.raises(WorkspaceError, match="不是工作区"):
        load_workspace(tmp_path)


@pytest.mark.parametrize(
    ("name", "ok"),
    [
        ("board_xlsx", True),
        ("obsidian:食饮库", True),
        ("Board", False),
        ("obsidian:a/b", False),
        ("../x", False),
    ],
)
def test_logical_names(name, ok):
    assert is_valid_logical_name(name) is ok
