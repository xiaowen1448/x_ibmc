"""netboot.xyz 引导层：ISO 内部引导文件探测 + 各家族 iPXE 引导行 + NBX 变量。

本模块是 PXE 服务端的"引导协议核心"，对外提供四样东西：

1. **``$$NBX_XXX$$`` 变量扩展**——本项目自有的应答文件变量命名空间
   （替代历史上的 iVentoy ``$$VT_XXX$$``）。变量在**下发时**按客户端展开，
   脚本源文件不改写（避免并发装机互相污染）。网上抄来的 kickstart /
   preseed / autoinstall 脚本可以把 ``$$VT_XXX$$`` 直接改写成
   ``$$NBX_XXX$$`` 使用，语义一一对应。

2. **ISO 内部引导文件探测**——打开 ISO 现场认内核/initrd/引导文件，
   带缓存，一台机器装机过程中重复探测不会反复遍历 ISO。

3. **直启条目生成**——按家族生成 iPXE 引导行，全部走 eiso 按需读：

   - Ubuntu：``kernel/initrd`` 走 eiso，``root=/dev/ram0 ramdisk_size=N
     url=<整块 ISO>`` 把镜像下进 tmpfs（**stock iPXE 即可**，不再依赖
     任何改版 ROM 的 HTTP 块设备）；
   - RHEL 系（CentOS/Rocky/Alma/openEuler/Kylin/Fedora）：
     ``inst.repo=<eiso 根>/``，anaconda 按需读 Packages/repodata；
   - Debian：preseed（``auto url=``）；
   - SUSE/SLES：autoyast；
   - Windows：wimboot 五件套取自 eiso；
   - ESXi：chain ``bootx64.efi`` + 动态 boot.cfg。

4. **无内核/initrd 的介质**（live 工具盘、PE）不再尝试整盘 sanboot
   （stock iPXE 没有 HTTP 块设备，必烂屏），改为给出明确提示并可选项地
   chain 到上游 netboot.xyz 菜单，由上游的正规 live 镜像入口接管。
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Optional

log = logging.getLogger("xibmc.pxe_local.nbx")

# ------------------------- NBX 变量 -------------------------

#: 支持的变量名清单（文档与校验共用）。
NBX_VARIABLES: tuple[str, ...] = (
    # 客户端标识
    "NBX_CLIENT_MAC_COLON_LOWER", "NBX_CLIENT_MAC_COLON_UPPER",
    "NBX_CLIENT_MAC_DASH_LOWER", "NBX_CLIENT_MAC_DASH_UPPER",
    # 网络
    "NBX_CLIENT_IP", "NBX_SERVER_IP", "NBX_NET_MASK", "NBX_NET_MASK_LEN",
    "NBX_GATEWAY", "NBX_DNS", "NBX_HTTP_PORT", "NBX_HTTP_URL",
    # 当前镜像
    "NBX_ISO_ID", "NBX_ISO_PMD5", "NBX_ISO_URL", "NBX_ISO_FILE_URL",
    "NBX_MENU_URL",
)

#: ``$$NBX_XXX$$`` 的匹配式：两侧各两个 $
_NBX_RE = re.compile(r"\$\$(NBX_[A-Z0-9_]+)\$\$")

#: 历史 iVentoy 变量名 → NBX 变量名。用于把存量应答文件一键迁移，
#: 也让人能看懂"老脚本里的 $$VT_*$$ 对应这里哪个值"。
VT_TO_NBX: dict[str, str] = {
    "VT_MAC_COLON_LOWER": "NBX_CLIENT_MAC_COLON_LOWER",
    "VT_MAC_COLON_UPPER": "NBX_CLIENT_MAC_COLON_UPPER",
    "VT_MAC_DASH_LOWER": "NBX_CLIENT_MAC_DASH_LOWER",
    "VT_MAC_DASH_UPPER": "NBX_CLIENT_MAC_DASH_UPPER",
    "VT_LOCAL_IP": "NBX_CLIENT_IP",
    "VT_SERVER_IP": "NBX_SERVER_IP",
    "VT_NET_MASK": "NBX_NET_MASK",
    "VT_NET_MASK_LEN": "NBX_NET_MASK_LEN",
    "VT_GATEWAY": "NBX_GATEWAY",
    "VT_DNS": "NBX_DNS",
    "VT_HTTP_PORT": "NBX_HTTP_PORT",
    "VT_IMG_ID": "NBX_ISO_ID",
    "VT_IMG_PMD5": "NBX_ISO_PMD5",
    "VT_IMG_ID_HTTP_URL": "NBX_ISO_URL",
    "VT_IMG_PMD5_HTTP_URL": "NBX_ISO_URL",
}


def _mask_to_len(mask: str) -> str:
    """``255.255.255.0`` → ``24``；解析不了返回空串。"""
    try:
        parts = [int(p) for p in (mask or "").split(".")]
        if len(parts) != 4 or any(p < 0 or p > 255 for p in parts):
            return ""
        bits = "".join(f"{p:08b}" for p in parts)
        return str(bits.count("1"))
    except ValueError:
        return ""


@dataclass
class NbxContext:
    """一台客户端一次装机过程的变量上下文。"""

    mac: str = ""
    client_ip: str = ""
    server_ip: str = ""
    net_mask: str = ""
    gateway: str = ""
    dns: str = ""
    http_port: str = ""
    # 镜像引用：EisoRef 或其等价物（有 iso_id/pmd5 即可）
    img: Any = None

    def values(self) -> dict[str, str]:
        # MAC 归一成冒号形式：DHCP 选项与 iPXE 上报的都可能是短横线形式，
        # 不归一的话 kickstart 的 --device= 拿到短横线会匹配不上网卡。
        mac = (self.mac or "").strip().lower().replace("-", ":")
        colon_lower = mac
        colon_upper = mac.upper()
        dash_lower = colon_lower.replace(":", "-")
        dash_upper = colon_upper.replace(":", "-")
        img = self.img
        img_id = str(getattr(img, "iso_id", "") or "")
        img_pmd5 = str(getattr(img, "pmd5", "") or "")
        base = f"http://{self.server_ip}:{self.http_port}" if self.server_ip else ""
        return {
            "NBX_CLIENT_MAC_COLON_LOWER": colon_lower,
            "NBX_CLIENT_MAC_COLON_UPPER": colon_upper,
            "NBX_CLIENT_MAC_DASH_LOWER": dash_lower,
            "NBX_CLIENT_MAC_DASH_UPPER": dash_upper,
            "NBX_CLIENT_IP": self.client_ip,
            "NBX_SERVER_IP": self.server_ip,
            "NBX_NET_MASK": self.net_mask,
            "NBX_NET_MASK_LEN": _mask_to_len(self.net_mask),
            "NBX_GATEWAY": self.gateway,
            "NBX_DNS": self.dns,
            "NBX_HTTP_PORT": self.http_port,
            "NBX_HTTP_URL": base,
            "NBX_ISO_ID": img_id,
            "NBX_ISO_PMD5": img_pmd5,
            "NBX_ISO_URL": (f"{base}/pxe/eiso/id/{img_id}" if img_id else
                            (f"{base}/pxe/eiso/pmd5/{img_pmd5}" if img_pmd5 else "")),
            "NBX_ISO_FILE_URL": (f"{base}/pxe/riso/id/{img_id}" if img_id else
                                 (f"{base}/pxe/riso/pmd5/{img_pmd5}" if img_pmd5 else "")),
            # 菜单地址由调用方按客户端网段解析后回填（渲染出口注入）
            "NBX_MENU_URL": "",
        }


def expand_variables(text: str, ctx: NbxContext) -> str:
    """把应答文件里的 ``$$NBX_XXX$$`` 展开成当前客户端的值。

    未识别的变量名**原样保留**并在日志里点名：静默替换成空串会让脚本
    少一段配置却看不出原因，而保留字面量至少能在安装日志里搜到。
    """
    if not text or "$$NBX_" not in text:
        return text
    values = ctx.values()

    def _sub(match: re.Match) -> str:
        name = match.group(1)
        if name in values:
            return values[name]
        log.warning("应答文件里出现不支持的变量 %s，原样保留", name)
        return match.group(0)

    return _NBX_RE.sub(_sub, text)


def migrate_vt_variables(text: str) -> str:
    """把存量应答文件里的 ``$$VT_XXX$$`` 改写成 ``$$NBX_XXX$$``。

    只做名字映射，不展开值：迁移后的文件仍是模板，下发时才展开。
    未知的 ``$$VT_XXX$$`` 原样保留并在日志点名。
    """
    if not text or "$$VT_" not in text:
        return text

    def _sub(match: re.Match) -> str:
        name = match.group(1)
        target = VT_TO_NBX.get(name)
        if target:
            return f"$${target}$$"
        log.warning("无法迁移的 iVentoy 变量 %s，请人工确认替代值", name)
        return match.group(0)

    return re.sub(r"\$\$(VT_[A-Z0-9_]+)\$\$", _sub, text)


# ------------------------- ISO 内部引导文件探测 -------------------------

#: 各角色的候选路径（ISO 内绝对路径，大小写按 Joliet/RR 的真实拼写）。
#: 顺序即优先级：同角色多个发行版摆法不同，取第一个命中的。
_KERNEL_CANDIDATES: tuple[str, ...] = (
    "/casper/vmlinuz",                    # Ubuntu
    "/install.amd/vmlinuz",               # Debian / Ubuntu 早期
    "/images/pxeboot/vmlinuz",            # CentOS / RHEL / Rocky / Alma / openEuler
    "/boot/x86_64/loader/linux",          # openSUSE / SLES
    "/boot/i386/loader/linux",
    "/sysresccd/boot/x86_64/vmlinuz",     # SystemRescue 6+
    "/isolinux/vmlinuz",                  # 通用
    "/live/vmlinuz",                      # 部分 live 介质
)
_INITRD_CANDIDATES: tuple[str, ...] = (
    "/casper/initrd",
    "/install.amd/initrd.gz",
    "/images/pxeboot/initrd.img",
    "/boot/x86_64/loader/initrd",
    "/sysresccd/boot/x86_64/sysresccd.img",
    "/isolinux/initrd.img",
)
_WINDOWS_CANDIDATES: dict[str, tuple[str, ...]] = {
    "bootmgr": ("/bootmgr",),
    "bootmgr.efi": ("/bootmgr.efi",),
    "bcd": ("/boot/bcd", "/Boot/BCD"),
    "boot.sdi": ("/boot/boot.sdi", "/Boot/boot.sdi"),
    "boot.wim": ("/sources/boot.wim", "/boot/boot.wim"),
}
_ESXI_CANDIDATES: dict[str, tuple[str, ...]] = {
    "boot.cfg": ("/boot.cfg",),
    "mboot.c32": ("/mboot.c32",),
    "bootx64.efi": ("/efi/boot/bootx64.efi",),
}
#: RHEL 系的安装源判定：有 .treeinfo 或 repodata/Packages 就认为 ISO 根
#: 可以直接当 inst.repo 用（anaconda 认这两种布局）
_REPO_FILE_MARKERS: tuple[str, ...] = ("/.treeinfo", "/treeinfo")
_REPO_DIR_MARKERS: tuple[str, ...] = ("/repodata", "/Packages")


@dataclass
class IsoProbe:
    """一个 ISO 的引导文件探测结果。"""

    kernel: str = ""
    initrd: str = ""
    windows: dict[str, str] = field(default_factory=dict)
    esxi: dict[str, str] = field(default_factory=dict)
    repo_ready: bool = False
    # 探测耗时（秒），仅用于日志
    elapsed: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "kernel": self.kernel, "initrd": self.initrd,
            "windows": dict(self.windows), "esxi": dict(self.esxi),
            "repo_ready": self.repo_ready, "elapsed": round(self.elapsed, 3),
        }


class _ProbeCache:
    """探测结果缓存：key = (ISO 路径, mtime_ns, size)。"""

    def __init__(self, capacity: int = 64):
        self._items: dict[tuple[str, int, int], IsoProbe] = {}
        self._lock = threading.Lock()
        self._capacity = capacity

    def get(self, key: tuple[str, int, int]) -> Optional[IsoProbe]:
        with self._lock:
            return self._items.get(key)

    def put(self, key: tuple[str, int, int], probe: IsoProbe) -> None:
        with self._lock:
            if len(self._items) >= self._capacity:
                # 直接清半仓：探测很便宜（一次 ISO 根目录列举），不值得上 LRU
                for stale in list(self._items)[: self._capacity // 2]:
                    self._items.pop(stale, None)
            self._items[key] = probe


_PROBE_CACHE = _ProbeCache()


def probe_iso(handle, filename: str = "") -> IsoProbe:
    """探测 ISO 内部的引导文件路径（带缓存）。

    ``handle`` 是 ``eiso.IsoHandle``；``filename`` 只用于日志。
    任何异常都吞掉返回空 probe——菜单渲染不能因为一个坏 ISO 整体失败。
    """
    import time as _time

    path = str(getattr(handle, "path", ""))
    try:
        st = handle.path.stat()
        key = (path, st.st_mtime_ns, st.st_size)
    except OSError:
        key = (path, 0, 0)
    cached = _PROBE_CACHE.get(key)
    if cached is not None:
        return cached

    started = _time.monotonic()
    probe = IsoProbe()
    try:
        # kernel / initrd
        for cand in _KERNEL_CANDIDATES:
            if handle.stat(cand) is not None:
                probe.kernel = cand
                break
        for cand in _INITRD_CANDIDATES:
            if handle.stat(cand) is not None:
                probe.initrd = cand
                break
        # Windows 五件套（含大小写回退）
        for role, cands in _WINDOWS_CANDIDATES.items():
            for cand in cands:
                if handle.stat(cand) is not None:
                    probe.windows[role] = cand
                    break
        # ESXi
        for role, cands in _ESXI_CANDIDATES.items():
            for cand in cands:
                if handle.stat(cand) is not None:
                    probe.esxi[role] = cand
                    break
        # RHEL 系安装源：根目录有标记即可当 inst.repo。
        # 注意 Windows/ESXi 介质根下也有 boot/ efi/ 之类目录，所以文件型
        # 标记（.treeinfo）优先，只有目录型标记命中且同时认得出内核时
        # 才算就绪——否则 Windows 会被误判成"可当 inst.repo"。
        for marker in _REPO_FILE_MARKERS:
            if handle.stat(marker) is not None:
                probe.repo_ready = True
                break
        if not probe.repo_ready and probe.kernel:
            for marker in _REPO_DIR_MARKERS:
                entry = handle.stat(marker)
                if entry is not None and entry.is_dir:
                    probe.repo_ready = True
                    break
    except Exception as exc:  # noqa: BLE001 - 探测失败按空结果走 generic 分支
        log.warning("探测 ISO 内部引导文件失败 %s: %s", filename or path, exc)
    probe.elapsed = _time.monotonic() - started
    _PROBE_CACHE.put(key, probe)
    return probe


# ------------------------- 直启条目生成 -------------------------

@dataclass
class BootEntry:
    """一个引导条目的渲染输入。"""

    ident: str
    label: str
    # eiso 虚拟寻址：id 或 pmd5（二选一，id 优先）
    iso_id: str = ""
    iso_pmd5: str = ""
    iso_name: str = ""
    os_family: str = ""
    # 应答文件在 unattended 目录下的名字（无人值守条目才有）
    answer_file: str = ""
    manual: bool = False
    # 构建器里逐条加的内核参数（模板菜单用）
    extra_args: str = ""
    # ISO 字节数（算 ramdisk_size 用）；0 = 现场查 eiso 索引
    iso_size: int = 0


def eiso_base(base_url: str, entry: BootEntry) -> str:
    """该条目引用的 eiso 根地址（按 id 优先，pmd5 兜底）。"""
    if entry.iso_id:
        return f"{base_url.rstrip('/')}/pxe/eiso/id/{entry.iso_id}"
    if entry.iso_pmd5:
        return f"{base_url.rstrip('/')}/pxe/eiso/pmd5/{entry.iso_pmd5}"
    return ""


def riso_url(base_url: str, entry: BootEntry) -> str:
    if entry.iso_id:
        return f"{base_url.rstrip('/')}/pxe/riso/id/{entry.iso_id}.iso"
    if entry.iso_pmd5:
        return f"{base_url.rstrip('/')}/pxe/riso/pmd5/{entry.iso_pmd5}.iso"
    return ""


#: ``url=`` 档把整块 ISO 下进 tmpfs，ramdisk 必须装得下它。
#: 余量 2GB：casper 解压 + 安装器自身也要占内存（写死 3.5GB 时桌面 ISO
#: 5.8GB 下到一半就被掐断，现场表现 "wget: connection closed prematurely"）。
_RAMDISK_HEADROOM_KB = 2 * 1024 * 1024
#: 超过这个门槛就在屏幕上提示需要多少内存，否则现场只看到
#: "failed to fetch stage2" / BusyBox，没有线索
_RAM_HINT_THRESHOLD_KB = 4 * 1024 * 1024


def ramdisk_size_kb(iso_size_bytes: int) -> tuple[int, str]:
    """ISO 大小 → ``(ramdisk_size KB, 内存需求提示)``。

    提示为 ``NEED-RAM>=N GB``（向上取整），不需要时空串。
    """
    if iso_size_bytes <= 0:
        return 3_500_000, ""                 # 旧默认值：拿不到大小时的回退
    kb = int(iso_size_bytes / 1024) + _RAMDISK_HEADROOM_KB
    need_gb = (kb // (1024 * 1024)) + 1
    note = ""
    if kb > _RAM_HINT_THRESHOLD_KB:
        note = f"NEED-RAM>={need_gb}GB-for-url-boot"
    return kb, note


def _iso_size_of(base_url: str, entry: BootEntry) -> int:
    """ISO 字节数（eiso 索引里记的扫描期大小；取不到返回 0）。"""
    from . import eiso

    ref = eiso.index().resolve(entry.iso_id or entry.iso_pmd5)
    return int(getattr(ref, "size", 0) or 0)


def _with_extra(args: str, extra: str) -> str:
    """把构建器里逐条加的 extra_args 拼到内核行尾部。"""
    extra = (extra or "").strip()
    return f"{args} {extra}" if extra else args


def boot_lines(base_url: str, ua_base: str, entry: BootEntry,
               probe: IsoProbe) -> list[str]:
    """生成一个直启条目的 iPXE 代码行。

    ``base_url`` 是本机对客户端公布的 HTTP 根（含端口）；``ua_base`` 是
    无人值守文件目录的对外地址；``probe`` 是 ``probe_iso`` 的结果。
    """
    root = eiso_base(base_url, entry)
    family = (entry.os_family or "").strip().lower()
    ram_note = ""
    ua_file = "" if entry.manual else (entry.answer_file or "")
    ks_url = f"{ua_base.rstrip('/')}/{ua_file}" if ua_file else ""
    lines = [f"echo Loading {entry.iso_name or entry.label} (direct ISO)..."]

    # ---------- Windows：wimboot 五件套，全部取自 eiso ----------
    if family.startswith("windows") or (probe.windows and not probe.kernel):
        lines += _windows_lines(base_url, root, ks_url, probe)
        return lines

    # ---------- ESXi：chain + 动态 boot.cfg ----------
    if family == "esxi" or (probe.esxi.get("boot.cfg")
                            and probe.esxi.get("mboot.c32") and not probe.kernel):
        lines += _esxi_lines(base_url, root, ks_url, entry, probe)
        return lines

    if not probe.kernel or not probe.initrd:
        # 认不出内核/initrd（live 工具盘、PE、杂项镜像）。stock iPXE 没有
        # HTTP 块设备，整盘 sanboot 必烂屏；给出明确提示，并（配了上游
        # netboot.xyz 时）把用户指向上游的正规 live 入口。
        return lines + [
            f"echo {entry.iso_name or entry.label}: no kernel/initrd inside "
            "this ISO",
            "echo live/tool ISOs are not direct-bootable with stock iPXE",
            "echo enable the upstream netboot.xyz menu for live images, or "
            "boot this ISO from local media",
            "sleep 5",
            "goto menu",
            "",
        ]

    kernel = f"{root}{probe.kernel}"
    initrd = f"{root}{probe.initrd}"

    # ---------- Ubuntu：kernel/initrd 走 eiso，squashfs 用 url= 进 tmpfs ----------
    # 形态对齐 netboot.xyz 的 ubuntu live-server 模板：stock iPXE 就能跑，
    # 不需要改版 ROM 的 HTTP 块设备。
    if family.startswith("ubuntu"):
        args = ["ip=dhcp"]
        if not entry.manual:
            args.append("autoinstall")
        size = entry.iso_size or _iso_size_of(base_url, entry)
        kb, note = ramdisk_size_kb(size)
        args.append("root=/dev/ram0")
        args.append(f"ramdisk_size={kb}")
        args.append(f"url={riso_url(base_url, entry)}")
        if note:
            ram_note = note
        # cloud-config-url=/dev/null 必须带：否则 subiquity 会去探
        # 169.254.169.254 云元数据服务，内网里直接卡住
        args.append("cloud-config-url=/dev/null")
        if ks_url:
            # ds=nocloud-net 放在 `---` 之前：`---` 之后的参数会被 casper
            # 抄进装机后系统的 bootloader，放后面会污染 GRUB_CMDLINE
            args.append(f"ds=nocloud-net;s={ks_url}/")
        args.append("---")
        kernel_line = f"kernel {kernel} {_with_extra(' '.join(args), entry.extra_args)}"
        # 内存提示挂在 kernel 命令之后：iPXE 的 ``||`` 是中段的命令分隔符，
        # 拼进 args 中段会把 url=/autoinstall 一起截断成 echo 的参数
        if ram_note:
            kernel_line += f" || echo {ram_note}"
        lines += [kernel_line, f"initrd {initrd}", "boot || goto failed", ""]
        return lines

    # ---------- RHEL 系：inst.repo 直接指向 ISO 内部目录 ----------
    if probe.repo_ready:
        args = [f"ip=dhcp", f"inst.repo={root}/"]
        if ks_url:
            # sendmac/sendsn 让 anaconda 上报网卡 MAC 与序列号，
            # 服务端据此渲染**这台机器**的应答文件（/pxe/ks?mac=...）
            args.append(f"inst.ks={ks_url} inst.ks.sendmac inst.ks.sendsn")
        lines += [
            f"kernel {kernel} {_with_extra(' '.join(args), entry.extra_args)}",
            f"initrd {initrd}",
            "boot || goto failed",
            "",
        ]
        return lines

    # ---------- Debian：preseed ----------
    if family.startswith("debian"):
        args = ["ip=dhcp"] if entry.manual else \
            ["auto=true", "priority=critical", "ip=dhcp"]
        if ks_url:
            args.append(f"auto url={ks_url}")
        lines += [
            f"kernel {kernel} {_with_extra(' '.join(args), entry.extra_args)}",
            f"initrd {initrd}",
            "boot || goto failed",
            "",
        ]
        return lines

    # ---------- SUSE：autoyast ----------
    if family in ("opensuse", "sles"):
        args = ["ip=dhcp"]
        if ks_url:
            args.append(f"autoyast={ks_url}")
        lines += [
            f"kernel {kernel} {_with_extra(' '.join(args), entry.extra_args)}",
            f"initrd {initrd}",
            "boot || goto failed",
            "",
        ]
        return lines

    # ---------- 兜底：认出内核就按 Linux 通用参数启动 ----------
    lines += [
        f"kernel {kernel} {_with_extra('ip=dhcp', entry.extra_args)}",
        f"initrd {initrd}",
        "boot || goto failed",
        "",
    ]
    return lines


def _windows_lines(base_url: str, root: str, ks_url: str,
                   probe: IsoProbe) -> list[str]:
    """wimboot 五件套（取自 eiso）+ autounattend.xml。

    形态对齐 netboot.xyz 的 ``windows.ipxe.j2``：``initrd -n`` 逐件映射，
    ``boot/bcd`` 与 ``Boot/BCD``、``boot/boot.sdi`` 与 ``Boot/boot.sdi``
    做大小写回退链——UDF 媒体上两种拼写都出现过，少一半就起不来。
    """
    wimboot = f"{base_url.rstrip('/')}/pxe/soft/wimboot"
    win = probe.windows
    lines = [f"kernel {wimboot}"]
    plan = (
        ("bootmgr", win.get("bootmgr", "/bootmgr"), False),
        ("bootmgr.efi", win.get("bootmgr.efi", "/bootmgr.efi"), False),
        ("bcd", win.get("bcd", "/boot/bcd"), True),
        ("boot.sdi", win.get("boot.sdi", "/boot/boot.sdi"), True),
        ("boot.wim", win.get("boot.wim", "/sources/boot.wim"), False),
    )
    for name, inner, has_alt in plan:
        src = f"{root}{inner}"
        if has_alt:
            # 大小写回退：`||` 让 iPXE 在 404 时试另一个候选
            alt = inner.replace("/boot/", "/Boot/")
            lines.append(f"initrd -n {name} {src} {name} || initrd -n {name} "
                         f"{root}{alt} {name}")
        else:
            lines.append(f"initrd -n {name} {src} {name}")
    if ks_url:
        # autounattend.xml 必须落在引导卷根目录，Setup 才会自动拾取
        lines.append(f"initrd -n autounattend.xml {ks_url} autounattend.xml")
    else:
        lines.append("echo WARNING: no autounattend file - setup will be interactive")
    lines += ["boot || goto failed", ""]
    return lines


def _esxi_lines(base_url: str, root: str, ks_url: str, entry: BootEntry,
                probe: IsoProbe) -> list[str]:
    """ESXi：chain bootx64.efi + 动态 boot.cfg（内核/模块地址走 eiso）。"""
    boot_cfg = f"{base_url.rstrip('/')}/pxe/esxi-boot.cfg?iso_id={entry.iso_id}"
    bootx64 = probe.esxi.get("bootx64.efi", "/efi/boot/bootx64.efi")
    mboot = probe.esxi.get("mboot.c32", "/mboot.c32")
    lines = [
        "# UEFI：chain EFI 引导器，boot.cfg 由服务端按本客户端地址动态生成",
        f"iseq ${{platform}} efi && chain {root}{bootx64} -c {boot_cfg} ||",
        "# BIOS：mboot.c32 是 multiboot 镜像，由 iPXE 加载后按 boot.cfg 取模块",
        f"kernel {root}{mboot} -c {boot_cfg}",
    ]
    if ks_url:
        lines.append(f"initrd -n ks.cfg {ks_url} ks.cfg || echo no ks.cfg")
    lines += ["boot || goto failed", ""]
    return lines
