"""适配器注册表：vendor 字符串 → 适配器类。

新增厂商只需在 ADAPTERS 里加一行。
"""

from __future__ import annotations

from typing import Any

from .adapters.base import BmcAdapter
from .adapters.ipmi import IpmiAdapter
from .adapters.mock import MockAdapter
from .adapters.redfish import RedfishAdapter
from .adapters.vendors import HuaweiAdapter, InspurAdapter, XfusionAdapter
from . import credentials

ADAPTERS: dict[str, type[BmcAdapter]] = {
    "mock": MockAdapter,
    "generic": RedfishAdapter,
    "ipmi": IpmiAdapter,
    "huawei": HuaweiAdapter,
    "inspur": InspurAdapter,
    "xfusion": XfusionAdapter,
    "lenovo": RedfishAdapter,
    "h3c": RedfishAdapter,
    "dell": RedfishAdapter,
}


def default_creds(vendor: str) -> tuple[str, str]:
    """返回厂商默认带外账号密码。

    优先使用用户在「默认密码配置」中保存的值，未配置时回退到内置出厂默认
    （浪潮 admin/admin，超聚变与华为 Administrator/Admin@9000）。
    """
    return credentials.creds_for(vendor)


def build(record: dict[str, Any], password: str = "") -> BmcAdapter:
    """按 vendor 构造适配器；未知厂商回退到通用 Redfish。

    当记录中未保存用户名/密码时，按厂商默认凭据兜底（含用户自定义默认值），
    避免在数据库中持久化明文密码。
    """
    vendor = record.get("vendor", "")
    username, resolved_pw = credentials.resolve(record, password)
    if username:
        record = {**record, "username": username}
    cls = ADAPTERS.get(vendor, RedfishAdapter)
    return cls(record, resolved_pw)


def capabilities_for(vendor: str) -> list[str]:
    cls = ADAPTERS.get(vendor)
    return list(cls.capabilities) if cls else []


def vendor_matrix() -> dict[str, dict[str, Any]]:
    """供 API 暴露：厂商 → 能力 + 备注。"""
    return {
        name: {
            "capabilities": list(cls.capabilities),
            "note": getattr(cls, "note", ""),
        }
        for name, cls in ADAPTERS.items()
    }
