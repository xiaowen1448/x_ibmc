"""tftpd64 风格多协议网络服务接口。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ... import dns_server, sntp_server, syslog_server, tftp_client, tftp_server
from ...network_services.tftp import safe_resolve

router = APIRouter(prefix="/tftpd64", tags=["tftpd64"])


@router.get("/status")
async def aggregate_status() -> dict[str, Any]:
    return {
        "ok": True,
        "tftp": tftp_server.manager().status(),
        "dns": dns_server.manager().status(),
        "sntp": sntp_server.manager().status(),
        "syslog": syslog_server.manager().status(),
    }


@router.get("/dns/status")
async def dns_status() -> dict[str, Any]:
    return {"ok": True, **dns_server.manager().status()}


@router.get("/dns/config")
async def dns_config() -> dict[str, Any]:
    return {"ok": True, "config": dns_server.manager().config()}


@router.put("/dns/config")
async def save_dns_config(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        saved = dns_server.manager().save_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "config": saved, "needs_restart": saved.get("needs_restart", False)}


@router.post("/dns/start")
async def start_dns() -> dict[str, Any]:
    return dns_server.manager().start()


@router.post("/dns/stop")
async def stop_dns() -> dict[str, Any]:
    return dns_server.manager().stop()


@router.post("/dns/restart")
async def restart_dns() -> dict[str, Any]:
    return dns_server.manager().restart()


@router.get("/dns/logs")
async def dns_logs(limit: int = 200) -> dict[str, Any]:
    return {"ok": True, "items": dns_server.manager().logs(limit)}


@router.get("/sntp/status")
async def sntp_status() -> dict[str, Any]:
    return {"ok": True, **sntp_server.manager().status()}


@router.get("/sntp/config")
async def sntp_config() -> dict[str, Any]:
    return {"ok": True, "config": sntp_server.manager().config()}


@router.put("/sntp/config")
async def save_sntp_config(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        saved = sntp_server.manager().save_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "config": saved, "needs_restart": saved.get("needs_restart", False)}


@router.post("/sntp/start")
async def start_sntp() -> dict[str, Any]:
    return sntp_server.manager().start()


@router.post("/sntp/stop")
async def stop_sntp() -> dict[str, Any]:
    return sntp_server.manager().stop()


@router.post("/sntp/restart")
async def restart_sntp() -> dict[str, Any]:
    return sntp_server.manager().restart()


@router.get("/sntp/logs")
async def sntp_logs(limit: int = 200) -> dict[str, Any]:
    return {"ok": True, "items": sntp_server.manager().logs(limit)}


@router.get("/syslog/status")
async def syslog_status() -> dict[str, Any]:
    return {"ok": True, **syslog_server.manager().status()}


@router.get("/syslog/config")
async def syslog_config() -> dict[str, Any]:
    return {"ok": True, "config": syslog_server.manager().config()}


@router.put("/syslog/config")
async def save_syslog_config(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        saved = syslog_server.manager().save_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "config": saved, "needs_restart": saved.get("needs_restart", False)}


@router.post("/syslog/start")
async def start_syslog() -> dict[str, Any]:
    return syslog_server.manager().start()


@router.post("/syslog/stop")
async def stop_syslog() -> dict[str, Any]:
    return syslog_server.manager().stop()


@router.post("/syslog/restart")
async def restart_syslog() -> dict[str, Any]:
    return syslog_server.manager().restart()


@router.get("/syslog/messages")
async def syslog_messages(limit: int = 500) -> dict[str, Any]:
    return {"ok": True, "items": syslog_server.manager().messages(limit)}


@router.post("/syslog/clear")
async def clear_syslog_messages() -> dict[str, Any]:
    syslog_server.manager().clear_messages()
    return {"ok": True}


@router.get("/syslog/download")
async def download_syslog() -> FileResponse:
    path = Path(syslog_server.manager().config()["file"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Syslog 文件不存在")
    return FileResponse(path, filename=path.name)


@router.get("/syslog/logs")
async def syslog_logs(limit: int = 200) -> dict[str, Any]:
    return {"ok": True, "items": syslog_server.manager().logs(limit)}


@router.post("/client/download")
async def client_download(payload: dict[str, Any]) -> dict[str, Any]:
    host = str(payload.get("host") or "").strip()
    remote_file = str(payload.get("remote_file") or "").strip()
    local_file = Path(str(payload.get("local_file") or remote_file).replace("\\", "/")).name
    if not host or not remote_file or not local_file:
        raise HTTPException(status_code=400, detail="主机、远端文件和本地文件不能为空")
    root = Path(tftp_server.manager().config()["root"]).resolve()
    target = (root / "client-downloads" / local_file).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="本地文件路径非法") from exc
    try:
        result = await asyncio.to_thread(
            tftp_client.download,
            host,
            int(payload.get("port") or 69),
            remote_file,
            target,
            blksize=int(payload.get("blksize") or 512),
            timeout=float(payload.get("timeout") or 3),
            retries=int(payload.get("retries") or 5),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "result": result}


@router.post("/client/upload")
async def client_upload(payload: dict[str, Any]) -> dict[str, Any]:
    host = str(payload.get("host") or "").strip()
    remote_file = str(payload.get("remote_file") or "").strip()
    local_file = str(payload.get("local_file") or "").strip()
    if not host or not remote_file or not local_file:
        raise HTTPException(status_code=400, detail="主机、本地文件和远端文件不能为空")
    root = Path(tftp_server.manager().config()["root"]).resolve()
    source = safe_resolve(root, local_file)
    if source is None or not source.is_file():
        raise HTTPException(status_code=400, detail="本地文件不存在或路径非法")
    try:
        result = await asyncio.to_thread(
            tftp_client.upload,
            host,
            int(payload.get("port") or 69),
            source,
            remote_file,
            blksize=int(payload.get("blksize") or 512),
            timeout=float(payload.get("timeout") or 3),
            retries=int(payload.get("retries") or 5),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "result": result}
