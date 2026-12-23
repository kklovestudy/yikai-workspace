"""连接 AI 工具：给常见的 MCP 客户端生成配置文字，由用户自己复制过去，工作台不改别的软件的配置。

各工具的写法来自官方文档（2026-12-23 核对，见 docs/tech/投研助手.md）。工具换了格式只改这里。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

NAME = "workbench"
ARGS = ["-m", "workbench", "mcp"]
STARTUP_TIMEOUT = 60  # Codex 默认只等 10 秒，电脑刚开机、杀毒软件扫描依赖时不够


def python_path() -> str:
    """拉起 MCP 服务用的 Python。网页服务由 pythonw 运行，它没有标准输入输出，要换成同目录的 python。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    return str(exe)


def _env() -> dict[str, str]:
    """改过本机环境目录时，AI 工具拉起的进程也要用同一个，否则读到的是另一份开关。"""
    home = os.environ.get("WORKBENCH_HOME")
    return {"WORKBENCH_HOME": home} if home else {}


def _q(s: str) -> str:
    # JSON 字符串的转义同样是合法的 TOML 基本字符串
    return json.dumps(s, ensure_ascii=False)


def _toml() -> str:
    lines = [f"[mcp_servers.{NAME}]", f"command = {_q(python_path())}", f"args = [{', '.join(map(_q, ARGS))}]",
             f"startup_timeout_sec = {STARTUP_TIMEOUT}"]
    if env := _env():
        lines += ["", f"[mcp_servers.{NAME}.env]", *(f"{k} = {_q(v)}" for k, v in env.items())]
    return "\n".join(lines) + "\n"


def _json(**extra: Any) -> dict[str, str]:
    """整份配置，以及文件里已有别的工具时要加的那一段。"""
    server: dict[str, Any] = {**extra, "command": python_path(), "args": ARGS}
    if env := _env():
        server["env"] = env
    whole = json.dumps({"mcpServers": {NAME: server}}, ensure_ascii=False, indent=2)
    entry = f"{_q(NAME)}: {json.dumps(server, ensure_ascii=False, indent=2)}"
    return {"snippet": whole + "\n", "entry": entry}


def _shell(prefix: str, env_flag: str = "--env") -> str:
    env = "".join(f' {env_flag} "{k}={v}"' for k, v in _env().items())
    return f'{prefix} {NAME}{env} -- "{python_path()}" {" ".join(ARGS)}'


def clients() -> list[dict[str, Any]]:
    """command 是在 PowerShell 里运行的一条命令；没有就只能改配置文件。"""
    rows: list[dict[str, Any]] = [
        {"key": "codex", "label": "Codex", "command": _shell("codex mcp add"),
         "file": "用户文件夹里的 .codex\\config.toml", "snippet": _toml(),
         "steps": ["运行下面的命令，或者把配置加到文件末尾，二选一。命令行、编辑器插件和桌面版共用这份配置。",
                   ("用命令添加后如果提示启动超时，在文件的 [mcp_servers.workbench] 下面加一行 "
                   f"startup_timeout_sec = {STARTUP_TIMEOUT}。"),
                   "重新打开 Codex，输入 /mcp 能看到 workbench 就是接好了。"]},
        {"key": "workbuddy", "label": "WorkBuddy", "file": "用户文件夹里的 .workbuddy\\mcp.json",
         **_json(type="stdio"),
         "steps": ["在 WorkBuddy 桌面版打开“专家·技能·连接器”→“连接器”→“自定义连接器”，添加 MCP，粘贴配置后保存。",
                   "编辑框里已经有别的工具时不要整份替换，展开下面的“配置里已经有别的工具”，只加那一段。",
                   "回到列表，第一次连接前要点“信任”，变成绿色就是接好了。",
                   "国际版的文件在 .workbuddy-ai\\mcp.json。"]},
        {"key": "pi", "label": "Pi", "command": _shell("pi mcp add"),
         "file": "用户文件夹里的 .pi\\agent\\mcp.json", **_json(),
         "steps": ["运行下面的命令，或者改配置文件，二选一。需要带 MCP 功能的较新版本。",
                   "已经打开的 Pi 里输入 /reload；在命令行运行 pi mcp list 可以检查有没有连上。"]},
        {"key": "claude-code", "label": "Claude Code", "command": _shell("claude mcp add --scope user"),
         "steps": ["运行下面的命令，再重新打开 Claude Code，输入 /mcp 检查。"]},
        {"key": "claude-desktop", "label": "Claude 桌面版", "file": "claude_desktop_config.json", **_json(),
         "steps": ["打开 设置 → 开发者 → 编辑配置，加入下面的内容，再完全退出并重新打开。"]},
        {"key": "other", "label": "其他工具", **_json(),
         "steps": ["支持 MCP 的工具大多认这种写法，粘贴到它的 MCP 配置里。",
                   "如果它要求分开填写：类型选 stdio（本地命令），命令填 command，参数按顺序填 args 里的三项。"]},
    ]
    empty = {"command": None, "file": None, "snippet": None, "entry": None}
    return [{**empty, **r} for r in rows]
