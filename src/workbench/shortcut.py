"""桌面图标：双击直接打开工作台，不出现命令行窗口。只用于 Windows。

第一次启动成功后自动建一个，之后不再重建，用户删掉就不会再冒出来；
新版本解压到别的目录启动后，把还在桌面上的图标改指新目录。建不成不影响使用。
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from workbench import PROGRAM_DIR
from workbench.env import env_dir
from workbench.utils.fileio import atomic_write_text

NAME = "投研工作台.lnk"
ICON = Path(__file__).parent / "resources" / "workbench.ico"

# 路径都从环境变量传进去，不拼进脚本，目录名带引号、空格、中文都不受影响。
# 桌面位置问系统要：常被 OneDrive 挪走。桌面上同名但不是本程序建的图标不碰。
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$dir = $env:WB_LNK_DESKTOP
if (-not $dir) { $dir = [Environment]::GetFolderPath('Desktop') }
$path = Join-Path $dir $env:WB_LNK_NAME
$exists = Test-Path -LiteralPath $path
if ($env:WB_LNK_ONLY_UPDATE -eq '1' -and -not $exists) { exit 0 }
$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
if ($exists -and $lnk.Arguments -ne $env:WB_LNK_ARGS) { exit 0 }
$lnk.TargetPath = $env:WB_LNK_TARGET
$lnk.Arguments = $env:WB_LNK_ARGS
$lnk.WorkingDirectory = $env:WB_LNK_WORKDIR
$lnk.IconLocation = $env:WB_LNK_ICON + ',0'
$lnk.Save()
"""


def ensure(python: str, desktop: Path | None = None) -> None:
    """按需要建或更新桌面图标。desktop 只在测试里指定。"""
    marker = env_dir() / ".desktop_icon"
    try:
        done = marker.read_text(encoding="utf-8") if marker.is_file() else None
        if done == str(PROGRAM_DIR):
            return
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
            check=True,
            capture_output=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={
                **os.environ,
                "WB_LNK_DESKTOP": str(desktop or ""),
                "WB_LNK_NAME": NAME,
                "WB_LNK_ONLY_UPDATE": "0" if done is None else "1",
                "WB_LNK_TARGET": python,
                "WB_LNK_ARGS": "-m workbench start",
                "WB_LNK_WORKDIR": str(PROGRAM_DIR),
                "WB_LNK_ICON": str(ICON),
            },
        )
        marker.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(marker, str(PROGRAM_DIR))
    except (OSError, UnicodeError, subprocess.SubprocessError) as e:
        logging.getLogger("workbench").warning("桌面图标没有建成：%s", e)
        print("桌面图标没有建成，不影响使用，仍可双击 start.bat 打开。")
