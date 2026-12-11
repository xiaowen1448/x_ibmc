"""Redfish 指纹：判定目标是否为真实 BMC，并识别其厂商。

关键约束：只有能解析出 Redfish 服务根的地址才算 BMC。
仅「端口开放」的设备（路由器、打印机、摄像头等 443 服务）不再计入扫描结果，
这是此前扫描出现大量假阳性的根因。
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

# 探测顺序：Redfish 常见端口（含非标准 8443 与明文 80，仅用于指纹识别）
_PROBE_PORTS = (443, 8443, 80)

# Redfish Vendor/Product 文本 → 内部 vendor key（先匹配 Vendor，再匹配 Product）
_VENDOR_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("xfusion", "xfusion"),
    ("inspur", "inspur"),
    ("浪潮", "inspur"),
    ("ieit", "inspur"),      # 浪潮 OEM 品牌 "IEIT SYSTEMS"
    ("huawei", "huawei"),
    ("华为", "huawei"),
    ("hisilicon", "huawei"),
    ("lenovo", "lenovo"),
    ("thinksystem", "lenovo"),
    ("h3c", "h3c"),
    ("hdm", "h3c"),
    ("dell", "dell"),
    ("idrac", "dell"),
    ("poweredge", "dell"),
)


def _match_keyword(text: Any) -> Optional[str]:
    low = str(text or "").lower()
    for kw, vendor in _VENDOR_KEYWORDS:
        if kw in low:
            return vendor
    return None


def match_vendor(vendor_text: Any, product_text: Any = "") -> str:
    """由 Redfish 指纹推断内部厂商 key；无法识别时回退 generic。"""
    return _match_keyword(vendor_text) or _match_keyword(product_text) or "generic"


def _is_service_root(data: Any) -> bool:
    """是否 Redfish 服务根文档（排除普通 JSON 服务）。"""
    if not isinstance(data, dict):
        return False
    if "RedfishVersion" in data:
        return True
    if "ServiceRoot" in str(data.get("@odata.type", "")):
        return True
    systems = data.get("Systems")
    return isinstance(systems, dict) and "@odata.id" in systems


def _is_redfish_challenge(data: Any, www_authenticate: str) -> bool:
    """401/403 时：凭据缺失的 BMC 会返回 Redfish 风格认证挑战。"""
    if "redfish" in www_authenticate:
        return True
    return isinstance(data, dict) and bool({"error", "@odata.type"} & set(data))


async def probe_redfish(
    host: str,
    timeout: float,
    client: httpx.AsyncClient | None = None,
) -> Optional[dict[str, Any]]:
    """返回首个可确认的 Redfish 服务根指纹；目标不是 BMC 时返回 None。"""
    for port in _PROBE_PORTS:
        scheme = "http" if port == 80 else "https"
        url = f"{scheme}://{host}:{port}/redfish/v1/"
        try:
            if client is None:
                async with httpx.AsyncClient(
                    verify=False, timeout=timeout, trust_env=False,
                ) as probe_client:
                    resp = await probe_client.get(url)
            else:
                resp = await client.get(url)
        except Exception:  # noqa: BLE001 - 探测失败直接跳过该端口
            continue

        if "json" not in resp.headers.get("content-type", ""):
            continue
        try:
            data = resp.json()
        except Exception:  # noqa: BLE001 - 非 JSON 响应不是 Redfish
            continue

        www = (resp.headers.get("www-authenticate") or "").lower()
        is_root = resp.status_code == 200 and _is_service_root(data)
        is_auth = resp.status_code in (401, 403) and _is_redfish_challenge(data, www)
        if not (is_root or is_auth):
            continue

        # 厂商信息：优先取顶层 Vendor/Product；
        # 部分厂商（如浪潮 ISBMC）把制造商放在 Oem.Public.Manufacturer/Model
        oem_public = (data.get("Oem") or {}).get("Public") if isinstance(data.get("Oem"), dict) else None
        vendor_text = (
            data.get("Vendor")
            or (oem_public or {}).get("Manufacturer")
            or ""
        )
        product_text = (
            data.get("Product")
            or (oem_public or {}).get("Model")
            or ""
        )

        return {
            "vendor": match_vendor(vendor_text, product_text),
            "vendor_text": str(vendor_text).strip(),
            "product": str(product_text).strip(),
            "redfish_version": str(data.get("RedfishVersion") or ""),
            "port": port,
            "authenticated": is_auth,
        }
    return None


def _members(data: Any) -> list[str]:
    """归一化集合 Members（兼容浪潮老固件返回字符串数组）。"""
    out: list[str] = []
    if not isinstance(data, dict):
        return out
    for m in data.get("Members", []) or []:
        if isinstance(m, str) and m:
            out.append(m)
        elif isinstance(m, dict) and m.get("@odata.id"):
            out.append(m["@odata.id"])
    return out


async def identify_vendor_with_creds(
    host: str,
    timeout: float,
    creds: list[tuple[str, str]],
    port: int = 443,
) -> Optional[dict[str, Any]]:
    """用默认凭据登录后识别厂商与机型（未认证指纹拿不到厂商信息时的补充手段）。

    浪潮老版本（NF5280M5 等）的未认证 /redfish/v1/ 不含 Vendor/Product 字段，
    只有带凭据读取 Systems/<id> 才能拿到 Manufacturer=inspur / Model=NF5280M5。

    返回 {vendor, vendor_text, product, username, model, serial} 或 None（全部凭据失败）。
    """
    scheme = "http" if port == 80 else "https"
    base = f"{scheme}://{host}:{port}"

    for username, password in creds:
        if not username:
            continue
        try:
            async with httpx.AsyncClient(
                base_url=base, auth=(username, password), verify=False,
                timeout=timeout, trust_env=False, headers={"Accept": "application/json"},
            ) as client:
                # 1) 服务根：认证后部分固件才暴露 Vendor/Product
                root = await client.get("/redfish/v1/")
                if root.status_code != 200:
                    continue
                try:
                    root_data = root.json()
                except Exception:  # noqa: BLE001
                    continue

                oem_public = (root_data.get("Oem") or {}).get("Public") \
                    if isinstance(root_data.get("Oem"), dict) else None
                vendor_text = root_data.get("Vendor") or (oem_public or {}).get("Manufacturer") or ""
                product_text = root_data.get("Product") or (oem_public or {}).get("Model") or ""
                vendor = match_vendor(vendor_text, product_text)

                # 2) ComputerSystem：读取 Manufacturer / Model / SerialNumber
                model = serial = ""
                sys_vendor = ""
                try:
                    systems_url = (root_data.get("Systems") or {}).get("@odata.id") or "/redfish/v1/Systems"
                    coll = await client.get(systems_url)
                    if coll.status_code == 200:
                        ids = _members(coll.json())
                        if ids:
                            sys_resp = await client.get(ids[0])
                            if sys_resp.status_code == 200:
                                sysd = sys_resp.json()
                                model = str(sysd.get("Model") or sysd.get("Name") or "")
                                serial = str(sysd.get("SerialNumber") or "")
                                sys_vendor = str(sysd.get("Manufacturer") or "")
                except Exception:  # noqa: BLE001 - 子资源失败不影响厂商判定
                    pass

                # 综合判定：System.Manufacturer 优先（最可靠），其次服务根指纹
                final = match_vendor(sys_vendor, model)
                if final == "generic":
                    final = vendor
                if final == "generic":
                    final = match_vendor(model, sys_vendor)

                return {
                    "vendor": final,
                    "vendor_text": (sys_vendor or str(vendor_text)).strip(),
                    "product": (model or str(product_text)).strip(),
                    "username": username,
                    "model": model,
                    "serial": serial,
                }
        except Exception:  # noqa: BLE001 - 该组凭据失败，尝试下一组
            continue
    return None
