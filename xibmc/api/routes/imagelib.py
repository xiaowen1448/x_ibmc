"""镜像库 REST 接口：本地目录配置 / 可用镜像 / 联网下载 / 手动下载。

挂 ``/api`` 前缀。目录设置与「PXE 服务 → 镜像分发配置」共用同一个 settings
键，登记与提取复用 pxe_local.iso_catalog，前端页面是 ``/xibmc/images``。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from ... import imagelib, pxe as pxe_svc

log = logging.getLogger("xibmc.api.routes.imagelib")

router = APIRouter()


@router.get("/image-lib/sources")
async def list_image_sources() -> dict[str, Any]:
    """内置联网下载源（官方 CDN 地址，现场可用自定义 URL 覆盖）。"""
    return {"ok": True, "sources": imagelib.list_sources()}


@router.get("/image-lib/dir")
async def read_image_dir() -> dict[str, Any]:
    """当前镜像目录 + 目录内文件（含未登记） + media_base_url。"""
    directory = imagelib.image_dir()
    files = imagelib.list_dir_files()
    return {
        "ok": True,
        "dir": str(directory),
        "default_dir": str(pxe_svc.config.ISO_DIR),
        "media_base_url": pxe_svc.media_base_url(),
        "count": len(files),
        "total_size": sum(f["size"] for f in files),
        "files": files,
    }


@router.put("/image-lib/dir")
async def write_image_dir(payload: dict[str, Any]) -> dict[str, Any]:
    """设置本地镜像目录（空串 = 恢复默认）。"""
    try:
        directory = imagelib.set_image_dir(str((payload or {}).get("iso_dir") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "dir": str(directory), "message": f"镜像目录已设置为 {directory}"}


@router.post("/image-lib/download")
async def start_image_download(payload: dict[str, Any]) -> dict[str, Any]:
    """开始联网下载；已有任务在进行中返回 409。"""
    body = payload or {}
    try:
        state = imagelib.start_download(
            str(body.get("url") or ""), str(body.get("filename") or ""))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **state}


@router.get("/image-lib/download")
async def read_image_download() -> dict[str, Any]:
    """下载进度（前端 1s 轮询）。"""
    return {"ok": True, **imagelib.download_state()}


@router.post("/image-lib/download/cancel")
async def cancel_image_download() -> dict[str, Any]:
    """取消进行中的下载（.part 临时文件会被清掉）。"""
    return {"ok": True, **imagelib.cancel_download()}
