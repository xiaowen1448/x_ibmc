"""镜像库 REST 接口：本地目录配置 / 可用镜像 / 联网下载 / 手动下载。

挂 ``/api`` 前缀。目录设置与「PXE 服务 → 镜像分发配置」共用同一个 settings
键，登记复用 imaging.iso_catalog，前端页面是 ``/xibmc/images``。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException

from ... import imagelib, media as media_svc
from ...imaging import eiso, iso_catalog

log = logging.getLogger("xibmc.api.routes.imagelib")

router = APIRouter()


@router.get("/image-lib/entries")
async def list_image_entries() -> dict[str, Any]:
    return {"ok": True, "items": imagelib.list_entries()}


@router.post("/image-lib/entries")
async def create_image_entry(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        item = imagelib.add_image_entry(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": item}


@router.delete("/image-lib/entries/{entry_id}")
async def delete_image_entry(entry_id: str) -> dict[str, Any]:
    if not imagelib.delete_image_entry(entry_id):
        raise HTTPException(status_code=404, detail="镜像记录不存在")
    return {"ok": True, "deleted": entry_id}


@router.put("/image-lib/entries/{entry_id}")
async def update_image_entry(entry_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    from ... import storage
    import json
    try:
        items = json.loads(storage.get_setting("image.lib.entries", "[]"))
    except (TypeError, ValueError):
        items = []
    item = next((entry for entry in items if entry.get("id") == entry_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="镜像记录不存在")
    name = str(payload.get("name") or item.get("name") or "").strip()
    os_family = str(payload.get("os_family") or item.get("os_family") or "").strip().lower()
    version = str(payload.get("version") or item.get("version") or "").strip()
    arch = str(payload.get("arch") or item.get("arch") or "").strip().lower()
    if not name or not os_family or not version or not arch:
        raise HTTPException(status_code=400, detail="名称、系统类型、版本和架构不能为空")
    item.update({
        "name": name,
        "note": str(payload.get("note") or "").strip(),
        "os_family": os_family,
        "version": version,
        "arch": arch,
    })
    storage.set_setting("image.lib.entries", json.dumps(items, ensure_ascii=False))
    return {"ok": True, "item": item}


@router.get("/image-lib/isos")
async def list_isos() -> dict[str, Any]:
    return {"ok": True, "items": [record.to_dict() for record in iso_catalog.ISOCatalog().list_isos()]}


@router.post("/image-lib/isos/scan")
async def scan_isos() -> dict[str, Any]:
    added = iso_catalog.ISOCatalog().scan_directory()
    eiso.reset_index()
    return {"ok": True, "added": len(added), "items": [record.to_dict() for record in added]}


@router.post("/image-lib/isos/import")
async def import_iso(payload: dict[str, Any]) -> dict[str, Any]:
    catalog = iso_catalog.ISOCatalog()
    filename = str((payload or {}).get("filename") or "").strip()
    if not filename:
        raise HTTPException(status_code=400, detail="缺少 filename")
    try:
        record = catalog.register_iso(filename)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    eiso.reset_index()
    return {"ok": True, "item": record.to_dict()}


@router.post("/image-lib/isos/import-folder")
async def import_iso_folder(payload: dict[str, Any]) -> dict[str, Any]:
    from fastapi.concurrency import run_in_threadpool
    try:
        return {"ok": True, **await run_in_threadpool(imagelib.import_local_directory, str((payload or {}).get("directory") or ""))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/image-lib/isos/analyze")
async def analyze_isos(payload: dict[str, Any]) -> dict[str, Any]:
    from fastapi.concurrency import run_in_threadpool
    body = payload or {}
    try:
        result = await run_in_threadpool(
            imagelib.analyze_local_isos,
            str(body.get("directory") or ""),
            body.get("paths") or [],
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **result}


@router.post("/image-lib/isos/register")
async def register_isos(payload: dict[str, Any], background_tasks: BackgroundTasks) -> dict[str, Any]:
    from fastapi.concurrency import run_in_threadpool
    items = (payload or {}).get("items") or []
    if not isinstance(items, list):
        raise HTTPException(status_code=400, detail="items 必须是列表")
    try:
        result = await run_in_threadpool(imagelib.register_local_isos, items)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result["items"]:
        eiso.reset_index()
    for iso_id in result.pop("validate_ids", []):
        background_tasks.add_task(imagelib.validate_iso_record, iso_id)
    return {"ok": True, **result}


@router.post("/image-lib/isos/{iso_id}/validate")
async def validate_iso(iso_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    if iso_catalog.ISOCatalog().get(iso_id) is None:
        raise HTTPException(status_code=404, detail="ISO 不存在")
    background_tasks.add_task(imagelib.validate_iso_record, iso_id)
    return {"ok": True, "status": "pending"}


@router.put("/image-lib/isos/{iso_id}")
async def update_iso(iso_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    from ... import storage
    catalog = iso_catalog.ISOCatalog()
    record = catalog.get(iso_id)
    if record is None:
        raise HTTPException(status_code=404, detail="ISO 不存在")
    metadata: dict[str, Any] = {}
    for field in ("os_family", "version", "arch"):
        if field in payload:
            value = str(payload.get(field) or "").strip()
            if field != "version" and not value:
                raise HTTPException(status_code=400, detail=f"{field} 不能为空")
            metadata[field] = value.lower() if field != "version" else value
    if metadata:
        display_name = str(payload.get("display_name") or "").strip()
        if not display_name:
            display_name = imagelib.build_image_name(
                metadata.get("os_family", record.os_family),
                metadata.get("version", record.version),
                metadata.get("arch", record.arch),
            )
        metadata["display_name"] = display_name
    elif str(payload.get("display_name") or "").strip():
        metadata["display_name"] = str(payload["display_name"]).strip()
    filename = str((payload or {}).get("filename") or "").strip()
    if filename:
        if Path(filename).name != filename or filename in {".", ".."} or Path(filename).suffix.lower() not in {".iso", ".img"}:
            raise HTTPException(status_code=400, detail="文件名必须为 .iso 或 .img，且不能包含路径")
        old_path = (media_svc.iso_dir() / record.filename).resolve()
        new_path = (media_svc.iso_dir() / filename).resolve()
        try:
            old_path.relative_to(media_svc.iso_dir().resolve())
            new_path.relative_to(media_svc.iso_dir().resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="非法镜像路径") from exc
        if new_path.exists() and new_path != old_path:
            raise HTTPException(status_code=400, detail="目标文件名已存在")
        if new_path != old_path:
            old_path.rename(new_path)
            storage.update_pxe_iso(iso_id, {"filename": filename})
    if "note" in payload:
        imagelib.set_image_note(iso_id, str(payload.get("note") or ""))
    if metadata:
        storage.update_pxe_iso(iso_id, metadata)
    eiso.reset_index()
    return {"ok": True, "item": catalog.get(iso_id).to_dict()}


@router.post("/image-lib/isos/{iso_id}/import")
async def reimport_iso(iso_id: int) -> dict[str, Any]:
    try:
        record = iso_catalog.ISOCatalog().import_iso(iso_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    eiso.reset_index()
    return {"ok": True, "item": record.to_dict()}


@router.delete("/image-lib/isos/{iso_id}")
async def delete_iso(iso_id: int, delete_file: bool = False) -> dict[str, Any]:
    catalog = iso_catalog.ISOCatalog()
    record = catalog.get(iso_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"ISO 不存在：{iso_id}")
    if delete_file:
        target = (media_svc.iso_dir() / record.filename).resolve()
        try:
            target.relative_to(media_svc.iso_dir().resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="非法镜像路径") from exc
        target.unlink(missing_ok=True)
    catalog.delete_iso(iso_id, cleanup_files=False)
    metadata = imagelib._iso_metadata_map()
    metadata.pop(str(iso_id), None)
    from ... import storage
    import json
    storage.set_setting(imagelib._ISO_META_KEY, json.dumps(metadata, ensure_ascii=False))
    eiso.reset_index()
    return {"ok": True, "deleted": iso_id}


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
        "default_dir": str(media_svc.config.ISO_DIR),
        "media_base_url": media_svc.media_base_url(),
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
            str(body.get("url") or ""), str(body.get("filename") or ""),
            int(body.get("iso_id") or 0))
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


@router.post("/image-lib/download/pause")
async def pause_image_download() -> dict[str, Any]:
    try:
        return {"ok": True, **imagelib.pause_download()}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/image-lib/download/resume")
async def resume_image_download() -> dict[str, Any]:
    try:
        return {"ok": True, **imagelib.resume_download()}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
