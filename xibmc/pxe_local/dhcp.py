"""本机 DHCP / ProxyDHCP 服务（纯标准库实现）。

不依赖 dnsmasq，也不需要远端 Linux 主机：在本进程内直接监听 UDP 端口，
解析 DHCP 报文并按客户端固件类型下发引导文件。

两种工作模式：

- proxy（默认）：只提供引导信息，不分配 IP（yiaddr 恒为 0.0.0.0）。
  与网络中已有的 DHCP（家用路由器、企业 DHCP）共存而不冲突——
  客户端会同时收到真实 DHCP 的地址和本服务下发的引导文件。
- dhcp：完整 DHCP，自行分配地址。同网段若已有其它 DHCP 服务器会互相干扰，
  仅在确认独占网段时使用。

报文格式依据 RFC 2131 / RFC 2132 与 Intel PXE 规范；
按 client-arch（Option 93）分流引导文件的做法参考 netboot（GPLv3）的设计思路，
代码为本项目独立实现，未复制其源码。
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import struct
import threading
import time
from typing import Any, Callable, Optional

from .sockutil import apply_bind_opts, bind_hint

# DHCP 报文魔数（RFC 2131），options 段以此为起始标志
MAGIC_COOKIE = b"\x63\x82\x53\x63"

# 固定头长度：op..file 共 236 字节 + 4 字节魔数
_HEADER_LEN = 240

# DHCP 报文类型（Option 53）
MSG_DISCOVER = 1
MSG_OFFER = 2
MSG_REQUEST = 3
MSG_DECLINE = 4
MSG_ACK = 5
MSG_NAK = 6
MSG_RELEASE = 7
MSG_INFORM = 8

# 观测租约的存活时长（秒）。ProxyDHCP 模式不发放地址，"在线"以
# “最近一次 DHCP 观测”为准：超过这个时长没再出现过即视为离线。
# 10 分钟覆盖安装过程中的租约续订间隔，又不让离线的机器在监控面赖太久。
_OBSERVE_TTL = 600.0

# 默认租约时长（秒），12 小时
_DEFAULT_LEASE = 12 * 3600

# Option 43（PXE 厂商专有）内容，两种模式共用。默认**不发**。
#
# 为什么默认关掉：dnsmasq 的 proxy-DHCP 默认完全不发 Option 43，只靠
# siaddr + file 字段加 Option 66/67 表达引导服务器位置，而这个组合在
# 联想 ThinkSystem 上是能用的。实测本项目发 Option 43 的两种写法都让
# 联想 UEFI PXE 栈（UNDI:003001）直接丢弃 OFFER：
#
#   - "discovery"（旧值）``06 01 08 ff``：子选项 6 = PXE_DISCOVERY_CONTROL
#     为 0x08，等于要求客户端改用子选项 8（PXE_BOOT_SERVERS）的引导服务器
#     列表，而该列表并没有一起发。
#   - "mtftp" ``01 04 00 00 00 00 ff``：ISC dhcpd 官方 PXE 示例里的最小
#     载荷（子选项 1 = PXE.mtftp-ip = 0.0.0.0，含义"不提供组播 TFTP"）。
#     这是 ISC 文档推荐的写法，但联想固件同样不接受。
#
# 需要 Option 43 的固件（少数老 PXE ROM 要求"至少一个 PXE 子选项"才承认
# 服务器是 PXE 服务器）可以在配置里打开。引导服务器位置始终由
# siaddr + file + Option 66/67 下发，与 dnsmasq / Windows DHCP+WDS 一致。
_OPT43_MODES = {
    "off": b"",
    "mtftp": bytes([1, 4, 0, 0, 0, 0, 255]),
    "discovery": bytes([6, 1, 8, 255]),
}


def opt43_payload(mode: str) -> bytes:
    """按配置名取 Option 43 载荷；未知值按 ``off`` 处理。"""
    return _OPT43_MODES.get(str(mode or "").strip().lower(), b"")


def parse_options(data: bytes) -> dict[int, bytes]:
    """解析 DHCP options 段为 {option_code: raw_value}。"""
    opts: dict[int, bytes] = {}
    i = 0
    n = len(data)
    while i < n:
        code = data[i]
        if code == 255:      # end
            break
        if code == 0:        # pad
            i += 1
            continue
        if i + 1 >= n:
            break
        length = data[i + 1]
        if i + 2 + length > n:
            break
        opts[code] = data[i + 2:i + 2 + length]
        i += 2 + length
    return opts


def encode_option(code: int, value: bytes) -> bytes:
    """编码单个 DHCP option。"""
    return bytes([code, len(value)]) + value


def parse_mac(pkt: bytes) -> str:
    """从报文提取客户端 MAC，格式化为小写冒号分隔。"""
    if len(pkt) < 44:
        return ""
    hlen = pkt[2]
    if hlen < 1 or hlen > 16:
        hlen = 6
    raw = pkt[28:28 + hlen]
    return ":".join(f"{b:02x}" for b in raw)


# DHCP Option 93（client system architecture）→ 本项目 arch 键。
# 取值依据 IANA "Processor Architecture" 注册表与 Intel PXE 规范：
#   0 = x86 BIOS、6 = EFI IA32、7/9 = EFI x64、10/11 = EFI ARM32/ARM64。
# 其余取值（1 NEC/PC-98、2 EFI Itanium、3 Alpha、4 Arc、5 Lean Client、
# 8 EFI Xscale、12+ RISC-V/LoongArch/MIPS 等）本项目没有对应固件，
# 一律走 DEFAULT_ARCH 兜底，**不能当成 BIOS**——现代服务器
# （浪潮/超聚变/联想新机型）UEFI-only，误判成 BIOS 会下发 undionly.kpxe，
# 客户端连文件都取不到就直接卡死。
ARCH_CODES: dict[int, str] = {
    0: "bios",
    6: "efi32",
    7: "efi64",
    9: "efi64",
    10: "efiarm32",
    11: "efiarm64",
}

# 认不出固件类型时的默认 arch。UEFI x64 是当前服务器的绝对主流，
# 猜它比猜 BIOS 更可能让机器继续往下走（UEFI 固件多数也认 legacy 引导项，
# 反过来不成立）。可在配置里改（pxe_local.dhcp_arch_default）。
DEFAULT_ARCH = "efi64"


def parse_vendor_class(vendor: str) -> dict[str, object]:
    """解析 DHCP Option 60 的 PXE vendor class 字符串。

    标准形态 ``PXEClient:Arch:00007:UNDI:003001``（**字段各自独立**，
    冒号分隔，不是 ``Arch:00007`` 一个字段）：

    - ``Arch``：客户端固件架构，与 Option 93 同源。**不少固件只在
      vendor class 里带这个字段而省略 Option 93**（浪潮/超聚变部分 UEFI
      实现如此），只认 Option 93 会把它们误判成 BIOS。
    - ``UNDI``：通用网络接口驱动版本号。``003xxx`` 是 UEFI 栈
      （联想 ThinkSystem 实测如此），``002xxx`` 是传统 BIOS PXE ROM。

    返回 ``{"arch_code": int|None, "undi": str, "is_pxe": bool}``；
    字段缺失时对应值为 None / ""。解析失败不抛异常。
    """
    out: dict[str, object] = {"arch_code": None, "undi": "", "is_pxe": False}
    text = (vendor or "").strip()
    if not text:
        return out
    out["is_pxe"] = "pxeclient" in text.lower()
    parts = [p.strip() for p in text.split(":")]
    for idx, part in enumerate(parts):
        low = part.lower()
        if low == "arch" and idx + 1 < len(parts):
            digits = parts[idx + 1]
            # 形如 00007：固定 5 位十进制；个别固件只写 7，两种都认
            if digits.isdigit():
                try:
                    out["arch_code"] = int(digits, 10)
                except ValueError:      # pragma: no cover - isdigit 已保证
                    pass
        elif low == "undi" and idx + 1 < len(parts):
            out["undi"] = parts[idx + 1]
    return out


def arch_from_option(value: bytes, vendor: str = "",
                     default: str = DEFAULT_ARCH) -> str:
    """按 Option 93 + Option 60 vendor class 判定固件类型。

    ``value`` 是 Option 93 原始值（可空）；``vendor`` 是 Option 60 字符串。
    优先级：Option 93 > vendor class 的 ``Arch`` 字段 > ``default``。

    返回 arch 键，与 bootfiles.ARCH_BOOT_FILES 一致
    的键一致。
    """
    code: int | None = None
    if len(value) >= 2:
        code = struct.unpack(">H", value[:2])[0]
    if code is None or code not in ARCH_CODES:
        info = parse_vendor_class(vendor)
        vcode = info.get("arch_code")
        if isinstance(vcode, int) and vcode in ARCH_CODES:
            code = vcode
    if code is None or code not in ARCH_CODES:
        return default if default in ARCH_CODES.values() else DEFAULT_ARCH
    return ARCH_CODES[code]


def is_pxe_client(opts: dict[int, bytes], vendor: str = "",
                  is_ipxe: bool = False) -> bool:
    """判断这个 DHCP 客户端是不是要 PXE 引导。

    只看 vendor class 会漏掉一批固件：有些 UEFI 实现（浪潮/超聚变旧款、
    部分联想/IBM System x）在 DISCOVER 里**不带 Option 60**，只带
    Option 93（client-arch）或 Option 94（client network interface
    identifier，RFC 4578 为 PXE 定义）。proxy 模式下这些客户端会被当成
    "普通 DHCP 客户端"直接忽略，现象就是机器停在 DHCP 阶段永不上行。

    判定条件（任一成立）：

    1. Option 60 含 ``PXEClient``（大小写不敏感，实际报文里有
       ``PXECLIENT`` 变体）；
    2. iPXE 标记（Option 175 / user class 含 iPXE）；
    3. 带 Option 93——普通操作系统客户端不发这个选项；
    4. 带 Option 94——PXE 客户端标识（RFC 4578），普通客户端同样不发。

    反过来，手机/电脑这类普通客户端（无 60、无 93、无 94）仍然判 False，
    proxy 模式与 pxe_only 模式下继续被忽略。
    """
    if is_ipxe:
        return True
    if vendor and "pxeclient" in vendor.lower():
        return True
    if len(opts.get(93, b"")) >= 2:
        return True
    return bool(opts.get(94))


class LeaseStore:
    """DHCP 租约存储（内存 + 可选持久化回调）。

    分配优先级：MAC 静态绑定 > 客户端请求且仍在池中 > 历史租约 > 池内顺序分配。
    """

    def __init__(self, pool_start: str, pool_end: str, subnet_mask: str,
                 lease_seconds: int = _DEFAULT_LEASE,
                 persist: Optional[Callable[[dict[str, Any]], None]] = None,
                 persist_interval: float = 2.0):
        self.pool_start = pool_start
        self.pool_end = pool_end
        self.subnet_mask = subnet_mask
        self.lease_seconds = max(60, int(lease_seconds or _DEFAULT_LEASE))
        self._persist = persist
        # 观测类写入（note_client）的落盘节流间隔：批量装机时每个 DHCP 报文
        # 都触发一次「全表 DELETE + INSERT」会打满 SQLite，故合并写入。
        self._persist_interval = max(0.0, float(persist_interval))
        self._last_persist = 0.0
        self._dirty = False
        self._lock = threading.Lock()
        # mac -> {"ip": str, "hostname": str, "arch": str, "expires": float}
        self._leases: dict[str, dict[str, Any]] = {}
        # mac -> ip 静态绑定
        self._static: dict[str, str] = {}

    # ---------- 载入/导出 ----------
    def load(self, leases: list[dict[str, Any]], static: Optional[dict[str, str]] = None) -> None:
        """从持久化数据恢复租约与静态绑定。"""
        with self._lock:
            for item in leases or []:
                mac = (item.get("mac") or "").lower()
                if not mac:
                    continue
                self._leases[mac] = {
                    "ip": item.get("ip", ""),
                    "hostname": item.get("hostname", ""),
                    "arch": item.get("arch", ""),
                    "expires": float(item.get("expires") or 0),
                }
            self._static = {k.lower(): v for k, v in (static or {}).items() if k and v}

    def snapshot(self) -> list[dict[str, Any]]:
        """导出当前租约（供持久化与页面展示）。"""
        now = time.time()
        with self._lock:
            out = []
            for mac, info in self._leases.items():
                out.append({
                    "mac": mac,
                    "ip": info["ip"],
                    "hostname": info.get("hostname", ""),
                    "arch": info.get("arch", ""),
                    "expires": int(info.get("expires") or 0),
                    "expired": bool(info.get("expires")) and info["expires"] < now,
                    "static": mac in self._static,
                })
            return out

    def set_static(self, mac: str, ip: str, hostname: str = "") -> None:
        with self._lock:
            mac = mac.lower()
            if ip:
                self._static[mac] = ip
                self._leases[mac] = {
                    "ip": ip, "hostname": hostname,
                    "arch": self._leases.get(mac, {}).get("arch", ""),
                    "expires": 0,     # 静态绑定不过期
                }
            else:
                self._static.pop(mac, None)
        self._save(force=True)      # 用户显式配置，立即落盘

    def remove_static(self, mac: str) -> None:
        self.set_static(mac, "")

    def static_map(self) -> dict[str, str]:
        with self._lock:
            return dict(self._static)

    def _save(self, force: bool = False) -> None:
        """落盘。force=False 时对高频观测写入按间隔节流，避免打满数据库。"""
        if self._persist is None:
            return
        now = time.time()
        if not force:
            if not self._dirty:
                return
            if now - self._last_persist < self._persist_interval:
                return          # 未到间隔，留待下次写入或 flush
        try:
            self._persist({"leases": self.snapshot(), "static": self.static_map()})
            self._last_persist = now
            self._dirty = False
        except Exception:  # noqa: BLE001 - 持久化失败不应中断 DHCP 服务
            pass

    def flush(self) -> None:
        """强制把尚未落盘的变更写入存储（停服前调用）。"""
        self._save(force=True)

    # ---------- 地址分配 ----------
    def _in_pool(self, ip: str) -> bool:
        try:
            addr = int(ipaddress.ip_address(ip))
            lo = int(ipaddress.ip_address(self.pool_start))
            hi = int(ipaddress.ip_address(self.pool_end))
        except ValueError:
            return False
        return lo <= addr <= hi

    def _pool_ips(self) -> list[str]:
        try:
            lo = int(ipaddress.ip_address(self.pool_start))
            hi = int(ipaddress.ip_address(self.pool_end))
        except ValueError:
            return []
        return [str(ipaddress.ip_address(i)) for i in range(lo, hi + 1)]

    def allocate(self, mac: str, requested: str, hostname: str = "",
                 arch: str = "", commit: bool = False) -> str:
        """为客户端分配地址；commit=True 时续租并落盘。返回空串表示无可用地址。"""
        mac = mac.lower()
        now = time.time()
        with self._lock:
            # 1. 静态绑定优先
            if mac in self._static:
                ip = self._static[mac]
                self._leases[mac] = {"ip": ip, "hostname": hostname, "arch": arch, "expires": 0}
                result = ip
            else:
                taken = {v["ip"] for k, v in self._leases.items()
                         if k != mac and v.get("expires", 0) > now}
                chosen = ""
                # 2. 客户端请求的地址，只要在池内且未被占用
                if requested and self._in_pool(requested) and requested not in taken:
                    chosen = requested
                # 3. 历史租约仍在池内且未被占用
                elif mac in self._leases:
                    prev = self._leases[mac]["ip"]
                    if self._in_pool(prev) and prev not in taken:
                        chosen = prev
                # 4. 池内顺序取首个空闲
                if not chosen:
                    for cand in self._pool_ips():
                        if cand not in taken:
                            chosen = cand
                            break
                if not chosen:
                    return ""
                self._leases[mac] = {
                    "ip": chosen, "hostname": hostname, "arch": arch,
                    "expires": now + self.lease_seconds if commit else now + 60,
                }
                result = chosen

        if commit:
            self._save(force=True)
        return result

    def release(self, mac: str, ip: str, decline: bool = False) -> None:
        """释放租约；decline=True 表示客户端报告地址冲突，短期隔离。"""
        mac = mac.lower()
        now = time.time()
        with self._lock:
            if mac in self._static:
                return          # 静态绑定不回收
            info = self._leases.get(mac)
            if not info:
                return
            if decline:
                info["expires"] = now + 600      # 隔离 10 分钟
            else:
                self._leases.pop(mac, None)
        self._save(force=True)      # 租约回收属关键变更，立即落盘

    def note_client(self, mac: str, ip: str, hostname: str, arch: str,
                    registry: bool = True) -> None:
        """记录观测到的客户端（不分配地址），用于页面展示。

        每个 PXE 报文都会调用一次，故走节流落盘：先置脏标记，
        由 _save() 按间隔合并写入，停服时 flush() 补齐最后一批。

        同步送入客户端注册表（Phase 3）：首次观测的 MAC 自动入库，
        支撑分组 / 绑定 / 批量装机。registry 内部按间隔节流，且异常
        不影响 DHCP 报文处理；延迟 import 避免 dhcp↔service 循环依赖。

        ``registry=False`` 时只写租约表（页面"在网设备"展示用），
        **不入客户端注册表**——注册表是 PXE 装机编排表，网段上的
        普通 DHCP 设备（手机 / 电脑 / 路由器）不该混进来，否则
        「删除历史记录」清掉后还会被下一个 DHCP 广播再填回来。
        """
        mac = mac.lower()
        now = time.time()
        with self._lock:
            prev = self._leases.get(mac)
            # 空值不覆盖已有信息：DHCP 首包（ciaddr=0.0.0.0、无 hostname）
            # 与扫描回写（只有 IP）都不该把已经观测到的 hostname/arch 清掉
            hostname = hostname or (prev.get("hostname", "") if prev else "")
            arch = arch or (prev.get("arch", "") if prev else "")
            changed = not (prev and prev["ip"] == ip and prev["hostname"] == hostname
                           and prev["arch"] == arch)
            # 观测即“最近出现过”：每次调用都刷新过期时间（内容没变则不置脏，
            # 避免无意义的重复写盘）。ProxyDHCP 模式不发放租约，这个 TTL 是
            # 页面“在线设备”判定的唯一真相——没有它，观测到的客户端永远显示
            # 离线（expires=0），监控面就只剩“扫过一次才在线”的怪象。
            self._leases[mac] = {
                "ip": ip, "hostname": hostname, "arch": arch,
                "expires": now + _OBSERVE_TTL,
            }
            if changed:
                self._dirty = True
        self._save()                # 节流：未到间隔则本次不写盘

        if not registry:
            return
        try:
            from . import client_registry
            client_registry.registry().observe(mac, ip, hostname, arch)
        except Exception as exc:                  # noqa: BLE001 - 注册表故障不影响 DHCP
            logging.getLogger("xibmc.pxe_local.dhcp").warning(
                "客户端注册表观测失败 %s：%s", mac, exc)


class DHCPService:
    """DHCP / ProxyDHCP 服务。

    绑定到指定网卡 IP（不用 0.0.0.0），避免与其它进程已占用的地址冲突。
    """

    def __init__(self, *, bind_ip: str, port: int = 67, mode: str = "proxy",
                 boot_files: Optional[dict[str, str]] = None,
                 ipxe_menu_url: str = "",
                 server_ip: Optional[str] = None,
                 router: str = "", dns_servers: Optional[list[str]] = None,
                 subnet_mask: str = "255.255.255.0",
                 lease: Optional[LeaseStore] = None,
                 mac_boot_resolver: Optional[Callable[[str, str, bool], str]] = None,
                 opt43: str = "off",
                 pxe_only: bool = False,
                 pxe_opts: str = "off",
                 arch_default: str = DEFAULT_ARCH,
                 extra_ports: Optional[list[int]] = None,
                 domain_name: str = "",
                 ntp_servers: Optional[list[str]] = None,
                 log: Optional[Callable[[str, str], None]] = None):
        self.bind_ip = bind_ip
        self.port = int(port or 67)
        self.mode = "dhcp" if str(mode).lower() == "dhcp" else "proxy"
        # 第一阶段引导文件：{arch: 文件名}，经 TFTP 下发（iPXE 固件本体）
        self.boot_files = dict(boot_files or {})
        # 第二阶段菜单脚本 URL：iPXE 启动后再次发起 DHCP，此时改发菜单脚本，
        # 由 iPXE 自行经 HTTP 拉取。留空则 iPXE 二次请求不下发引导信息。
        self.ipxe_menu_url = (ipxe_menu_url or "").strip()
        # 按 MAC 覆盖引导目标：``(mac, arch, is_ipxe) -> bootfile 或脚本 URL``。
        # 返回空串表示"这台机器没有特殊安排，走默认链路"。
        # 用来实现 netboot.xyz README 里那个设想——"根据 MAC 返回不同的
        # boot-filename / 菜单"，让同一网段的不同机器第一次引导就各装各的系统。
        self.mac_boot_resolver = mac_boot_resolver
        # Option 43 载荷模式：off / mtftp / discovery，见模块顶部说明
        self.opt43 = opt43_payload(opt43)
        # 完整 DHCP 模式下只应答 PXE 客户端：网段里已有别的 DHCP（家用路由器等）
        # 时，避免本服务和它抢普通设备的地址，只把地址发给要装机的机器。
        self.pxe_only = bool(pxe_only)
        # 是否在应答里带 Option 60 / 66 / 67。默认关。
        #
        # 关掉的理由（两条互相印证）：
        #   1. 微软 KB 259670：应答里同时带 Option 60（PXEClient）、66（启动
        #      服务器名）、67（引导文件名）时，PXE 客户端会转而向 4011 端口
        #      寻找 ProxyDHCP；那里没人应答就放弃，即使 67 上的 OFFER 完全
        #      正确也没用。
        #   2. 微软 KB 4491871（SCCM PXE 高级故障排除）直接写明：
        #      「请勿使用 DHCP 选项 60、66 或 67。不支持它。」
        #
        # 引导服务器位置本来就有 RFC 2131 的标准表达：``siaddr``（next-server）
        # 加 ``file`` 字段，UEFI PXE 驱动读的就是这两个。Option 66/67 只是
        # 等价冗余，Option 60 更是客户端用来标识自己的、服务器不必回显。
        # dnsmasq / Windows DHCP + WDS 的组合都不依赖这三个选项。
        self.send_pxe_opts = str(pxe_opts or "").strip().lower() != "off"
        # 认不出固件类型时按哪个 arch 下发引导文件，见 arch_from_option()。
        # 现代服务器几乎都是 UEFI x64，兜底猜它比猜 BIOS 更可能让机器继续走。
        self.arch_default = str(arch_default or "").strip() or DEFAULT_ARCH
        self.extra_ports = list(extra_ports) if extra_ports is not None else None
        self.domain_name = str(domain_name or "").strip()
        self.ntp_servers = list(ntp_servers or [])
        # 响应里的 next-server / server-identifier：默认用绑定地址
        self.server_ip = server_ip or bind_ip
        self.router = router
        self.dns_servers = list(dns_servers or [])
        self.subnet_mask = subnet_mask
        self.lease = lease
        self._log = log or (lambda level, msg: None)

        self._socks: dict[int, socket.socket] = {}
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self.running = False
        self.last_error = ""
        self.stats = {"received": 0, "replied": 0, "ignored": 0, "errors": 0}
        # mac -> 是否为「本项目管理的机器」的缓存，见 _is_managed_client()。
        # pxe_only 模式下每个非 PXE 报文都要判定一次，而判据要查 SQLite，
        # 缓存避免装机时反复打库；只缓存 True（判定为管理机器后不会变），
        # False 不缓存——客户端随时可能第一次 PXE 引导入库，缓存了会漏放行。
        self._managed_cache: dict[str, bool] = {}
        # 本进程生命周期内以 PXE 客户端身份出现过的 MAC，见 _is_managed_client()。
        # 内存集合，比查注册表快；同时兜住注册表写库失败的情况——只要它这一轮
        # PXE 引导过，紧随其后的安装程序 DISCOVER 就该放行。
        self._pxe_macs: set[str] = set()

    @property
    def broadcast_targets(self) -> list[tuple[str, int]]:
        """广播响应的目标地址列表：受限广播 + 子网定向广播。

        为什么两个都要发：

        - 客户端把 DHCPDISCOVER 发到 **255.255.255.255**（受限广播），
          置了广播位后期望响应也是广播。不少 PXE 客户端固件的 UNDI 接收
          过滤只认「目的地址 = 255.255.255.255 或自己的 IP」，**不认子网
          定向广播**——只发 192.168.1.255 时，这类固件永远收不到 OFFER，
          现象是"服务显示已启动、replied 也在涨，但机器一直停在 DHCP 阶段"。
        - 另一些客户端（以及需要跨网段可见的场景）只认子网定向广播。

        两份响应的 xid / yiaddr / 内容完全相同，客户端按 xid 去重，
        不会混淆。路由器（Realtek CPE）发的就是 255.255.255.255，
          客户端是能收到的，这反证了受限广播这条路通。

        早先只发子网定向广播，是因为当年 socket 绑在 0.0.0.0 上，
        发往 255.255.255.255 会走默认路由落到 TUN 网卡。现在 socket 明确
        绑在部署网卡 IP 上，出接口由绑定地址决定（已实测验证源地址正确），
        这个前提不再成立。
        """
        out: list[tuple[str, int]] = [("255.255.255.255", 68)]
        subnet = self.subnet_broadcast
        if subnet and subnet != "255.255.255.255":
            out.append((subnet, 68))
        return out

    @property
    def subnet_broadcast(self) -> str:
        """本服务所在子网的定向广播地址（如 192.168.142.255）。

        按「绑定网卡 IP + 子网掩码」计算，保证与监听网段一致。
        掩码非法或绑定地址不是具体 IP（0.0.0.0）时无法确定网段，
        退回全局广播——那种场景本就依赖默认路由，行为与修改前一致。
        """
        try:
            net = ipaddress.ip_network(
                f"{self.bind_ip}/{self.subnet_mask or '255.255.255.0'}", strict=False
            )
        except ValueError:
            return "255.255.255.255"
        if not net.broadcast_address or self.bind_ip in ("0.0.0.0", ""):
            return "255.255.255.255"
        return str(net.broadcast_address)

    def listen_ports(self) -> list[int]:
        """本服务要监听的 UDP 端口列表。**两种模式都是 67 + 4011。**

        - **67**：标准 DHCP 端口，所有客户端都会往这里发 DISCOVER。
        - **4011**：PXE 规范定义的「PXE Boot Server Discovery」端口。

        为什么完整 DHCP 模式也必须听 4011：微软 KB 259670 记载，
        当 DHCP 服务器在应答里同时带 Option 60（``PXEClient``）、
        Option 66（启动服务器名）、Option 67（引导文件名）时，PXE 客户端
        会据此判定「网络上还有一个 ProxyDHCP 服务」，转而向 4011 端口
        查询引导信息。4011 无人应答时，客户端报
        ``PXE-E16 No valid offer received`` 直接放弃——
        即使 67 上的 OFFER 完全正确也没用。联想 ThinkSystem 正是这种行为。

        两个端口的分工（按收到的报文所在端口决定，与 ``mode`` 无关）：

        - 4011 上只做 ProxyDHCP：``yiaddr`` 恒为 0，不下发地址与网络参数，
          只带 siaddr / file / Option 60 66 67；
        - 67 上：proxy 模式同样只做 ProxyDHCP；dhcp 模式才分配地址。

        这与 Go 引擎（netboot）一致——它也是 67 与 4011 都听。
        """
        ports = [self.port]
        extras = self.extra_ports if self.extra_ports is not None else (4011, 67)
        for extra in extras:
            if extra not in ports:
                ports.append(extra)
        return ports

    # ---------- 生命周期 ----------
    def start(self) -> tuple[bool, str]:
        if self.running:
            return True, "服务已在运行"
        if not self.mode == "proxy" and self.lease is None:
            return False, "完整 DHCP 模式需要提供租约存储"

        errors: list[str] = []
        for port in self.listen_ports():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            apply_bind_opts(sock)
            try:
                sock.bind((self.bind_ip, port))
            except OSError as exc:
                sock.close()
                msg = (f"绑定 {self.bind_ip}:{port} 失败：{exc}"
                       + bind_hint(self.bind_ip, port))
                if port == self.port:
                    # 主端口起不来就是真的起不来
                    self.last_error = msg
                    self._close_socks()
                    return False, msg
                # 附加端口（proxy 模式下的 67）被别的进程占着不算致命：
                # 4011 仍然在工作，客户端照样拿得到引导信息
                errors.append(msg)
                continue
            try:
                # DHCP 需要向 255.255.255.255 广播响应
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass
            sock.settimeout(1.0)     # 便于响应停止信号
            self._socks[port] = sock

        if not self._socks:
            self.last_error = errors[0] if errors else "没有可用的监听端口"
            return False, self.last_error

        self._stop.clear()
        self._threads = []
        for port, sock in self._socks.items():
            th = threading.Thread(target=self._serve, args=(sock, port),
                                  name=f"local-pxe-dhcp-{port}", daemon=True)
            th.start()
            self._threads.append(th)
        self.running = True
        for msg in errors:
            self._log("warn", msg)

        ports_txt = "/".join(str(p) for p in self._socks)
        kind = "DHCP" if self.mode == "dhcp" else "ProxyDHCP"
        bcast_txt = " + ".join(f"{ip}:68" for ip, _ in self.broadcast_targets)
        self._log("info", f"{kind} 已启动：{self.bind_ip}:{ports_txt}，"
                          f"广播响应发往 {bcast_txt}")
        return True, ""

    def _close_socks(self) -> None:
        for sock in self._socks.values():
            try:
                sock.close()
            except OSError:
                pass
        self._socks = {}

    def stop(self) -> None:
        self._stop.set()
        self._close_socks()
        for th in self._threads:
            th.join(timeout=3)
        self._threads = []
        if self.running:
            self._log("info", "DHCP 服务已停止")
        self.running = False

    def _serve(self, sock: socket.socket, port: int) -> None:
        buf = bytearray(1600)
        while not self._stop.is_set():
            try:
                # recvfrom_into 才能把数据写进已有缓冲区；recvfrom 只接受长度整数
                n, addr = sock.recvfrom_into(buf)
            except socket.timeout:
                continue
            except OSError as exc:
                if self._stop.is_set():
                    break
                self.stats["errors"] += 1
                self._log("error", f"接收失败（:{port}）：{exc}")
                continue

            self.stats["received"] += 1
            pkt = bytes(buf[:n])
            try:
                resp = self.build_response(pkt, addr, port)
            except Exception as exc:  # noqa: BLE001 - 单个畸形报文不能终止服务
                self.stats["errors"] += 1
                self._log("error", f"处理来自 {addr[0]} 的报文失败：{exc}")
                continue
            if resp is None:
                self.stats["ignored"] += 1
                continue
            targets = self._targets(pkt, resp, addr, port)
            delivered = False
            for target in targets:
                try:
                    sock.sendto(resp, target)
                    delivered = True
                except OSError as exc:
                    self.stats["errors"] += 1
                    self._log("error", f"响应发送失败（{target[0]}:{target[1]}）：{exc}")
            if delivered:
                self.stats["replied"] += 1
                where = ",".join(f"{ip}:{p}" for ip, p in targets)
                self._log("info", f"已响应 :{port} → {where}")

    # ---------- 报文处理 ----------
    def _is_managed_client(self, mac: str) -> bool:
        """这个 MAC 是否属于「本项目管理的机器」，用于 pxe_only 放行判定。

        为什么需要它：``pxe_only`` 的语义是"只把地址发给要装机的机器，
        不去抢网段里手机/电脑的客户"，判据是 :func:`is_pxe_client`。但装机
        **过程本身分两个阶段**，两个阶段的 DHCP 客户端完全不同：

        - 阶段一：固件里的 PXE 栈（UNDI / iPXE）发 DISCOVER，带 Option 60
          ``PXEClient``、93 client-arch、94 或 iPXE 标记 → 判为 PXE 客户端，放行。
        - 阶段二：内核起来后，**安装程序里的 dhclient / systemd-networkd**
          重新发 DISCOVER 配置业务网络。它是普通 Linux DHCP 客户端，
          **不带 Option 60/93/94**，也没有 iPXE 标记 → ``is_pxe_client()``
          判 False → 被 ``pxe_only`` 当成"网段里的普通设备"直接 ``return None``。

        结果就是 pxe_only 的本意（只服务装机机器）与实际行为**恰好相反**：
        正在装机的机器被排除在外。现象极具误导性——PXE 引导全程成功、
        TFTP 传完了固件、HTTP 下发了 menu.ipxe/vmlinuz/initrd、NFS 也挂载了
        squashfs，机器却停在安装界面报「DHCP 失败 / 无地址」，网络落到
        ``169.254.x.x``（APIPA 链路本地地址），服务端只有 ``ignored`` 计数在涨。

        放行判据（任一成立即认为是我们自己的机器）：

        1. 该 MAC 在本服务生命周期内曾以 PXE 客户端身份出现过（``_pxe_macs``）；
        2. 客户端注册表 ``pxe_clients`` 里有这条 MAC —— 覆盖服务重启后
           安装程序才发 DISCOVER 的情形（阶段一在上一轮进程里）。

        判据 2 查 SQLite，故对结果做 ``_managed_cache`` 缓存，且**只缓存 True**：
        判定为管理机器后不会再变；False 不缓存，否则一台机器首次 PXE 引导
        入库后仍会被旧缓存挡住。

        注册表查询失败时保守返回 False——维持原有"只发 PXE 客户端"的语义，
        不因数据库故障把地址发给网段里所有设备。
        """
        if not mac:
            return False
        if mac in self._pxe_macs or self._managed_cache.get(mac):
            return True
        try:
            from . import client_registry
            managed = client_registry.registry().by_mac(mac) is not None
        except Exception as exc:              # noqa: BLE001 - 查库失败不能中断 DHCP
            self._log("warn", f"查询客户端注册表失败 {mac}：{exc}")
            return False
        if managed:
            self._managed_cache[mac] = True
        return managed

    def build_response(self, pkt: bytes, addr: tuple[str, int],
                       port: Optional[int] = None) -> Optional[bytes]:
        """构造 DHCP 响应；返回 None 表示不应答。

        ``port`` 是收到该报文的监听端口，仅用于日志区分，缺省取 ``self.port``。
        """
        listen_port = self.port if port is None else port
        # 4011 端口一律按 ProxyDHCP 行事（不下发地址），即便整体是 dhcp 模式。
        # 客户端带 Option 60/66/67 时会按微软 KB 259670 的约定来 4011 找
        # ProxyDHCP，这里必须只补引导信息，不能再塞一个地址给它。
        as_proxy = (self.mode == "proxy") or (listen_port == 4011)
        if len(pkt) < _HEADER_LEN:
            return None
        if pkt[0] != 1 or pkt[1] != 1 or pkt[2] != 6:
            return None                      # 只处理以太网的请求报文
        if pkt[_HEADER_LEN - 4:_HEADER_LEN] != MAGIC_COOKIE:
            return None
        # 不接受 DHCP 中继转发的报文：本服务只服务直连的同一广播域
        if pkt[24:28] != b"\x00\x00\x00\x00":
            return None

        opts = parse_options(pkt[_HEADER_LEN:])
        msg_type = opts.get(53, b"\x00")[0] if opts.get(53) else 0
        mac = parse_mac(pkt)
        vendor = opts.get(60, b"").decode("latin-1", "replace")
        user_class = opts.get(77, b"").decode("latin-1", "replace")
        arch = arch_from_option(opts.get(93, b""), vendor, self.arch_default)
        hostname = opts.get(12, b"").decode("latin-1", "replace")

        # iPXE 二次请求识别：Option 175 或 user/vendor class 含 iPXE。
        is_ipxe = bool(opts.get(175)) or "iPXE" in user_class or "iPXE" in vendor

        # RELEASE / DECLINE：只清理租约，不应答
        if msg_type in (MSG_RELEASE, MSG_DECLINE):
            if not as_proxy and self.lease is not None:
                ciaddr = socket.inet_ntoa(pkt[12:16])
                self.lease.release(mac, ciaddr, decline=(msg_type == MSG_DECLINE))
                self._log("info", f"{'DECLINE' if msg_type == MSG_DECLINE else 'RELEASE'} "
                                  f"{mac} {ciaddr}")
            return None
        if msg_type not in (MSG_DISCOVER, MSG_REQUEST):
            return None

        # RFC 2131 §4.3.1：REQUEST 处于 SELECTING 状态时带着它选中的
        # server-identifier（Option 54）。若不是本服务器，必须保持沉默。
        #
        # 这条在完整 DHCP 模式下尤其关键：本网段常有另一台 DHCP（例如
        # 192.168.1.1 的家用路由器），两个服务器都会收到广播的 REQUEST。
        # 我们也回一个 ACK，客户端就会同时拿到两份 yiaddr 不同的 ACK，
        # 按 RFC 2131 §4.3.2 只能判定协议出错、整条 DORA 作废重来——
        # 表现为反复 DISCOVER 却永远进不到 TFTP。
        # 只在「我们是地址发放方」时拦截：proxy 模式与 4011 端口都不拥有
        # 租约，客户端的 REQUEST 该由真实 DHCP 服务器应答。
        if (not as_proxy and msg_type == MSG_REQUEST
                and len(opts.get(54, b"")) == 4):
            chosen = socket.inet_ntoa(opts[54])
            if chosen != self.server_ip:
                self._log("info", f"忽略 {mac} 发往其它 DHCP 服务器 "
                                  f"{chosen} 的 REQUEST（本服务 {self.server_ip}）")
                return None

        # ---- 引导文件选择（两阶段）----
        # 阶段一：原生 PXE 固件（undionly.kpxe / ipxe.efi 等），经 TFTP 下发
        # 阶段二：客户端已是 iPXE，改发菜单脚本 URL，由 iPXE 自行经 HTTP 拉取。
        #         若此处仍发固件本体，iPXE 会反复加载自身造成死循环。
        #
        # 是否 PXE 客户端只依据 vendor class / iPXE 标记判定，
        # 不能用「本地是否配了引导文件」推断——否则普通 Windows 客户端
        # 也会被下发引导信息，在 proxy 模式下会干扰网络中正常设备的启动。
        # 多厂商兼容：除 vendor class 外还认 Option 93 / 94，见 is_pxe_client()。
        is_pxe = is_pxe_client(opts, vendor, is_ipxe)

        # 客户端 IP 的取值优先级：报文源地址 > ciaddr。DISCOVER/REQUEST-
        # SELECTING 的 ciaddr 是 0.0.0.0（还没地址），客户端拿到地址后
        # 续订/INFORM 报文从真实 IP 发出——源地址才是它在网的真身。
        src_ip = addr[0] if addr else ""
        ciaddr = socket.inet_ntoa(pkt[12:16])
        client_ip = (src_ip if src_ip and src_ip not in ("0.0.0.0", "255.255.255.255")
                     else ciaddr) or "-"

        if is_pxe:
            boot, stage = self._resolve_boot(mac, arch, is_ipxe)
            if not boot:
                self._log("warn", f"未给 {mac} 找到可下发的引导目标"
                                  f"（arch={arch} ipxe={is_ipxe}）")
                if as_proxy:
                    return None
                # 完整 DHCP 模式仍需回网络参数，否则客户端拿不到地址
                return self._offer(pkt, msg_type, mac, hostname, arch, boot="", pxe=False)
        else:
            boot = ""
            stage = "仅网络参数"
            # 普通 DHCP 客户端：ProxyDHCP（4011 或 proxy 模式）一律忽略。
            # 完整 DHCP 模式默认照常应答（独占网段的用法）；pxe_only 打开时
            # 只把地址发给要 PXE 装机的机器，**但「装机的机器」不止 PXE 栈**：
            # 内核起来后安装程序里的 dhclient 会再发一次不带 PXE 标记的
            # DISCOVER 来配业务网络，那正是我们要服务的对象。见
            # _is_managed_client() 的说明——把它一起挡掉的后果是引导全程成功、
            # 机器却停在安装界面报 DHCP 失败、地址落到 169.254.x.x。
            if as_proxy:
                self._log("info", f"忽略普通 DHCP 客户端 {mac}（vendor={vendor!r}）")
                return None
            if self.pxe_only and not self._is_managed_client(mac):
                self._log("info", f"忽略非受管 DHCP 客户端 {mac}（vendor={vendor!r}）"
                                  f"：pxe_only 已开启且该 MAC 未 PXE 引导过")
                return None
            if self.pxe_only:
                self._log("info", f"放行受管客户端 {mac} 的普通 DHCP 请求"
                                  f"（安装程序 / 已装系统的续租），照常分配地址")
            if self.lease is not None:
                # 普通 DHCP 设备只进租约表（页面展示在网设备），
                # 不进客户端注册表——见 note_client 的 registry 参数说明
                self.lease.note_client(mac, client_ip,
                                       hostname, arch or "-", registry=False)

        if is_pxe and mac:
            # 记住这个 MAC 以 PXE 客户端身份出现过：安装程序随后的普通
            # DISCOVER 靠它放行（pxe_only 模式），见 _is_managed_client()
            self._pxe_macs.add(mac)
        if self.lease is not None and arch and is_pxe:
            self.lease.note_client(mac, client_ip, hostname, arch)

        # 诊断信息：来源地址 / 收到报文的监听端口 / 请求里的广播位 /
        # 客户端的参数请求列表（Option 55）。
        # 「服务显示已启动、replied 在涨，但机器就是不引导」这类问题，
        # 必须能看清报文从哪个端口进来、从哪个端口回去、客户端要了哪些
        # 选项才有办法定位——缺了 Option 55 里的某一项，严格的客户端会
        # 直接判定 OFFER 无效（PXE-E16）。
        flags = struct.unpack(">H", pkt[10:12])[0]
        want = ",".join(str(c) for c in opts.get(55, b""))
        self._log("info", f"客户端 {mac} 请求引导信息：msg={msg_type} arch={arch} "
                          f"vendor={vendor!r} 阶段={stage} → {boot or '(不下发)'}"
                          f"（来自 {addr[0] if addr else '?'}:{addr[1] if addr else '?'}"
                          f" 监听 :{listen_port} 广播位={'1' if flags & 0x8000 else '0'}）")
        if want:
            self._log("info", f"  ↳ {mac} 的 Option 55 参数请求列表：{want}")
        return self._offer(pkt, msg_type, mac, hostname, arch, boot=boot,
                           pxe=is_pxe, as_proxy=as_proxy)

    def _resolve_boot(self, mac: str, arch: str, is_ipxe: bool) -> tuple[str, str]:
        """选这台机器这一轮该下发的引导目标，返回 ``(boot, 阶段说明)``。

        优先级：**按 MAC 覆盖** > 按 arch 默认。

        按 MAC 覆盖对应 netboot.xyz README 的设想（"根据 MAC 返回不同的
        boot-filename / 菜单"）：同一网段里 A 机器要装 Rocky、B 机器要装
        Ubuntu，第一次引导就该分开，而不是都进同一个交互菜单再手选。
        """
        if self.mac_boot_resolver is not None:
            try:
                override = self.mac_boot_resolver(mac, arch, is_ipxe) or ""
            except Exception as exc:  # noqa: BLE001 - 解析失败不能阻断引导
                self._log("warn", f"按 MAC 解析引导目标失败 {mac}：{exc}")
                override = ""
            if override:
                return override, "按 MAC 覆盖"

        if is_ipxe:
            # iPXE 二次请求必须发菜单脚本 URL；发固件本体会让它反复加载自身
            return self.ipxe_menu_url, "iPXE 菜单脚本"
        return self._boot_file_for(arch), "PXE 固件"

    def _boot_file_for(self, arch: str) -> str:
        """按 arch 取引导文件名；该架构没就绪时退回 BIOS 固件并告警。

        退回 BIOS 对 UEFI -only 的服务器（浪潮/超聚变/联想新机型）仍然导不动，
        但比一声不响地发空文件名好——日志里能看到缺哪个架构的文件，
        页面「引导文件（固件）」面板也会标出缺失项。
        """
        name = self.boot_files.get(arch)
        if name:
            return name
        fallback = self.boot_files.get("bios", "")
        if fallback and arch not in ("bios", ""):
            self._log("warn", f"缺少 {arch} 架构的引导文件，临时退回 BIOS 固件 "
                              f"{fallback}；UEFI 专用服务器可能因此无法引导")
        return fallback

    def _offer(self, pkt: bytes, msg_type: int, mac: str, hostname: str,
               arch: str, boot: str, pxe: bool,
               as_proxy: bool = False) -> Optional[bytes]:
        """构造 OFFER / ACK 响应。

        ``as_proxy=True`` 时按 ProxyDHCP 行事：``yiaddr`` 恒为 0，不下发
        子网掩码 / 网关 / DNS / 租期，只补引导信息。
        """
        server_ip = socket.inet_aton(self.server_ip)
        reply_type = MSG_ACK if msg_type == MSG_REQUEST else MSG_OFFER

        yiaddr = b"\x00\x00\x00\x00"
        if not as_proxy and self.lease is not None:
            requested = ""
            opts = parse_options(pkt[_HEADER_LEN:])
            if opts.get(50):
                requested = socket.inet_ntoa(opts[50])
            else:
                ciaddr = socket.inet_ntoa(pkt[12:16])
                if ciaddr != "0.0.0.0":
                    requested = ciaddr
            ip = self.lease.allocate(mac, requested, hostname, arch,
                                     commit=(msg_type == MSG_REQUEST))
            if not ip:
                return self._nak(pkt, "地址池已耗尽，无可用地址")
            if msg_type == MSG_REQUEST and requested and ip != requested:
                return self._nak(pkt, f"请求的地址 {requested} 不可用")
            yiaddr = socket.inet_aton(ip)
        # proxy 模式恒不分配地址，由网络中真实 DHCP 负责

        # next-server：有引导文件时指向本服务，客户端据此发起 TFTP 请求
        next_server = server_ip if (pxe and boot) else b"\x00\x00\x00\x00"

        out = bytearray()
        out += bytes([2, 1, 6, 0])                 # op=bootreply, htype=ethernet, hlen=6
        out += pkt[4:8]                            # xid 原样返回
        out += b"\x00\x00" + pkt[10:12]            # secs=0, flags 原样返回（含广播位）
        out += pkt[12:16]                          # ciaddr
        out += yiaddr
        out += next_server                         # siaddr = next-server
        out += pkt[24:28]                          # giaddr
        out += pkt[28:44]                          # chaddr
        out += b"\x00" * 64                        # sname
        file_bytes = boot.encode("utf-8")[:127]
        if boot:
            boot = boot.replace("$MAC$", mac).replace("$IP$", socket.inet_ntoa(yiaddr))
            file_bytes = boot.encode("utf-8")[:127]
        out += file_bytes + b"\x00" * (128 - len(file_bytes))
        out += MAGIC_COOKIE

        out += encode_option(53, bytes([reply_type]))
        out += encode_option(54, server_ip)        # server identifier

        if not as_proxy and self.lease is not None:
            out += encode_option(51, struct.pack(">I", self.lease.lease_seconds))
            out += encode_option(1, socket.inet_aton(self.lease.subnet_mask or self.subnet_mask))
            if self.domain_name:
                out += encode_option(15, self.domain_name.encode("utf-8")[:255])
            if self.router:
                out += encode_option(3, socket.inet_aton(self.router))
            for dns in self.dns_servers:
                try:
                    out += encode_option(6, socket.inet_aton(dns))
                except OSError:
                    continue
            for ntp in self.ntp_servers:
                try:
                    out += encode_option(4, socket.inet_aton(ntp))
                except OSError:
                    continue

        if pxe:
            if self.send_pxe_opts:
                out += encode_option(60, b"PXEClient")
                # Option 66/67 与 file/siaddr 字段冗余下发，兼容只认 option 的固件
                out += encode_option(66, self.server_ip.encode("ascii"))
                out += encode_option(67, file_bytes)
            if self.opt43:
                out += encode_option(43, self.opt43)

        # UUID/GUID 原样回传，部分固件校验此字段
        opts = parse_options(pkt[_HEADER_LEN:])
        if opts.get(97):
            out += encode_option(97, opts[97])

        out += bytes([255])                        # end
        return bytes(out)

    def _nak(self, pkt: bytes, message: str) -> bytes:
        """构造 NAK 响应。"""
        out = bytearray()
        out += bytes([2, 1, 6, 0])
        out += pkt[4:8]
        out += b"\x00\x00" + pkt[10:12]
        out += pkt[12:16]
        out += b"\x00\x00\x00\x00"                 # yiaddr
        out += b"\x00\x00\x00\x00"                 # siaddr
        out += pkt[24:28]
        out += pkt[28:44]
        out += b"\x00" * 64                        # sname
        out += b"\x00" * 128                       # file
        out += MAGIC_COOKIE
        out += encode_option(53, bytes([MSG_NAK]))
        out += encode_option(54, socket.inet_aton(self.server_ip))
        out += encode_option(56, message.encode("utf-8"))
        out += bytes([255])
        return bytes(out)

    def _targets(self, pkt: bytes, resp: bytes, addr: tuple[str, int],
                 port: Optional[int] = None) -> list[tuple[str, int]]:
        """决定响应发往何处，返回一个或多个目标地址。

        广播一律用**子网定向广播**而不是 255.255.255.255：Windows 没有
        SO_BINDTODEVICE，发往 255.255.255.255 的包由**默认路由**选出接口，
        而不是由 socket 绑定的地址决定。多网卡机器（物理网卡 + VMware 虚拟网卡
        + 代理隧道 TAP）上，默认路由往往落在别的网卡上，于是 OFFER 从错误的
        网卡发出，同一广播域内的 PXE 客户端永远收不到——现象正是"服务显示
        已启动、能收到 DISCOVER、replied 也在涨，但客户端一直停在
        PXE-E51 No DHCP offers received"。子网定向广播（如 192.168.1.255）
        走直连路由，出接口确定正确。

        三种情况：

        1. **ProxyDHCP**（4011，或 proxy 模式下的 67）：客户端没有地址时
           ``recvfrom`` 拿到的来源是 ``0.0.0.0``。早年这里直接回给来源地址，
           于是响应被发去 0.0.0.0——客户端什么都收不到，proxy 模式形同虚设。
           现在来源不可用时退回广播的 68 端口（PXE 规范规定 ProxyDHCP 的
           响应发往客户端的 DHCP 客户端端口）。
        2. **完整 DHCP，客户端已带 ciaddr**（RENEWING / REBINDING）：单播
           给它，避免无谓广播。
        3. **完整 DHCP，客户端还没有地址**：RFC 2131 §4.1 要求"请求没置
           广播位时单播、置了才广播"。但此刻客户端尚未把 yiaddr 配到自己
           身上，单播要等 ARP 解析，个别固件不理会这个地址的 ARP。所以两种
           各发一份：广播保底，单播满足严格要求广播位的固件。两份响应的
           xid / yiaddr / 内容完全相同，客户端按 xid 去重，不会混淆。

        广播一律**受限广播 + 子网定向广播各一份**，见
        :attr:`broadcast_targets` 的说明——只发子网定向广播会让只认
        255.255.255.255 的客户端固件永远收不到响应。
        """
        listen_port = self.port if port is None else port
        broadcasts = self.broadcast_targets

        if self.mode == "proxy" or listen_port == 4011:
            out: list[tuple[str, int]] = []
            src_ip = addr[0] if addr else ""
            src_port = addr[1] if addr and len(addr) > 1 else 0
            if src_ip and src_ip not in ("0.0.0.0", ""):
                # 客户端已有地址（iPXE 二次请求、ProxyDHCP 发现等）：直接回给它。
                #
                # 除了标准的 68，还必须回客户端的**实际源端口**：联想
                # ThinkSystem 的 UEFI PXE 栈拿到地址后，会从 **4011** 端口发
                # ProxyDHCP 发现请求并在 4011 上等响应。只回 68 时它的 68 端口
                # 并未监听，于是回 ICMP port unreachable（Windows 侧表现为下一次
                # recvfrom 抛 WinError 10054），客户端收不到引导信息就一直重发
                # REQUEST，永远进不到 TFTP——现象是 DHCP 统计 received/replied
                # 都在涨、errors 也在涨，但 tftp.requests 恒为 0。
                # dict.fromkeys 去重：源端口本就是 68 时不重复发送。
                for p in dict.fromkeys((68, src_port)):
                    if p:
                        out.append((src_ip, p))
            out.extend(broadcasts)
            return out

        opts = parse_options(resp[_HEADER_LEN:])
        if opts.get(53) and opts[53][0] == MSG_NAK:
            return list(broadcasts)

        ciaddr = pkt[12:16]
        if ciaddr != b"\x00\x00\x00\x00":
            return [(socket.inet_ntoa(ciaddr), 68)]

        targets = list(broadcasts)
        flags = struct.unpack(">H", pkt[10:12])[0]
        yiaddr = socket.inet_ntoa(resp[16:20])
        if not (flags & 0x8000) and yiaddr not in ("0.0.0.0", ""):
            targets.append((yiaddr, 68))
        return targets
