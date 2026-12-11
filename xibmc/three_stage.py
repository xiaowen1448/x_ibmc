"""三阶段自动化安装编排器。

流程：
1. PXE 引导到预启动环境（Linux PE）
2. 在 PE 中执行 StorCLI 自动创建 RAID 阵列
3. 重启后进入无人值守操作系统安装
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Optional
from pathlib import Path

from . import storage, pxe as pxe_svc, unattended, preos, credentials
from .adapters.base import BmcAdapter, NotSupported


async def execute_three_stage_install(
    adapter: BmcAdapter,
    params: dict[str, Any],
    task_id: str,
) -> dict[str, Any]:
    """执行三阶段自动化安装。
    
    Args:
        adapter: BMC 适配器
        params: 安装参数
        task_id: 任务 ID
    
    Returns:
        安装结果
    """
    result = {
        "task_id": task_id,
        "stages": {},
        "status": "pending",
    }
    
    try:
        # ========== 阶段 1: 准备预启动环境 ==========
        storage.update_task(task_id, progress=10, message="阶段1: 准备预启动环境...")
        
        hostname = params.get("hostname", "server")
        os_id = params.get("os_id")
        pe_iso_name = params.get("pe_iso_name", "linux_pe.iso")
        
        # 生成 RAID 配置脚本
        raid_config = params.get("raid_config", {})
        raid_script = preos.generate_raid_script(
            hostname=hostname,
            raid_level=raid_config.get("level", "5"),
            drives=raid_config.get("drives", []),
            volume_name=raid_config.get("volume_name", "RAID_Volume"),
            jbod_mode=raid_config.get("jbod_mode", False),
        )
        
        # 生成引导脚本
        network_config = params.get("network", {})
        boot_script = preos.generate_preos_boot_script(
            hostname=hostname,
            remote_scripts_url=f"http://{adapter.host}:8787/api/preos/scripts",
            network_dhcp=network_config.get("dhcp", True),
            ip_address=network_config.get("ip", ""),
            subnet_mask=network_config.get("mask", ""),
            gateway=network_config.get("gateway", ""),
            dns_server=network_config.get("dns", ""),
            wait_for_init=params.get("wait_for_raid_init", True),
            set_boot_to_disk=True,
        )
        
        result["stages"]["stage1_preos"] = {
            "status": "completed",
            "raid_script_url": raid_script["script_url"],
            "boot_script_url": boot_script["script_url"],
        }
        
        # ========== 阶段 2: PXE 引导到预启动环境 ==========
        storage.update_task(task_id, progress=30, message="阶段2: 配置 PXE 引导...")
        
        # 生成 PXE 配置
        pe_kernel = params.get("pe_kernel", "vmlinuz")
        pe_initrd = params.get("pe_initrd", "initrd.img")
        pe_append = params.get("pe_append", "root=live:CDLABEL=LINUX_PE")
        
        pxe_config = preos.generate_pxe_preos_config(
            kernel=pe_kernel,
            initrd=pe_initrd,
            append=pe_append,
        )
        
        # 设置 BMC 启动设备为 PXE
        await adapter.set_boot("pxe", once=True)
        
        # 重启服务器
        power_state = await adapter.get_power()
        if power_state.lower() == "on":
            await adapter.set_power("reset")
        else:
            await adapter.set_power("on")
        
        result["stages"]["stage2_pxe_boot"] = {
            "status": "completed",
            "pxe_config": pxe_config["config_content"],
            "boot_device": "pxe",
        }
        
        # 等待预启动环境执行完成
        storage.update_task(task_id, progress=50, message="等待预启动环境执行 RAID 配置...")
        pe_timeout = params.get("pe_timeout", 600)  # 默认 10 分钟
        await asyncio.sleep(pe_timeout)
        
        # ========== 阶段 3: 无人值守操作系统安装 ==========
        storage.update_task(task_id, progress=70, message="阶段3: 配置无人值守安装...")
        
        # 生成无人值守配置
        admin_password = credentials.resolve_os_password(params.get("admin_password") or "")
        unattended_config = unattended.generate_unattended_config(
            os_id=os_id,
            hostname=hostname,
            admin_password=admin_password,
            network=network_config,
            partition=params.get("partition"),
            timezone=params.get("timezone", "Asia/Shanghai"),
            extra_params=params.get("extra_params"),
        )
        
        # 准备操作系统 ISO
        iso_name = params.get("iso_name")
        iso_path = params.get("iso_path")
        iso_url = params.get("iso_url")
        
        actual_iso_url = iso_url
        if iso_path:
            copy_result = pxe_svc.copy_local_iso_to_service(iso_path)
            actual_iso_url = copy_result["url"]
            iso_name = copy_result["name"]
        elif iso_name and not actual_iso_url:
            actual_iso_url = pxe_svc.iso_url(iso_name)
        
        if not actual_iso_url:
            raise ValueError("必须提供 iso_name、iso_url 或 iso_path 之一")
        
        # 挂载 ISO 到虚拟媒体
        await adapter.mount_media(actual_iso_url)
        
        # 设置启动设备为 CD/DVD
        await adapter.set_boot("cd", once=True)
        
        # 重启进入安装
        await adapter.set_power("reset")
        
        result["stages"]["stage3_unattended_install"] = {
            "status": "completed",
            "os_id": os_id,
            "iso_url": actual_iso_url,
            "unattended_config_url": unattended_config["config_url"],
            "unattended_type": unattended_config["config_type"],
            "boot_parameter": unattended_config.get("boot_parameter", ""),
        }
        
        # 等待安装完成
        if params.get("auto_cleanup", False):
            storage.update_task(task_id, progress=90, message="等待操作系统安装完成...")
            cleanup_delay = params.get("cleanup_delay", 1800)
            await asyncio.sleep(cleanup_delay)
            
            # 卸载虚拟媒体
            try:
                await adapter.unmount_media()
            except Exception:
                pass
            
            # 设置启动设备为硬盘
            await adapter.set_boot("hdd", once=False)
            
            # 重启进入新系统
            await adapter.set_power("reset")
            
            result["stages"]["stage4_cleanup"] = {
                "status": "completed",
                "action": "unmount_iso_and_boot_from_disk",
            }
        
        result["status"] = "success"
        storage.update_task(
            task_id,
            progress=100,
            status="success",
            message="三阶段安装完成",
            result=result,
        )
        
    except Exception as e:
        result["status"] = "failed"
        result["error"] = str(e)
        storage.update_task(
            task_id,
            status="failed",
            message=f"安装失败: {e}",
            result=result,
        )
        raise
    
    return result


def create_three_stage_task(params: dict[str, Any]) -> dict[str, Any]:
    """创建三阶段安装任务。
    
    Args:
        params: 安装参数
    
    Returns:
        任务信息
    """
    task = storage.add_task(
        kind="three_stage_install",
        targets=params.get("bmc_ids", []),
        params=params,
    )
    return task


def list_three_stage_tasks() -> list[dict[str, Any]]:
    """列出所有三阶段安装任务。"""
    return storage.list_tasks(kind="three_stage_install")
