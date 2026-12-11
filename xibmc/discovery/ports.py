"""厂商默认端口表：扫描时按厂商选择要探测的端口。"""

from __future__ import annotations

# [Redfish/HTTPS, IPMI over LAN]
VENDOR_PORTS: dict[str, list[int]] = {
    "huawei": [443, 623],
    "inspur": [443, 623],
    "xfusion": [443, 623],
    "generic": [443],
    "ipmi": [623],
    "mock": [443],
}


def vendor_ports(vendor: str) -> list[int]:
    """返回厂商默认扫描端口；未知厂商回退到通用 Redfish 端口。"""
    return VENDOR_PORTS.get(vendor, [443])
