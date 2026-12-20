#!/usr/bin/env sh
# 个人投研工作台 Mac / Linux / 统信 UOS 启动脚本（二期适配，MVP 只按 Windows 验收）
set -e
cd "$(dirname "$0")"

if [ -x "./uv" ]; then UV="./uv"; elif command -v uv >/dev/null 2>&1; then UV="uv"; else
  echo "没有找到 uv。安装方法：https://docs.astral.sh/uv/ ，或把 uv 放在本目录。"
  exit 1
fi

echo "准备运行环境（uv sync）…"
"$UV" sync --frozen --no-dev --inexact
exec .venv/bin/python -m workbench start "$@"
