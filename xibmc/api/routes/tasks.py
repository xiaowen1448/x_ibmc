"""任务域接口：RAID 配置、虚拟光驱装机、采集与任务管理。"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import orchestrator, storage
from ...adapters.base import NotSupported
from ...models import ProvisionRequest, RaidRequest, RaidSpec, TaskOut
from ._common import require_bmc

router = APIRouter()


class BatchCollect(BaseModel):
    bmc_ids: list[str]


class BatchRaid(BaseModel):
    bmc_ids: list[str]
    spec: RaidSpec


class BatchProvision(BaseModel):
    bmc_ids: list[str]
    os_id: str
    iso_name: Optional[str] = None
    iso_url: Optional[str] = None
    iso_path: Optional[str] = None
    hostname: Optional[str] = None
    network: Optional[dict] = None
    boot_method: str = "cd"
    auto_cleanup: bool = False
    cleanup_delay: int = 1800
    admin_password: Optional[str] = None
    partition: Optional[dict] = None
    timezone: str = "Asia/Shanghai"
    extra_params: Optional[dict] = None


@router.post("/bmcs/{bmc_id}/raid", response_model=TaskOut)
async def raid(bmc_id: str, payload: RaidRequest) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.raid([bmc_id], payload.spec))


@router.post("/raid", response_model=TaskOut)
async def batch_raid(payload: BatchRaid) -> TaskOut:
    return TaskOut(**orchestrator.raid(payload.bmc_ids, payload.spec))


@router.post("/bmcs/{bmc_id}/collect", response_model=TaskOut)
async def collect_one(bmc_id: str) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.collect([bmc_id]))


@router.post("/collect", response_model=TaskOut)
async def batch_collect(payload: BatchCollect) -> TaskOut:
    return TaskOut(**orchestrator.collect(payload.bmc_ids))


@router.post("/bmcs/{bmc_id}/provision", response_model=TaskOut)
async def provision(bmc_id: str, payload: ProvisionRequest) -> TaskOut:
    require_bmc(bmc_id)
    try:
        return TaskOut(**orchestrator.provision([bmc_id], payload.model_dump()))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/provision", response_model=TaskOut)
async def batch_provision(payload: BatchProvision) -> TaskOut:
    try:
        params = payload.model_dump(exclude={"bmc_ids"})
        return TaskOut(**orchestrator.provision(payload.bmc_ids, params))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/tasks", response_model=list[TaskOut])
async def list_tasks(limit: int = 100, kind: Optional[str] = None) -> list[TaskOut]:
    return [TaskOut(**task) for task in storage.list_tasks(limit, kind)]


@router.get("/tasks/{task_id}", response_model=TaskOut)
async def get_task(task_id: str) -> TaskOut:
    task = storage.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return TaskOut(**task)


@router.post("/tasks/{task_id}/start", response_model=TaskOut)
async def start_task(task_id: str) -> TaskOut:
    task = storage.get_task(task_id)
    if task and task.get("kind") == "opengauss_install":
        from . import opengauss
        try:
            return TaskOut(**opengauss.start_task(task_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return TaskOut(**orchestrator.start(task_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except NotSupported as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/stop", response_model=TaskOut)
async def stop_task(task_id: str) -> TaskOut:
    task = storage.get_task(task_id)
    if task and task.get("kind") == "opengauss_install":
        from . import opengauss
        try:
            return TaskOut(**opengauss.stop_task(task_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return TaskOut(**orchestrator.stop(task_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except NotSupported as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class BatchDelete(BaseModel):
    task_ids: list[str]


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str) -> dict[str, Any]:
    if not storage.delete_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"ok": True, "deleted": task_id}


@router.delete("/tasks")
async def batch_delete_tasks(payload: BatchDelete) -> dict[str, Any]:
    return {"ok": True, "deleted_count": storage.delete_tasks(payload.task_ids)}
