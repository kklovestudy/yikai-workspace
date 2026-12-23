"""桌面图标：双击直接打开工作台，不出现命令行窗口。只用于 Windows。

第一次启动成功后自动建一个，之后不再重建，用户删掉就不会再冒出来；
新版本解压到别的目录启动后，把还在桌面上的图标改指新目录。建不成不影响使用。
"""

from __future__ import annotations

import logging
from pathlib import Path

from workbench import PROGRAM_DIR
from workbench.env import env_dir
from workbench.utils.fileio import atomic_write_text

NAME = "投研工作台.lnk"
ICON = Path(__file__).parent / "resources" / "workbench.ico"

ARGS = "-m workbench start"


def _save(path: Path, python: str, only_update: bool) -> None:
    """直接用系统的 Unicode 接口写快捷方式。WScript.Shell 只认系统代码页，英文系统上写不了中文名字和路径。"""
    import pythoncom
    from win32com.shell import shell

    exists = path.exists()
    if only_update and not exists:
        return
    pythoncom.CoInitialize()
    link = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
    )
    file = link.QueryInterface(pythoncom.IID_IPersistFile)
    if exists:
        file.Load(str(path))
        if link.GetArguments() != ARGS:
            return  # 桌面上同名但不是本程序建的图标不碰
    link.SetPath(python)
    link.SetArguments(ARGS)
    link.SetWorkingDirectory(str(PROGRAM_DIR))
    link.SetIconLocation(str(ICON), 0)
    file.Save(str(path), True)


def _desktop() -> Path:
    """桌面位置问系统要：常被 OneDrive 挪走。"""
    from win32com.shell import shell

    return Path(shell.SHGetKnownFolderPath(shell.FOLDERID_Desktop, 0, None))


def ensure(python: str, desktop: Path | None = None) -> None:
    """按需要建或更新桌面图标。desktop 只在测试里指定。"""
    marker = env_dir() / ".desktop_icon"
    try:
        done = marker.read_text(encoding="utf-8") if marker.is_file() else None
        if done == str(PROGRAM_DIR):
            return
        _save((desktop or _desktop()) / NAME, python, only_update=done is not None)
        marker.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(marker, str(PROGRAM_DIR))
    except Exception as e:  # noqa: BLE001  图标只是方便，任何原因建不成都不能影响启动
        logging.getLogger("workbench").warning("桌面图标没有建成：%s", e)
        print("桌面图标没有建成，不影响使用，仍可双击 start.bat 打开。")
