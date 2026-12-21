"""系统模板采集配置、假数据预览与示例结构。"""

from __future__ import annotations

import json
import time
from typing import Any

from . import storage

_CONFIG_KEY = "os.config.template_config"

COLLECTION_FIELDS = [
    {"key": "system", "label": "系统类型和版本", "description": "操作系统名称、发行版、版本、内核、架构与主机名", "default": True},
    {"key": "ip_address", "label": "IP 地址", "description": "主机名、主 IP 地址与网卡 IP 列表", "default": True},
    {"key": "analysis", "label": "分析信息", "description": "系统运行分析、虚拟化、运行时长与启动方式", "default": True},
    {"key": "disk", "label": "磁盘信息", "description": "RAID 控制器、物理硬盘、型号、序列号、容量与健康状态", "default": True},
    {"key": "partitions", "label": "分区信息", "description": "磁盘分区、文件系统、挂载点、容量与使用率", "default": True},
    {"key": "cpu", "label": "CPU 信息", "description": "CPU 型号、路数、物理核心、逻辑线程与主频", "default": True},
    {"key": "memory", "label": "内存信息", "description": "内存总量、DIMM 数量、单条容量、频率与厂商", "default": True},
    {"key": "network", "label": "网卡信息", "description": "网卡型号、MAC、速率、驱动与 IP 地址", "default": True},
    {"key": "gpu", "label": "GPU 信息", "description": "GPU 型号、数量、显存、驱动、CUDA、PCIe 与 NVLink", "default": True},
    {"key": "log_collect", "label": "日志收集", "description": "采集完成后自动收集主流 Linux 系统日志并保存到主机目录", "default": False},
    {"key": "users", "label": "系统级用户密码", "description": "系统用户、登录凭据来源与密码是否已配置，不保存明文密码", "default": True},
    {"key": "ipmi_version", "label": "IPMI 版本", "description": "ipmitool 客户端版本与可执行文件路径", "default": True},
    {"key": "ipmi_fru", "label": "IPMI 产品 / 主板信息", "description": "采集厂商、型号、序列号、部件号与主板信息", "default": True},
    {"key": "ipmi_lan", "label": "IPMI BMC 网络信息", "description": "采集 BMC IP、MAC、子网掩码与网关", "default": True},
    {"key": "ipmi_chassis", "label": "IPMI 电源 / 机箱信息", "description": "采集电源状态、风扇与机箱入侵状态", "default": True},
    {"key": "ipmi_sensors", "label": "IPMI 传感器信息", "description": "采集温度、电压、风扇与电源传感器", "default": True},
    {"key": "ipmi_sel", "label": "IPMI 系统事件日志", "description": "采集 SEL 硬件事件与故障记录", "default": True},
    {"key": "ipmi_cpu", "label": "IPMI CPU 信息", "description": "独立采集 CPU 型号、架构、核心数与线程数", "default": True},
    {"key": "ipmi_pci", "label": "IPMI PCI 设备", "description": "采集 PCI 设备型号、厂商、设备 ID 与驱动", "default": True},
    {"key": "ipmi_mc", "label": "IPMI BMC 控制器信息", "description": "采集 BMC 控制器型号、固件、 GUID 与设备支持能力", "default": True},
    {"key": "ipmi_sdr", "label": "IPMI 传感器原始记录", "description": "采集完整 SDR 传感器记录与读数", "default": True},
    {"key": "ipmi_channels", "label": "IPMI 通道信息", "description": "采集 LAN、串口等 IPMI 通道配置", "default": True},
    {"key": "ipmi_sessions", "label": "IPMI 会话信息", "description": "采集当前 IPMI 会话与活动连接", "default": False},
    {"key": "ipmi_users", "label": "IPMI 用户信息", "description": "采集 IPMI 用户、权限与通道状态", "default": False},
    {"key": "ipmi_power", "label": "IPMI 功耗信息", "description": "采集 DCMI 实时功耗、峰值与电源统计", "default": True},
    {"key": "ipmi_firmware", "label": "IPMI 固件信息", "description": "采集 BMC 与可升级固件组件状态", "default": True},
    {"key": "ipmi_memory", "label": "IPMI 内存信息", "description": "采集内存总量、DIMM 数量、型号与容量", "default": True},
    {"key": "ipmi_disk", "label": "IPMI 硬盘信息", "description": "采集物理硬盘、NVMe、型号、序列号与容量", "default": True},
    {"key": "ipmi_raid", "label": "IPMI RAID 信息", "description": "采集 RAID 控制器、虚拟盘与硬盘状态", "default": True},
    {"key": "ipmi_network", "label": "IPMI 网卡信息", "description": "采集网卡型号、MAC、速率与驱动", "default": True},
    {"key": "ipmi_gpu", "label": "IPMI GPU 信息", "description": "采集 GPU 型号、数量、显存、驱动与温度", "default": True},
    {"key": "ibmc", "label": "iBMC 信息", "description": "目标系统支持时采集 FRU、LAN、机箱、传感器与 SEL 信息", "default": False},
]

_BOOL_KEYS = {item["key"] for item in COLLECTION_FIELDS} | {"ibmc_supported"}


def default_config() -> dict[str, bool]:
    config = {item["key"]: item["default"] for item in COLLECTION_FIELDS}
    config["ibmc_supported"] = False
    return config


def normalize_config(payload: dict[str, Any] | None = None) -> dict[str, bool]:
    config = default_config()
    for key in _BOOL_KEYS:
        if key in (payload or {}):
            config[key] = bool((payload or {}).get(key))
    if not config["ibmc_supported"]:
        config["ibmc"] = False
    return config


def get_config() -> dict[str, bool]:
    try:
        saved = json.loads(storage.get_setting(_CONFIG_KEY, "{}"))
    except (TypeError, ValueError):
        saved = {}
    return normalize_config(saved if isinstance(saved, dict) else {})


def save_config(payload: dict[str, Any]) -> dict[str, bool]:
    config = normalize_config(payload)
    storage.set_setting(_CONFIG_KEY, json.dumps(config, ensure_ascii=False))
    return config


def build_preview(config: dict[str, bool] | None = None, name: str = "", include_disabled: bool = False) -> dict[str, Any]:
    config = normalize_config(config)
    if include_disabled:
        sample_config = {item["key"]: True for item in COLLECTION_FIELDS}
        sample_config["ibmc_supported"] = True
        available_sections = build_preview(sample_config, name)["sections"]
        preview = build_preview(config, name)
        preview["available_sections"] = available_sections
        return preview
    preview: dict[str, Any] = {
        "template_name": name.strip() or "系统模板-GPU服务器示例",
        "generated_at": time.time(),
        "data_source": "gpu-install-linux/reports/report-192.168.0.102-20260825",
        "collection_config": config,
        "sections": {},
    }
    sections = preview["sections"]

    if config["system"]:
        sections["system"] = {
            "hostname": "gpu-node-102",
            "system_type": "Linux",
            "os_name": "Ubuntu",
            "os_version": "22.04",
            "pretty_name": "Ubuntu 22.04.4 LTS",
            "kernel": "6.8.0-138-generic",
            "arch": "x86_64",
            "virtualization": "kvm",
            "uptime": "up 12 days, 4 hours, 36 minutes",
        }
    if config["ip_address"]:
        sections["ip_address"] = {
            "hostname": "gpu-node-102",
            "primary_ip": "192.168.0.102",
            "addresses": [
                {"interface": "eno1", "family": "IPv4", "address": "192.168.0.102/24", "gateway": "192.168.0.1"},
                {"interface": "eno2", "family": "IPv4", "address": "10.0.0.102/24", "gateway": ""},
                {"interface": "lo", "family": "IPv4", "address": "127.0.0.1/8", "gateway": ""},
            ],
        }
    if config["analysis"]:
        sections["analysis"] = {
            "os_release": 'NAME="Ubuntu"\nVERSION_ID="22.04"\nPRETTY_NAME="Ubuntu 22.04.4 LTS"\nID=ubuntu',
            "virtualization": "KVM",
            "boot_mode": "UEFI",
            "kernel": "6.8.0-138-generic",
            "uptime": "up 12 days, 4 hours, 36 minutes",
            "load_average": {"1_min": 0.42, "5_min": 0.38, "15_min": 0.31},
            "services": {"gdm3": "active", "nvidia-persistenced": "active", "nvidia-fabricmanager": "active"},
        }
    if config["disk"]:
        sections["disk"] = {
            "controller": {"model": "Broadcom/LSI MR9540-8i", "cache": "993.8 GB", "health": "OK"},
            "disks": [
                {"name": "nvme0n1", "model": "Micron 7450 MTFDKCB3T8TFR", "serial": "24384B20C7ED", "size_bytes": 3840755982336, "type": "NVMe", "health": "OK"},
                {"name": "nvme1n1", "model": "Micron 7450 MTFDKCB3T8TFR", "serial": "24384B20C80D", "size_bytes": 3840755982336, "type": "NVMe", "health": "OK"},
                {"name": "sda", "model": "LSI MR9540-8i Virtual Disk", "serial": "60002e8a-7f4c-4f2a-9a51-8f2e6d2b7101", "size_bytes": 3840755982336, "type": "RAID", "health": "OK"},
            ],
        }
    if config["partitions"]:
        sections["partitions"] = [
            {"device": "/dev/nvme0n1p1", "mountpoint": "/boot/efi", "filesystem": "vfat", "size": "1.1G", "used": "128M", "use_percent": "12%"},
            {"device": "/dev/nvme0n1p2", "mountpoint": "/boot", "filesystem": "ext4", "size": "2.0G", "used": "311M", "use_percent": "16%"},
            {"device": "/dev/mapper/ubuntu--vg-ubuntu--lv", "mountpoint": "/", "filesystem": "ext4", "size": "879G", "used": "126G", "use_percent": "15%"},
            {"device": "/dev/mapper/ubuntu--vg-data--lv", "mountpoint": "/data", "filesystem": "ext4", "size": "1.5T", "used": "420G", "use_percent": "28%"},
            {"device": "/dev/nvme1n1p1", "mountpoint": "SWAP", "filesystem": "swap", "size": "64G", "used": "0B", "use_percent": "0%"},
        ]
    if config["cpu"]:
        sections["cpu"] = {
            "model": "Intel Xeon Platinum 8462Y+",
            "sockets": 2,
            "physical_cores": 64,
            "logical_threads": 128,
            "max_speed_mhz": 3200,
            "base_speed_mhz": 2800,
            "l3_cache": "105 MB",
            "architecture": "x86_64",
        }
    if config["memory"]:
        sections["memory"] = {
            "total_gb": 2048,
            "total_bytes": 2199023255552,
            "dimm_count": 32,
            "dimms": [
                {"slot": f"DIMM{i:02d}", "capacity_gb": 64, "manufacturer": "Micron", "part_number": "MTC40F2046S1RC72BH12", "speed_mt_s": 4400, "health": "OK"}
                for i in range(1, 33)
            ],
        }
    if config["network"]:
        sections["network"] = [
            {"interface": "eno1", "model": "Intel Ethernet Controller E810-XXVDA", "mac": "3c:ec:8f:2a:11:01", "speed": "25 GbE", "driver": "ice", "ipv4": "192.168.0.102/24"},
            {"interface": "eno2", "model": "Intel Ethernet Controller E810-XXVDA", "mac": "3c:ec:8f:2a:11:02", "speed": "25 GbE", "driver": "ice", "ipv4": "10.0.0.102/24"},
            {"interface": "bmc", "model": "ASPEED AST2600", "mac": "00:1a:2b:3c:4d:5e", "speed": "1 GbE", "driver": "ftgmac100", "ipv4": "192.168.0.110/24"},
        ]
    if config["gpu"]:
        sections["gpu"] = {
            "count": 8,
            "driver_version": "580.167.08",
            "cuda_version": "13.0",
            "fabric_manager": "580.167.08",
            "gpus": [
                {
                    "index": index,
                    "model": "NVIDIA H20-3e",
                    "architecture": "Hopper",
                    "memory_mib": 143771,
                    "driver_version": "580.167.08",
                    "cuda_version": "13.0",
                    "pcie": "5.0 x16",
                    "nvlink": "NV18",
                    "serial": f"16503252368{index + 10}",
                    "uuid": f"GPU-5cb4cdd8-35ce-f5cb-f875-ffd243c5d4{index}",
                    "health": "OK",
                }
                for index in range(8)
            ],
            "nvlink_detail": {
                "available": True,
                "active_links": 144,
                "topology": "GPU0 GPU1 GPU2 GPU3 GPU4 GPU5 GPU6 GPU7\nGPU0 NV18 NV18 NV18 NV18 NV18 NV18 NV18\nGPU1 NV18 NV18 NV18 NV18 NV18 NV18 NV18",
                "status": "GPU 0: Link 0: Active\nGPU 0: Link 1: Active",
                "counters": "GPU 0: Link 0: 0 errors",
                "kernel_modules": "nvidia 580.167.08\nnvidia_uvm 580.167.08",
                "nvswitch_devices": "/dev/nvidia-nvswitch0",
                "fabric_manager": "Active: active (running)",
            },
        }
    if config["log_collect"]:
        sections["log_collect"] = {
            "enabled": True,
            "categories": ["系统日志", "事件日志", "安装/装机日志", "应用与性能"],
            "types": ["系统日志", "内核日志", "审计日志", "服务日志", "应用日志"],
        }
    if config["users"]:
        sections["users"] = [
            {"username": "root", "uid": 0, "sudo": True, "password_configured": True, "password": "********", "credential_source": "SSH 登录凭据"},
            {"username": "admin", "uid": 1000, "sudo": True, "password_configured": True, "password": "********", "credential_source": "系统用户配置"},
        ]
    if config["ipmi_version"]:
        sections["ipmi_version"] = {"tool": "ipmitool", "version": "ipmitool 1.8.19", "binary": "/usr/sbin/ipmitool"}
        hardware_fields = {
            "fru": ("ipmi_fru", "Board Manufacturer : Huawei\nBoard Product Name : 2288H V5\nBoard Serial Number : 210235A4XPH25B000043"),
            "lan": ("ipmi_lan", "IP Address : 192.168.0.110\nMAC Address : 00:1a:2b:3c:4d:5e\nSubnet Mask : 255.255.255.255"),
            "chassis": ("ipmi_chassis", "System Power State : On\nPower Overload : false\nChassis Intrusion : false"),
            "sensors": ("ipmi_sensors", "CPU1 Temp : 45 deg C\nCPU2 Temp : 47 deg C\nInlet Temp : 24 deg C"),
            "sel": ("ipmi_sel", "No SEL entries present"),
            "cpu": ("ipmi_cpu", "Architecture: x86_64\nCPU(s): 128\nModel name: Intel Xeon Platinum 8462Y+"),
            "pci": ("ipmi_pci", "0000:18:00.0 Processing accelerators [1200]: NVIDIA Corporation H20 [10de:2235]"),
            "mc": ("ipmi_mc", "Device ID : 32\nFirmware Revision : 7.25.00.00\nManufacturer ID : Huawei"),
            "sdr": ("ipmi_sdr", "CPU1 Temp | 45 degrees C | ok\nFAN1 | 5000 RPM | ok"),
            "channels": ("ipmi_channels", "Channel Type : 802.3 LAN\nMedium Type : 10baseT"),
            "sessions": ("ipmi_sessions", "ID 1 | active | 192.168.0.10"),
            "users": ("ipmi_users", "User ID | User Name | Priv | Enable"),
            "power": ("ipmi_power", "Instantaneous power reading : 320 Watts"),
            "firmware": ("ipmi_firmware", "BMC Firmware : 7.25.00.00"),
            "memory": ("ipmi_memory", "Memory Device : 64 GB DDR4\nManufacturer : Huawei"),
            "disk": ("ipmi_disk", "NAME MODEL SERIAL SIZE\nnvme0n1 MU330 123456 3.8T"),
            "raid": ("ipmi_raid", "RAID Controller : LSI MR9540-8i\nVirtual Drive : 0 Optimal"),
            "network": ("ipmi_network", "eno1 Intel E810 3c:ec:8f:2a:11:01 25000Mb/s ice"),
            "gpu": ("ipmi_gpu", "NVIDIA H20-3e : 143771 MiB : 580.167.08 : 45 C"),
        }
        sections["ipmi_hardware"] = {
            key: {"ok": True, "output": output}
            for key, (config_key, output) in hardware_fields.items() if config[config_key]
        }
    if config["ibmc"] and config["ibmc_supported"]:
        sections["ibmc"] = {
            "supported": True,
            "vendor": "Huawei",
            "model": "2288H V5",
            "firmware": "7.25.00.00",
            "address": "192.168.0.110",
            "sections": {
                "fru": {"ok": True, "output": "Board Manufacturer : Huawei\nBoard Product Name : 2288H V5\nBoard Serial Number : 210235A4XPH25B000043"},
                "lan": {"ok": True, "output": "IP Address : 192.168.0.110\nMAC Address : 00:1a:2b:3c:4d:5e\nSubnet Mask : 255.255.255.0"},
                "chassis": {"ok": True, "output": "System Power State : On\nPower Overload : false\nChassis Intrusion : false"},
                "sensors": {"ok": True, "output": "CPU1 Temp : 45 deg C\nCPU2 Temp : 47 deg C\nInlet Temp : 24 deg C"},
                "sel": {"ok": True, "output": "No SEL entries present"},
            },
        }
    return preview
