"""本机自包含 PXE 服务编排器。

把 DHCP/ProxyDHCP、TFTP、引导菜单三层组合成一个可整体启停的服务，
并对接 x_ibmc 的配置（settings 表）与租约持久化。

与原「SSH 远程编排 dnsmasq/tftpd-hpa/apache2」方案的关系：
本模块完全在本进程内运行，不需要远端 Linux 主机，也不调用任何系统服务。
HTTP 文件分发复用 x_ibmc 自身的 FastAPI 端口（见 api/routes/local_pxe.py）。

架构整合（Phase 5）：``manager()`` 已改为后端选择器，按 settings 的
``pxe_local.backend`` 在「本机自包含」与「SSH 远程编排」之间切换，
两者共同的运维语义见 backend.py。
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .. import config, storage
# pxe.py 只提供 ISO 目录与 URL 工具，且自身只依赖 config/storage，
# 不会反向 import pxe_local，因此这里导入不构成循环
from .. import pxe as iso_svc
from . import bootfiles, eiso, image_versions, menu as menu_mod
from .dhcp import DHCPService, LeaseStore
from .tftp import TFTPService

log = logging.getLogger("xibmc.pxe_local.service")
# ------------------------- settings key -------------------------
SET_ENABLED = "pxe_local.enabled"
SET_MODE = "pxe_local.mode"              # proxy | dhcp
SET_NIC_IP = "pxe_local.nic_ip"          # 监听网卡 IP（不用 0.0.0.0）
SET_DHCP_PORT = "pxe_local.dhcp_port"
SET_TFTP_PORT = "pxe_local.tftp_port"
SET_POOL_START = "pxe_local.pool_start"
SET_POOL_END = "pxe_local.pool_end"
SET_SUBNET = "pxe_local.subnet_mask"
SET_ROUTER = "pxe_local.router"
SET_DNS = "pxe_local.dns"
SET_LEASE = "pxe_local.lease_seconds"
SET_MENU_CUSTOM = "pxe_local.menu_custom"
SET_DEFAULT_ISO = "pxe_local.default_iso_id"   # 默认分发镜像（装机工作台用）
# 引导菜单的镜像版本选择：os_type -> image_key（JSON）
SET_MENU_VERSIONS = "pxe_local.menu_versions"
# DHCP Option 43（PXE 厂商专有）载荷：off | mtftp | discovery。
# 默认 off：dnsmasq 的 proxy-DHCP 默认不发 Option 43，只靠
# siaddr + file + Option 66/67，这个组合在联想 ThinkSystem 上可用；
# 发 Option 43 的两种已知写法都会让严格的 UEFI PXE 栈丢弃 OFFER。
SET_OPT43 = "pxe_local.dhcp_opt43"
# 完整 DHCP 模式下是否只应答 PXE 客户端（0/1，默认 0）。
# 网段里已有别的 DHCP（家用路由器）时置 1：本服务只把地址发给要装机的
# 机器，普通手机/电脑仍由路由器分配，避免两个 DHCP 互相抢客户。
SET_PXE_ONLY = "pxe_local.dhcp_pxe_only"
# 是否在 DHCP 应答里带 Option 60/66/67（on/off，默认 off）。
# 微软 KB 259670 + KB 4491871：这三个选项会让 PXE 客户端转而寻找 4011 上的
# ProxyDHCP，而部分固件（联想 ThinkSystem）根本不查询 4011，于是卡在
# 「定位引导文件」阶段报 PXE-E18。引导服务器位置用 siaddr + file 字段表达即可。
SET_PXE_OPTS = "pxe_local.dhcp_pxe_opts"
# 菜单形态：netbootxyz（默认，netboot.xyz 风格层级菜单：架构探测 +
# 主菜单 → 发行版分组 → 条目）| classic（历史扁平菜单）。
# 引导行、应答文件、eiso 按需读两形态完全一致，只是呈现层不同。
SET_MENU_STYLE = "pxe_local.menu_style"
# 上游 netboot.xyz 菜单地址：非空时菜单里多一项 "Upstream netboot.xyz"，
# 供 live 镜像 / 工具盘 chain 过去（stock iPXE 直启不了无内核的 ISO）。
# 置空表示不提供该入口（纯内网部署的默认状态）。
SET_UPSTREAM_MENU = "pxe_local.upstream_menu_url"
# 菜单默认项：install（默认，超时直接开装第一个安装条目 = 启动即自动装机）
# | local（超时回本地磁盘，旧行为，防误重装）。
SET_MENU_DEFAULT = "pxe_local.menu_default"
# 是否为每个安装条目再生成一条「交互式安装」(manual)：内核/安装源相同但不带
# 应答文件参数，机器停在各系统自己的安装页面（Ubuntu subiquity / anaconda 图形页）。
SET_MENU_INTERACTIVE = "pxe_local.menu_interactive"
# apt 反向代理的上游镜像。PXE 客户端没有外网出口，由控制台代取——上游的
# 速率直接决定装机快慢：aliyun 实测只有 ~100KiB/s，一个 200MB+ 的包要
# 700 多秒，超过 apt 默认 120s 超时，system-install 就退 100。
SET_APT_UPSTREAM = "pxe_local.apt_upstream"
# 认不出固件类型时按哪个 arch 下发引导文件（bios/efi32/efi64/efiarm32/efiarm64）。
# 默认 efi64：联想/浪潮/超聚变等新机型几乎都是 UEFI x64；报错 arch 的机器
# （RISC-V、龙芯、或只带 vendor class Arch 字段的老固件）按它兜底比按 BIOS
# 更可能继续引导。纯 BIOS 的老机器会把 arch=0 说清楚，不受这个默认值影响。
SET_ARCH_DEFAULT = "pxe_local.dhcp_arch_default"

# 运行时目录（项目内，跨平台，不依赖 /var/lib/tftpboot）
TFTP_ROOT = config.DATA_DIR / "pxe" / "tftpboot"
# IMAGES_ROOT / UNATTENDED_ROOT 由 image_versions 与下方定义，
# 其中 IMAGES_ROOT 与镜像版本体系共用同一份定义，避免两处漂移
IMAGES_ROOT = image_versions.IMAGES_ROOT
UNATTENDED_ROOT = config.DATA_DIR / "pxe" / "unattended"


def _unattended_names() -> list[str]:
    """无人值守目录下的文件名清单（菜单猜应答文件名用）。"""
    if not UNATTENDED_ROOT.is_dir():
        return []
    try:
        return [p.name for p in UNATTENDED_ROOT.iterdir() if p.is_file()]
    except OSError:
        return []

_DEFAULTS = {
    SET_MODE: "proxy",
    SET_DHCP_PORT: "67",
    SET_TFTP_PORT: "69",
    SET_POOL_START: "192.168.10.200",
    SET_POOL_END: "192.168.10.250",
    SET_SUBNET: "255.255.255.0",
    SET_ROUTER: "192.168.10.1",
    SET_DNS: "8.8.8.8,8.8.4.4",
    SET_LEASE: str(12 * 3600),
    SET_OPT43: "off",
    SET_MENU_STYLE: "netbootxyz",
    SET_UPSTREAM_MENU: "",
    SET_PXE_ONLY: "0",
    SET_PXE_OPTS: "off",
    SET_ARCH_DEFAULT: "efi64",
    SET_MENU_DEFAULT: "install",
    SET_MENU_INTERACTIVE: "1",
}

# 完整 DHCP 模式下的默认监听端口；ProxyDHCP 用 4011（非特权，不冲突）
_PROXY_PORT = 4011


def _get(key: str) -> str:
    val = storage.get_setting(key, "")
    return val if val else _DEFAULTS.get(key, "")


def ensure_dirs() -> None:
    for d in (TFTP_ROOT, IMAGES_ROOT, UNATTENDED_ROOT):
        d.mkdir(parents=True, exist_ok=True)


def _url_host(url: str) -> str:
    """取出 URL 的主机部分；解析失败返回空串。"""
    from urllib.parse import urlsplit
    try:
        return (urlsplit(url).hostname or "").strip()
    except ValueError:
        return ""


def resolve_media_base_url(nic_ip: str) -> tuple[str, str]:
    """决定本机 PXE 对客户端公布的 HTTP 根地址。

    返回 (media_base_url, warning)。

    注意 config.MEDIA_BASE_URL 原本是给「BMC 访问本机 ISO 服务」用的（虚拟媒体挂载），
    与本机 PXE 的分发地址是两个用途。若它的主机与 PXE 实际监听网卡不一致，
    直接沿用会让菜单里的内核/initrd URL 指向一台不提供这些文件的地址，
    客户端会在下载内核时失败。此处只在两者一致时才沿用配置值，
    否则回退到监听网卡地址并给出告警，让页面上能直接看到原因。
    """
    port = config.PORT
    fallback = f"http://{nic_ip}:{port}"
    configured = (config.MEDIA_BASE_URL or "").strip().rstrip("/")
    if not configured:
        return fallback, ""

    cfg_host = _url_host(configured)
    if not nic_ip or cfg_host == nic_ip:
        return configured, ""

    warning = (f"配置的 XIBMC_MEDIA_BASE_URL（{configured}）与 PXE 监听网卡（{nic_ip}）"
               f"不一致，已改用 {fallback} 对客户端公布菜单与镜像地址；"
               f"如确需固定地址，请更新 .env 中的该项或在页面指定网卡 IP")
    return fallback, warning


def resolve_media_base_url_for_client(client_ip: str, nic_ip: str = "") -> tuple[str, str]:
    """根据目标客户端 IP 动态决定 PXE 菜单中公布的 HTTP 根地址。

    与 resolve_media_base_url 的区别：
    - resolve_media_base_url(nic_ip)：基于**监听网卡 IP**，所有客户端共用同一个地址；
    - resolve_media_base_url_for_client(client_ip)：基于**目标客户端 IP**，
      选择与客户端同网段的本地 IP，确保多网卡环境下菜单内嵌的 URL 对每个客户端都可达。

    优先级：
    1. 若显式配置了 config.MEDIA_BASE_URL，且其地址能被客户端访问到，则沿用；
    2. 客户端与监听网卡 nic_ip 同网段 → nic_ip（PXE 客户端就是从该网卡
       拿到租约的，该规则优先于 OS 路由探测，原因见下方注释）；
    3. 否则根据 client_ip 选择最合适的本机 IP；
    4. 兜底到 nic_ip。
    """
    from ..orchestrator import _select_source_ip

    port = config.PORT
    configured = (config.MEDIA_BASE_URL or "").strip().rstrip("/")

    # 优先：若用户显式配置了 MEDIA_BASE_URL，且与客户端同网段，则沿用
    if configured:
        cfg_host = _url_host(configured)
        if cfg_host:
            try:
                import ipaddress
                client = ipaddress.ip_address(client_ip)
                cfg_addr = ipaddress.ip_address(cfg_host)
                # 检查配置地址是否与客户端在同一个 /24 网段
                client_net = ipaddress.ip_network(f"{client_ip}/24", strict=False)
                if cfg_addr in client_net:
                    return configured, ""
            except Exception:
                pass

    # 监听网卡优先于 OS 路由探测：PXE 客户端是从 nic_ip 拿到租约的，必然
    # 在 nic_ip 所在网段，该网段内的客户端一律公布 nic_ip。多网卡机器上
    # _select_source_ip 按本机路由表选源 IP，可能落到桌面网卡 / VPN /
    # 隧道网卡——那个地址对 PXE 网段不可达，应答文件里的 apt 代理与
    # install-done 回呼会连不动（curtin system-install 退 100、装机
    # 完成状态不回传），现场表现就是无人值守装到一半失败。
    if nic_ip and client_ip:
        try:
            import ipaddress
            client = ipaddress.ip_address(client_ip)
            nic_addr = ipaddress.ip_address(nic_ip)
            if client.version == 4 and nic_addr.version == 4 and client in \
                    ipaddress.ip_network(f"{nic_ip}/24", strict=False):
                return f"http://{nic_ip}:{port}", ""
        except Exception:
            pass

    # 动态选择与客户端最合适的源 IP
    src_ip = _select_source_ip(client_ip)
    if src_ip and src_ip != "0.0.0.0":
        return f"http://{src_ip}:{port}", ""

    # 兜底
    if not nic_ip:
        nic_ip = _detect_nic_ip()
    return f"http://{nic_ip}:{port}", ""


def _arch_default() -> str:
    """读取「认不出固件类型时的兜底 arch」，非法值回落 efi64。

    单独一个函数是因为保存时也会用到同一套校验，避免两处漂移。
    """
    want = (_get(SET_ARCH_DEFAULT) or "efi64").strip().lower()
    return want if want in bootfiles.ARCH_BOOT_FILES else "efi64"


def get_config() -> dict[str, Any]:
    """读取本机 PXE 服务配置（settings 优先，回退默认值）。"""
    ensure_dirs()
    dns = [d.strip() for d in _get(SET_DNS).split(",") if d.strip()]
    mode = _get(SET_MODE) or "proxy"
    # ProxyDHCP 固定用 4011，避免与系统/Hyper-V 占用的 67 冲突
    dhcp_port = _PROXY_PORT if mode == "proxy" else int(_get(SET_DHCP_PORT) or 67)
    # 监听网卡 IP：客户端要经这个地址回来取引导文件与菜单，
    # 因此必须与 DHCP 绑定地址一致，不能用「自动探测到的任意网卡」。
    # 多网卡机器（WiFi + 虚拟机网卡 + 隧道）上探测结果往往不是部署网段。
    nic_ip = _get(SET_NIC_IP) or _detect_nic_ip()
    media_base_url, media_warning = resolve_media_base_url(nic_ip)
    return {
        "enabled": _get(SET_ENABLED) == "1",
        "mode": mode,
        "nic_ip": nic_ip,
        "dhcp_port": dhcp_port,
        "tftp_port": int(_get(SET_TFTP_PORT) or 69),
        "pool_start": _get(SET_POOL_START),
        "pool_end": _get(SET_POOL_END),
        "subnet_mask": _get(SET_SUBNET),
        "router": _get(SET_ROUTER),
        "dns_servers": dns,
        "lease_seconds": int(_get(SET_LEASE) or 12 * 3600),
        "tftp_root": str(TFTP_ROOT),
        "images_root": str(IMAGES_ROOT),
        "unattended_root": str(UNATTENDED_ROOT),
        "media_base_url": media_base_url,
        "media_url_warning": media_warning,
        "default_iso_id": _get(SET_DEFAULT_ISO),
        "dhcp_opt43": (_get(SET_OPT43) or "off").strip().lower(),
        "dhcp_pxe_only": _get(SET_PXE_ONLY) == "1",
        "dhcp_pxe_opts": (_get(SET_PXE_OPTS) or "off").strip().lower(),
        "menu_style": (_get(SET_MENU_STYLE) or "netbootxyz").strip().lower(),
        "upstream_menu_url": (_get(SET_UPSTREAM_MENU) or "").strip(),
        "apt_upstream": (_get(SET_APT_UPSTREAM).strip()
                         or "http://mirrors.cloud.tencent.com/ubuntu"),
        "dhcp_arch_default": _arch_default(),
        "menu_versions": get_menu_versions(),
    }


def get_menu_versions() -> dict[str, str]:
    """读取引导菜单的镜像版本选择（os_type -> image_key）。

    设置里存 JSON；读失败或内容非法时返回空 dict（= 全部按自动/最新）。
    """
    raw = _get(SET_MENU_VERSIONS)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if k and v}

def save_config(data: dict[str, Any]) -> dict[str, Any]:
    mapping = {
        "enabled": SET_ENABLED, "mode": SET_MODE, "nic_ip": SET_NIC_IP,
        "dhcp_port": SET_DHCP_PORT, "tftp_port": SET_TFTP_PORT,
        "pool_start": SET_POOL_START, "pool_end": SET_POOL_END,
        "subnet_mask": SET_SUBNET, "router": SET_ROUTER,
        "lease_seconds": SET_LEASE, "menu_custom": SET_MENU_CUSTOM,
        "default_iso_id": SET_DEFAULT_ISO, "dhcp_opt43": SET_OPT43,
        "dhcp_pxe_only": SET_PXE_ONLY, "dhcp_pxe_opts": SET_PXE_OPTS,
        "dhcp_arch_default": SET_ARCH_DEFAULT,
        "apt_upstream": SET_APT_UPSTREAM,
        "menu_default": SET_MENU_DEFAULT,
        "menu_interactive": SET_MENU_INTERACTIVE,
        "menu_style": SET_MENU_STYLE,
        "upstream_menu_url": SET_UPSTREAM_MENU,
        "pe_rootpass": "pxe_local.pe_rootpass",
    }
    for field, key in mapping.items():
        if field in data and data[field] is not None:
            val = data[field]
            if field in ("enabled",):
                val = "1" if val in (True, 1, "1", "true", "True") else "0"
            storage.set_setting(key, str(val))
    # 菜单样式与默认项只接受白名单值，写错时回落默认，避免菜单渲染出
    # 不存在的默认项导致客户端卡在 choose
    if data.get("menu_interactive") is not None:
        val = "1" if data["menu_interactive"] in (True, 1, "1", "true", "True", "on") else "0"
        storage.set_setting(SET_MENU_INTERACTIVE, val)
    if data.get("menu_default") is not None:
        want = str(data.get("menu_default") or "").strip().lower()
        if want not in ("install", "local"):
            storage.set_setting(SET_MENU_DEFAULT, "install")
    if data.get("menu_style") is not None:
        want = str(data.get("menu_style") or "").strip().lower()
        if want not in ("netbootxyz", "classic"):
            storage.set_setting(SET_MENU_STYLE, "netbootxyz")
    # 兜底 arch 只接受已知 arch 键：写错值会在识别失败时把引导文件下发成
    # 另一个架构，机器照样导不动，不如保存时就拦下来回落到默认值。
    if data.get("dhcp_arch_default") is not None:
        want = str(data.get("dhcp_arch_default") or "").strip().lower()
        if want not in bootfiles.ARCH_BOOT_FILES:
            storage.set_setting(SET_ARCH_DEFAULT, "efi64")
    # 镜像版本选择：JSON dict 原样存；空 dict 表示全部恢复"自动（最新）"
    if "menu_versions" in data and data["menu_versions"] is not None:
        versions = data["menu_versions"]
        if not isinstance(versions, dict):
            versions = {}
        storage.set_setting(
            SET_MENU_VERSIONS,
            json.dumps({str(k): str(v) for k, v in versions.items() if k and v},
                       ensure_ascii=False),
        )
    if "dns_servers" in data and data["dns_servers"] is not None:
        dns = data["dns_servers"]
        if isinstance(dns, list):
            dns = ",".join(str(d).strip() for d in dns if str(d).strip())
        storage.set_setting(SET_DNS, str(dns))
    return get_config()


def _detect_nic_ip() -> str:
    """探测本机在部署网段中的可达 IP（优先物理网卡）。"""
    try:
        from ..discovery import nics
        candidates = nics.local_nics()
    except Exception:  # noqa: BLE001 - psutil 缺失时降级
        candidates = []
    # 优先物理网卡，其次任意非回环
    for want_virtual in (False, True):
        for nic in candidates:
            if nic.get("virtual", False) == want_virtual:
                return nic["ip"]
    if candidates:
        return candidates[0]["ip"]
    try:
        # 兜底：连一个外部地址看走哪张网卡（不真正发包）
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("192.168.10.1", 53))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "0.0.0.0"


# ------------------------- 租约持久化 -------------------------

def _load_leases() -> list[dict[str, Any]]:
    try:
        return storage.list_pxe_leases()
    except Exception:  # noqa: BLE001
        return []


def _persist_leases(payload: dict[str, Any]) -> None:
    """LeaseStore 的落盘回调：整表覆盖为当前快照。"""
    try:
        storage.replace_pxe_leases(payload.get("leases", []))
    except Exception:  # noqa: BLE001 - 持久化失败不应中断 DHCP 服务
        pass


# ------------------------- 服务编排 -------------------------

class LocalPXEManager:
    """本机 PXE 服务的进程内单例编排器。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.dhcp: Optional[DHCPService] = None
        self.tftp: Optional[TFTPService] = None
        self.lease: Optional[LeaseStore] = None
        self.started_at: float = 0.0
        self._logs: list[dict[str, Any]] = []

    def _log(self, level: str, msg: str) -> None:
        entry = {"time": time.time(), "level": level, "message": msg}
        with self._lock:
            self._logs.append(entry)
            # 只保留最近 500 条：删除超出部分（[:-500]），
            # 注意不能写成 [-500:]——那会在不足 500 条时把全部日志删光
            del self._logs[:-500]

    def logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(x) for x in self._logs[-limit:]]

    @property
    def running(self) -> bool:
        return bool(self.dhcp and self.dhcp.running) or bool(self.tftp and self.tftp.running)

    def _menu_url(self, cfg: dict[str, Any]) -> str:
        """iPXE 第二阶段菜单脚本的 HTTP URL（复用 FastAPI 端口）。

        官方 iPXE 二进制没有 bootfile 名校验，用标准的 ``menu.ipxe``；
        服务端同时保留 ``/pxe/01-menu.ipxe`` 别名以兼容历史配置。
        """
        base = (cfg.get("media_base_url") or "").rstrip("/")
        return f"{base}/pxe/menu.ipxe"

    def _reporter_url(self, cfg: dict[str, Any]) -> str:
        """iPXE 第一阶段 reporter 脚本的 URL（DHCP 下发给 iPXE 客户端）。

        reporter 用 iPXE 运行期变量把客户端掩码/网关/DNS/MAC 拼进查询串，
        再 chain 真正的菜单，因此官方 iPXE 也能支撑
        ``$$NBX_NET_MASK$$`` / ``$$NBX_GATEWAY`` / ``$$NBX_DNS```` 展开。
        """
        base = (cfg.get("media_base_url") or "").rstrip("/")
        return f"{base}/pxe/boot.ipxe"

    def _boot_files(self) -> dict[str, str]:
        return bootfiles.resolve_boot_files(TFTP_ROOT)

    def _mac_boot_resolver(self, menu_url: str) -> Callable[[str, str, bool], str]:
        """按 MAC 决定引导目标（netboot.xyz README 的设想落地）。

        两类覆盖：

        1. **iPXE 客户端**：注册表里绑定了 ISO / 模板，或机器档案里按
           ``mg_nic_mac`` 登记过并指定了 os_id → 下发带 ``?mac=`` 的菜单脚本，
           ``serve_pxe_menu`` 据此直达该机器的安装条目。DHCP 阶段只有 MAC、
           还没有 IP，按 IP 反查注册表的做法在第一轮引导时必然落空，
           所以这一条是"第一次引导就装对系统"的关键。
        其余情况返回空串，交回按 arch 的默认链路。
        """
        from .client_registry import normalize_mac

        def resolve(mac: str, arch: str, is_ipxe: bool) -> str:
            key = normalize_mac(mac)
            if not key:
                return ""
            if is_ipxe and self._mac_has_binding(key):
                return f"{menu_url}?mac={key}"
            return ""

        return resolve

    @staticmethod
    def _mac_has_binding(mac: str) -> bool:
        from .client_registry import registry
        client = registry().by_mac(mac)
        if client and (client.get("assigned_iso_id") or client.get("assigned_template_id")):
            return True
        return LocalPXEManager._mac_registered(mac)

    @staticmethod
    def _mac_registered(mac: str) -> bool:
        """机器档案里是否按 mg_nic_mac 登记过这台机器（且指定了系统）。"""
        from .client_registry import normalize_mac
        key = normalize_mac(mac)
        if not key:
            return False
        try:
            rows = storage.list_pxe_machines()
        except Exception:  # noqa: BLE001 - 档案表异常不该阻断引导
            return False
        return any(str(r.get("mg_nic_mac") or "").lower() == key
                   and str(r.get("os_id") or "").strip() for r in rows)

    def status(self) -> dict[str, Any]:
        cfg = get_config()
        boot = bootfiles.boot_file_status(TFTP_ROOT)
        missing_req = bootfiles.missing_required(TFTP_ROOT)
        result: dict[str, Any] = {
            "running": self.running,
            "config": cfg,
            "dhcp": {
                "running": bool(self.dhcp and self.dhcp.running),
                "error": (self.dhcp.last_error if self.dhcp else ""),
                "stats": (self.dhcp.stats if self.dhcp else {}),
            },
            "tftp": {
                "running": bool(self.tftp and self.tftp.running),
                "error": (self.tftp.last_error if self.tftp else ""),
                "stats": (self.tftp.stats if self.tftp else {}),
                "transfers": (self.tftp.recent_transfers(20) if self.tftp else []),
            },
            "boot_files": boot,
            "missing_required": missing_req,
            "ready": self.running and not missing_req,
            "started_at": self.started_at,
            "menu_url": self._menu_url(cfg),
        }
        return result

    def start(self, cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """启动 DHCP + TFTP。返回启动结果与状态。"""
        with self._lock:
            if self.running:
                return {"ok": True, "message": "服务已在运行", **self.status()}

            cfg = cfg or get_config()
            ensure_dirs()

            missing = bootfiles.missing_required(TFTP_ROOT)
            if missing:
                msg = ("缺少必需引导文件：" + ", ".join(missing)
                       + "。请先在页面上下载或手动放入 TFTP 根目录")
                self._log("error", msg)
                return {"ok": False, "message": msg, **self.status()}

            nic_ip = cfg["nic_ip"]
            if not nic_ip or nic_ip == "0.0.0.0":
                msg = "未指定监听网卡 IP。完整/代理 DHCP 必须绑定具体网卡，不能用 0.0.0.0"
                self._log("error", msg)
                return {"ok": False, "message": msg, **self.status()}

            errors: list[str] = []

            # 地址不一致不阻断启动，但会让客户端取不到内核，必须显式记一条
            if cfg.get("media_url_warning"):
                self._log("warn", cfg["media_url_warning"])

            # TFTP 先起：引导文件传输是基础
            tftp = TFTPService(bind_ip=nic_ip, port=cfg["tftp_port"],
                               root=TFTP_ROOT, log=self._log)
            ok, err = tftp.start()
            if ok:
                self.tftp = tftp
            else:
                errors.append(f"TFTP：{err}")
                self._log("error", f"TFTP 启动失败：{err}")

            # DHCP / ProxyDHCP
            # 两种模式都维护租约存储：
            # - dhcp 模式：真正分配地址，allocate() 会生效
            # - proxy 模式：不分配地址（yiaddr 恒为 0），仅记录观测到的客户端与
            #   MAC 静态绑定，供页面展示与后续切换模式时复用
            lease = LeaseStore(
                pool_start=cfg["pool_start"], pool_end=cfg["pool_end"],
                subnet_mask=cfg["subnet_mask"], lease_seconds=cfg["lease_seconds"],
                persist=_persist_leases,
            )
            lease.load(_load_leases(), storage.get_pxe_static_bindings())
            self.lease = lease

            dhcp = DHCPService(
                bind_ip=nic_ip, port=cfg["dhcp_port"], mode=cfg["mode"],
                boot_files=self._boot_files(),
                ipxe_menu_url=self._reporter_url(cfg),
                server_ip=nic_ip, router=cfg["router"],
                dns_servers=cfg["dns_servers"], subnet_mask=cfg["subnet_mask"],
                lease=lease, log=self._log,
                mac_boot_resolver=self._mac_boot_resolver(self._menu_url(cfg)),
                opt43=cfg.get("dhcp_opt43", "off"),
                pxe_only=bool(cfg.get("dhcp_pxe_only")),
                pxe_opts=cfg.get("dhcp_pxe_opts", "off"),
                arch_default=cfg.get("dhcp_arch_default", "efi64"),
            )
            ok, err = dhcp.start()
            if ok:
                self.dhcp = dhcp
            else:
                errors.append(f"DHCP：{err}")
                self._log("error", f"DHCP 启动失败：{err}")
                # DHCP 起不来，TFTP 单独存在没意义，回滚
                if self.tftp:
                    self.tftp.stop()
                    self.tftp = None

            self.started_at = time.time() if self.running else 0.0
            storage.set_setting(SET_ENABLED, "1" if self.running else "0")

            if errors:
                msg = "；".join(errors)
                self._log("error", "启动失败：" + msg)
                return {"ok": False, "message": msg, **self.status()}

            mode_txt = "ProxyDHCP" if cfg["mode"] == "proxy" else "完整 DHCP"
            msg = (f"{mode_txt} 已启动：DHCP {nic_ip}:{cfg['dhcp_port']}，"
                   f"TFTP {nic_ip}:{cfg['tftp_port']}")
            self._log("info", msg)
            return {"ok": True, "message": msg, **self.status()}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            for svc in (self.dhcp, self.tftp):
                if svc is not None:
                    svc.stop()
            # 节流期间可能还有未落盘的观测记录，停服前强制补齐
            if self.lease is not None:
                try:
                    self.lease.flush()
                except Exception:  # noqa: BLE001 - 落盘失败不应阻止停服
                    pass
            self.dhcp = None
            self.tftp = None
            # eiso 句柄池：停服时关掉，避免 ISO 文件句柄在服务停止后仍被占用
            eiso.housekeep_all()
            self.started_at = 0.0
            storage.set_setting(SET_ENABLED, "0")
            self._log("info", "本机 PXE 服务已停止")
            return {"ok": True, "message": "已停止", **self.status()}

    def restart(self, cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        with self._lock:
            if self.running:
                self.stop()
            return self.start(cfg)

    def reload_boot_files(self) -> None:
        """引导文件变动后刷新 DHCP 服务的下发表（无需重启）。"""
        if self.dhcp is not None:
            self.dhcp.boot_files = self._boot_files()
            self._log("info", "已刷新引导文件下发表")

    def render_menu(self, client_ip: str = "") -> tuple[str, str]:
        return self.render_menu_with(
            custom=storage.get_setting(SET_MENU_CUSTOM, ""),
            client_ip=client_ip,
        )

    def render_menu_with(self, custom: str = "", client_ip: str = "") -> tuple[str, str]:
        """按当前配置渲染菜单；custom 非空时使用自定义脚本覆盖生成结果。

        预览接口传 custom="" 以忽略已保存的自定义脚本，从而看到与
        客户端实际下发一致的默认菜单（含 ISO / 无人值守等动态来源）。

        client_ip: 请求菜单的客户端 IP，用于动态选择与该客户端同网段的
        服务地址，确保多网卡环境下菜单内嵌的 URL 对每个客户端都可达。
        为空时回退到静态 nic_ip 配置。
        """
        cfg = get_config()
        # 如果提供了客户端 IP，则动态选择与该客户端最合适的媒体地址
        if client_ip:
            media_base_url, media_warning = resolve_media_base_url_for_client(
                client_ip, cfg.get("nic_ip", "")
            )
            cfg = {**cfg, "media_base_url": media_base_url}
            if media_warning:
                self._log("info", f"[menu per-client] {media_warning}")
        # 条目来源 = ISO 目录登记记录（不再需要"解压出来的镜像目录"清单）：
        # 内核/initrd 与安装源全部走 eiso 按需读，见 menu.default_menu 说明。
        unattended = [p.name for p in UNATTENDED_ROOT.iterdir()
                      if p.is_file()] if UNATTENDED_ROOT.is_dir() else []
        try:
            from . import iso_catalog
            isos = [rec.to_dict()
                    for rec in iso_catalog.ISOCatalog().list_isos()]
        except Exception as exc:  # noqa: BLE001 - 目录读不到时菜单退化为空
            log.warning("读取 ISO 目录失败，菜单可能为空：%s", exc)
            isos = []
        return menu_mod.render_menu(
            {**cfg, "unattended": unattended, "isos": isos,
             "versions": cfg.get("menu_versions") or {},
             "menu_default": _get(SET_MENU_DEFAULT),
             "default_iso_id": _get(SET_DEFAULT_ISO)},
            custom=custom,
            style=_get(SET_MENU_STYLE) or "netbootxyz",
            upstream_url=_get(SET_UPSTREAM_MENU) or "",
        )


# 进程内单例（本地后端的引擎）
_manager = LocalPXEManager()


def local_manager() -> LocalPXEManager:
    """本地后端的引擎实例（backend.LocalPXEBackend 包住它）。"""
    return _manager


def manager() -> Any:
    """后端选择器（Phase 5）。

    按 settings 的 ``pxe_local.backend`` 返回本地或远程后端；默认本地，
    因此既有调用点（``manager().status()`` / ``.tftp`` / ``.lease`` 等）
    行为不变。远程后端只实现共同运维语义，见 pxe_local/backend.py。
    """
    from . import backend
    return backend.select_backend()
