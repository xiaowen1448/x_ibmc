"""集中配置，全部支持环境变量覆盖。"""

from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path

# 先加载 xibmc.env / .env，再读取下面这些 os.environ —— 顺序不能颠倒。
# 本模块在 import 时就把配置算成模块级常量，环境变量晚注入就等于没注入。
# 真实环境变量仍然优先于文件值（见 envfile.load_env 的 override=False）。
from .envfile import load_env

load_env()

# 项目根目录（x_ibmc/）
BASE_DIR = Path(__file__).resolve().parent.parent

DATA_DIR = Path(os.environ.get("XIBMC_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "xibmc.db"

# 前端静态资源目录：默认使用 web-xibmc 构建产物（Vue3 SPA，
# 由 scripts\build-web.bat 生成）；XIBMC_WEB_DIST 可指向自定义产物目录。
WEB_DIST = (
    Path(os.environ["XIBMC_WEB_DIST"])
    if os.environ.get("XIBMC_WEB_DIST")
    else BASE_DIR / "web-xibmc" / "dist"
)

# 系统镜像（ISO）目录：装机时从这里选择 ISO 挂载/分发
ISO_DIR = Path(os.environ.get("XIBMC_ISO_DIR", DATA_DIR / "images"))
ISO_DIR.mkdir(parents=True, exist_ok=True)

# ISO 上传上限（GB）：超过则拒绝，避免误传撑满磁盘
ISO_UPLOAD_MAX_GB = float(os.environ.get("XIBMC_ISO_UPLOAD_MAX_GB", "20"))

# 允许作为"本机路径"来源的目录根（分号分隔）。留空表示不限制盘符，
# 但仍拒绝系统敏感目录。x_ibmc 跑在运维笔记本上，默认放开由使用者自行判断。
ISO_SOURCE_ROOTS = [
    p.strip() for p in os.environ.get("XIBMC_ISO_SOURCE_ROOTS", "").split(";") if p.strip()
]

# 禁止作为"本机路径"来源的目录前缀（防止把系统关键文件当 ISO 暴露给 BMC）
ISO_SOURCE_DENY_PREFIXES = tuple(
    p.lower() for p in (
        os.environ.get("WINDIR", r"C:\Windows"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ) if p
)

# 驱动包目录 / 工具目录（供资产库登记与校验）
DRIVER_DIR = Path(os.environ.get("XIBMC_DRIVER_DIR", DATA_DIR / "drivers"))
DRIVER_DIR.mkdir(parents=True, exist_ok=True)
TOOL_DIR = Path(os.environ.get("XIBMC_TOOL_DIR", DATA_DIR / "tools"))
TOOL_DIR.mkdir(parents=True, exist_ok=True)

# 硬件配置 / SN 报表导出目录
REPORT_DIR = Path(os.environ.get("XIBMC_REPORT_DIR", DATA_DIR / "reports"))
REPORT_DIR.mkdir(parents=True, exist_ok=True)

# 界面品牌资源目录（自定义 logo 图片落盘处）
BRAND_DIR = Path(os.environ.get("XIBMC_BRAND_DIR", DATA_DIR / "brand"))
BRAND_DIR.mkdir(parents=True, exist_ok=True)

# 自定义 logo 上传上限（字节）：logo 是小图，2 MB 足够，防止误传大文件
BRAND_LOGO_MAX_BYTES = int(os.environ.get("XIBMC_BRAND_LOGO_MAX_BYTES", str(2 * 1024 ** 2)))

# 界面品牌默认值（未自定义时使用）
BRAND_DEFAULT_TITLE = os.environ.get("XIBMC_BRAND_TITLE", "x_ibmc 批量带外控制台")
BRAND_DEFAULT_NAME = os.environ.get("XIBMC_BRAND_NAME", "x_ibmc")

SUPPORT_DIR = Path(os.environ.get("XIBMC_SUPPORT_DIR", DATA_DIR / "support"))
SUPPORT_DIR.mkdir(parents=True, exist_ok=True)

IMPLEMENTATION_DIR = Path(os.environ.get("XIBMC_IMPLEMENTATION_DIR", DATA_DIR / "implementation"))
IMPLEMENTATION_DIR.mkdir(parents=True, exist_ok=True)

# ---------------- Go PXE 引擎（netboot） ----------------
# PXE 网络层（DHCP/ProxyDHCP、TFTP、HTTP Boot、SMB）由 Go 二进制 netboot 承担，
# 源码在仓库 _netboot_ref/（上游 sky22333/netboot 快照），用
# `python tools_pxe/build_netboot.py` 构建。Python 只负责托管进程与调用它的
# /api/v1 管理接口，自身不再起 DHCP/TFTP。
GO_PXE_SRC = Path(os.environ.get("XIBMC_GO_PXE_SRC", BASE_DIR / "_netboot_ref"))
GO_PXE_BIN = Path(
    os.environ.get(
        "XIBMC_GO_PXE_BIN",
        GO_PXE_SRC / "bin" / ("netboot.exe" if os.name == "nt" else "netboot"),
    )
)
# 管理端只绑回环：外部访问一律经 Python 的 /api/pxe-local/go/* 代理
GO_PXE_HOST = os.environ.get("XIBMC_GO_PXE_HOST", "127.0.0.1")
GO_PXE_PORT = int(os.environ.get("XIBMC_GO_PXE_PORT", "9777"))
# Go 侧数据目录（sqlite / 日志），与 Python 的 data/pxe 共享以便共用引导文件
GO_PXE_DATA_DIR = Path(os.environ.get("XIBMC_GO_PXE_DATA_DIR", DATA_DIR / "pxe"))
# HTTP Boot 监听端口（Go 侧 httpboot.addr）
GO_PXE_HTTP_PORT = int(os.environ.get("XIBMC_GO_PXE_HTTP_PORT", "8788"))

# ---------------- netboot.xyz 引导层（第一阶段固件与菜单产物） ----------------
# 第一阶段固件一律用官方 iPXE 二进制（boot.ipxe.org 下载，见
# pxe_local/bootfiles.py）；netboot.xyz 的菜单/引导产物（iPXE 二进制 +
# 上游菜单）由 tools_pxe/fetch_netbootxyz.py 落到 data/pxe/netbootxyz/，
# 服务端按需引用，不再从源码构建改版 ROM。
NETBOOTXYZ_DIR = Path(os.environ.get("XIBMC_NETBOOTXYZ_DIR",
                                     DATA_DIR / "pxe" / "netbootxyz"))
# 启动探活超时（秒）
GO_PXE_START_TIMEOUT = float(os.environ.get("XIBMC_GO_PXE_START_TIMEOUT", "20"))

# 远端日志拉取（Linux SSH / Windows SSH+WinRM）
LOG_PULL_DIR = Path(os.environ.get("XIBMC_LOG_PULL_DIR", DATA_DIR / "logpull"))
LOG_PULL_DIR.mkdir(parents=True, exist_ok=True)

# 单次采集的体积 / 文件数上限：日志动辄几个 GB，超限截断而不是把磁盘撑满
LOG_PULL_MAX_BYTES = int(os.environ.get("XIBMC_LOG_PULL_MAX_BYTES", str(512 * 1024 ** 2)))
LOG_PULL_MAX_FILES = int(os.environ.get("XIBMC_LOG_PULL_MAX_FILES", "2000"))

# 保留最近多少个任务归档，超出按创建时间删旧
LOG_PULL_KEEP = int(os.environ.get("XIBMC_LOG_PULL_KEEP", "20"))

# 连接与单条命令超时（秒）
LOG_PULL_TIMEOUT = float(os.environ.get("XIBMC_LOG_PULL_TIMEOUT", "120"))

# 并发采集的任务数
LOG_PULL_WORKERS = int(os.environ.get("XIBMC_LOG_PULL_WORKERS", "2"))

# 导出报表时单台设备的采集超时（秒）：避免个别设备无响应拖死整批导出
EXPORT_COLLECT_TIMEOUT = float(os.environ.get("XIBMC_EXPORT_TIMEOUT", "60"))

# BMC 访问本机 HTTP 服务时使用的地址（虚拟媒体挂 ISO 用）：
# 必须是 BMC 带外网能访问到的本机地址，例如 http://192.168.0.100:8787
MEDIA_BASE_URL = os.environ.get("XIBMC_MEDIA_BASE_URL", "")

# 单次扫描的最大主机数（防止误填大网段把带外网打爆）
MAX_SCAN_HOSTS = int(os.environ.get("XIBMC_MAX_SCAN_HOSTS", "4096"))

# 扫描时的并发探测数（大网段下限流，避免瞬间打满连接）
SCAN_CONCURRENCY = int(os.environ.get("XIBMC_SCAN_CONCURRENCY", "128"))

# BMC 登录与状态采集并发：与地址探测隔离，慢设备不能堵住后续主机
SCAN_DEEP_CONCURRENCY = int(os.environ.get("XIBMC_SCAN_DEEP_CONCURRENCY", "8"))

def _detect_lan_ip() -> str:
    """自动检测本机局域网 IPv4 地址。

    策略：
    1. 先读取默认路由所在接口的 IP（最贴近真实业务网段）；
    2. 再回退到 RFC1918 私有地址，优先 192.168.x.x（小局域网最常用）；
    3. 避开链路本地、Docker/WSL/VMware 等虚拟接口；
    4. 均失败时返回 0.0.0.0（监听所有接口）。
    """
    _PREFERRED_SUBNETS = (
        ipaddress.ip_network("192.168.0.0/16"),
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
    )
    _SKIP_NETWORKS = (
        ipaddress.ip_network("169.254.0.0/16"),
        ipaddress.ip_network("198.18.0.0/15"),
    )

    def _score(ip_str: str) -> tuple[int, str]:
        addr = ipaddress.ip_address(ip_str)
        if addr.version != 4 or addr.is_loopback or addr.is_unspecified:
            return (999, ip_str)
        for skip in _SKIP_NETWORKS:
            if addr in skip:
                return (999, ip_str)
        for idx, net in enumerate(_PREFERRED_SUBNETS):
            if addr in net:
                return (idx, ip_str)
        return (999, ip_str)

    def _best(candidates: list[str]) -> str | None:
        valid = [ip for ip in candidates if _score(ip)[0] < 999]
        if not valid:
            return None
        valid.sort(key=lambda ip: _score(ip))
        return valid[0]

    # 方法 1：读取默认路由所在接口的 IP（优先）
    try:
        with open("/proc/net/route", "r", encoding="utf-8") as f:
            for line in f.readlines()[2:]:
                parts = line.strip().split()
                if len(parts) >= 4 and parts[1] == "00000000":
                    iface = parts[0]
                    break
            else:
                iface = None
        if iface:
            import subprocess
            out = subprocess.check_output(
                ["ip", "-4", "addr", "show", iface],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
            )
            import re
            for m in re.finditer(r"inet (\d+\.\d+\.\d+\.\d+)", out):
                ip_str = m.group(1)
                score = _score(ip_str)
                if score[0] < 999:
                    return ip_str
    except Exception:
        pass

    # 方法 2：解析主机名，取最优 IPv4
    try:
        hostname = socket.gethostname()
        best = _best(socket.gethostbyname_ex(hostname)[2])
        if best:
            return best
    except Exception:
        pass

    # 方法 3：通过 UDP socket 获取出口 IP，再过滤
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            score = _score(ip)
            if score[0] < 999:
                return ip
    except Exception:
        pass

    # 兜底：监听所有接口
    return "0.0.0.0"



HOST = os.environ.get("XIBMC_HOST") or _detect_lan_ip()
PORT = int(os.environ.get("XIBMC_PORT", "8787"))

# 单批并发操作的 BMC 数量上限（BMC 并发能力有限，避免打爆带外网）
MAX_CONCURRENCY = int(os.environ.get("XIBMC_CONCURRENCY", "8"))

# 凭据加密密钥 —— 生产环境务必通过环境变量注入并妥善保管
SECRET_KEY = os.environ.get("XIBMC_SECRET", "change-me-xibmc")

# BMC 自签证书：默认跳过校验。生产可改为 True 并配置可信 CA
VERIFY_TLS = os.environ.get("XIBMC_VERIFY_TLS", "0") == "1"

# 网络探测/请求超时（秒）—— 连接阶段用，快速判定设备是否可达
DEFAULT_TIMEOUT = float(os.environ.get("XIBMC_TIMEOUT", "10"))

# BMC 单个资源的读取超时（秒）。
# 部分浪潮机型响应极慢：CS5280F3（iBMC 4.18.00）实测 Chassis/Power 需 16.6 秒、
# Managers/EthernetInterfaces 需 11.6 秒，Memory 集合需 9.2 秒。若读取超时仍取
# DEFAULT_TIMEOUT（10 秒），这些分区会被超时截断并被 except 静默跳过，表现为
# "采集成功但 psus/drives/nics 时有时无"，且 warnings 为空、难以定位。
# 因此连接阶段保持短超时，仅放宽读取阶段。
READ_TIMEOUT = float(os.environ.get("XIBMC_READ_TIMEOUT", "60"))

# 单台 BMC 库存明细的并发请求数；老款 ISBMC 串行采集耗时过长
INVENTORY_CONCURRENCY = int(os.environ.get("XIBMC_INVENTORY_CONCURRENCY", "8"))

# 单台 BMC 完整库存采集的总预算；超时仍返回已采到的基本信息
HARDWARE_COLLECT_TIMEOUT = float(os.environ.get("XIBMC_HARDWARE_COLLECT_TIMEOUT", "180"))

# RAID 阵列异步操作（建卷/删除/初始化）的任务轮询超时（秒）。
# 大阵列的 FullInit 可能跑很久，故默认值明显大于普通请求超时。
RAID_TASK_TIMEOUT = int(os.environ.get("XIBMC_RAID_TASK_TIMEOUT", "300"))

# PXE 服务器配置
# 远程 PXE 服务器地址（如果为空则使用本机）
PXE_SERVER_HOST = os.environ.get("XIBMC_PXE_SERVER_HOST", "")
PXE_SERVER_PORT = int(os.environ.get("XIBMC_PXE_SERVER_PORT", "22"))
PXE_SERVER_USER = os.environ.get("XIBMC_PXE_SERVER_USER", "")
PXE_SERVER_PASS = os.environ.get("XIBMC_PXE_SERVER_PASS", "")

# PXE 服务器路径配置
PXE_TFTP_ROOT = os.environ.get("XIBMC_PXE_TFTP_ROOT", "/var/lib/tftpboot")
PXE_HTTP_ROOT = os.environ.get("XIBMC_PXE_HTTP_ROOT", "/var/www/html/xibmc")
PXE_CONFIG_DIR = os.environ.get("XIBMC_PXE_CONFIG_DIR", "/var/lib/tftpboot/pxelinux.cfg")
PXE_IMAGES_DIR = os.environ.get("XIBMC_PXE_IMAGES_DIR", "/var/lib/tftpboot/images")
PXE_UNATTENDED_DIR = os.environ.get("XIBMC_PXE_UNATTENDED_DIR", "/var/www/html/xibmc/unattended")

# PXE 网络配置
PXE_DHCP_RANGE_START = os.environ.get("XIBMC_PXE_DHCP_START", "192.168.10.200")
PXE_DHCP_RANGE_END = os.environ.get("XIBMC_PXE_DHCP_END", "192.168.10.250")
PXE_GATEWAY = os.environ.get("XIBMC_PXE_GATEWAY", "192.168.10.1")
PXE_DNS_SERVERS = os.environ.get("XIBMC_PXE_DNS", "8.8.8.8,8.8.4.4")
