"""服务器机型库。

用途：
1. 机型匹配（match_model）——把 BMC 采集到的 Model 字符串归一到标准机型；
2. 机型配置查询（get_model）——返回该机型的规格、RAID 卡、网卡、支持的操作系统与注意事项。

数据为参考主流机型整理的静态知识库，随固件/配置不同可能有差异，仅作编排依据。
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from .. import storage

_CUSTOM_MODELS_KEY = "catalog.server_models.custom"

# 统一的操作系统支持清单片段（复用，避免重复书写）
_OS_WIN = "Windows Server 2016 / 2019 / 2022 / 2025"
_OS_RHEL = "RHEL 7.9 / 8 / 9、CentOS 7.9、Rocky 8 / 9、AlmaLinux 8 / 9"
_OS_DEB = "Ubuntu 20.04 / 22.04 / 24.04、Debian 11 / 12"
_OS_CN = "openEuler 20.03 / 22.03、银河麒麟 V10、统信 UOS 20"
_OS_ESXI = "VMware ESXi 6.7U3 / 7.0U3 / 8.0"

SERVER_MODELS: list[dict[str, Any]] = [
    # ---------------------------- 华为 FusionServer ----------------------------
    {
        "key": "huawei-2288h-v5",
        "vendor": "huawei",
        "name": "FusionServer 2288H V5",
        "match": ["2288h v5", "2288hv5", "2288h-v5", "rh2288h v5"],
        "form_factor": "2U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第1/2代 (Skylake/Cascade Lake)", "max_cores_per_cpu": 28},
        "memory": {"slots": 24, "type": "DDR4 RDIMM/LRDIMM 2933MT/s", "max_gb": 3072},
        "storage": {"bays": '12x3.5" 或 24x2.5"（可后置 2 盘位）', "nvme": "4x NVMe SSD"},
        "raid": {"controllers": ["LSI SAS3008", "LSI SAS3108", "华为 SP186"], "out_of_band": False},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE", "Intel 82599 10GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN, _OS_ESXI],
        "notes": "SAS3008 等老卡不支持 iBMC 带外 RAID，需降级为 PXE+storcli 或开机 Ctrl+R 配置；BIOS 由 FDM 接管错误上报",
    },
    {
        "key": "huawei-2288h-v6",
        "vendor": "huawei",
        "name": "FusionServer 2288H V6",
        "match": ["2288h v6", "2288hv6", "2288h-v6"],
        "form_factor": "2U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第3代 (Ice Lake)", "max_cores_per_cpu": 40},
        "memory": {"slots": 32, "type": "DDR4 RDIMM/LRDIMM 3200MT/s", "max_gb": 4096},
        "storage": {"bays": '12x3.5" 或 24x2.5"', "nvme": "支持 NVMe"},
        "raid": {"controllers": ["华为 SP186", "SP196", "LSI SAS3508"], "out_of_band": True},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE", "E810 25GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN, _OS_ESXI],
        "notes": "新 RAID 卡（SP186/SP196）支持 Redfish Storage 带外建卷",
    },
    {
        "key": "huawei-1288h-v5",
        "vendor": "huawei",
        "name": "FusionServer 1288H V5",
        "match": ["1288h v5", "1288hv5", "1288h-v5"],
        "form_factor": "1U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第1/2代", "max_cores_per_cpu": 28},
        "memory": {"slots": 16, "type": "DDR4 RDIMM 2666MT/s", "max_gb": 1024},
        "storage": {"bays": '8x2.5" 或 4x3.5"', "nvme": "可选 2x NVMe"},
        "raid": {"controllers": ["LSI SAS3008", "LSI SAS3108"], "out_of_band": False},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN],
        "notes": "1U 机型盘位少，装机前先确认 RAID 阵列规划",
    },
    {
        "key": "huawei-5288-v5",
        "vendor": "huawei",
        "name": "FusionServer 5288 V5",
        "match": ["5288 v5", "5288v5", "5288-v5"],
        "form_factor": "4U 存储型机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第1/2代", "max_cores_per_cpu": 28},
        "memory": {"slots": 12, "type": "DDR4 RDIMM 2666MT/s", "max_gb": 768},
        "storage": {"bays": '24x3.5" + 后置盘位', "nvme": "—"},
        "raid": {"controllers": ["LSI SAS3008", "LSI SAS3108"], "out_of_band": False},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN],
        "notes": "大容量存储机型，适合分布式存储节点",
    },
    # ---------------------------- 浪潮 Inspur ----------------------------
    {
        "key": "inspur-cs5280f3",
        "vendor": "inspur",
        "name": "浪潮英政 CS5280F3（信创/飞腾）",
        "match": ["cs5280f3"],
        "form_factor": "2U 机架（国产化信创）",
        "cpu": {"sockets": 2, "platform": "飞腾腾云 S5000C-64（64 核/颗，2.1GHz，整机 128 核）；2026-05 起有 S5000C-E 80 核版本（整机 160 核）", "max_cores_per_cpu": 64},
        "memory": {"slots": 16, "type": "DDR5 5600MT/s", "max_gb": 1024},
        "storage": {"bays": "4x3.5\"（部分配置为 8/12 盘位，视 SKU 而定）", "nvme": "支持 NVMe 全闪"},
        "raid": {"controllers": ["Microchip PM8222-SHBA", "浪潮 PM8204"], "out_of_band": True},
        "network": {"onboard": "2xGE（Intel I350）", "optional": ["PCIe 5.0 扩展槽 10 个，可加装 10GE/25GE"]},
        "os_support": [_OS_CN, _OS_DEB, _OS_RHEL],
        "notes": "飞腾 ARM64 信创机型：装机须用 aarch64 版系统镜像（银河麒麟 V10 / 统信 UOS / openEuler），"
                "x86_64 镜像无法引导；PXE 需下发 arm64-efi 固件。iBMC 4.18.x 响应较慢，"
                "单个 Redfish 资源可达 10-17 秒，采集超时需放宽（见 XIBMC_READ_TIMEOUT）",
    },
    {
        "key": "inspur-nf5280m5",
        "vendor": "inspur",
        "name": "浪潮 NF5280M5",
        "match": ["nf5280m5"],
        "form_factor": "2U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第2代 (Cascade Lake)", "max_cores_per_cpu": 28},
        "memory": {"slots": 24, "type": "DDR4 RDIMM 2933MT/s", "max_gb": 3072},
        "storage": {"bays": '12x3.5" 或 24x2.5"', "nvme": "支持 NVMe"},
        "raid": {"controllers": ["LSI SAS3008", "LSI SAS3108", "浪潮 PM8204"], "out_of_band": False},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE", "Mellanox CX4"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN, _OS_ESXI],
        "notes": "ISBMC Redfish 与私有接口混合，部分 BIOS 属性名需单独映射",
    },
    {
        "key": "inspur-nf5280m6",
        "vendor": "inspur",
        "name": "浪潮 NF5280M6",
        "match": ["nf5280m6"],
        "form_factor": "2U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第3代 (Ice Lake)", "max_cores_per_cpu": 40},
        "memory": {"slots": 32, "type": "DDR4 RDIMM 3200MT/s", "max_gb": 4096},
        "storage": {"bays": '12x3.5" 或 24x2.5"', "nvme": "支持 NVMe"},
        "raid": {"controllers": ["浪潮 PM8204", "LSI SAS3508"], "out_of_band": True},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE", "E810 25GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN, _OS_ESXI],
        "notes": "新机型 ISBMC 对 Redfish Storage 支持较完整",
    },
    {
        "key": "inspur-nf5180m5",
        "vendor": "inspur",
        "name": "浪潮 NF5180M5",
        "match": ["nf5180m5"],
        "form_factor": "1U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第2代", "max_cores_per_cpu": 28},
        "memory": {"slots": 16, "type": "DDR4 RDIMM 2666MT/s", "max_gb": 1024},
        "storage": {"bays": '10x2.5"', "nvme": "可选 2x NVMe"},
        "raid": {"controllers": ["LSI SAS3008", "浪潮 PM8204"], "out_of_band": False},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN],
        "notes": "1U 高密机型，注意散热与盘位数量限制",
    },
    {
        "key": "inspur-nf5270m5",
        "vendor": "inspur",
        "name": "浪潮 NF5270M5",
        "match": ["nf5270m5"],
        "form_factor": "2U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第2代", "max_cores_per_cpu": 28},
        "memory": {"slots": 16, "type": "DDR4 RDIMM 2666MT/s", "max_gb": 1024},
        "storage": {"bays": '12x3.5"', "nvme": "—"},
        "raid": {"controllers": ["LSI SAS3008", "LSI SAS3108"], "out_of_band": False},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN],
        "notes": "通用 2U 机型",
    },
    # ---------------------------- 超聚变 xFusion ----------------------------
    {
        "key": "xfusion-2288h-v6",
        "vendor": "xfusion",
        "name": "超聚变 FusionServer 2288H V6",
        "match": ["2288h v6", "2288hv6"],
        "form_factor": "2U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第3代 (Ice Lake)", "max_cores_per_cpu": 40},
        "memory": {"slots": 32, "type": "DDR4 RDIMM 3200MT/s", "max_gb": 4096},
        "storage": {"bays": '12x3.5" 或 24x2.5"', "nvme": "支持 NVMe"},
        "raid": {"controllers": ["华为 SP186", "SP196"], "out_of_band": True},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE", "E810 25GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN, _OS_ESXI],
        "notes": "Redfish 支持较完整；与华为 2288H V6 同平台，按厂商区分",
    },
    {
        "key": "xfusion-2288h-v7",
        "vendor": "xfusion",
        "name": "超聚变 FusionServer 2288H V7",
        "match": ["2288h v7", "2288hv7"],
        "form_factor": "2U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第4代 (Sapphire Rapids)", "max_cores_per_cpu": 60},
        "memory": {"slots": 32, "type": "DDR5 RDIMM 4800MT/s", "max_gb": 8192},
        "storage": {"bays": '12x3.5" 或 24x2.5" E3.S', "nvme": "支持 NVMe / E3.S"},
        "raid": {"controllers": ["华为 SP686", "SP686C"], "out_of_band": True},
        "network": {"onboard": "2xGE", "optional": ["E810 25GE", "OCP3.0"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN, _OS_ESXI],
        "notes": "DDR5 新平台，老版本 OS 需确认驱动/内核支持",
    },
    {
        "key": "xfusion-1288h-v6",
        "vendor": "xfusion",
        "name": "超聚变 FusionServer 1288H V6",
        "match": ["1288h v6", "1288hv6"],
        "form_factor": "1U 机架",
        "cpu": {"sockets": 2, "platform": "Intel Xeon Scalable 第3代 (Ice Lake)", "max_cores_per_cpu": 40},
        "memory": {"slots": 16, "type": "DDR4 RDIMM 3200MT/s", "max_gb": 2048},
        "storage": {"bays": '10x2.5"', "nvme": "支持 NVMe"},
        "raid": {"controllers": ["华为 SP186"], "out_of_band": True},
        "network": {"onboard": "2xGE", "optional": ["Intel X710 10GE"]},
        "os_support": [_OS_WIN, _OS_RHEL, _OS_DEB, _OS_CN, _OS_ESXI],
        "notes": "1U 机型",
    },
]

_BY_KEY = {m["key"]: m for m in SERVER_MODELS}


def _custom_models() -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(_CUSTOM_MODELS_KEY, "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _all_models() -> list[dict[str, Any]]:
    return [*SERVER_MODELS, *_custom_models()]


def save_custom_model(payload: dict[str, Any]) -> dict[str, Any]:
    key = str(payload.get("key") or "").strip()
    name = str(payload.get("name") or "").strip()
    vendor = str(payload.get("vendor") or "").strip()
    if not key or not name or not vendor:
        raise ValueError("请填写机型标识、名称和厂商")
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", key):
        raise ValueError("机型标识只能使用小写字母、数字、点、横线和下划线")
    if any(item.get("key") == key for item in _all_models()):
        raise ValueError("机型标识已存在")
    match = payload.get("match") or []
    if isinstance(match, str):
        match = [item.strip() for item in re.split(r"[,，\n]", match) if item.strip()]
    model = {
        "key": key,
        "name": name,
        "vendor": vendor,
        "custom": True,
        "match": [str(item).strip() for item in match if str(item).strip()] or [name],
        "form_factor": str(payload.get("form_factor") or "").strip(),
        "cpu": {
            "sockets": int(payload.get("cpu_sockets") or 0),
            "platform": str(payload.get("cpu_platform") or "").strip(),
            "max_cores_per_cpu": int(payload.get("cpu_max_cores") or 0),
        },
        "memory": {
            "slots": int(payload.get("memory_slots") or 0),
            "type": str(payload.get("memory_type") or "").strip(),
            "max_gb": int(payload.get("memory_max_gb") or 0),
        },
        "storage": {
            "bays": str(payload.get("storage_bays") or "").strip(),
            "nvme": str(payload.get("storage_nvme") or "").strip(),
        },
        "raid": {
            "controllers": [str(item).strip() for item in (payload.get("raid_controllers") or []) if str(item).strip()],
            "out_of_band": bool(payload.get("raid_out_of_band")),
        },
        "network": {
            "onboard": str(payload.get("network_onboard") or "").strip(),
            "optional": [str(item).strip() for item in (payload.get("network_optional") or []) if str(item).strip()],
        },
        "os_support": [str(item).strip() for item in (payload.get("os_support") or []) if str(item).strip()],
        "notes": str(payload.get("notes") or "").strip(),
    }
    items = _custom_models()
    items.append(model)
    storage.set_setting(_CUSTOM_MODELS_KEY, json.dumps(items, ensure_ascii=False))
    return model


def delete_custom_model(key: str) -> bool:
    items = _custom_models()
    remaining = [item for item in items if item.get("key") != key]
    if len(remaining) == len(items):
        return False
    storage.set_setting(_CUSTOM_MODELS_KEY, json.dumps(remaining, ensure_ascii=False))
    return True


def _norm(text: str | None) -> str:
    return re.sub(r"[\s\-_./]+", "", (text or "").lower())


def model_list() -> list[dict[str, Any]]:
    """机型库精简列表（供前端下拉/浏览）。"""
    return [
        {
            "key": m["key"],
            "vendor": m["vendor"],
            "name": m["name"],
            "form_factor": m["form_factor"],
            "custom": bool(m.get("custom")),
        }
        for m in _all_models()
    ]


def get_model(key: str) -> Optional[dict[str, Any]]:
    return next((item for item in _all_models() if item.get("key") == key), None)


def match_model(model_text: str | None, vendor: str | None = None) -> Optional[dict[str, Any]]:
    """把 BMC 上报的 Model 字符串匹配到机型库条目。

    匹配规则：对匹配词做归一化（去掉空格/横线/点）后做子串匹配；
    同厂商命中优先（加权 +100），其次取匹配词最长者。
    无命中返回 None（上层按“未知机型”处理）。
    """
    target = _norm(model_text)
    if not target:
        return None
    best: Optional[dict[str, Any]] = None
    best_score = 0
    for entry in _all_models():
        for token in entry["match"]:
            t = _norm(token)
            if not t or t not in target:
                continue
            score = len(t) + (100 if vendor and entry["vendor"] == vendor else 0)
            if score > best_score:
                best_score, best = score, entry
    return best
