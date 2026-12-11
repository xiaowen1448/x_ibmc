"""物理服务器批量装机编排（Phase D）。

把 Phase A/B/C 的能力串成"一键开刷"：

1. **带外建 RAID**：档案里配了 ``raid_spec`` 且 BMC 适配器支持时，先走 Redfish
   建卷（``raid.to_adapter_spec``）；不支持的卡由 kickstart ``%pre`` 里的 CLI 兜底。
2. **设 PXE 一次引导 + 重启**：让机器从本机 PXE 服务引导。
3. **等装机完成**：``%post`` 回调（``POST /pxe/install-done``）会把档案状态改成
   installed/failed，这里轮询档案而不是盲目 sleep——修复旧三阶段流程
   ``asyncio.sleep(pe_timeout)`` 盲等、且多台 BMC 结果互相覆盖的问题。
4. **恢复硬盘启动**（可选）：装完把启动顺序改回硬盘，避免下次重启又进 PXE。

任务类型 ``pxe_provision`` 注册进 ``orchestrator._build_op``，因此自动获得：
按 BMC 汇总结果（``result.per_bmc``）、停止、重跑、并发上限。

与 ``three_stage.py`` 的关系：那条链路（PE → RAID → 无人值守）保留兼容，
但新装机一律走本模块；``three_stage`` 的缺陷（``remote_scripts_url`` 用 BMC IP、
盲等、结果覆盖）不再带入新流程。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from . import storage
from .pxe_local import machines as machines_mod, raid
log = logging.getLogger("xibmc.provision")

# 轮询档案状态的间隔与默认超时（分钟）
_POLL_INTERVAL = 10.0
_DEFAULT_TIMEOUT_MINUTES = 45


def build_op(params: dict[str, Any]):
    """构造 ``pxe_provision`` 任务的操作函数（供 orchestrator._build_op 调用）。"""
    serial = str((params or {}).get("serial") or "").strip()
    if not serial:
        raise ValueError("pxe_provision 任务必须提供 serial（机器档案序列号）")
    try:
        timeout = float(params.get("timeout_minutes") or _DEFAULT_TIMEOUT_MINUTES)
    except (TypeError, ValueError):
        timeout = _DEFAULT_TIMEOUT_MINUTES
    # timeout_seconds 供测试/内部调用精确控制；生产用 timeout_minutes（最小 1 分钟）
    if params.get("timeout_seconds"):
        timeout = max(1.0, float(params["timeout_seconds"]))
    else:
        timeout = max(1.0, timeout) * 60.0
    restore_boot = bool(params.get("restore_boot", True))
    skip_raid = bool(params.get("skip_raid", False))
    reg = machines_mod.registry()

    async def op(adapter: Any) -> dict[str, Any]:
        machine = storage.get_pxe_machine(serial)
        if machine is None:
            raise ValueError(f"机器档案不存在: {serial}（请先在装机工作台登记）")
        bmc_id = machine.get("bmc_id") or ""
        if not bmc_id:
            raise ValueError(f"机器 {serial} 未关联 BMC，无法带外引导；"
                             "请在档案里 bind-bmc，或改用 PXE 手动加电")
        result: dict[str, Any] = {
            "serial": serial,
            "hostname": machine.get("hostname") or "",
            "bmc_id": bmc_id,
        }

        # ---------- 1. 带外建 RAID ----------
        plan = raid.plan_from_machine(machine)
        if plan is None or skip_raid:
            result["raid"] = "skipped（档案未配置或本次跳过）"
        elif not adapter.supports("raid"):
            # 老卡不暴露 Volumes：交给 %pre CLI，不视为失败
            result["raid"] = "skipped（适配器不支持带外建卷，由 kickstart %pre 兜底）"
            log.info("机器 %s 的 RAID 卡不支持带外建卷，改由 %%pre CLI 处理", serial)
        else:
            try:
                await adapter.create_raid(plan.to_adapter_spec())
                result["raid"] = "created"
                reg.set_status(serial, "raid_ok", stage="raid-done")
            except Exception as exc:  # noqa: BLE001 - 交由上层转成可读消息
                reg.set_status(serial, "failed", stage="raid", error=str(exc))
                result["raid"] = f"failed: {exc.__class__.__name__}"
                raise

        # ---------- 2. PXE 一次引导 + 重启 ----------
        await adapter.set_boot("pxe", once=True)
        result["boot"] = "pxe (once)"
        try:
            power_state = str(await adapter.get_power()).lower()
        except Exception:  # noqa: BLE001 - 取不到电源状态时默认按开机处理
            power_state = "on"
        action = "cycle" if "on" in power_state else "on"
        await adapter.set_power(action)
        result["power_action"] = action
        reg.set_status(serial, "booting", stage="pxe-booting")

        # ---------- 3. 等装机完成（靠 %post 回调推进状态） ----------
        # 不无条件置 installing：回调可能在任务创建后、进入等待前就到了，
        # 直接覆盖会把已到达的 installed 冲掉，导致永远等不到。
        row = storage.get_pxe_machine(serial) or {}
        if str(row.get("install_status") or "") != "installed":
            reg.set_status(serial, "installing", stage="waiting-install-done")
        deadline = time.monotonic() + timeout
        last_status = ""
        while True:
            row = storage.get_pxe_machine(serial) or {}
            last_status = str(row.get("install_status") or "")
            if last_status == "installed":
                result["phase"] = "installed"
                result["ks_requests"] = int(row.get("ks_request_count") or 0)
                break
            if last_status == "failed":
                result["phase"] = "failed"
                raise RuntimeError(row.get("last_error") or "装机过程上报失败")
            if time.monotonic() >= deadline:
                result["phase"] = "timeout"
                reg.set_status(serial, "failed", stage="timeout",
                               error=f"等待装机完成超时（{timeout / 60:.0f} 分钟），"
                                     "请到「PXE → 客户端与监控」查看传输与日志")
                raise TimeoutError(
                    f"等待装机完成超时（{timeout / 60:.0f} 分钟）；"
                    "机器可能仍在安装、卡在应答文件或根本没引导起来，"
                    "请到「PXE → 客户端与监控」看传输记录与服务日志")
            await asyncio.sleep(_POLL_INTERVAL)

        # ---------- 4. 恢复硬盘启动 ----------
        if restore_boot:
            try:
                await adapter.set_boot("hdd", once=False)
                result["boot_restored"] = True
            except Exception as exc:  # noqa: BLE001 - 恢复失败不影响装机结果
                result["boot_restored"] = f"failed: {exc}"
        return result

    return op


def build_op_from_task(task: dict[str, Any]):
    """从任务记录重建操作函数（``orchestrator.start`` 重跑时用）。"""
    return build_op(task.get("params") or {})


# --------------------------- 提交便捷入口 ---------------------------

def submit_provision(serials: list[str], bmc_ids_by_serial: Optional[dict[str, str]] = None,
                     timeout_minutes: float = _DEFAULT_TIMEOUT_MINUTES,
                     restore_boot: bool = True, skip_raid: bool = False) -> dict[str, Any]:
    """为多台机器创建 ``pxe_provision`` 任务并立即返回。

    每台机器一个任务：这样单台失败/超时不会影响其它机器的结果汇总，
    也便于单独重跑某一台。
    """
    from . import orchestrator
    reg = machines_mod.registry()
    tasks: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for serial in serials:
        serial = str(serial or "").strip()
        machine = storage.get_pxe_machine(serial)
        if machine is None:
            errors.append({"serial": serial, "error": "档案不存在"})
            continue
        bmc_id = (bmc_ids_by_serial or {}).get(serial) or machine.get("bmc_id") or ""
        if not bmc_id:
            errors.append({"serial": serial, "error": "未关联 BMC"})
            continue
        if storage.get_bmc(bmc_id) is None:
            errors.append({"serial": serial, "error": f"BMC 不存在: {bmc_id}"})
            continue
        params = {"serial": serial, "bmc_id": bmc_id,
                  "timeout_minutes": timeout_minutes,
                  "restore_boot": restore_boot, "skip_raid": skip_raid}
        reg.set_status(serial, "pending", stage="task-created")
        tasks.append(orchestrator.submit("pxe_provision", [bmc_id], params,
                                         orchestrator._build_op("pxe_provision", params)))
    return {"ok": not errors, "tasks": tasks, "failed": errors,
            "submitted": len(tasks)}
