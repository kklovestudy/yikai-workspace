"""从后端接口生成前端类型：frontend/src/api/schema.gen.ts。

改了接口的请求、返回模型（Pydantic）后运行：

    uv run python scripts/gen_api_types.py           # 重新生成
    uv run python scripts/gen_api_types.py --check   # 只检查是否最新，CI 用

需要先在 frontend/ 下 npm ci（用其中的 openapi-typescript）。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
TARGET = FRONTEND / "src" / "api" / "schema.gen.ts"
HEADER = "// 自动生成，不要手改：uv run python scripts/gen_api_types.py\n"


def openapi() -> dict:
    # 只取接口定义，不启动服务；环境目录指到临时位置，不碰本机真实数据
    with tempfile.TemporaryDirectory() as d:
        os.environ["WORKBENCH_HOME"] = d
        from workbench.server import create_app

        spec = create_app(port=1, token="-", kb_watch=False).openapi()
    # 只要数据模型，不要路径清单：前端按模型引用，加接口时不必每次都重新生成
    return {
        "openapi": spec["openapi"],
        "info": {"title": "workbench", "version": "0"},
        "paths": {},
        "components": {"schemas": spec["components"]["schemas"]},
    }


def generate() -> str:
    npx = shutil.which("npx")
    if not npx or not (FRONTEND / "node_modules" / "openapi-typescript").is_dir():
        sys.exit("缺少 openapi-typescript：先在 frontend/ 下运行 npm ci")
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d) / "openapi.json", Path(d) / "schema.ts"
        src.write_text(json.dumps(openapi(), ensure_ascii=False), encoding="utf-8")
        subprocess.run(
            [npx, "openapi-typescript", str(src), "-o", str(out)],
            cwd=FRONTEND, check=True, capture_output=True,
        )
        return HEADER + out.read_text(encoding="utf-8").replace("\r\n", "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="从后端接口生成前端类型")
    ap.add_argument("--check", action="store_true", help="只检查生成结果是否最新")
    args = ap.parse_args()
    text = generate()
    old = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
    if args.check:
        if text != old:
            print("前端类型和后端接口对不上：运行 uv run python scripts/gen_api_types.py 后提交", file=sys.stderr)
            return 1
        print("前端类型是最新的")
        return 0
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"{'已更新' if text != old else '没有变化'}：{TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
