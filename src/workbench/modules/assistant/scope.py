"""投研助手的外发开关和外发记录。

工具返回什么，客户端就会把什么发给云端模型，所以这里是“数据不出本机”的唯一例外，规则从严：

- 触发更新（update.py）是单独的开关，默认关：它不外发数据内容，但会让工作台联网取数、写本机数据；
- 只有两类内容可以开放：研究笔记、公告类文档（用户 2026-12-22 决定）。行情、财务结果、券商研报和
  调研纪要没有对应的工具，打开开关也读不到；
- 开关默认全关，只记在本机 env.yaml，不随工作区复制到别的电脑；每次调用都重新读，关掉立即生效；
- 每次外发先在本机 logs/assistant.jsonl 记一行，记不下来就不返回内容。
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from typing import Any

from workbench.env import EnvError, load_env, logs_dir, update_env

SCOPES = {
    "notes": "研究笔记（Obsidian 公司主页和边际变化，含评级、目标价、催化剂）",
    "filings": "公告类文档（文档库里类型为“公告财报”的原文）",
}
UPDATE_LABEL = "让 AI 工具触发更新：行情与汇率取数、扫描 Obsidian 库（只返回状态和时间）"
LOG_FILE = "assistant.jsonl"
_log_lock = threading.Lock()


class AssistantError(Exception):
    """可以原样给用户看的失败原因；不写本机路径。"""


def allowed() -> set[str]:
    """已打开的范围。env.yaml 里手写的未知名字不算数。"""
    try:
        return set(load_env().assistant_allow) & set(SCOPES)
    except EnvError as e:
        raise AssistantError("本机配置文件 env.yaml 格式有误，请先打开工作台修好") from e


def set_allowed(scopes: set[str]) -> None:
    unknown = scopes - set(SCOPES)
    if unknown:
        raise AssistantError(f"没有这个范围：{'、'.join(sorted(unknown))}（可选 {'、'.join(SCOPES)}）")
    update_env(assistant_allow=[s for s in SCOPES if s in scopes])


def update_allowed() -> bool:
    try:
        return load_env().assistant_update
    except EnvError as e:
        raise AssistantError("本机配置文件 env.yaml 格式有误，请先打开工作台修好") from e


def set_update(on: bool) -> None:
    update_env(assistant_update=on)


def require_update() -> None:
    if not update_allowed():
        raise AssistantError(
            "没有开放：触发更新。要开放，请用户本人在工作台“数据中心”的“连接 AI 工具”里勾选"
        )


def require(scope: str) -> None:
    if scope not in allowed():
        raise AssistantError(
            f"没有开放：{SCOPES[scope]}。要开放，请用户本人在工作台“数据中心”的"
            "“连接 AI 工具”里勾选"
        )


def record(tool: str, args: dict[str, Any], chars: int, sources: list[str], **extra: Any) -> None:
    line = json.dumps(
        {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "tool": tool,
         "args": args, "chars": chars, "sources": sources, **extra},
        ensure_ascii=False,
    )
    try:
        with _log_lock:
            logs_dir().mkdir(parents=True, exist_ok=True)
            with open(logs_dir() / LOG_FILE, "a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
    except OSError as e:
        raise AssistantError("外发记录写不进本机日志，这次没有返回内容") from e


def read_dates() -> dict[str, str]:
    """外发记录里读到过末页的公告：{编号: 最近一次的日期}。记录文件不存在算都没读过；读不了时抛 OSError。"""
    out: dict[str, str] = {}
    try:
        with open(logs_dir() / LOG_FILE, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    if row["tool"] == "read_filing" and row.get("read_to_end"):
                        out[row["args"]["doc_id"]] = row["at"][:10]
                except (ValueError, KeyError, TypeError):
                    continue  # 写到一半的行：当作没读过，最多重读一次
    except FileNotFoundError:
        pass
    return out
