"""独立 TFTP 服务接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile

from ... import tftp_server

router = APIRouter(prefix="/tftp-server", tags=["tftp-server"])


@router.get("/status")
async def status() -> dict[str, Any]:
    return {"ok": True, **tftp_server.manager().status()}


@router.get("/config")
async def config() -> dict[str, Any]:
    return {"ok": True, "config": tftp_server.manager().config()}


@router.put("/config")
async def save_config(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        saved = tftp_server.manager().save_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "config": saved, "needs_restart": saved.get("needs_restart", False)}


@router.post("/start")
async def start() -> dict[str, Any]:
    return tftp_server.manager().start()


@router.post("/stop")
async def stop() -> dict[str, Any]:
    return tftp_server.manager().stop()


@router.post("/restart")
async def restart() -> dict[str, Any]:
    return tftp_server.manager().restart()


@router.get("/logs")
async def logs(limit: int = 200) -> dict[str, Any]:
    return {"ok": True, "items": tftp_server.manager().logs(limit)}


@router.get("/transfers")
async def transfers(limit: int = 100) -> dict[str, Any]:
    return {"ok": True, "items": tftp_server.manager().transfers(limit)}


@router.get("/files")
async def files(limit: int = 500) -> dict[str, Any]:
    return {"ok": True, "items": tftp_server.manager().list_files(limit)}


@router.post("/files/upload")
async def upload(file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    try:
        item = tftp_server.manager().upload_file(file.filename or "", data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": item}


@router.delete("/files/{path:path}")
async def delete(path: str) -> dict[str, Any]:
    try:
        tftp_server.manager().delete_file(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "deleted": path}
