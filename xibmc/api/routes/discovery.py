"""iBMC 发现接口：本机网卡 / 网段扫描。

扫描结果只包含 Redfish 指纹确认的 iBMC，厂商由指纹决定（不再由前端表单指定）。
指纹无法确定厂商时，用各厂商默认凭据登录后补充识别（老版本浪潮尤其需要）。

``/discovery/scan-batch`` 是现场要的**批量扫描**：多个网段/范围一次扫完，
每台命中设备自动用厂商默认凭据登录，并抓取状态（电源/健康/传感器）与机型
配置摘要（型号/序列号/BMC 与 BIOS 版本/CPU/内存/磁盘）。
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException

from ... import credentials, discovery
from ...models import DiscoveryRequest

router = APIRouter()


class DiscoveryBatchRequest(DiscoveryRequest):
    """批量扫描请求：targets 里可以放多个网段 / IP 范围。"""

    targets: list[dict[str, Any]] = []
    ports: list[int] | None = None
    deep: bool = True
    deep_timeout: float = 8.0
    collect_inventory: bool = False


@router.get("/local-nics")
async def local_nics() -> dict[str, Any]:
    """本机网卡与其所在网段（iBMC 扫描默认取同网段；virtual 标记用于排除虚拟网卡）。"""
    return {"nics": discovery.local_nics()}


@router.post("/discovery/scan")
async def scan(payload: DiscoveryRequest) -> dict[str, Any]:
    """iBMC 扫描：按所选厂商的默认端口探测，仅返回确认的 iBMC。"""
    ports = discovery.vendor_ports(payload.vendor)
    try:
        found = await discovery.scan(
            mode=payload.mode.value,
            cidr=payload.cidr,
            start=payload.start,
            end=payload.end,
            ports=ports,
            timeout=payload.timeout,
            resolve_vendor=payload.resolve_vendor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 为每台设备附上入库建议凭据（前端据此自动填充，无需手工输入账号密码）
    for host in found:
        hint = host.get("cred_hint") or {}
        vendor = host.get("vendor") or "generic"
        username = hint.get("username") or credentials.creds_for(vendor)[0]
        host["suggested"] = {
            "vendor": vendor,
            "username": username,
            "model": hint.get("model") or "",
            "serial": hint.get("serial") or "",
            "port": hint.get("port"),
        }

    return {
        "count": len(found),
        "hosts": found,
        "ports": ports,
        "vendor": payload.vendor,
        "resolved_vendor": payload.resolve_vendor,
    }


@router.post("/discovery/scan-batch")
async def scan_batch(payload: "DiscoveryBatchRequest") -> dict[str, Any]:
    """批量扫描：多个网段/范围一次扫完，命中设备自动登录并抓状态与配置。

    Request Body:
        targets:   [{"mode":"cidr","cidr":"192.168.1.0/24"},
                    {"mode":"range","start":"10.0.0.1","end":"10.0.0.60"}]（至少一个）
        ports:     探测端口；留空按厂商默认
        timeout:   TCP 探测超时（秒）
        deep:      是否深度探测（默认 True）——自动登录 + 抓状态 + 抓配置摘要
        deep_timeout: 单台设备状态采集超时（秒）
        collect_inventory: 是否额外读取完整硬件库存（默认关闭）

    响应里每台设备除 ``host`` / ``vendor`` / ``redfish`` 外，还带：

    * ``login``  —— 自动登录结果：``{ok, username, vendor, error}``
    * ``status`` —— ``{power_state, health, hostname, sensors}``
    * ``config`` —— ``{model, serial, bmc_firmware, bios_version, cpu_*, memory_*, ...}``
    * ``suggested`` —— 入库建议（厂商 / 账号 / 端口 / 机型 / 序列号）
    """
    started = time.perf_counter()
    try:
        found = await discovery.scan_batch(
            targets=[t if isinstance(t, dict) else dict(t) for t in payload.targets],
            ports=payload.ports,
            timeout=payload.timeout,
            resolve_vendor=True,
            deep=payload.deep,
            deep_timeout=payload.deep_timeout,
            collect_inventory=payload.collect_inventory,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    for host in found:
        hint = host.get("cred_hint") or {}
        vendor = host.get("vendor") or "generic"
        login = host.get("login") or {}
        config = host.get("config") or {}
        username = (login.get("username") or hint.get("username")
                    or credentials.creds_for(vendor)[0])
        host["suggested"] = {
            "vendor": vendor,
            "username": username,
            "model": hint.get("model") or config.get("model") or "",
            "serial": hint.get("serial") or config.get("serial") or "",
            "port": hint.get("port") or (host.get("redfish") or {}).get("port"),
        }
        host["login_ok"] = bool(login.get("ok"))

    return {
        "count": len(found),
        "hosts": found,
        "deep": payload.deep,
        "login_ok": sum(1 for h in found if h.get("login_ok")),
        "collect_inventory": payload.collect_inventory,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }
