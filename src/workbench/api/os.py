from __future__ import annotations

from fastapi import APIRouter, HTTPException

from workbench.osbridge import Listing, list_dir

router = APIRouter(prefix="/api/os")


@router.get("/browse", response_model=Listing)
def browse(path: str | None = None, show_hidden: bool = False) -> Listing:
    try:
        return list_dir(path, show_hidden)
    except FileNotFoundError as e:
        raise HTTPException(404, f"文件夹不存在：{e}") from e
    except PermissionError as e:
        raise HTTPException(403, f"没有权限读取：{path}") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        # 设备未就绪（U 盘拔出、网络盘断开）等
        raise HTTPException(503, f"读取失败：{e.strerror or e}") from e
