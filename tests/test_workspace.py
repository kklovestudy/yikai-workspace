import shutil
import uuid

import pytest

from workbench.env import EnvConfig, load_env, save_env
from workbench.workspace import (
    NotAWorkspace,
    WorkspaceError,
    create_workspace,
    is_valid_logical_name,
    is_valid_workspace_id,
    load_workspace,
    runtime_dir,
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
    assert set(res.config.sources) == {"board_xlsx", "wind_xlsx", "wind_fin_xlsx", "wb_results", "finance_db", "quant_strategies"}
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


def test_create_in_non_empty_folder_keeps_files(tmp_path):
    ws = tmp_path / "研究资料"
    (ws / "files").mkdir(parents=True)
    (ws / "files" / "研报.pdf").write_bytes(b"pdf")
    (ws / "笔记.md").write_text("原有内容", encoding="utf-8")
    (ws / ".gitignore").write_text("*.tmp", encoding="utf-8")  # 末尾没有换行
    create_workspace(ws)
    assert (ws / "workspace.yaml").is_file()
    assert (ws / "笔记.md").read_text(encoding="utf-8") == "原有内容"
    assert (ws / "files" / "研报.pdf").read_bytes() == b"pdf"
    lines = (ws / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "*.tmp"
    assert "files/" in lines and "snapshots/" in lines


def test_gitignore_not_duplicated(tmp_path):
    ws = tmp_path / "w"
    ws.mkdir()
    (ws / ".gitignore").write_text("files/\nsnapshots/\n", encoding="utf-8")
    create_workspace(ws)
    assert (ws / ".gitignore").read_text(encoding="utf-8") == "files/\nsnapshots/\n"


@pytest.mark.skipif(shutil.which("git") is None, reason="本机没有 git")
def test_git_commits_only_own_files_in_non_empty_folder(tmp_path):
    import subprocess

    ws = tmp_path / "w"
    ws.mkdir()
    (ws / "私人资料.xlsx").write_bytes(b"x")
    res = create_workspace(ws)
    assert "原有文件没有自动加入" in res.git
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ws, capture_output=True, text=True, check=True
    ).stdout.split()
    assert sorted(tracked) == [".gitignore", "workspace.yaml"]


def test_existing_git_repo_untouched(tmp_path):
    ws = tmp_path / "w"
    (ws / ".git").mkdir(parents=True)
    res = create_workspace(ws)
    assert "已经在 Git 管理下" in res.git


def test_create_refuses_existing_workspace(tmp_path):
    create_workspace(tmp_path / "w")
    with pytest.raises(WorkspaceError, match="已经是一个工作区"):
        create_workspace(tmp_path / "w")


def test_load_non_workspace(tmp_path):
    with pytest.raises(NotAWorkspace, match="还不是工作区"):
        load_workspace(tmp_path)
    with pytest.raises(WorkspaceError, match="文件夹不存在"):
        load_workspace(tmp_path / "无")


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


@pytest.mark.parametrize(
    ("wid", "ok"),
    [
        (str(uuid.uuid4()), True),
        ("my_ws-01", True),
        ("../../evil", False),
        ("..", False),
        ("a/b", False),
        ("a\\b", False),
        ("C:evil", False),
        ("/abs", False),
        ("", False),
        (".hidden", False),
        ("x" * 65, False),
        ("ok\n", False),
    ],
)
def test_workspace_id_format(wid, ok):
    assert is_valid_workspace_id(wid) is ok


def test_tampered_workspace_id_rejected(tmp_path, isolated_env):
    """workspace.yaml 里的 workspace_id 被改成路径穿越：读取失败，环境目录外不留任何东西。"""
    ws = tmp_path / "w"
    create_workspace(ws)
    f = ws / "workspace.yaml"
    text = f.read_text(encoding="utf-8")
    cfg = load_workspace(ws)
    f.write_text(text.replace(cfg.workspace_id, "../../escaped"), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="workspace_id 不合法"):
        load_workspace(ws)
    with pytest.raises(WorkspaceError, match="workspace_id 不合法"):
        runtime_dir("../../escaped")
    assert not (isolated_env.parent / "escaped").exists()
    assert not (isolated_env / "escaped").exists()
