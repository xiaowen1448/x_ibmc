"""深度探测：用厂商默认凭据自动登录 iBMC，抓取状态与机型配置摘要。

扫描（``scanner.probe_hosts``）只回答"这台是不是 BMC、是哪家"；现场还要
"能不能登进去、现在什么状态、什么配置"。这个模块补上后三件事：

1. **自动登录匹配**：按 ``credentials.candidates_for_host`` 依次尝试
   （厂商默认 → 各厂商默认回退 → 自定义账户），成功即止，并把验证过的凭据
   记进运行期缓存，后续操作不再重复建连——老版本 BMC（浪潮 ISBMC 4.27.x）
   HTTPS 并发连接上限很低，反复试凭据会把连接打满。
2. **状态抓取**：电源状态、整体健康、温度/电源/风扇传感器摘要。
3. **配置抓取**：机型、序列号、BMC 固件版本、BIOS 版本、CPU、内存、磁盘、
   网卡、电源的**摘要**（不是全量库存——全量留给「库存采集」按钮按需拉）。

全部失败都不抛异常：深度探测是加分项，不能因为它让整台设备从扫描结果里
消失。失败时 ``login.ok=False`` 并带上原因，前端照常展示"未登录"。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from .. import credentials
from ..adapters.redfish import AuthError

log = logging.getLogger("xibmc.discovery.deep")


def _summarize_inventory(inv: dict[str, Any]) -> dict[str, Any]:
    """把全量库存压成一行能看懂的摘要（扫描结果表用）。

    输入为空（适配器没返回库存）时返回空字典——调用方据此判断"没有摘要"，
    而不是看到一整排 None。
    """
    if not isinstance(inv, dict) or not inv:
        return {}
    cpu = inv.get("cpu") or {}
    mem = inv.get("memory") or {}
    drives = inv.get("disks") or inv.get("drives") or []
    nics = inv.get("nics") or []
    psus = inv.get("power_supplies") or inv.get("psus") or []
    controllers = (inv.get("storage") or inv.get("raid_controllers")
                   or inv.get("controllers") or [])
    dimms = inv.get("dimms") or []
    firmware = inv.get("firmware")
    # 总量兜底：Summary 没给 GiB 时用逐条 DIMM 累加，否则"内存"一行只能显示 "—"
    memory_gb = mem.get("total_gb")
    if not memory_gb and dimms:
        memory_gb = sum(d.get("capacity_gb") or 0 for d in dimms) or None
    # CPU 颗数兜底：明细读不全（主机下电）时用 ProcessorSummary.Count
    cpu_count = cpu.get("count") or (cpu.get("summary") or {}).get("Count")
    sensors = _sensor_summary(inv)
    out: dict[str, Any] = {
        "cpu_count": cpu_count or None,
        "cpu_model": cpu.get("model") or "",
        "cpu_cores": cpu.get("total_cores"),
        "cpu_threads": cpu.get("total_threads"),
        "memory_gb": memory_gb,
        "dimm_count": mem.get("dimm_count") or (len(dimms) if dimms else None),
        "disk_count": len(drives) if isinstance(drives, list) else None,
        "disk_total_gb": (
            round(sum(float(d.get("capacity_gb") or 0) for d in drives), 1)
            if isinstance(drives, list) and drives else None
        ),
        "nic_count": len(nics) if isinstance(nics, list) else None,
        "psu_count": len(psus) if isinstance(psus, list) else None,
        "raid_controllers": len(controllers) if isinstance(controllers, list) else None,
        "firmware_count": len(firmware) if isinstance(firmware, list) else None,
    }
    if sensors:
        out["sensor_total"] = sensors["total"]
        out["sensor_abnormal"] = sensors["abnormal"]
    # 固件版本一行摘要（BMC/BIOS/RAID 卡/背板），扫描表上直接看得到，
    # 不必再点「库存采集」翻全量清单
    if isinstance(firmware, list) and firmware:
        parts = []
        for fw in firmware[:6]:
            if not isinstance(fw, dict):
                continue
            label = fw.get("name") or fw.get("id") or ""
            version = fw.get("version")
            if label and version:
                parts.append(f"{label} {version}")
        if len(firmware) > 6:
            parts.append(f"…等 {len(firmware)} 项")
        out["firmware_summary"] = "；".join(parts)
    return out


def _first_not_none(*values: Any) -> Any:
    """返回第一个非 None 的值。

    传感器读数里 0 是合法值（风扇停转、电压为 0），用 ``or`` 取值会把 0
    误判成"没有读数"，异常项就显示不出具体数值。
    """
    for value in values:
        if value is not None:
            return value
    return None


def _flatten_sensors(inv: dict[str, Any]) -> list[dict[str, Any]]:
    """把库存里的传感器归一成扁平列表：``[{name, reading, unit, status}]``。

    适配器有两种输出形态，都要认：
    - Redfish 适配器：``{"sensors": {"temperatures": [...], "fans": [...]}}``，
      每项健康字段叫 ``health``；
    - 其他实现 / 测试夹具：``{"sensors": [{name, reading, status}, ...]}`` 扁平列表。

    不归一的话 ``_sensor_summary`` 对 Redfish 库存永远返回空，扫描结果的
    "健康"列只能退化成整体健康字符串，异常温度/风扇看不出来。
    """
    if not isinstance(inv, dict):
        return []
    sensors = inv.get("sensors")
    if isinstance(sensors, dict):
        flat: list[dict[str, Any]] = []
        for key, unit in (("temperatures", "°C"), ("fans", "RPM")):
            for item in sensors.get(key) or []:
                if not isinstance(item, dict):
                    continue
                flat.append({
                    "name": item.get("name"),
                    "reading": _first_not_none(item.get("reading"), item.get("celsius")),
                    "unit": item.get("unit") or unit,
                    "status": item.get("status") or item.get("health") or "",
                })
        return flat
    if isinstance(sensors, list):
        return [s for s in sensors if isinstance(s, dict)]
    return []


def _sensor_summary(inv: dict[str, Any]) -> dict[str, Any]:
    """传感器摘要：不健康的项单独列出来，一眼看到异常。"""
    sensors = _flatten_sensors(inv)
    if not sensors:
        return {}
    bad = [s for s in sensors
           if str(s.get("status") or "").lower() not in ("ok", "enabled", "")]
    return {
        "total": len(sensors),
        "abnormal": len(bad),
        "abnormal_items": [
            {"name": s.get("name"), "reading": s.get("reading"),
             "status": s.get("status"), "unit": s.get("unit")}
            for s in bad[:8]
        ],
    }


async def deep_probe(host: str, vendor: str, port: Optional[int] = None,
                     timeout: float = 8.0,
                     collect_inventory: bool = True) -> dict[str, Any]:
    """对一台已确认的 BMC 做深度探测，返回 ``{login, status, config}``。

    ``vendor`` 是扫描阶段识别出的厂商（可能还是 generic）；登录时按
    ``candidates_for_host`` 依次尝试，因此 generic 也能自动匹配到真实凭据。
    ``timeout`` 是单台设备的总预算；``collect_inventory=False`` 时只采状态与型号。
    """
    out: dict[str, Any] = {
        "login": {"ok": False, "username": "", "vendor": vendor, "error": ""},
        "status": {},
        "config": {},
        "warnings": [],
    }
    timeout = max(float(timeout), 0.1)
    try:
        return await asyncio.wait_for(
            _deep_probe(host, vendor, port, timeout, collect_inventory), timeout=timeout,
        )
    except asyncio.TimeoutError:
        out["login"] = {
            "ok": False, "username": "", "vendor": vendor,
            "error": f"采集超时（{timeout:g} 秒）",
        }
        return out


async def _deep_probe(host: str, vendor: str, port: Optional[int],
                      timeout: float, collect_inventory: bool) -> dict[str, Any]:
    from ..registry import build

    out: dict[str, Any] = {
        "login": {"ok": False, "username": "", "vendor": vendor, "error": ""},
        "status": {},
        "config": {},
        "warnings": [],
    }
    candidates = credentials.candidates_for_host(host, vendor)
    if not candidates:
        out["login"]["error"] = "该厂商未配置默认凭据（配置 → iBMC 默认密码配置）"
        return out

    tried: list[str] = []
    last_err = ""
    for username, password in candidates:
        tried.append(username)
        record = {"host": host, "port": port, "vendor": vendor, "username": username}
        adapter = build(record, password)
        try:
            async with adapter:
                info = await adapter.get_info()
                power = await adapter.get_power()
                out["status"] = _status_from(info, power)
                out["config"] = _config_from(info, adapter)
                if collect_inventory:
                    await _fill_inventory_summary(adapter, out)
        except AuthError as exc:
            last_err = str(exc)
            continue
        except Exception as exc:  # noqa: BLE001 - 连接层失败与凭据无关，直接记原因
            out["login"]["error"] = f"{exc.__class__.__name__}: {exc}"
            return out

        credentials.remember(host, vendor, username, password)
        out["login"] = {"ok": True, "username": username, "vendor": vendor,
                        "error": ""}
        return out

    out["login"]["error"] = (
        f"默认凭据均未通过（已试 {', '.join(dict.fromkeys(tried))}）"
        + (f"：{last_err}" if last_err else "")
    )
    return out


def _status_from(info: dict[str, Any], power: Any) -> dict[str, Any]:
    """电源 + 健康状态。``info`` 各厂商字段名不一，这里做归一。"""
    power_state = power
    if isinstance(power, dict):
        power_state = power.get("power_state") or power.get("state") or ""
    health = (info or {}).get("health") or (info or {}).get("status") or ""
    return {
        "power_state": str(power_state or ""),
        "health": str(health or ""),
        "hostname": str((info or {}).get("hostname") or ""),
        "uuid": str((info or {}).get("uuid") or ""),
    }


def _config_from(info: dict[str, Any], adapter: Any) -> dict[str, Any]:
    """机型配置摘要：型号 / 序列号 / BMC 与 BIOS 固件版本 / 主机名 / UUID。

    BMC 固件版本在适配器里有三种叫法（``bmc_firmware`` / ``bmc_version`` /
    ``firmware``），全部尝试：只认一种就会出现"设备详情里 BMC 固件永远 —"。
    """
    info = info or {}
    return {
        "model": str(info.get("model") or ""),
        "serial": str(info.get("serial") or info.get("serial_number") or ""),
        "manufacturer": str(info.get("manufacturer") or ""),
        "bmc_firmware": str(
            info.get("bmc_firmware") or info.get("bmc_version") or info.get("firmware") or ""
        ),
        "bios_version": str(info.get("bios_version") or ""),
        "vendor_text": str(info.get("vendor") or ""),
        "hostname": str(info.get("hostname") or ""),
        "uuid": str(info.get("uuid") or ""),
        "part_number": str(info.get("part_number") or ""),
        "total_memory_gb": info.get("total_memory_gb"),
        "processor_count": info.get("processor_count"),
    }


async def _fill_inventory_summary(adapter: Any, out: dict[str, Any]) -> None:
    """补一份库存摘要；适配器不支持或读取失败都不算错误。"""
    try:
        inv = await adapter.get_inventory()
    except Exception as exc:  # noqa: BLE001 - 摘要是加分项，失败静默
        log.debug("库存摘要读取失败 %s：%s", out.get("config", {}).get("serial"), exc)
        return
    if not isinstance(inv, dict):
        return
    out["config"] = {**out.get("config", {}), **_summarize_inventory(inv)}
    sensors = _sensor_summary(inv)
    if sensors:
        out["status"] = {**out.get("status", {}), "sensors": sensors}
    # 采集告警：哪些分区因设备侧异常为空（下电 / 500 / 超时）。
    # 不透出的话"采集成功但只有一半盘"与"设备就这么多盘"无法区分
    warnings = inv.get("warnings")
    if isinstance(warnings, list) and warnings:
        out["warnings"] = list(warnings)
