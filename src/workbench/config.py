"""统一读取配置：config/settings.yaml + .env。

密钥只从环境变量/.env 读取，不写入代码或 yaml。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"

load_dotenv(ROOT / ".env")


@lru_cache(maxsize=1)
def settings() -> dict[str, Any]:
    """读取 config/settings.yaml。"""
    with open(CONFIG_DIR / "settings.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _resolve(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def data_dir() -> Path:
    default = settings().get("paths", {}).get("data_dir", "data")
    return _resolve(os.getenv("DATA_DIR") or default)


def output_dir() -> Path:
    default = settings().get("paths", {}).get("output_dir", "output")
    return _resolve(os.getenv("OUTPUT_DIR") or default)


def get_secret(name: str, required: bool = True) -> str | None:
    """读取密钥；缺失时给出清晰提示，而不是在请求时才报鉴权错误。"""
    value = (os.getenv(name) or "").strip()
    if not value and required:
        raise RuntimeError(
            f"未配置 {name}。请复制 .env.example 为 .env 并填写该项，"
            "或在系统环境变量中设置。"
        )
    return value or None
