"""独立 DHCP 服务接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ... import dhcp_server

router = APIRouter(prefix="/dhcp-server", tags=["dhcp-server"])


@router.get("/status")
async def status() -> dict[str, Any]:
    return {"ok": True, **dhcp_server.manager().status()}


@router.get("/config")
async def config() -> dict[str, Any]:
    return {"ok": True, "config": dhcp_server.manager().config()}


@router.put("/config")
async def save_config(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        saved = dhcp_server.manager().save_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "config": saved, "needs_restart": saved.get("needs_restart", False)}


@router.post("/start")
async def start() -> dict[str, Any]:
    return dhcp_server.manager().start()


@router.post("/stop")
async def stop() -> dict[str, Any]:
    return dhcp_server.manager().stop()


@router.post("/restart")
async def restart() -> dict[str, Any]:
    return dhcp_server.manager().restart()


@router.get("/leases")
async def leases() -> dict[str, Any]:
    return {"ok": True, "items": dhcp_server.manager().leases()}


@router.put("/bindings")
async def save_bindings(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        items = dhcp_server.manager().save_static_bindings(payload.get("bindings") or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "bindings": items}


@router.get("/logs")
async def logs(limit: int = 200) -> dict[str, Any]:
    return {"ok": True, "items": dhcp_server.manager().logs(limit)}
