"""本机网卡枚举：供 iBMC 扫描默认取「本机同网段」。

只保留启用中、非回环、非链路本地的 IPv4 地址，并标记是否虚拟网卡，
便于前端下拉只列物理网卡。
"""

from __future__ import annotations

import ipaddress
import os
import socket
import struct
import subprocess
import threading
import time
from typing import Any

# 虚拟网卡名称关键字（Windows/Linux 常见虚拟机、隧道、回环适配器）
_VIRTUAL_NIC_KEYWORDS = (
    "vmware", "vmnet", "virtualbox", "vbox", "hyper-v", "vethernet",
    "loopback", "tap", "tun", "bluetooth", "wsl", "docker", "virtual",
    "vpn", "zerotier", "tailscale", "meta",
)

_LOOPBACK = ipaddress.ip_network("127.0.0.0/8")
_LINK_LOCAL = ipaddress.ip_network("169.254.0.0/16")


def is_virtual_nic(name: str) -> bool:
    """按名称关键字判断是否为虚拟网卡（物理网卡返回 False）。"""
    low = name.lower()
    return any(k in low for k in _VIRTUAL_NIC_KEYWORDS)


def local_nics() -> list[dict[str, Any]]:
    """枚举本机可用网卡的 IPv4 地址及所在网段。

    每项带 virtual 标记（前端据此只列物理网卡）。
    缺少 psutil 时返回空列表（前端仍可手填网段）。

    除原有字段外还带 **gateway / pool_start / pool_end**：PXE 服务配置页
    选监听网卡时要按这个网卡所在的网段推导子网掩码、网关与地址池，
    否则换一台机器、换一个网段就得手填一遍，填错的表现是"服务起来了但
    客户端拿不到地址/网关"。网关取不到时留空，由前端按 ``x.x.x.1`` 猜。
    """
    try:
        import psutil
    except Exception:  # noqa: BLE001 - 可选依赖缺失时降级
        return []

    gateways = default_gateways()
    stats = psutil.net_if_stats()
    out: list[dict[str, Any]] = []
    for name, addrs in psutil.net_if_addrs().items():
        st = stats.get(name)
        if st is not None and not st.isup:
            continue
        for a in addrs:
            if a.family != socket.AF_INET or not a.netmask:
                continue
            try:
                ip = ipaddress.ip_address(a.address)
                net = ipaddress.ip_network(f"{a.address}/{a.netmask}", strict=False)
            except ValueError:
                continue
            if ip.is_loopback or ip in _LOOPBACK or ip in _LINK_LOCAL:
                continue
            start, end = suggest_pool(net, str(ip))
            out.append({
                "name": name,
                "ip": str(ip),
                "netmask": a.netmask,
                "cidr": str(net),
                "prefix": net.prefixlen,
                "virtual": is_virtual_nic(name),
                "gateway": gateways.get(name, ""),
                "pool_start": start,
                "pool_end": end,
            })
    return out


def suggest_pool(net: ipaddress.IPv4Network, own_ip: str = "") -> tuple[str, str]:
    """给一个网段建议 DHCP 地址池起止地址。

    规则（可预测、跨网段一致）：

    - 可用地址 >= 512 个（/24 及更大）时用经典的 ``.200 ~ .250``；
    - 更小的网段放在**上半段**，避开网关常驻的 .1 与网络/广播地址；
    - 起止都不等于本机 IP（把自己圈进池子里会立刻撞车）。

    返回 (start, end)；网段小到放不下两个地址时两者相同。
    """
    try:
        total = net.num_addresses
        broadcast = net.broadcast_address
        first = net.network_address
    except (AttributeError, ValueError):       # pragma: no cover - 调用方已保证
        return "", ""

    if total >= 256:
        lo_off, hi_off = 200, 250
    else:
        lo_off = max(1, total // 2)
        hi_off = min(total - 2, lo_off + 50)
    if hi_off < lo_off:
        hi_off = lo_off

    def at(offset: int) -> int:
        return int(first) + offset

    lo = at(lo_off)
    hi = at(hi_off)
    # 收尾校验：必须落在 (网络地址, 广播地址) 开区间内
    lo = max(lo, int(first) + 1)
    hi = min(hi, int(broadcast) - 1)
    if hi < lo:
        hi = lo
    own = int(ipaddress.ip_address(own_ip)) if own_ip else -1
    if lo <= own <= hi:                        # 本机 IP 落在建议区间内：整段下移
        shift = own - lo + 1
        lo, hi = lo + shift, hi + shift
        hi = min(hi, int(broadcast) - 1)
    return str(ipaddress.ip_address(lo)), str(ipaddress.ip_address(hi))


# ------------------------- 默认网关探测 -------------------------

# 网关探测要跑外部命令（netsh / 读 /proc），缓存几秒足够：
# 页面加载时只问一次，没必要每次请求都起一个进程。
_GATEWAY_CACHE: dict[str, Any] = {"at": 0.0, "data": {}}
_GATEWAY_TTL = 5.0
_GATEWAY_LOCK = threading.Lock()


def default_gateways() -> dict[str, str]:
    """返回 {网卡名: 该网卡的默认网关 IP}，取不到时该项缺失。

    Windows 走 ``netsh``，Linux 读 ``/proc/net/route``，其余平台返回空表。
    任何一步失败都只影响"网关自动填充"，不影响网卡枚举本身。
    """
    now = time.monotonic()
    with _GATEWAY_LOCK:
        if now - _GATEWAY_CACHE["at"] < _GATEWAY_TTL:
            return dict(_GATEWAY_CACHE["data"])
    try:
        data = _gateways_linux() if os.name == "posix" else _gateways_windows()
    except Exception:  # noqa: BLE001 - 探测失败不应影响网卡列表
        data = {}
    with _GATEWAY_LOCK:
        _GATEWAY_CACHE.update({"at": time.monotonic(), "data": data})
    return dict(data)


def _gateways_linux() -> dict[str, str]:
    """解析 /proc/net/route：Destination 为 0 的行即默认路由。

    网关字段是小端十六进制，例如 ``0101A8C0`` → ``192.168.1.1``。
    """
    out: dict[str, str] = {}
    with open("/proc/net/route", "r", encoding="utf-8", errors="replace") as fh:
        next(fh, None)                          # 表头
        for line in fh:
            parts = line.split()
            if len(parts) < 3 or parts[1] != "00000000":
                continue
            try:
                raw = int(parts[2], 16)
                gw = ipaddress.ip_address(
                    struct.pack("<L", raw))
            except (ValueError, struct.error):
                continue
            if gw.is_unspecified or gw.is_loopback:
                continue
            out[parts[0]] = str(gw)
    return out


def _gateways_windows() -> dict[str, str]:
    """用 netsh 取每个网卡的默认网关。

    两步：``show interfaces`` 拿 Idx→网卡名，``show route`` 拿
    ``0.0.0.0/0`` 的 NextHop 与 Idx。按列位置解析而不是按表头文字，
    中文系统的表头是本地化的，列顺序不变。
    """
    idx_to_name = _netsh_interfaces()
    if not idx_to_name:
        return {}
    out: dict[str, str] = {}
    text = _run_capture(["netsh", "interface", "ipv4", "show", "route"])
    for line in text.splitlines():
        parts = line.split()
        # 找 "前缀 Idx 网关" 三段：前缀形如 0.0.0.0/0
        for i, part in enumerate(parts):
            if "/" not in part or not _is_prefix(part):
                continue
            if i + 2 >= len(parts):
                break
            if parts[i] != "0.0.0.0/0":
                break
            idx = parts[i + 1]
            gateway = parts[i + 2]
            if not idx.isdigit() or not _is_ipv4(gateway):
                break
            name = idx_to_name.get(idx)
            if name:
                out[name] = gateway
            break
    return out


def _netsh_interfaces() -> dict[str, str]:
    """Idx → 网卡名（netsh interface ipv4 show interfaces）。"""
    text = _run_capture(["netsh", "interface", "ipv4", "show", "interfaces"])
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or not parts[0].isdigit():
            continue
        # 列顺序固定为 Idx Met MTU State Name；Name 可能含空格
        out[parts[0]] = " ".join(parts[4:])
    return out


def _run_capture(cmd: list[str]) -> str:
    """跑一条命令并返回 stdout；失败返回空串（不抛异常）。"""
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout or ""


def _is_prefix(text: str) -> bool:
    try:
        ipaddress.ip_network(text, strict=False)
    except ValueError:
        return False
    return "/" in text


def _is_ipv4(text: str) -> bool:
    try:
        return ipaddress.ip_address(text).version == 4
    except ValueError:
        return False
