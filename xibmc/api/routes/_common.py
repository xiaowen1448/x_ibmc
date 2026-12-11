"""路由层共享工具：BMC 记录读取、出参组装与带凭据回退的适配器打开。"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from ... import credentials, registry, storage
from ...adapters.redfish import AuthError, _brief
from ...models import BmcOut


def bmc_out(rec: dict[str, Any]) -> BmcOut:
    """BMC 出参：附带该厂商的能力清单。"""
    return BmcOut(**{**rec, "capabilities": registry.capabilities_for(rec["vendor"])})


def require_bmc(bmc_id: str) -> dict[str, Any]:
    """读取 BMC 记录（含凭据），不存在则 404。"""
    rec = storage.get_bmc(bmc_id)
    if not rec:
        raise HTTPException(status_code=404, detail="BMC 不存在")
    return rec


async def open_adapter(rec: dict[str, Any]) -> Any:
    """按候选凭据打开一个已连接的适配器；调用方负责 close()。

    记录自带账号密码优先，否则用「默认密码配置」中的厂商默认值；
    vendor 为 generic（扫描未识别厂商）时依次尝试各厂商默认凭据。
    成功后把凭据记入运行期缓存，同一台设备的后续操作直接复用——
    老版本 BMC（如浪潮 ISBMC）HTTPS 并发上限很低，反复建连会被拒绝。
    全部失败时抛 401，并带上已尝试的账号，便于前端给出准确提示。
    """
    vendor = rec.get("vendor") or "generic"
    host = rec.get("host") or ""
    record_user = rec.get("username") or ""

    # 命中缓存：只用已验证的那组凭据，不再重试全部候选
    cached = credentials.known(host) if host else None
    if cached and (not record_user or record_user == cached[1]):
        candidates = [(cached[1], cached[2])]
    else:
        candidates = credentials.candidates_for_record(rec)

    if not candidates:
        raise HTTPException(
            status_code=400,
            detail=f"厂商 {vendor} 未配置默认凭据，"
                   "请在「配置 → iBMC 默认密码配置」中设置账号密码后重试",
        )

    tried: list[str] = []
    last_err = ""
    for username, password in candidates:
        tried.append(username)
        adapter = registry.build({**rec, "username": username}, password)
        try:
            await adapter.connect()
            if host:
                credentials.remember(host, vendor, username, password)
            return adapter
        except Exception as exc:  # noqa: BLE001
            await adapter.close()
            if isinstance(exc, AuthError):
                last_err = str(exc)
                # 该组凭据已失效，清除缓存避免后续继续复用
                credentials.forget(host)
                continue
            raise HTTPException(
                status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}"
            ) from exc

    raise HTTPException(
        status_code=401,
        detail=f"认证失败：已尝试账号 {', '.join(tried)}。{last_err}"
               f"请在「配置 → iBMC 默认密码配置」中核对 {vendor} 的默认账号密码。",
    )
