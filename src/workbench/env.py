"""本机环境目录与 env.yaml：每台电脑独有、不复制、可重建。

位置由 platformdirs 决定：
- Windows：%LOCALAPPDATA%\\InvestWorkbench\\
- Mac：~/Library/Application Support/InvestWorkbench/
- Linux / UOS：~/.local/share/InvestWorkbench/
测试或便携使用时可用环境变量 WORKBENCH_HOME 覆盖。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir
from pydantic import BaseModel, Field

from workbench.utils.fileio import nfc, read_yaml, write_yaml

APP_DIR_NAME = "InvestWorkbench"
DEFAULT_PORT = 18765

_HEADER = (
    "# 本机环境配置（只属于这台电脑，不要复制到别的电脑）\n"
    "# workspace：当前工作区目录；sources：数据源逻辑名 → 本机路径；port：默认端口\n"
    "# assistant_allow：允许 AI 工具读取的内容，默认空（见 docs/tech/投研助手.md）\n"
    "# assistant_update：允许 AI 工具触发行情取数和知识库扫描，默认关\n"
)


def env_dir() -> Path:
    override = os.environ.get("WORKBENCH_HOME")
    if override:
        return Path(override)
    return Path(user_data_dir(APP_DIR_NAME, appauthor=False, roaming=False))


def env_file() -> Path:
    return env_dir() / "env.yaml"


def logs_dir() -> Path:
    return env_dir() / "logs"


class EnvConfig(BaseModel):
    schema_version: int = 1
    workspace: str | None = None
    port: int = Field(default=DEFAULT_PORT, ge=1024, le=65535)
    proxy: str | None = None
    sources: dict[str, str] = Field(default_factory=dict)
    # 投研助手可以外发的范围，默认全关（modules/assistant/scope.py）。用列表而不是枚举，写错名字不影响启动
    assistant_allow: list[str] = Field(default_factory=list)
    # 能不能让 AI 工具触发本机更新（modules/assistant/update.py），和外发范围是两回事
    assistant_update: bool = False


class EnvError(Exception):
    """env.yaml 读不了：给出文件位置和原因，方便用户自己改或删掉重建。"""


def load_env() -> EnvConfig:
    f = env_file()
    if not f.is_file():
        return EnvConfig()
    try:
        return EnvConfig.model_validate(read_yaml(f))
    except Exception as e:
        first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        raise EnvError(
            f"本机配置文件 {f} 格式有误：{first}。"
            "可以用记事本改正；或者把它删掉，下次启动会重新走首次启动向导"
            "（工作区里的设置不受影响）。"
        ) from e


def save_env(cfg: EnvConfig) -> None:
    cfg = cfg.model_copy(
        update={
            "workspace": nfc(cfg.workspace) if cfg.workspace else None,
            "sources": {nfc(k): nfc(v) for k, v in cfg.sources.items() if v},
        }
    )
    write_yaml(env_file(), cfg.model_dump(), header=_HEADER)


_update_lock = threading.RLock()


def update_env(**changes: Any) -> EnvConfig:
    """只改给出的字段，其余以磁盘上的为准。

    服务运行时命令行也会改 env.yaml（例如关闭投研助手），拿内存里的旧配置整份写回会把它改回去。"""
    with _update_lock:
        save_env(load_env().model_copy(update=changes))
        return load_env()
