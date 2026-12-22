"""外发审计：每次调用在本机 logs/gateway.jsonl 记两行，先记 start 再发请求，结束后记 end。

只记元数据，不记密钥、Prompt 和响应正文；网关报错的原文可能引用 Prompt，也不记，只记错误类别。
start 写不进去就不发请求。只有 start 没有 end，说明请求发出后程序中断，内容可能已经外发。
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from typing import Any

from workbench.env import logs_dir
from workbench.modules.gateway.config import AUDIT_FILE, AuditError

_lock = threading.Lock()


def write(rec: dict[str, Any]) -> None:
    at = dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
    line = json.dumps({"at": at, **rec}, ensure_ascii=False)
    try:
        with _lock:
            logs_dir().mkdir(parents=True, exist_ok=True)
            with open(logs_dir() / AUDIT_FILE, "a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
    except OSError as e:
        raise AuditError(f"审计日志 {AUDIT_FILE} 写不进去，没有发起调用。请检查本机日志目录的权限和磁盘空间") from e
