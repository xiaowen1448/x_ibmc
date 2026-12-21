"""BMC 资产与单机/批量电源、启动项、虚拟媒体接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import hardware, operation_logs, orchestrator, registry, storage
from ...adapters.base import NotSupported
from ...adapters.redfish import AuthError, _brief
from ...models import (
    BmcIn,
    BmcOut,
    BootDevice,
    BootRequest,
    IdentifyResult,
    MediaRequest,
    PowerAction,
    PowerRequest,
    ServerState,
    TaskOut,
)
from ._common import bmc_out, open_adapter, require_bmc

router = APIRouter()


class BatchPower(BaseModel):
    bmc_ids: list[str]
    action: PowerAction


class BatchBoot(BaseModel):
    bmc_ids: list[str]
    device: BootDevice = BootDevice.pxe
    once: bool = True


# ------------------------------ BMC 资产 ------------------------------

@router.get("/bmcs", response_model=list[BmcOut])
async def list_bmcs() -> list[BmcOut]:
    return [bmc_out(r) for r in storage.list_bmcs()]


@router.post("/bmcs", response_model=BmcOut)
async def create_bmc(payload: BmcIn) -> BmcOut:
    rec = storage.add_bmc(payload.model_dump())
    return bmc_out(rec)


@router.delete("/bmcs/{bmc_id}")
async def delete_bmc(bmc_id: str) -> dict[str, bool]:
    if not storage.delete_bmc(bmc_id):
        raise HTTPException(status_code=404, detail="BMC 不存在")
    return {"deleted": True}


# ------------------------------ 状态 / 识别 ------------------------------

def _raise_adapter_error(exc: Exception) -> None:
    """把适配器异常映射为合适的 HTTP 状态码与可操作提示。"""
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, AuthError):
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if isinstance(exc, NotSupported):
        raise HTTPException(
            status_code=501,
            detail=f"该机型不支持此操作：{exc.hint or exc.feature}",
        ) from exc
    raise HTTPException(
        status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}"
    ) from exc


@router.get("/bmcs/{bmc_id}/state", response_model=ServerState)
async def get_state(bmc_id: str) -> ServerState:
    require_bmc(bmc_id)
    try:
        return await orchestrator.collect_state(bmc_id)
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)


@router.post("/bmcs/{bmc_id}/identify", response_model=IdentifyResult)
async def identify_bmc(bmc_id: str) -> IdentifyResult:
    """机型识别：采集信息 + 库存明细 + 机型库匹配。"""
    require_bmc(bmc_id)
    try:
        return await orchestrator.identify(bmc_id)
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)


@router.get("/bmcs/{bmc_id}/hardware")
async def get_hardware(bmc_id: str) -> dict[str, Any]:
    """返回标准化的整机硬件信息。"""
    require_bmc(bmc_id)
    try:
        result = await orchestrator.identify(bmc_id)
        return {
            "ok": True,
            "state": result.state.model_dump(),
            "model_match": result.model_match.model_dump(),
            "hardware": hardware.normalize_hardware(
                result.state.model_dump(), result.inventory or {},
            ),
        }
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)


@router.get("/bmcs/{bmc_id}/logs")
async def get_bmc_logs(bmc_id: str, limit: int = 200) -> dict[str, Any]:
    require_bmc(bmc_id)
    logs = [item for item in operation_logs.list_logs(2000) if bmc_id in str(item.get("path") or "") or bmc_id in str(item.get("message") or "")]
    return {"logs": logs[:limit]}


# ------------------------------ 电源 / 启动项 ------------------------------

@router.post("/bmcs/{bmc_id}/power", response_model=TaskOut)
async def power(bmc_id: str, payload: PowerRequest) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.power([bmc_id], payload.action.value))


@router.post("/power", response_model=TaskOut)
async def batch_power(payload: BatchPower) -> TaskOut:
    return TaskOut(**orchestrator.power(payload.bmc_ids, payload.action.value))


@router.post("/bmcs/{bmc_id}/boot", response_model=TaskOut)
async def boot(bmc_id: str, payload: BootRequest) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.boot([bmc_id], payload.device.value, payload.once))


@router.post("/boot", response_model=TaskOut)
async def batch_boot(payload: BatchBoot) -> TaskOut:
    return TaskOut(**orchestrator.boot(payload.bmc_ids, payload.device.value, payload.once))


# ------------------------------ 虚拟媒体 ------------------------------

@router.post("/bmcs/{bmc_id}/media", response_model=TaskOut)
async def media(bmc_id: str, payload: MediaRequest) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.media([bmc_id], payload.iso_url, payload.eject))


class BatchMedia(BaseModel):
    bmc_ids: list[str]
    iso_url: str = ""
    eject: bool = False


@router.post("/media", response_model=TaskOut)
async def batch_media(payload: BatchMedia) -> TaskOut:
    if not payload.eject and not payload.iso_url:
        raise HTTPException(status_code=400, detail="挂载需要提供 iso_url")
    return TaskOut(**orchestrator.media(payload.bmc_ids, payload.iso_url, payload.eject))


# ------------------------------ 存储 / RAID 明细 ------------------------------

class BootOrderRequest(BaseModel):
    order: list[str]


class BatchBootOrder(BaseModel):
    bmc_ids: list[str]
    order: list[str]


@router.get("/bmcs/{bmc_id}/boot-order")
async def get_bmc_boot_order(bmc_id: str) -> dict[str, Any]:
    rec = require_bmc(bmc_id)
    try:
        adapter = await open_adapter(rec)
        try:
            return {"ok": True, "order": await adapter.get_boot_order()}
        finally:
            await adapter.close()
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)


@router.post("/bmcs/{bmc_id}/boot-order")
async def set_bmc_boot_order(bmc_id: str, payload: BootOrderRequest) -> dict[str, Any]:
    rec = require_bmc(bmc_id)
    if not payload.order:
        raise HTTPException(status_code=400, detail="引导顺序不能为空")
    try:
        adapter = await open_adapter(rec)
        try:
            await adapter.set_boot_order(payload.order)
        finally:
            await adapter.close()
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)
    return {"ok": True, "order": payload.order}


@router.post("/boot-order")
async def batch_set_boot_order(payload: BatchBootOrder) -> dict[str, Any]:
    if not payload.order:
        raise HTTPException(status_code=400, detail="引导顺序不能为空")
    results = []
    for bmc_id in payload.bmc_ids:
        try:
            rec = require_bmc(bmc_id)
            adapter = await open_adapter(rec)
            try:
                await adapter.set_boot_order(payload.order)
            finally:
                await adapter.close()
            results.append({"bmc_id": bmc_id, "ok": True})
        except Exception as exc:  # noqa: BLE001
            results.append({"bmc_id": bmc_id, "ok": False, "error": str(exc)})
    return {"ok": all(item["ok"] for item in results), "items": results}

@router.get("/bmcs/{bmc_id}/storage")
async def list_storage(bmc_id: str) -> dict[str, Any]:
    """列出 RAID 控制器及物理盘，供前端 RAID 配置选择。"""
    rec = require_bmc(bmc_id)
    try:
        adapter = await open_adapter(rec)
        try:
            controllers = await adapter.list_storage()
        finally:
            await adapter.close()
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)
    return {"controllers": controllers}


# ------------------------------ BIOS ------------------------------

class BiosSetRequest(BaseModel):
    attributes: dict[str, Any]


class BatchBios(BaseModel):
    bmc_ids: list[str]
    attributes: dict[str, Any]


@router.get("/bmcs/{bmc_id}/bios")
async def get_bios(bmc_id: str) -> dict[str, Any]:
    rec = require_bmc(bmc_id)
    try:
        adapter = await open_adapter(rec)
        try:
            return await adapter.get_bios()
        finally:
            await adapter.close()
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)


@router.post("/bmcs/{bmc_id}/bios", response_model=TaskOut)
async def set_bios(bmc_id: str, payload: BiosSetRequest) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.bios([bmc_id], payload.attributes))


@router.post("/bios", response_model=TaskOut)
async def batch_bios(payload: BatchBios) -> TaskOut:
    return TaskOut(**orchestrator.bios(payload.bmc_ids, payload.attributes))


# ------------------------------ 固件升级 ------------------------------

class FirmwareRequest(BaseModel):
    url: str


class BatchFirmware(BaseModel):
    bmc_ids: list[str]
    url: str


@router.post("/bmcs/{bmc_id}/firmware", response_model=TaskOut)
async def update_firmware(bmc_id: str, payload: FirmwareRequest) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.firmware([bmc_id], payload.url))


@router.post("/firmware", response_model=TaskOut)
async def batch_firmware(payload: BatchFirmware) -> TaskOut:
    return TaskOut(**orchestrator.firmware(payload.bmc_ids, payload.url))


# ------------------------------ 远程控制台 ------------------------------

@router.get("/bmcs/{bmc_id}/console")
async def get_console(bmc_id: str) -> dict[str, str]:
    """返回远程控制台（KVM）入口 URL，前端可直接打开。"""
    rec = require_bmc(bmc_id)
    try:
        adapter = await open_adapter(rec)
        try:
            url = await adapter.get_console_url()
        finally:
            await adapter.close()
    except Exception as exc:  # noqa: BLE001
        _raise_adapter_error(exc)
    return {"url": url}
