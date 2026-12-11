"""主流操作系统镜像库。

用于装机时选择目标系统与无人值守模板类型。覆盖：
- Windows（Server 2016/2019/2022/2025、Windows 10/11）
- RHEL 系（RHEL / CentOS / Rocky / AlmaLinux）
- Debian 系（Debian / Ubuntu）
- SUSE
- VMware ESXi
- 国产（openEuler / 银河麒麟 / 统信 UOS）

字段说明：
  install_method —— 无人值守模板类型（kickstart / preseed / autoinstall / autoyast / autounattend）
  media          —— 支持的引导介质（cd=虚拟媒体挂 ISO，pxe=网络引导）
  driver_injection —— 装机过程是否需要额外注入驱动（Windows/ESXi 通常需要）
"""

from __future__ import annotations
from typing import Any, Optional

OS_CATALOG: list[dict[str, Any]] = [
    # ------------------------------ Windows ------------------------------
    {"id": "win-srv-2016", "family": "windows", "name": "Windows Server 2016", "arch": ["x86_64"], "install_method": "autounattend", "media": ["cd", "pxe"], "driver_injection": True, "notes": "需 WinPE + DISM 注入 RAID/网卡驱动"},
    {"id": "win-srv-2019", "family": "windows", "name": "Windows Server 2019", "arch": ["x86_64"], "install_method": "autounattend", "media": ["cd", "pxe"], "driver_injection": True, "notes": "需 WinPE + DISM 注入 RAID/网卡驱动"},
    {"id": "win-srv-2022", "family": "windows", "name": "Windows Server 2022", "arch": ["x86_64"], "install_method": "autounattend", "media": ["cd", "pxe"], "driver_injection": True, "notes": "主流生产版本，推荐搭配最新芯片组驱动"},
    {"id": "win-srv-2025", "family": "windows", "name": "Windows Server 2025", "arch": ["x86_64"], "install_method": "autounattend", "media": ["cd", "pxe"], "driver_injection": True, "notes": "新平台（DDR5/SPR）适配更好"},
    {"id": "win-10", "family": "windows", "name": "Windows 10 (22H2)", "arch": ["x86_64"], "install_method": "autounattend", "media": ["cd"], "driver_injection": True, "notes": "客户端系统，一般仅用于测试"},
    {"id": "win-11", "family": "windows", "name": "Windows 11 (23H2)", "arch": ["x86_64"], "install_method": "autounattend", "media": ["cd"], "driver_injection": True, "notes": "需要 TPM2.0/SecureBoot，服务器上通常跳过检查"},
    # ------------------------------ RHEL 系 ------------------------------
    {"id": "rhel-7.9", "family": "rhel", "name": "RHEL 7.9", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "老平台兼容性最好，已停止主流维护"},
    {"id": "rhel-8", "family": "rhel", "name": "RHEL 8", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "企业生产常用"},
    {"id": "rhel-9", "family": "rhel", "name": "RHEL 9", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "新版内核，适配新硬件"},
    {"id": "centos-7.9", "family": "rhel", "name": "CentOS 7.9", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "已 EOL，存量环境多"},
    {"id": "rocky-8", "family": "rhel", "name": "Rocky Linux 8", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "RHEL 8 兼容替代"},
    {"id": "rocky-9", "family": "rhel", "name": "Rocky Linux 9", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "RHEL 9 兼容替代"},
    {"id": "almalinux-8", "family": "rhel", "name": "AlmaLinux 8", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "RHEL 8 兼容替代"},
    {"id": "almalinux-9", "family": "rhel", "name": "AlmaLinux 9", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "RHEL 9 兼容替代"},
    {"id": "fedora-40", "family": "rhel", "name": "Fedora 40 Server", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "社区前沿版本；anaconda kickstart"},
    {"id": "fedora-41", "family": "rhel", "name": "Fedora 41 Server", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "社区前沿版本；anaconda kickstart"},
    # ------------------------------ Debian 系 ------------------------------
    {"id": "debian-11", "family": "debian", "name": "Debian 11 (Bullseye)", "arch": ["x86_64"], "install_method": "preseed", "media": ["cd", "pxe"], "driver_injection": False, "notes": "稳定，适合通用服务器"},
    {"id": "debian-12", "family": "debian", "name": "Debian 12 (Bookworm)", "arch": ["x86_64"], "install_method": "preseed", "media": ["cd", "pxe"], "driver_injection": False, "notes": "当前稳定版"},
    {"id": "ubuntu-20.04", "family": "debian", "name": "Ubuntu 20.04 LTS", "arch": ["x86_64"], "install_method": "preseed", "media": ["cd", "pxe"], "driver_injection": False, "notes": "长期支持，生态广"},
    {"id": "ubuntu-22.04", "family": "debian", "name": "Ubuntu 22.04 LTS", "arch": ["x86_64"], "install_method": "autoinstall", "media": ["cd", "pxe"], "driver_injection": False, "notes": "主流生产版本，subiquity autoinstall"},
    {"id": "ubuntu-24.04", "family": "debian", "name": "Ubuntu 24.04 LTS", "arch": ["x86_64"], "install_method": "autoinstall", "media": ["cd", "pxe"], "driver_injection": False, "notes": "新内核，新硬件适配好，subiquity autoinstall"},
    # ------------------------------ 桌面版 ------------------------------
    # 桌面版与服务器版共用同一套 subiquity autoinstall / preseed 渲染，区别只在
    # 应答文件里多装桌面元包（见 unattended._generate_autoinstall_config 的
    # desktop 分支）与菜单挑 ISO 时优先桌面镜像（menu._guess_iso）。
    {"id": "ubuntu-22.04-desktop", "family": "debian", "name": "Ubuntu 22.04 LTS 桌面版", "arch": ["x86_64"], "install_method": "autoinstall", "media": ["cd", "pxe"], "driver_injection": False, "desktop": True, "notes": "subiquity autoinstall + ubuntu-desktop 元包"},
    {"id": "ubuntu-24.04-desktop", "family": "debian", "name": "Ubuntu 24.04 LTS 桌面版", "arch": ["x86_64"], "install_method": "autoinstall", "media": ["cd", "pxe"], "driver_injection": False, "desktop": True, "notes": "subiquity autoinstall + ubuntu-desktop 元包"},
    {"id": "debian-12-desktop", "family": "debian", "name": "Debian 12 桌面版", "arch": ["x86_64"], "install_method": "preseed", "media": ["cd", "pxe"], "driver_injection": False, "desktop": True, "notes": "preseed + task-desktop"},
    {"id": "fedora-40-desktop", "family": "rhel", "name": "Fedora 40 工作站版", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "desktop": True, "notes": "anaconda kickstart + @workstation-product-environment"},
    {"id": "fedora-41-desktop", "family": "rhel", "name": "Fedora 41 工作站版", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "desktop": True, "notes": "anaconda kickstart + @workstation-product-environment"},
    # ------------------------------ SUSE ------------------------------
    {"id": "sles-15", "family": "suse", "name": "SUSE Linux Enterprise Server 15", "arch": ["x86_64"], "install_method": "autoyast", "media": ["cd", "pxe"], "driver_injection": False, "notes": "Autoyast 无人值守"},
    {"id": "opensuse-15.6", "family": "suse", "name": "openSUSE Leap 15.6", "arch": ["x86_64"], "install_method": "autoyast", "media": ["cd", "pxe"], "driver_injection": False, "notes": "Autoyast 无人值守；Leap 社区版"},
    # ------------------------------ VMware ESXi ------------------------------
    {"id": "esxi-6.7u3", "family": "esxi", "name": "VMware ESXi 6.7 U3", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd"], "driver_injection": True, "notes": "老硬件兼容；需定制驱动包（如 RAID/网卡）"},
    {"id": "esxi-7.0u3", "family": "esxi", "name": "VMware ESXi 7.0 U3", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd"], "driver_injection": True, "notes": "主流虚拟化版本"},
    {"id": "esxi-8.0", "family": "esxi", "name": "VMware ESXi 8.0", "arch": ["x86_64"], "install_method": "kickstart", "media": ["cd"], "driver_injection": True, "notes": "新平台；对 CPU/驱动要求高"},
    # ------------------------------ 国产 ------------------------------
    {"id": "openeuler-20.03", "family": "domestic", "name": "openEuler 20.03 LTS", "arch": ["x86_64", "aarch64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "华为生态，鲲鹏/x86 双支持"},
    {"id": "openeuler-22.03", "family": "domestic", "name": "openEuler 22.03 LTS", "arch": ["x86_64", "aarch64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "当前主流国产化版本"},
    {"id": "kylin-v10", "family": "domestic", "name": "银河麒麟 Kylin V10", "arch": ["x86_64", "aarch64"], "install_method": "kickstart", "media": ["cd", "pxe"], "driver_injection": False, "notes": "信创场景常用"},
    {"id": "uos-20", "family": "domestic", "name": "统信 UOS 20", "arch": ["x86_64", "aarch64"], "install_method": "preseed", "media": ["cd", "pxe"], "driver_injection": False, "notes": "信创场景常用"},
]

_BY_ID = {o["id"]: o for o in OS_CATALOG}

_FAMILY_LABEL = {
    "windows": "Windows",
    "rhel": "RHEL 系（RHEL/CentOS/Rocky/Alma）",
    "debian": "Debian 系（Debian/Ubuntu）",
    "suse": "SUSE",
    "esxi": "VMware ESXi",
    "domestic": "国产操作系统",
}


def get_os(os_id: str) -> Optional[dict[str, Any]]:
    return _BY_ID.get(os_id)


def family_list() -> list[dict[str, str]]:
    return [{"key": k, "label": v} for k, v in _FAMILY_LABEL.items()]


def by_family() -> dict[str, list[dict[str, Any]]]:
    """按系统家族分组，便于前端下拉分组展示。"""
    grouped: dict[str, list[dict[str, Any]]] = {k: [] for k in _FAMILY_LABEL}
    for item in OS_CATALOG:
        grouped.setdefault(item["family"], []).append(
            {
                "id": item["id"],
                "name": item["name"],
                "arch": item["arch"],
                "install_method": item["install_method"],
                "media": item["media"],
                "driver_injection": item["driver_injection"],
                "desktop": bool(item.get("desktop")),
                "notes": item["notes"],
            }
        )
    return grouped
