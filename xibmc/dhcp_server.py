"""独立 DHCP 服务管理，与 PXE 服务隔离配置、租约和生命周期。"""

from __future__ import annotations

import ipaddress
import json
import re
import threading
import time
from typing import Any

from . import config, storage
from .pxe_local.dhcp import DHCPService, LeaseStore

SET_ENABLED = "dhcp_server.enabled"
SET_BIND_IP = "dhcp_server.bind_ip"
SET_PORT = "dhcp_server.port"
SET_POOL_START = "dhcp_server.pool_start"
SET_POOL_END = "dhcp_server.pool_end"
SET_SUBNET = "dhcp_server.subnet_mask"
SET_ROUTER = "dhcp_server.router"
SET_DNS = "dhcp_server.dns"
SET_DOMAIN = "dhcp_server.domain_name"
SET_NTP = "dhcp_server.ntp_servers"
SET_LEASE = "dhcp_server.lease_seconds"
SET_STATIC = "dhcp_server.static_bindings"
SET_STATE = "dhcp_server.lease_state"
SET_BOOT_FILE = "dhcp_server.boot_file"
SET_NEXT_SERVER = "dhcp_server.next_server"
SET_PXE_ONLY = "dhcp_server.pxe_only"
SET_OPT43 = "dhcp_server.opt43"
SET_PXE_OPTS = "dhcp_server.pxe_opts"

_DEFAULTS = {
    SET_PORT: "67",
    SET_SUBNET: "255.255.255.0",
    SET_LEASE: "43200",
    SET_DOMAIN: "",
    SET_DNS: "",
    SET_NTP: "",
    SET_ROUTER: "",
}

_LOCK = threading.RLock()
_MANAGER: "DhcpServerManager | None" = None


def _get(key: str) -> str:
    return storage.get_setting(key, "") or _DEFAULTS.get(key, "")


def _ip(value: str, field: str) -> str:
    try:
        address = ipaddress.ip_address(str(value or "").strip())
    except ValueError as exc:
        raise ValueError(f"{field} 不是合法 IPv4 地址") from exc
    if address.version != 4 or str(address) == "0.0.0.0":
        raise ValueError(f"{field} 必须是具体 IPv4 地址")
    return str(address)


def _ip_list(value: Any) -> list[str]:
    if isinstance(value, list):
        items = value
    else:
        items = str(value or "").replace(";", ",").split(",")
    return [_ip(item, "IP 地址") for item in items if str(item).strip()]


def validate_config(data: dict[str, Any]) -> dict[str, Any]:
    bind_ip = _ip(data.get("bind_ip") or "", "监听网卡 IP")
    port = int(data.get("port") or 67)
    if not 1 <= port <= 65535:
        raise ValueError("DHCP 端口必须在 1-65535 之间")
    subnet = _ip(data.get("subnet_mask") or "255.255.255.0", "子网掩码")
    network = ipaddress.ip_network(f"{bind_ip}/{subnet}", strict=False)
    pool_start = _ip(data.get("pool_start") or "", "地址池起始")
    pool_end = _ip(data.get("pool_end") or "", "地址池结束")
    if ipaddress.ip_address(pool_start) not in network or ipaddress.ip_address(pool_end) not in network:
        raise ValueError("地址池必须位于监听网卡所在子网")
    if int(ipaddress.ip_address(pool_start)) > int(ipaddress.ip_address(pool_end)):
        raise ValueError("地址池起始不能大于结束地址")
    if int(ipaddress.ip_address(pool_end)) - int(ipaddress.ip_address(pool_start)) > 4095:
        raise ValueError("单个地址池最多支持 4096 个地址")
    if pool_start in {bind_ip, str(network.network_address), str(network.broadcast_address)} or \
            pool_end in {bind_ip, str(network.network_address), str(network.broadcast_address)}:
        raise ValueError("地址池不能包含网络地址、广播地址或 DHCP 服务器地址")
    router = _ip(data["router"], "网关") if data.get("router") else ""
    lease = int(data.get("lease_seconds") or 43200)
    if not 60 <= lease <= 604800:
        raise ValueError("租约时间必须在 60-604800 秒之间")
    return {
        "bind_ip": bind_ip,
        "port": port,
        "pool_start": pool_start,
        "pool_end": pool_end,
        "subnet_mask": subnet,
        "router": router,
        "dns_servers": _ip_list(data.get("dns_servers")),
        "domain_name": str(data.get("domain_name") or "").strip()[:255],
        "ntp_servers": _ip_list(data.get("ntp_servers")),
        "lease_seconds": lease,
    }


def validate_static_bindings(bindings: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    used: set[str] = set()
    for raw_mac, raw_ip in (bindings or {}).items():
        mac = str(raw_mac or "").strip().lower().replace("-", ":")
        if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
            raise ValueError(f"MAC 地址格式不正确：{raw_mac}")
        ip = _ip(raw_ip, "绑定 IP")
        if ip in used:
            raise ValueError(f"绑定 IP 重复：{ip}")
        used.add(ip)
        out[mac] = ip
    return out


class DhcpServerManager:
    def __init__(self) -> None:
        self.service: DHCPService | None = None
        self.lease: LeaseStore | None = None
        self.started_at = 0.0
        self._logs: list[dict[str, Any]] = []

    @property
    def running(self) -> bool:
        return bool(self.service and self.service.running)

    def _log(self, level: str, message: str) -> None:
        self._logs.append({"time": time.time(), "level": level, "message": message})
        if len(self._logs) > 1000:
            del self._logs[:200]

    def logs(self, limit: int = 200) -> list[dict[str, Any]]:
        return self._logs[-max(1, min(limit, 1000)):]

    def config(self) -> dict[str, Any]:
        bind_ip = _get(SET_BIND_IP) or config._detect_lan_ip()
        if not bind_ip or bind_ip == "0.0.0.0":
            bind_ip = "127.0.0.1"
        network = ipaddress.ip_network(f"{bind_ip}/{_get(SET_SUBNET) or '255.255.255.0'}", strict=False)
        try:
            static_bindings = json.loads(_get(SET_STATIC) or "{}")
            if not isinstance(static_bindings, dict):
                static_bindings = {}
        except (ValueError, TypeError, json.JSONDecodeError):
            static_bindings = {}
        return {
            "enabled": _get(SET_ENABLED) == "1",
            "bind_ip": bind_ip,
            "port": int(_get(SET_PORT) or 67),
            "pool_start": _get(SET_POOL_START) or str(network.network_address + 200),
            "pool_end": _get(SET_POOL_END) or str(network.network_address + 250),
            "subnet_mask": _get(SET_SUBNET) or "255.255.255.0",
            "router": _get(SET_ROUTER),
            "dns_servers": _ip_list(_get(SET_DNS)),
            "domain_name": _get(SET_DOMAIN),
            "ntp_servers": _ip_list(_get(SET_NTP)),
            "lease_seconds": int(_get(SET_LEASE) or 43200),
            "static_bindings": static_bindings,
            "boot_file": _get(SET_BOOT_FILE),
            "next_server": _get(SET_NEXT_SERVER),
            "pxe_only": _get(SET_PXE_ONLY) == "1",
            "opt43": _get(SET_OPT43) or "off",
            "pxe_opts": _get(SET_PXE_OPTS) or "off",
        }

    def save_config(self, data: dict[str, Any]) -> dict[str, Any]:
        current = self.config()
        merged = {**current, **data}
        cleaned = validate_config(merged)
        for key, value in (
            (SET_BIND_IP, cleaned["bind_ip"]),
            (SET_PORT, cleaned["port"]),
            (SET_POOL_START, cleaned["pool_start"]),
            (SET_POOL_END, cleaned["pool_end"]),
            (SET_SUBNET, cleaned["subnet_mask"]),
            (SET_ROUTER, cleaned["router"]),
            (SET_DNS, ",".join(cleaned["dns_servers"])),
            (SET_DOMAIN, cleaned["domain_name"]),
            (SET_NTP, ",".join(cleaned["ntp_servers"])),
            (SET_LEASE, cleaned["lease_seconds"]),
            (SET_BOOT_FILE, str(merged.get("boot_file") or "")),
            (SET_NEXT_SERVER, _ip(merged["next_server"], "下一服务器") if merged.get("next_server") else ""),
            (SET_PXE_ONLY, "1" if merged.get("pxe_only") else "0"),
            (SET_OPT43, str(merged.get("opt43") or "off")),
            (SET_PXE_OPTS, str(merged.get("pxe_opts") or "off")),
        ):
            storage.set_setting(key, str(value))
        return {**cleaned, "needs_restart": self.running}

    def static_bindings(self) -> dict[str, str]:
        try:
            return validate_static_bindings(json.loads(_get(SET_STATIC) or "{}"))
        except (ValueError, TypeError, json.JSONDecodeError):
            return {}

    def save_static_bindings(self, bindings: dict[str, str]) -> dict[str, str]:
        cleaned = validate_static_bindings(bindings)
        storage.set_setting(SET_STATIC, json.dumps(cleaned, ensure_ascii=False))
        if self.lease:
            for mac in list(self.lease.static_map()):
                if mac not in cleaned:
                    self.lease.remove_static(mac)
            for mac, ip in cleaned.items():
                self.lease.set_static(mac, ip)
        return cleaned

    def leases(self) -> list[dict[str, Any]]:
        if not self.lease:
            try:
                state = json.loads(_get(SET_STATE) or "{}")
                return state.get("leases") or []
            except (ValueError, TypeError, json.JSONDecodeError):
                return []
        return self.lease.snapshot()

    def _persist(self, state: dict[str, Any]) -> None:
        storage.set_setting(SET_STATE, json.dumps(state, ensure_ascii=False))

    def pxe_conflict(self, bind_ip: str) -> str:
        from .pxe_local import backend

        try:
            manager = backend.select_backend()
            if manager.running:
                cfg = manager.config()
                if str(cfg.get("nic_ip") or "") == bind_ip:
                    return f"PXE 服务正在 {bind_ip} 上运行，独立 DHCP 不能使用同一网卡"
        except Exception:
            pass
        return ""

    def start(self) -> dict[str, Any]:
        if self.running:
            return {"ok": True, "message": "DHCP 服务已在运行"}
        cfg = validate_config(self.config())
        conflict = self.pxe_conflict(cfg["bind_ip"])
        if conflict:
            return {"ok": False, "message": conflict}
        try:
            state = json.loads(_get(SET_STATE) or "{}")
        except (ValueError, TypeError, json.JSONDecodeError):
            state = {}
        lease = LeaseStore(
            cfg["pool_start"], cfg["pool_end"], cfg["subnet_mask"],
            lease_seconds=cfg["lease_seconds"], persist=self._persist,
        )
        lease.load(state.get("leases") or [], self.static_bindings())
        service = DHCPService(
            bind_ip=cfg["bind_ip"], port=cfg["port"], mode="dhcp",
            router=cfg["router"], dns_servers=cfg["dns_servers"],
            subnet_mask=cfg["subnet_mask"], lease=lease,
            domain_name=cfg["domain_name"], ntp_servers=cfg["ntp_servers"],
            boot_files={arch: cfg["boot_file"] for arch in ("bios", "efi32", "efi64", "efiarm32", "efiarm64")} if cfg["boot_file"] else {},
            server_ip=cfg["next_server"] or cfg["bind_ip"],
            pxe_only=cfg["pxe_only"], opt43=cfg["opt43"], pxe_opts=cfg["pxe_opts"],
            extra_ports=[], log=self._log,
        )
        ok, error = service.start()
        if not ok:
            return {"ok": False, "message": error}
        self.service = service
        self.lease = lease
        self.started_at = time.time()
        storage.set_setting(SET_ENABLED, "1")
        return {"ok": True, "message": f"DHCP 已启动：{cfg['bind_ip']}:{cfg['port']}"}

    def stop(self) -> dict[str, Any]:
        if self.lease:
            self.lease.flush()
        if self.service:
            self.service.stop()
        self.service = None
        self.lease = None
        storage.set_setting(SET_ENABLED, "0")
        return {"ok": True, "message": "DHCP 服务已停止"}

    def restart(self) -> dict[str, Any]:
        self.stop()
        return self.start()

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "started_at": self.started_at or None,
            "stats": self.service.stats if self.service else {},
            "error": self.service.last_error if self.service else "",
            "lease_count": len(self.leases()),
            "config": self.config(),
        }


def manager() -> DhcpServerManager:
    global _MANAGER
    with _LOCK:
        if _MANAGER is None:
            _MANAGER = DhcpServerManager()
        return _MANAGER
