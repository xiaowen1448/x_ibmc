"""任务域接口：RAID 配置 / 系统装机 / 机型配置采集，以及任务查询与启停。"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import orchestrator, storage, three_stage
from ...adapters.base import NotSupported
from ...models import ProvisionRequest, RaidRequest, RaidSpec, TaskOut, ThreeStageInstallRequest
from ._common import require_bmc

router = APIRouter()
log = logging.getLogger("xibmc.api.routes.tasks")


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
    iso_path: Optional[str] = None          # 本地 ISO 文件路径
    hostname: Optional[str] = None
    network: Optional[dict] = None
    boot_method: str = "cd"                 # 引导方式: cd 或 pxe
    auto_cleanup: bool = False
    cleanup_delay: int = 1800
    admin_password: Optional[str] = None  # 管理员密码；留空则用「默认密码」页配置的系统级密码
    partition: Optional[dict] = None        # 分区配置
    timezone: str = "Asia/Shanghai"         # 时区
    extra_params: Optional[dict] = None     # 额外参数


class PxeInstallRequest(BaseModel):
    """PXE 批量装机请求（无 iBMC 场景，仅依赖本机 PXE/ISO 服务）。"""
    iso_name: str
    kernel: str = ""        # 可选：自定义 kernel 路径
    initrd: str = ""        # 可选：自定义 initrd 路径
    append: str = ""        # 可选：内核附加参数（如 ks= 无人值守配置）


# ------------------------------ RAID ------------------------------

@router.post("/bmcs/{bmc_id}/raid", response_model=TaskOut)
async def raid(bmc_id: str, payload: RaidRequest) -> TaskOut:
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.raid([bmc_id], payload.spec))


@router.post("/raid", response_model=TaskOut)
async def batch_raid(payload: BatchRaid) -> TaskOut:
    return TaskOut(**orchestrator.raid(payload.bmc_ids, payload.spec))


# ------------------------------ 机型配置采集 ------------------------------

@router.post("/bmcs/{bmc_id}/collect", response_model=TaskOut)
async def collect_one(bmc_id: str) -> TaskOut:
    """采集机器配置任务（单台）。"""
    require_bmc(bmc_id)
    return TaskOut(**orchestrator.collect([bmc_id]))


@router.post("/collect", response_model=TaskOut)
async def batch_collect(payload: BatchCollect) -> TaskOut:
    """采集机器配置任务（批量）。"""
    return TaskOut(**orchestrator.collect(payload.bmc_ids))


# ------------------------------ 系统装机 ------------------------------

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
        return TaskOut(**orchestrator.provision(payload.bmc_ids, payload.model_dump(exclude={"bmc_ids"})))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ------------------------------ PXE 批量装机（无 iBMC） ------------------------------

@router.post("/pxe-install", response_model=TaskOut)
async def pxe_install(payload: PxeInstallRequest) -> TaskOut:
    """PXE 批量装机：生成本机 PXE 引导配置，分发 ISO 供无 iBMC 机器网络安装。

    不依赖任何带外管理口，目标机器需手动上电并从网络（PXE）引导。
    """
    try:
        return TaskOut(**orchestrator.pxe_install(payload.model_dump()))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ------------------------------ 任务查询 / 启动 / 停止 ------------------------------

@router.get("/tasks", response_model=list[TaskOut])
async def list_tasks(limit: int = 100, kind: Optional[str] = None) -> list[TaskOut]:
    return [TaskOut(**t) for t in storage.list_tasks(limit, kind)]


@router.get("/tasks/{task_id}", response_model=TaskOut)
async def get_task(task_id: str) -> TaskOut:
    task = storage.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return TaskOut(**task)


@router.post("/tasks/{task_id}/start", response_model=TaskOut)
async def start_task(task_id: str) -> TaskOut:
    """启动 / 重新执行任务。"""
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
    """停止正在运行 / 排队中的任务。"""
    task = storage.get_task(task_id)
    if task and task.get("kind") == "opengauss_install":
        from . import opengauss
        try:
            return TaskOut(**opengauss.stop_task(task_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc
    try:
        return TaskOut(**orchestrator.stop(task_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


# ------------------------------ 任务删除 ------------------------------

class BatchDelete(BaseModel):
    task_ids: list[str]


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str) -> dict[str, Any]:
    """删除单个任务。"""
    ok = storage.delete_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"ok": True, "deleted": task_id}


@router.delete("/tasks")
async def batch_delete_tasks(payload: BatchDelete) -> dict[str, Any]:
    """批量删除任务。"""
    count = storage.delete_tasks(payload.task_ids)
    return {"ok": True, "deleted_count": count}


# ------------------------------ 三阶段安装 ------------------------------

# create_task 的返回值必须持有强引用。直接丢掉 handle 的话，任务里抛出的异常
# 只会在 GC 时打一句 "Task exception was never retrieved"——没有堆栈、没有任务 ID，
# 现场根本没法定位。这里集中持有，并在 done 时把异常完整记进日志。
_BG_TASKS: set[asyncio.Task] = set()


def _spawn_task(coro) -> asyncio.Task:
    """起一个后台任务：持引用 + 异常落日志（含堆栈）。"""
    task = asyncio.create_task(coro)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    task.add_done_callback(_log_task_error)
    return task


def _log_task_error(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.exception("后台任务异常：%s", exc)


@router.post("/three-stage-install", response_model=TaskOut)
async def three_stage_install(payload: ThreeStageInstallRequest) -> TaskOut:
    """三阶段自动化安装：PXE 预启动环境 + RAID 配置 + 无人值守安装
    
    流程：
    1. PXE 引导到 Linux 预启动环境
    2. 在预启动环境中执行 StorCLI 自动创建 RAID 阵列
    3. 重启后进入无人值守操作系统安装
    """
    # 先把 BMC 存在性校验掉：否则任务建成功、接口返回 200，
    # 异常却只在后台任务里冒出来，用户看到的是"成功了但一直失败"
    missing = [b for b in payload.bmc_ids if not storage.get_bmc(b)]
    if missing:
        raise HTTPException(status_code=400,
                            detail=f"BMC 记录不存在: {', '.join(missing)}")

    try:
        # 创建任务
        task = storage.add_task(
            kind="three_stage_install",
            targets=payload.bmc_ids,
            params=payload.dict(),
        )
        
        # 启动任务执行
        from ... import registry
        
        async def execute_three_stage():
            """执行三阶段安装"""
            try:
                storage.update_task(task["id"], status="running", progress=0)
                
                for bmc_id in payload.bmc_ids:
                    # 获取 BMC 记录
                    bmc_record = storage.get_bmc(bmc_id)
                    if not bmc_record:
                        raise ValueError(f"BMC 记录不存在: {bmc_id}")
                    
                    # 构建适配器
                    adapter = registry.build(bmc_record)
                    
                    # 执行三阶段安装
                    from ...three_stage import execute_three_stage_install
                    result = await execute_three_stage_install(
                        adapter=adapter,
                        params=payload.dict(),
                        task_id=task["id"],
                    )
                    
                    storage.update_task(
                        task["id"],
                        progress=100,
                        status="success",
                        result=result,
                    )
                    
            except Exception as e:
                storage.update_task(
                    task["id"],
                    status="failed",
                    message=f"三阶段安装失败: {str(e)}",
                )
                # 继续抛出：_spawn_task 的 done 回调会把堆栈记进日志
                raise
        
        # 在后台执行任务（必须持有引用，否则异常会被 asyncio 静默丢弃）
        _spawn_task(execute_three_stage())
        
        return TaskOut(**task)
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/three-stage-tasks", response_model=list[TaskOut])
async def list_three_stage_tasks() -> list[TaskOut]:
    """列出所有三阶段安装任务。"""
    tasks = three_stage.list_three_stage_tasks()
    return [TaskOut(**task) for task in tasks]
