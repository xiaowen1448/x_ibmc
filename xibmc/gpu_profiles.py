"""NVIDIA 驱动 / CUDA 版本矩阵、安装包管理与压力测试主机环境安装。"""

from __future__ import annotations

import hashlib
import json
import os
import concurrent.futures
import re
import shutil
import shlex
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from . import catalog_paths, config, operation_logs, storage, stress_hosts

PACKAGE_ROOT = config.BASE_DIR / "data" / "gpu_packages"
PACKAGE_ROOT.mkdir(parents=True, exist_ok=True)

# Linux 下 CUDA Toolkit 的最低驱动版本；驱动包与 Toolkit 均按 CPU 架构、OS 仓库选择。
PROFILES = [
    {
        "id": "nvidia-570-cuda128",
        "name": "NVIDIA 570.148.08 + CUDA 12.8",
        "driver_version": "570.148.08",
        "cuda_version": "12.8",
        "minimum_driver": "525.60.13",
        "arch": "x86_64",
        "driver_url": "https://download.nvidia.com/XFree86/Linux-x86_64/570.148.08/NVIDIA-Linux-x86_64-570.148.08.run",
        "cuda_url": "https://developer.download.nvidia.com/compute/cuda/12.8.2/local_installers/cuda_12.8.2_570.211.01_linux.run",
        "reference": "gpu-install-linux/host_10.40（麒麟 L20）；host_1.4（CUDA 12.8）",
        "tested": ["Kylin V10 SP3 / NVIDIA L20", "Ubuntu 22.04 / NVIDIA"],
        "systems": ["ubuntu2204", "kylin-v10", "rhel9", "generic"],
        "gpu_models": ["NVIDIA L20", "NVIDIA A100", "NVIDIA A800", "NVIDIA V100"],
    },
    {
        "id": "nvidia-580-cuda130",
        "name": "NVIDIA 580.173.02 + CUDA 13.0",
        "driver_version": "580.173.02",
        "cuda_version": "13.0",
        "minimum_driver": "580.65.06",
        "arch": "x86_64",
        "driver_url": "https://download.nvidia.com/XFree86/Linux-x86_64/580.173.02/NVIDIA-Linux-x86_64-580.173.02.run",
        "cuda_url": "https://developer.download.nvidia.com/compute/cuda/13.0.2/local_installers/cuda_13.0.2_580.95.05_linux.run",
        "reference": "gpu-install-linux/packages/nvidia/NVIDIA-Linux-x86_64-580.173.02.run",
        "tested": ["NVIDIA 580 驱动包（CUDA 13.0 组合待目标机验证）"],
        "systems": ["ubuntu2204", "ubuntu2404", "generic"],
        "gpu_models": ["NVIDIA RTX 40 系列", "NVIDIA L40", "NVIDIA H20-3e", "NVIDIA H100", "NVIDIA H200", "NVIDIA B200", "NVIDIA GB200"],
    },
    {
        "id": "nvidia-550-cuda124",
        "name": "NVIDIA 550.54.15 + CUDA 12.4",
        "driver_version": "550.54.15",
        "cuda_version": "12.4",
        "minimum_driver": "550.54.15",
        "arch": "x86_64",
        "driver_url": "https://download.nvidia.com/XFree86/Linux-x86_64/550.54.15/NVIDIA-Linux-x86_64-550.54.15.run",
        "cuda_url": "https://developer.download.nvidia.com/compute/cuda/12.4.1/local_installers/cuda_12.4.1_550.54.15_linux.run",
        "reference": "NVIDIA CUDA Linux 安装包命名规则",
        "tested": ["CUDA 12.4 兼容组合（待目标机验证）"],
        "systems": ["ubuntu2204", "kylin-v10", "rhel9", "generic"],
        "gpu_models": ["NVIDIA T4", "NVIDIA A100", "NVIDIA A800", "NVIDIA V100"],
    },
]

for _profile in PROFILES:
    _profile["vendor"] = "nvidia"

COMMON_PROFILE_SPECS = [
    ("520.61.05", "11.8", "11.8.0", "x86_64", ["NVIDIA T4", "NVIDIA V100", "NVIDIA A100", "NVIDIA A800"]),
    ("525.60.13", "12.0", "12.0.0", "x86_64", ["NVIDIA A100", "NVIDIA A800", "NVIDIA V100"]),
    ("530.30.02", "12.1", "12.1.1", "x86_64", ["NVIDIA A100", "NVIDIA A800", "NVIDIA RTX 30 系列"]),
    ("535.54.03", "12.2", "12.2.2", "x86_64", ["NVIDIA A100", "NVIDIA A800", "NVIDIA RTX 30 系列", "NVIDIA T4"]),
    ("545.23.06", "12.3", "12.3.2", "x86_64", ["NVIDIA A100", "NVIDIA A800", "NVIDIA RTX 40 系列", "NVIDIA L20"]),
    ("560.35.05", "12.6", "12.6.3", "x86_64", ["NVIDIA L20", "NVIDIA L40", "NVIDIA A100", "NVIDIA A800", "NVIDIA H100"]),
    ("575.57.08", "12.9", "12.9.1", "x86_64", ["NVIDIA H100", "NVIDIA H200", "NVIDIA L40", "NVIDIA RTX 40 系列"]),
    ("580.178.04", "13.0", "13.0.2", "x86_64", ["NVIDIA L40", "NVIDIA H20-3e", "NVIDIA H100", "NVIDIA H200", "NVIDIA RTX 40 系列"]),
    ("550.54.15", "12.4", "12.4.1", "aarch64", ["NVIDIA Grace H100", "NVIDIA Grace H200", "NVIDIA GB200"]),
    ("570.148.08", "12.8", "12.8.2", "aarch64", ["NVIDIA Grace H100", "NVIDIA Grace H200", "NVIDIA GB200"]),
    ("580.173.02", "13.0", "13.0.3", "aarch64", ["NVIDIA Grace H100", "NVIDIA Grace H200", "NVIDIA GB200", "NVIDIA B200"]),
]

for driver_version, cuda_version, cuda_full, arch, gpu_models in COMMON_PROFILE_SPECS:
    driver_platform = "Linux-x86_64" if arch == "x86_64" else "Linux-aarch64"
    cuda_suffix = "linux" if arch == "x86_64" else "linux_sbsa"
    cuda_package_driver = "580.95.05" if driver_version == "580.178.04" else "580.126.20" if driver_version == "580.173.02" else driver_version
    PROFILES.append({
        "id": f"nvidia-{driver_version.split('.')[0]}-cuda{cuda_version.replace('.', '')}-{arch}",
        "name": f"NVIDIA {driver_version} + CUDA {cuda_version} ({arch})",
        "vendor": "nvidia",
        "driver_version": driver_version,
        "cuda_version": cuda_version,
        "minimum_driver": driver_version,
        "arch": arch,
        "driver_url": f"https://download.nvidia.com/XFree86/{driver_platform}/{driver_version}/NVIDIA-{driver_platform}-{driver_version}.run",
        "cuda_url": f"https://developer.download.nvidia.com/compute/cuda/{cuda_full}/local_installers/cuda_{cuda_full}_{cuda_package_driver}_{cuda_suffix}.run",
        "reference": "NVIDIA 官方 Linux 驱动与 CUDA Toolkit 安装包",
        "tested": ["常用兼容组合，安装前请确认目标 GPU 与内核支持情况"],
        "systems": ["ubuntu2204", "ubuntu2404", "kylin-v10", "kylin-v11", "rhel9", "openeuler2203sp3", "openeuler2203sp4", "openeuler2403", "generic"],
        "gpu_models": gpu_models,
    })

SYSTEMS = [
    {"id": "ubuntu2204", "label": "Ubuntu 22.04", "arch": "x86_64", "repository": "ubuntu2204"},
    {"id": "ubuntu2404", "label": "Ubuntu 24.04", "arch": "x86_64", "repository": "ubuntu2404"},
    {"id": "kylin-v10", "label": "Kylin V10 SP3", "arch": "x86_64", "repository": "rhel9"},
    {"id": "rhel9", "label": "RHEL / Rocky / AlmaLinux 9", "arch": "x86_64", "repository": "rhel9"},
    {"id": "openeuler2203", "label": "openEuler 22.03 LTS", "arch": "x86_64", "repository": "openeuler2203"},
    {"id": "openeuler2203sp3", "label": "openEuler 22.03 LTS SP3", "arch": "x86_64", "repository": "openeuler2203"},
    {"id": "openeuler2203sp4", "label": "openEuler 22.03 LTS SP4", "arch": "x86_64", "repository": "openeuler2203"},
    {"id": "openeuler2403", "label": "openEuler 24.03 LTS", "arch": "x86_64", "repository": "openeuler2403"},
    {"id": "generic", "label": "通用 Linux x86_64", "arch": "x86_64", "repository": "generic"},
]

CUDA_MINIMUM_DRIVERS = {
    "11.8": "520.61.05",
    "12.0": "525.60.13",
    "12.1": "525.60.13",
    "12.2": "525.60.13",
    "12.3": "545.23.06",
    "12.4": "550.54.15",
    "12.6": "525.60.13",
    "12.8": "525.60.13",
    "12.9": "575.57.08",
    "13.1": "590.0.0",
    "13.2": "595.0.0",
    "13.3": "610.0.0",
    "13.4": "615.0.0",
    "13.5": "620.0.0",
    "13.0": "580.65.06",
}

LOCAL_SYSTEM_CATEGORIES = [
    {"id": "rhel", "label": "RHEL", "versions": [{"id": "rhel7", "label": "7", "available": True}]},
    {"id": "openeuler", "label": "openEuler", "versions": [
        {"id": "openeuler2203", "label": "22.03 LTS", "available": True},
        {"id": "openeuler2203sp3", "label": "22.03 SP3", "available": True},
        {"id": "openeuler2203sp4", "label": "22.03 SP4", "available": True},
        {"id": "openeuler2403", "label": "24.03 LTS", "available": True},
    ]},
    {"id": "kylin", "label": "Kylin", "versions": [
        {"id": "kylin-v10", "label": "V10 SP3", "available": True},
        {"id": "kylin-v11", "label": "V11", "available": True},
    ]},
]


class DownloadPaused(Exception):
    pass


def _profile_package_directory(profile: dict[str, Any]) -> Path:
    name = re.sub(r'[<>:"/\\|?*]+', '_', str(profile.get("name") or "gpu-package")).strip(" .")
    return PACKAGE_ROOT / (name or "gpu-package")

REFERENCE_CHAPTERS = [
    {"title": "系统与 GPU 侦察", "reference": "host_10.40/01_recon.py、host_1.4/08_verify_all.py", "tests": "OS / 内核 / 架构 / GPU 型号 / 当前驱动 / nouveau 状态"},
    {"title": "编译依赖与 nouveau", "reference": "host_10.40/02_deps.py、03_blacklist_nouveau.py", "tests": "gcc、make、DKMS、kernel-devel / headers、initramfs"},
    {"title": "驱动上传与安装", "reference": "host_10.40/04_upload_driver.py、06_install_driver.py", "tests": "570.148.08 .run、--dkms、多用户模式、恢复桌面、nvidia-smi"},
    {"title": "CUDA Toolkit 与环境变量", "reference": "host_1.4/07_install_cuda_12.8.py、08_verify_all.py", "tests": "CUDA 12.8、nvcc --version、/usr/local/cuda、PATH / LD_LIBRARY_PATH"},
    {"title": "GPU 压力测试参考", "reference": "GPU驱动安装流程详解.md §7.3、host_10.24/reports", "tests": "GPU 利用率、温度、功耗、XID / ECC、gpu_burn 30 分钟"},
]


def _setting(name: str, default: Any) -> Any:
    try:
        return json.loads(storage.get_setting(f"stress.gpu.{name}", json.dumps(default)))
    except (TypeError, ValueError):
        return default


def _save_setting(name: str, value: Any) -> None:
    storage.set_setting(f"stress.gpu.{name}", json.dumps(value, ensure_ascii=False))


def list_profiles() -> list[dict[str, Any]]:
    custom = _setting("profiles", [])
    overrides = _setting("profile_overrides", {})
    deleted = set(_setting("deleted_profiles", []))
    builtins = [
        {**item, **overrides.get(item["id"], {})}
        for item in PROFILES
        if item["id"] not in deleted
    ]
    return [
        {
            **item,
            "chapters": item.get("chapters") or REFERENCE_CHAPTERS,
            "systems": item.get("systems") or [system["id"] for system in SYSTEMS],
            "gpu_models": item.get("gpu_models") or ["待目标机验证"],
        }
        for item in builtins + [entry for entry in custom if isinstance(entry, dict)]
    ]


def get_profile(profile_id: str) -> dict[str, Any]:
    profile = next((item for item in list_profiles() if item.get("id") == profile_id), None)
    if not profile:
        raise ValueError("GPU 兼容版本配置不存在")
    return profile


def save_profile(payload: dict[str, Any]) -> dict[str, Any]:
    required = ("name", "driver_version", "cuda_version", "minimum_driver", "arch", "driver_url", "cuda_url")
    profile = {key: str(payload.get(key) or "").strip() for key in required}
    profile["vendor"] = "nvidia"
    if not all(profile.values()):
        raise ValueError("请完整填写驱动、CUDA、最低驱动、架构和下载地址")
    if profile["arch"] not in ("x86_64", "aarch64"):
        raise ValueError("NVIDIA .run 安装包仅支持 x86_64 / aarch64")
    if not profile["driver_url"].startswith("https://") or not profile["cuda_url"].startswith("https://"):
        raise ValueError("下载地址必须使用 HTTPS")
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", profile["driver_version"]):
        raise ValueError("NVIDIA 驱动版本格式不正确")
    if not re.fullmatch(r"\d+\.\d+", profile["cuda_version"]):
        raise ValueError("CUDA 版本格式应为例如 12.8")
    if any(
        str(item.get("name") or "").strip().lower() == profile["name"].lower()
        for item in list_profiles()
    ):
        raise ValueError("组合名称已存在，请使用其他名称")
    compatibility = check_compatibility(profile["driver_version"], profile["cuda_version"])
    if not compatibility["compatible"]:
        raise ValueError(compatibility["message"])
    profile["minimum_driver"] = compatibility["minimum_driver"] or profile["minimum_driver"]
    profile.update({
        "id": "custom-" + uuid.uuid4().hex[:10],
        "reference": str(payload.get("reference") or "用户自定义版本组合"),
        "tested": ["自定义配置，安装前请确认 GPU 与内核兼容"],
        "systems": payload.get("systems") or [system["id"] for system in SYSTEMS],
        "gpu_models": payload.get("gpu_models") or ["待目标机验证"],
    })
    items = _setting("profiles", [])
    items.append(profile)
    _save_setting("profiles", items)
    return profile


def update_profile(profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    items = _setting("profiles", [])
    current = next((item for item in items if item.get("id") == profile_id), None)
    builtin = not current and next((item for item in PROFILES if item.get("id") == profile_id), None)
    if not current and not builtin:
        raise ValueError("组合配置不存在")
    current = current or builtin
    merged = {**current, **payload}
    required = ("name", "driver_version", "cuda_version", "minimum_driver", "arch", "driver_url", "cuda_url")
    profile = {key: str(merged.get(key) or "").strip() for key in required}
    profile["vendor"] = "nvidia"
    if not all(profile.values()):
        raise ValueError("请完整填写驱动、CUDA、最低驱动、架构和下载地址")
    if profile["arch"] not in ("x86_64", "aarch64"):
        raise ValueError("NVIDIA .run 安装包仅支持 x86_64 / aarch64")
    if not profile["driver_url"].startswith("https://") or not profile["cuda_url"].startswith("https://"):
        raise ValueError("下载地址必须使用 HTTPS")
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", profile["driver_version"]):
        raise ValueError("NVIDIA 驱动版本格式不正确")
    if not re.fullmatch(r"\d+\.\d+", profile["cuda_version"]):
        raise ValueError("CUDA 版本格式应为例如 12.8")
    compatibility = check_compatibility(profile["driver_version"], profile["cuda_version"])
    if not compatibility["compatible"]:
        raise ValueError(compatibility["message"])
    profile["minimum_driver"] = compatibility["minimum_driver"] or profile["minimum_driver"]
    if any(
        item.get("id") != profile_id
        and str(item.get("name") or "").strip().lower() == profile["name"].lower()
        for item in list_profiles()
    ):
        raise ValueError("组合名称已存在，请使用其他名称")
    profile.update({
        "id": profile_id,
        "reference": str(merged.get("reference") or "用户自定义版本组合"),
        "tested": merged.get("tested") or ["自定义配置，安装前请确认 GPU 与内核兼容"],
        "systems": merged.get("systems") or [system["id"] for system in SYSTEMS],
        "gpu_models": merged.get("gpu_models") or ["待目标机验证"],
    })
    if builtin:
        overrides = _setting("profile_overrides", {})
        overrides[profile_id] = profile
        _save_setting("profile_overrides", overrides)
    else:
        items = [profile if item.get("id") == profile_id else item for item in items]
        _save_setting("profiles", items)
    return profile


def delete_profile(profile_id: str) -> bool:
    if any(item.get("id") == profile_id for item in PROFILES):
        deleted = set(_setting("deleted_profiles", []))
        deleted.add(profile_id)
        _save_setting("deleted_profiles", sorted(deleted))
        return True
    items = _setting("profiles", [])
    remaining = [item for item in items if item.get("id") != profile_id]
    if len(remaining) == len(items):
        return False
    _save_setting("profiles", remaining)
    return True


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def check_compatibility(driver_version: str, cuda_version: str) -> dict[str, Any]:
    minimum = CUDA_MINIMUM_DRIVERS.get(cuda_version, "")
    if not minimum:
        return {
            "compatible": True, "verified": False, "minimum_driver": "",
            "message": f"未收录 CUDA {cuda_version} 的最低驱动规则，无法自动验证兼容性",
        }
    compatible = _version_tuple(driver_version) >= _version_tuple(minimum)
    return {
        "compatible": compatible,
        "verified": True,
        "minimum_driver": minimum,
        "message": (
            f"驱动 {driver_version} 满足 CUDA {cuda_version} 的最低驱动 {minimum}"
            if compatible else
            f"驱动 {driver_version} 低于 CUDA {cuda_version} 要求的最低驱动 {minimum}"
        ),
    }


def _fetch_text(url: str) -> str:
    request = Request(url, headers={"User-Agent": "xibmc-gpu-package-manager/1.0"})
    with urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def _parse_system_catalog(html: str) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    prefixes = [
        ("ubuntu", "Ubuntu"), ("rhel", "RHEL"), ("rocky", "Rocky Linux"),
        ("almalinux", "AlmaLinux"), ("debian", "Debian"), ("fedora", "Fedora"),
        ("opensuse", "openSUSE"), ("sles", "SUSE Linux Enterprise"),
        ("amzn", "Amazon Linux"), ("azl", "Azure Linux"),
    ]
    for repository in sorted(set(re.findall(r"href=['\"]([a-z0-9]+)/['\"]", html))):
        for prefix, label in prefixes:
            if not repository.startswith(prefix):
                continue
            suffix = repository[len(prefix):]
            digits = re.search(r"(\d+)(?:\D+(\d+))?$", suffix)
            if not digits:
                continue
            major = int(digits.group(1))
            minor = int(digits.group(2) or 0)
            if prefix == "ubuntu":
                if len(digits.group(1)) >= 4:
                    major = int(digits.group(1)[:2])
                    minor = int(digits.group(1)[2:4])
                version_label = f"{major}.{minor:02d}" if minor else f"{major}.04"
                if major < 20:
                    continue
            elif prefix in ("rhel", "rocky", "almalinux", "debian", "sles", "opensuse"):
                version_label = str(major)
                if major < 8 and prefix != "debian":
                    continue
                if prefix == "debian" and major < 10:
                    continue
            elif prefix == "fedora":
                version_label = str(major)
                if major < 35:
                    continue
            elif prefix == "amzn":
                version_label = f"20{major:02d}" if major < 100 else str(major)
            else:
                version_label = str(major)
            group = groups.setdefault(prefix, {"id": prefix, "label": label, "versions": []})
            group["versions"].append({"id": repository, "label": version_label})
            break
    for group in groups.values():
        group["versions"].sort(key=lambda item: item["label"], reverse=True)
    return sorted(groups.values(), key=lambda item: item["label"])


def _validate_system_repositories(systems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    versions = [
        (category, version)
        for category in systems
        for version in category.get("versions", [])
    ]

    def probe(item: tuple[dict[str, Any], dict[str, Any]]) -> bool:
        repository = item[1].get("id") or ""
        if repository.startswith(("kylin", "openeuler")) or repository == "rhel7":
            return True
        try:
            request = Request(
                f"https://developer.download.nvidia.com/compute/cuda/repos/{repository}/",
                method="HEAD",
                headers={"User-Agent": "xibmc-gpu-package-manager/1.0"},
            )
            with urlopen(request, timeout=10):
                return True
        except Exception:
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(probe, versions))
    for (_, version), available in zip(versions, results):
        version["available"] = available
    return systems


def _url_available(url: str) -> bool:
    try:
        request = Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=15) as response:
            return response.status < 400
    except Exception:
        return False


def _cuda_runfile_url(cuda_version: str, arch: str) -> str:
    catalog = _setting("official_cache", {})
    archive = (catalog.get("cuda_archives") or {}).get(cuda_version)
    if not archive:
        return ""
    html = _fetch_text(archive)
    pattern = r'https://developer\.download\.nvidia\.com/compute/cuda/[^"\'<> ]+_linux_sbsa\.run' if arch == "aarch64" else r'https://developer\.download\.nvidia\.com/compute/cuda/[^"\'<> ]+_linux\.run'
    match = re.search(pattern, html)
    return match.group(0) if match else ""


def official_versions(refresh: bool = False, arch: str = "") -> dict[str, Any]:
    cache = _setting("official_cache", {})
    if cache and cache.get("systems") and not refresh and not arch:
        return cache
    driver_html = _fetch_text("https://download.nvidia.com/XFree86/Linux-x86_64/")
    drivers = sorted(set(re.findall(r"href=['\"](\d+\.\d+\.\d+)/['\"]", driver_html)), key=lambda value: tuple(map(int, value.split("."))), reverse=True)
    archive_html = _fetch_text("https://developer.nvidia.com/cuda-toolkit-archive")
    archives: dict[str, str] = {}
    for path, version in re.findall(r'href="(/cuda-\d+-\d+(?:-\d+)?-download-archive)"[^>]*>\s*CUDA Toolkit (\d+\.\d+)', archive_html):
        archives.setdefault(version, "https://developer.nvidia.com" + path)
    cuda_versions = sorted(archives, key=lambda value: tuple(map(int, value.split("."))), reverse=True)
    repos_html = _fetch_text("https://developer.download.nvidia.com/compute/cuda/repos/")
    systems = _parse_system_catalog(repos_html)
    for local in LOCAL_SYSTEM_CATEGORIES:
        existing = next((item for item in systems if item.get("id") == local["id"]), None)
        if existing:
            known = {version["id"] for version in existing["versions"]}
            existing["versions"].extend(version for version in local["versions"] if version["id"] not in known)
        else:
            systems.append(local)
    systems = _validate_system_repositories(systems)
    latest_driver = drivers[0] if drivers else ""
    latest_cuda = cuda_versions[0] if cuda_versions else ""
    result = {
        "driver_versions": drivers[:80],
        "cuda_versions": cuda_versions[:40],
        "cuda_archives": archives,
        "systems": systems,
        "compatibility_summary": {
            "driver_version": latest_driver,
            "cuda_version": latest_cuda,
            **check_compatibility(latest_driver, latest_cuda),
        },
        "updated_at": time.time(),
    }
    full_result = json.loads(json.dumps(result))
    if arch in ("x86_64", "aarch64"):
        driver_platform = "Linux-aarch64" if arch == "aarch64" else "Linux-x86_64"
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as executor:
            driver_available = list(executor.map(
                lambda version: _url_available(f"https://download.nvidia.com/XFree86/{driver_platform}/{version}/NVIDIA-{driver_platform}-{version}.run"),
                result["driver_versions"],
            ))
            cuda_available = list(executor.map(
                lambda version: _url_available(_cuda_runfile_url(version, arch)),
                result["cuda_versions"],
            ))
        result["driver_versions"] = [version for version, available in zip(result["driver_versions"], driver_available) if available]
        result["cuda_versions"] = [version for version, available in zip(result["cuda_versions"], cuda_available) if available]
    catalog_path = catalog_paths.writable_catalog_dir() / "nvidia" / "nvidia_official_catalog.json"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(json.dumps(full_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _save_setting("official_cache", full_result)
    return result


def official_cache() -> dict[str, Any]:
    cache = _setting("official_cache", {})
    return cache if isinstance(cache, dict) else {}


def resolve_official_urls(driver_version: str, cuda_version: str, arch: str = "x86_64") -> dict[str, str]:
    catalog = official_versions()
    if not re.fullmatch(r"\d+\.\d+\.\d+", driver_version):
        raise ValueError("NVIDIA 驱动版本格式不正确")
    compatibility = check_compatibility(driver_version, cuda_version)
    if not compatibility["compatible"]:
        raise ValueError(compatibility["message"])
    archive = catalog["cuda_archives"].get(cuda_version)
    if not archive:
        raise ValueError("该 CUDA 版本不在 NVIDIA 官方归档中")
    html = _fetch_text(archive)
    if arch == "aarch64":
        sbsa_match = re.search(r'https://developer\.download\.nvidia\.com/compute/cuda/[^"\'<> ]+_linux_sbsa\.run', html)
        if sbsa_match:
            return {
                "driver_url": f"https://download.nvidia.com/XFree86/Linux-aarch64/{driver_version}/NVIDIA-Linux-aarch64-{driver_version}.run",
                "cuda_url": sbsa_match.group(0),
            }
    match = re.search(r'https://developer\.download\.nvidia\.com/compute/cuda/[^"\'<> ]+_linux\.run', html)
    if not match:
        raise ValueError("官方页面未找到 Linux .run 安装包，请手动指定下载地址")
    cuda_url = match.group(0)
    driver_platform = "Linux-aarch64" if arch == "aarch64" else "Linux-x86_64"
    if arch == "aarch64":
        version_match = re.search(r"/compute/cuda/(\d+\.\d+\.\d+)/", cuda_url)
        if version_match:
            cuda_url = f"https://developer.download.nvidia.com/compute/cuda/{version_match.group(1)}/local_installers/cuda_{version_match.group(1)}_linux_sbsa.run"
    return {
        "driver_url": f"https://download.nvidia.com/XFree86/{driver_platform}/{driver_version}/NVIDIA-{driver_platform}-{driver_version}.run",
        "cuda_url": cuda_url,
    }


def package_directories() -> list[Path]:
    configured = _setting("package_directories", [])
    if configured:
        _save_setting("package_directories", [])
    return [PACKAGE_ROOT]


def register_package_directory(path: str) -> dict[str, Any]:
    directory = Path(path).expanduser().resolve()
    if not directory.is_dir():
        raise ValueError("本地安装包目录不存在")
    items = [item for item in _setting("package_directories", []) if isinstance(item, str)]
    if str(directory) not in items:
        items.append(str(directory))
        _save_setting("package_directories", items)
    return {"ok": True, "directory": str(directory)}


def _package(path: Path, directory: Path) -> dict[str, Any]:
    stat = path.stat()
    lowered = path.name.lower()
    kind = "driver" if lowered.startswith("nvidia-linux-") else "cuda" if lowered.startswith("cuda_") else "ascend_driver" if "npu-driver" in lowered else "ascend_firmware" if "npu-firmware" in lowered else "ascend_cann" if "cann" in lowered else "other"
    version = ""
    if kind == "driver":
        match = re.search(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)", path.name)
        version = match.group(1) if match else ""
    elif kind == "cuda":
        match = re.search(r"(?<!\d)(\d+\.\d+)(?:\.\d+)?(?!\d)", path.name)
        version = match.group(1) if match else ""
    elif kind.startswith("ascend_"):
        match = re.search(r"(?<!\d)(\d+\.\d+(?:\.\d+)?(?:\.rc\d+)?)(?!\d)", path.name)
        version = match.group(1) if match else ""
    valid, error = _package_validity(path, kind)
    return {
        "id": str(path.resolve()), "name": path.name, "path": str(path.resolve()),
        "kind": kind, "version": version, "size_bytes": stat.st_size,
        "modified_at": stat.st_mtime, "directory": str(directory),
        "valid": valid, "integrity_error": error,
    }


def _package_validity(path: Path, kind: str) -> tuple[bool, str]:
    minimum_size = 10 * 1024 * 1024 if kind == "driver" else 100 * 1024 * 1024 if kind == "cuda" else 100 * 1024 if kind == "ascend_firmware" else 1024 * 1024
    size = path.stat().st_size
    if size < minimum_size:
        return False, f"文件大小异常（{size} 字节）"
    try:
        with path.open("rb") as handle:
            header = handle.read(4096)
    except OSError as exc:
        return False, str(exc)
    if not header.startswith(b"#!"):
        return False, "文件头无效，可能不是完整的安装包"
    marker = b"NVIDIA" if kind == "driver" else b"cuda" if kind == "cuda" else b"ascend" if kind == "ascend_cann" else b"npu"
    if marker.lower() not in header.lower():
        return False, "安装包类型标记不匹配"
    return True, ""


def list_packages() -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for directory in package_directories():
        for path in directory.rglob("*.run"):
            if path.is_file():
                item = _package(path, directory)
                found.setdefault(f"{item['kind']}:{item['name']}:{item['size_bytes']}", item)
    return sorted(found.values(), key=lambda item: (item["kind"], item["name"]))


def import_package(path: str) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError("本地安装包不存在")
    if source.suffix.lower() != ".run":
        raise ValueError("目前支持 NVIDIA、CUDA 和昇腾 .run 安装包")
    destination = source
    package_root = PACKAGE_ROOT.resolve()
    if package_root != source.parent and package_root not in source.parents:
        destination = PACKAGE_ROOT / source.name
        if source.resolve() != destination.resolve():
            shutil.copy2(source, destination)
    item = _package(destination, destination.parent)
    if item["kind"] == "other":
        raise ValueError("无法识别安装包类型，文件名应包含 NVIDIA-Linux、cuda、npu-driver、npu-firmware 或 cann")
    return item


async def save_uploaded_package(filename: str, stream: Any) -> dict[str, Any]:
    if not filename.lower().endswith(".run"):
        raise ValueError("仅支持 .run 安装包")
    safe_name = Path(filename).name
    if safe_name != filename or ".." in safe_name:
        raise ValueError("安装包文件名不合法")
    destination = PACKAGE_ROOT / safe_name
    temporary = destination.with_suffix(destination.suffix + ".part")
    size = 0
    try:
        with temporary.open("wb") as target:
            while chunk := await stream.read(1024 * 1024):
                target.write(chunk)
                size += len(chunk)
        if size < 1024:
            raise ValueError("安装包为空或已损坏")
        temporary.replace(destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return import_package(str(destination))


def package_by_id(package_id: str) -> dict[str, Any]:
    package = next((item for item in list_packages() if item["id"] == package_id), None)
    if not package:
        raise ValueError("安装包不存在，请先导入本地包或从版本配置联网下载")
    return package


def validate_selection(profile: dict[str, Any], driver_id: str, cuda_id: str, components: list[str]) -> None:
    if not components or any(item not in ("driver", "cuda") for item in components):
        raise ValueError("请至少选择 NVIDIA 驱动或 CUDA 开发环境")
    for component, package_id in (("driver", driver_id), ("cuda", cuda_id)):
        if component not in components:
            continue
        package = package_by_id(package_id)
        if package["kind"] != component:
            raise ValueError(f"{package['name']} 不是{'驱动' if component == 'driver' else 'CUDA'}安装包")
        expected = profile[f"{component}_version"]
        if package["version"] and package["version"] != expected:
            raise ValueError(f"版本不兼容：配置需要 {component.upper()} {expected}，安装包为 {package['version']}")
        if not package["version"]:
            raise ValueError("安装包文件名不包含版本号，无法验证兼容性")


def detect_host_gpu(host_id: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    host = stress_hosts.get_host(host_id)
    if not host:
        raise ValueError("测试主机不存在")
    if host.get("transport") != "ssh" or host.get("system_type") == "windows":
        raise ValueError("GPU 检测仅支持 Linux SSH 测试主机")
    transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    transport.connect()
    try:
        commands = [
            ("GPU 设备", "lspci -nn 2>/dev/null | grep -iE 'vga|3d|display|nvidia'", True),
            ("NVIDIA 驱动", "command -v nvidia-smi || test -x /usr/bin/nvidia-smi || test -x /usr/local/bin/nvidia-smi", True),
            ("CUDA Toolkit", "command -v nvcc", True),
            ("CUDA 运行库", "find /usr/local -path '*/lib64/libcuda.so.1' -print -quit 2>/dev/null", False),
            ("Ascend 驱动 / 固件", "command -v npu-smi && npu-smi info", False),
            ("Ascend CANN", "command -v ccec || test -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec", False),
        ]
        checks = []
        for name, command, required in commands:
            result = transport.run(command, timeout=30)
            detail = (result.stdout or result.stderr).strip()
            if name == "NVIDIA 驱动":
                driver_version = ""
                if result.exit_code == 0:
                    nvidia_smi = "nvidia-smi"
                    if transport.run("command -v nvidia-smi", timeout=15).exit_code != 0:
                        nvidia_smi = "/usr/bin/nvidia-smi" if transport.run("test -x /usr/bin/nvidia-smi", timeout=15).exit_code == 0 else "/usr/local/bin/nvidia-smi"
                    version_result = transport.run(f"{nvidia_smi} --query-gpu=name,driver_version --format=csv,noheader", timeout=30)
                    if version_result.exit_code == 0 and version_result.stdout.strip():
                        detail = version_result.stdout.strip()
                        match = re.search(r",\s*([0-9]+(?:\.[0-9]+)+)\s*$", detail)
                        driver_version = match.group(1) if match else ""
                if not driver_version:
                    module_result = transport.run("modinfo -F version nvidia 2>/dev/null || sed -n 's/.*NVRM version: NVIDIA \\([^ ]*\\).*/\\1/p' /proc/driver/nvidia/version", timeout=20)
                    driver_version = module_result.stdout.strip() if module_result.exit_code == 0 else ""
                    if driver_version:
                        detail = driver_version
                result.exit_code = 0 if driver_version else 1
            if name == "CUDA Toolkit" and result.exit_code == 0:
                version = transport.run("nvcc --version", timeout=20)
                if version.stdout.strip():
                    detail = version.stdout.strip().splitlines()[-1]
            checks.append({"name": name, "ok": result.exit_code == 0, "required": required, "detail": detail or ("已检测" if result.exit_code == 0 else "未检测到")})
        ascend_detected = any((item["name"] or "").startswith("Ascend") and item["ok"] for item in checks)
        available = all(item["ok"] for item in checks if item["required"]) if not ascend_detected else all(
            item["ok"] for item in checks if (item["name"] or "").startswith("Ascend")
        )
        tools = dict(host.get("tools") or {})
        tools["gpu_environment"] = {
            "available": available,
            "driver_version": next((item["detail"] for item in checks if item["name"] == "NVIDIA 驱动" and item["ok"]), ""),
            "cuda_version": next((item["detail"] for item in checks if item["name"] == "CUDA Toolkit" and item["ok"]), ""),
            "checked_at": time.time(),
        }
        stress_hosts.update_status(host_id, "connected", "GPU 环境检测完成", tools)
        operation_logs.record("CHECK", f"gpu:{host_id}", 200 if available else 409, 0, "GPU 设备 / NVIDIA 驱动 / CUDA 检测完成")
        return {"ok": True, "available": available, "checks": checks, "tools": tools.get("gpu_environment")}
    finally:
        transport.close()


class GpuJobManager:
    _KEY = "stress.gpu.jobs"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active_downloads: set[str] = set()
        self._restored = False

    def _reset_interrupted_install(self, job: dict[str, Any]) -> None:
        job.update(
            status="running",
            progress=0,
            current_step="",
            error="",
            finished_at=0,
            pause_requested=False,
            stop_requested=False,
        )
        for field in ("paused_phase", "download_progress", "upload_progress", "download_job_id", "download_component"):
            job.pop(field, None)
        job["component_progress"] = {}
        for step in job.get("steps", []):
            step.update(status="pending", started_at=0, finished_at=0)
            for field in ("error", "warning", "version", "output", "download_progress", "upload_progress", "package_progress"):
                step.pop(field, None)
        job.setdefault("logs", []).append(f"[{time.strftime('%H:%M:%S')}] 平台重启，安装任务已清零并重新开始")
        job["logs"] = job["logs"][-1500:]

    def _start_install_worker(self, job: dict[str, Any]) -> None:
        if job.get("vendor") == "ascend" or (job.get("profile") or {}).get("vendor") == "ascend":
            threading.Thread(target=self._run_ascend_script, args=(job, "install_ascend"), daemon=True).start()
        else:
            threading.Thread(target=self._install, args=(job,), daemon=True).start()

    def restore(self) -> None:
        if self._restored:
            return
        self._restored = True
        interrupted_installs = []
        for item in _setting("jobs", []):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            if item.get("kind") == "install" and item.get("status") in ("running", "paused"):
                self._reset_interrupted_install(item)
                interrupted_installs.append(item)
            elif item.get("status") == "running" and item.get("kind") == "download":
                item.update(status="paused", error="服务重启，下载已暂停，可继续", finished_at=0)
                for state in (item.get("component_progress") or {}).values():
                    if state.get("status") == "downloading":
                        state["status"] = "paused"
            elif item.get("status") == "running":
                item.update(status="paused", paused_phase="download", error="服务重启，GPU 安装任务已暂停，可继续", finished_at=0)
            if item.get("vendor") == "ascend" or (item.get("profile") or {}).get("vendor") == "ascend":
                selected = set(item.get("components") or [])
                for phase in ("download_progress", "upload_progress"):
                    progress = item.get(phase) or {}
                    filename = str(progress.get("file") or "").lower()
                    mismatched = (
                        selected == {"cann"} and ("npu-driver" in filename or "npu-firmware" in filename)
                    ) or (
                        "cann" not in selected and "cann" in filename
                    )
                    if mismatched:
                        item.pop(phase, None)
                if item.get("kind") == "install":
                    fetch_step = next((step for step in item.get("steps", []) if step.get("key") == "fetch_packages"), None)
                    install_step = next((step for step in item.get("steps", []) if step.get("key") == "install_driver"), None)
                    if selected.intersection({"driver", "firmware"}) and not any(step.get("key") == "install_driver_dependencies" for step in item.get("steps", [])):
                        dependency_step = {
                            "key": "install_driver_dependencies",
                            "title": "安装依赖环境",
                            "status": "done" if item.get("status") == "done" or (install_step or {}).get("status") == "done" else "pending",
                        }
                        insert_at = next((index + 1 for index, step in enumerate(item.get("steps", [])) if step.get("key") == "fetch_packages"), 0)
                        item["steps"].insert(insert_at, dependency_step)
                    if fetch_step and install_step:
                        for phase in ("download_progress", "upload_progress"):
                            if not fetch_step.get(phase) and install_step.get(phase):
                                fetch_step[phase] = install_step[phase]
                            install_step.pop(phase, None)
                        if install_step.get("package_progress"):
                            fetch_step.setdefault("package_progress", {}).update(install_step.pop("package_progress"))
                        upload_progress = fetch_step.get("upload_progress") or {}
                        if upload_progress and not fetch_step.get("download_progress"):
                            fetch_step["download_progress"] = {
                                "file": upload_progress.get("file") or "",
                                "status": "done",
                                "percent": 100,
                                "downloaded": upload_progress.get("uploaded") or upload_progress.get("total") or 0,
                                "total": upload_progress.get("total") or 0,
                            }
                        for progress in (fetch_step.get("package_progress") or {}).values():
                            upload = progress.get("upload_progress") or {}
                            if upload and not progress.get("download_progress"):
                                progress["download_progress"] = {
                                    "file": upload.get("file") or progress.get("file") or "",
                                    "status": "done",
                                    "percent": 100,
                                    "downloaded": upload.get("uploaded") or upload.get("total") or 0,
                                    "total": upload.get("total") or 0,
                                }
            elif item.get("kind") == "install":
                selected = set(item.get("components") or [])
                if selected:
                    steps = []
                    for step in item.get("steps") or []:
                        key = step.get("key")
                        if key in ("driver", "cuda") and key not in selected:
                            continue
                        if key == "verify":
                            step["title"] = self._nvidia_verify_title(selected)
                        steps.append(step)
                    prepare_step = next((step for step in steps if step.get("key") == "prepare_packages"), None)
                    if not prepare_step:
                        prepare_step = {"key": "prepare_packages", "title": "安装文件进度", "status": "pending"}
                        insert_at = next((index + 1 for index, step in enumerate(steps) if step.get("key") == "connect"), 0)
                        steps.insert(insert_at, prepare_step)
                    for phase in ("download_progress", "upload_progress"):
                        progress = prepare_step.get(phase)
                        if not progress:
                            progress = next((step.get(phase) for step in steps if step.get("key") in ("driver", "cuda") and step.get(phase)), None)
                        if not progress:
                            progress = item.get(phase)
                        if progress:
                            if isinstance(progress, (int, float)):
                                percent = int(progress)
                                progress = {
                                    "file": str(item.get("filename") or ""),
                                    "percent": percent,
                                    "status": "done" if percent >= 100 else "downloading" if phase == "download_progress" else "uploading",
                                    "total": 0,
                                }
                            prepare_step[phase] = progress
                        for step in steps:
                            if step.get("key") in ("driver", "cuda"):
                                step.pop(phase, None)
                    if prepare_step.get("status") == "pending":
                        progress_states = [prepare_step.get(phase, {}).get("status") for phase in ("download_progress", "upload_progress")]
                        install_started = any(step.get("key") in selected and step.get("status") in ("running", "done", "failed", "paused") for step in steps)
                        if item.get("status") == "done":
                            prepare_step["status"] = "done"
                        elif any(state in ("uploading", "downloading") for state in progress_states):
                            prepare_step["status"] = "paused" if item.get("status") == "paused" else "failed" if item.get("status") == "failed" else "running"
                        elif any(state in ("done", "skipped") for state in progress_states) and install_started:
                            prepare_step["status"] = "done"
                    item["steps"] = steps
            if item.get("status") in ("running", "paused", "failed"):
                for step in item.get("steps") or []:
                    if step.get("status") != "running":
                        continue
                    if item.get("status") == "failed":
                        step.update(status="failed", finished_at=time.time(), error=item.get("error") or "任务执行失败")
                    else:
                        step.update(status="paused", finished_at=0)
            self._jobs[item["id"]] = item
        for job in interrupted_installs:
            self._persist(job)
            self._start_install_worker(job)

    def list(self, host_id: str = "") -> list[dict[str, Any]]:
        self.restore()
        return sorted(
            [dict(item) for item in self._jobs.values() if not host_id or item.get("host_id") == host_id],
            key=lambda item: item.get("created_at", 0), reverse=True,
        )

    def get(self, job_id: str) -> dict[str, Any] | None:
        self.restore()
        item = self._jobs.get(job_id)
        return dict(item) if item else None

    def delete_job(self, job_id: str, delete_files: bool = True) -> bool:
        job = self._jobs.get(job_id)
        if not job:
            return False
        if job.get("kind") == "download" and delete_files:
            self.clean_download_files(job_id)
        self._jobs.pop(job_id, None)
        items = [dict(item) for item in self._jobs.values()]
        _save_setting("jobs", sorted(items, key=lambda item: item.get("created_at", 0))[-100:])
        from . import os_config

        os_config.clear_gpu_job_reference(job_id)
        operation_logs.record("GPU_DELETE", job_id, 200, 0, "GPU 任务记录已删除")
        return True

    def clean_download_files(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.get("kind") != "download":
            return False
        profile = job.get("profile") or {}
        if any(
            item.get("id") != job_id
            and item.get("kind") == "download"
            and item.get("status") == "running"
            and (item.get("profile") or {}).get("id") == profile.get("id")
            and set(item.get("components") or []) & set(job.get("components") or [])
            for item in self._jobs.values()
        ):
            raise ValueError("该安装包仍有下载任务运行中，暂不能清理文件")
        root = PACKAGE_ROOT.resolve()
        folder = _profile_package_directory(profile).resolve()
        if root != folder and root not in folder.parents:
            raise ValueError("下载目录不在项目安装包目录内，拒绝删除")
        paths: set[Path] = set()
        for package in job.get("packages") or []:
            if isinstance(package, dict) and package.get("path"):
                paths.add(Path(package["path"]))
        if isinstance(job.get("package"), dict) and job["package"].get("path"):
            paths.add(Path(job["package"]["path"]))
        for state in (job.get("component_progress") or {}).values():
            package = state.get("package") if isinstance(state, dict) else None
            if isinstance(package, dict) and package.get("path"):
                paths.add(Path(package["path"]))
        for component in job.get("components") or []:
            url = str(profile.get(f"{component}_url") or "")
            if url:
                destination = folder / Path(url).name
                paths.add(destination)
                paths.add(destination.with_suffix(destination.suffix + ".part"))
        for path in paths:
            resolved = path.resolve()
            if root != resolved and root not in resolved.parents:
                continue
            if resolved.is_file():
                resolved.unlink(missing_ok=True)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        operation_logs.record("GPU_CLEAN", job_id, 200, 0, f"GPU 下载文件已清理：{self._download_target(job)}")
        return True

    @staticmethod
    def _download_target(job: dict[str, Any]) -> str:
        profile = job.get("profile") or {}
        components = job.get("components") or []
        if len(components) == 1 and components[0] in ("driver", "cuda"):
            component = components[0]
            version = profile.get(f"{component}_version") or ""
            return f"NVIDIA {version}".strip() if component == "driver" else f"CUDA {version}".strip()
        return str(profile.get("name") or job.get("filename") or "GPU 安装包")

    @staticmethod
    def _nvidia_verify_title(components: list[str] | set[str]) -> str:
        selected = set(components)
        if selected == {"driver"}:
            return "验证 NVIDIA 驱动并记录版本"
        if selected == {"cuda"}:
            return "验证 nvcc 并记录版本"
        return "验证 nvidia-smi / nvcc 并记录版本"

    def _nvidia_install_steps(self, profile: dict[str, Any], components: list[str]) -> list[dict[str, Any]]:
        selected = set(components)
        steps = [
            {"key": "connect", "title": "连接主机并检查系统 / GPU", "status": "pending"},
            {"key": "prepare_packages", "title": "安装文件进度", "status": "pending"},
        ]
        if "driver" in selected:
            steps.append({"key": "driver", "title": f"安装 NVIDIA 驱动 {profile['driver_version']}", "status": "pending"})
        if "cuda" in selected:
            steps.append({"key": "cuda", "title": f"安装 CUDA Toolkit {profile['cuda_version']}", "status": "pending"})
        steps.append({"key": "verify", "title": self._nvidia_verify_title(selected), "status": "pending"})
        return steps

    def start(self, host_id: str, profile_id: str, driver_id: str, cuda_id: str,
              components: list[str], install_cuda: bool = True, reboot_after: bool = False) -> str:
        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        if host.get("transport") != "ssh" or host.get("system_type") == "windows":
            raise ValueError("NVIDIA 安装仅支持 Linux SSH 测试主机")
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有 GPU 安装任务正在运行")
        profile = get_profile(profile_id)
        validate_selection(profile, driver_id, cuda_id, components)
        job = self._new_job("install", host_id=host_id, profile=profile, components=components,
                            driver_id=driver_id, cuda_id=cuda_id, install_cuda=install_cuda,
                            reboot_after=reboot_after)
        job["steps"] = self._nvidia_install_steps(profile, components)
        self._persist(job)
        threading.Thread(target=self._install, args=(job,), daemon=True).start()
        return job["id"]

    def start_auto(self, host_id: str, components: list[str] | None = None, profile_id: str = "") -> str:
        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        if host.get("transport") != "ssh" or host.get("system_type") == "windows":
            raise ValueError("NVIDIA 自动安装仅支持 Linux SSH 测试主机")
        components = components or ["driver", "cuda"]
        if any(item not in ("driver", "cuda") for item in components):
            raise ValueError("GPU 安装组件不正确")
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有 GPU 任务正在运行")
        distro = str(host.get("distro") or host.get("detected_distro") or "generic").lower()
        version = str(host.get("os_version") or "")
        system = "ubuntu2404" if distro == "ubuntu" and version.startswith("24.") else {
            "ubuntu": "ubuntu2204", "kylin": "kylin-v10", "rhel": "rhel9",
            "redhat": "rhel9", "centos": "rhel9", "rocky": "rhel9", "almalinux": "rhel9",
        }.get(distro, "generic")
        packages = list_packages()
        if profile_id:
            candidates = [get_profile(profile_id)]
        else:
            candidates = [item for item in list_profiles() if system in item.get("systems", [])]
            candidates.sort(key=lambda item: sum(
                any(pkg["kind"] == component and pkg["version"] == item[f"{component}_version"] for pkg in packages)
                for component in components
            ), reverse=True)
        if not candidates:
            raise ValueError(f"没有适配 {distro} {version} 的 NVIDIA / CUDA 版本配置")
        profile = candidates[0]
        job = self._new_job("install", host_id=host_id, profile=profile, components=components,
                            driver_id="", cuda_id="", auto_download=True, reboot_after=False,
                            system_version=system)
        job["steps"] = self._nvidia_install_steps(profile, components)
        self._persist(job)
        stress_hosts.update_task_status(host_id, "安装工具中")
        threading.Thread(target=self._install, args=(job,), daemon=True).start()
        return job["id"]

    def start_uninstall(self, host_id: str, components: list[str] | None = None) -> str:
        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        if host.get("transport") != "ssh" or host.get("system_type") == "windows":
            raise ValueError("NVIDIA 卸载仅支持 Linux SSH 测试主机")
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有 GPU 任务正在运行")
        components = components or ["driver", "cuda"]
        if any(component not in ("driver", "cuda") for component in components):
            raise ValueError("GPU 卸载组件不正确")
        job = self._new_job("uninstall", host_id=host_id, components=components)
        job["steps"] = [
            {"key": "connect", "title": "连接主机并检查系统", "status": "pending"},
            {"key": "driver", "title": "卸载 NVIDIA 驱动", "status": "pending"},
            {"key": "cuda", "title": "卸载 CUDA Toolkit", "status": "pending"},
            {"key": "verify", "title": "验证 GPU 环境卸载结果", "status": "pending"},
        ]
        self._persist(job)
        stress_hosts.update_task_status(host_id, "安装工具中")
        threading.Thread(target=self._uninstall, args=(job,), daemon=True).start()
        return job["id"]

    def start_ascend(self, host_id: str, profile_id: str, components: list[str]) -> str:
        from . import domestic_gpu_profiles

        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        if host.get("transport") != "ssh" or host.get("system_type") == "windows":
            raise ValueError("昇腾安装仅支持 Linux SSH 测试主机")
        components = components or ["driver", "firmware", "cann"]
        if any(component not in ("firmware", "driver", "cann") for component in components):
            raise ValueError("昇腾安装组件不正确")
        if any(component in components for component in ("driver", "firmware")):
            components = ["driver", "firmware", *[component for component in components if component == "cann"]]
        components = [component for component in ("driver", "firmware", "cann") if component in components]
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有 GPU 任务正在运行")
        profile = domestic_gpu_profiles.get_profile(profile_id)
        job = self._new_job("install", host_id=host_id, profile=profile, components=components, vendor="ascend")
        job["steps"] = []
        if any(component in components for component in ("driver", "firmware")):
            job["steps"].extend([
                {"key": "fetch_packages", "title": "获取固件与驱动", "status": "pending"},
                {"key": "install_driver_dependencies", "title": "安装依赖环境", "status": "pending"},
                {"key": "configure_user", "title": "配置用户属组", "status": "pending"},
                {"key": "install_driver", "title": "安装驱动（含固件）", "status": "pending"},
                {"key": "verify_driver", "title": "安装后验证", "status": "pending"},
            ])
        if "cann" in components:
            job["steps"].extend([
                {"key": "install_dependencies", "title": "安装依赖", "status": "pending"},
                {"key": "install_cann", "title": "安装 Toolkit+算子包", "status": "pending"},
                {"key": "verify_cann", "title": "安装后验证", "status": "pending"},
            ])
        self._persist(job)
        stress_hosts.update_task_status(host_id, "安装工具中")
        threading.Thread(target=self._run_ascend_script, args=(job, "install_ascend"), daemon=True).start()
        return job["id"]

    def start_uninstall_ascend(self, host_id: str, components: list[str]) -> str:
        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        components = components or ["cann", "driver", "firmware"]
        if any(component not in ("firmware", "driver", "cann") for component in components):
            raise ValueError("昇腾卸载组件不正确")
        if any(component in components for component in ("driver", "firmware")):
            components = ["driver", "firmware", *[component for component in components if component == "cann"]]
        components = [component for component in ("cann", "driver", "firmware") if component in components]
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有 GPU 任务正在运行")
        job = self._new_job("uninstall", host_id=host_id, components=components, vendor="ascend")
        job["steps"] = []
        if "cann" in components:
            job["steps"].append({"key": "uninstall_cann", "title": "卸载 CANN", "status": "pending"})
        if any(component in components for component in ("driver", "firmware")):
            job["steps"].append({"key": "uninstall_driver", "title": "卸载驱动（含固件）", "status": "pending"})
        job["steps"].append({"key": "verify_uninstall", "title": "验证卸载结果", "status": "pending"})
        self._persist(job)
        stress_hosts.update_task_status(host_id, "安装工具中")
        threading.Thread(target=self._run_ascend_script, args=(job, "uninstall_ascend"), daemon=True).start()
        return job["id"]

    def _run_ascend_script(self, job: dict[str, Any], action: str) -> None:
        from . import stress_button_scripts

        started = time.time()
        host = stress_hosts.get_host(job["host_id"])
        components = job.get("components") or []
        extra = {
            "ascend_profile_id": (job.get("profile") or {}).get("id", ""),
            "components": ",".join(components),
        }
        if action == "install_ascend":
            plan = []
            if any(component in components for component in ("driver", "firmware")):
                plan.extend([
                    ("fetch_packages", "ascend_fetch_packages", "获取固件与驱动"),
                    ("install_driver_dependencies", "ascend_install_driver_dependencies", "安装依赖环境"),
                    ("configure_user", "ascend_configure_user", "配置用户属组"),
                ])
                if "driver" in components:
                    plan.append(("install_driver", "ascend_install_driver", "安装驱动（含固件）"))
                plan.append(("verify_driver", "check_ascend_driver", "安装后验证"))
            if "cann" in components:
                plan.extend([
                    ("install_dependencies", "ascend_install_dependencies", "安装依赖"),
                    ("install_cann", "ascend_install_cann", "安装 Toolkit+算子包"),
                    ("verify_cann", "ascend_verify_cann", "安装后验证"),
                ])
        else:
            plan = []
            if "cann" in components:
                plan.append(("uninstall_cann", "ascend_uninstall_cann", "卸载 CANN"))
            if "driver" in components:
                plan.append(("uninstall_driver", "ascend_uninstall_driver", "卸载驱动（含固件）"))
            plan.append(("verify_uninstall", "ascend_verify_uninstall", "验证卸载结果"))
        try:
            selected = {key for key, _, _ in plan}
            for step in job.get("steps", []):
                if step["key"] not in selected:
                    self.step(job, step["key"], "skipped")
            total = len(plan)
            for index, (key, script_action, title) in enumerate(plan, start=1):
                self._wait_if_paused(job)
                job.pop("upload_progress", None)
                job.pop("download_progress", None)
                step = next((item for item in job.get("steps", []) if item.get("key") == key), None)
                if step and step.get("status") in ("done", "skipped"):
                    self.log(job, f"跳过已成功步骤：{title}")
                    continue
                job["current_step"] = key
                self.step(job, key, "running")
                self.log(job, f"开始执行：{title}", int(5 + 90 * (index - 1) / max(total, 1)))
                def report_upload(state: dict[str, Any]) -> None:
                    phase = state.get("phase") or ("download_progress" if state.get("status") == "downloading" else "upload_progress")
                    if phase not in ("download_progress", "upload_progress"):
                        phase = "upload_progress"
                    job[phase] = state
                    if phase == "download_progress":
                        job.pop("upload_progress", None)
                    else:
                        job.pop("download_progress", None)
                    self.package_progress(job, key, phase, state)
                    self.log(job, state.get("message") or "驱动文件上传中")

                progress_callback = report_upload if key in ("fetch_packages", "install_cann") else None
                result = stress_button_scripts.execute(script_action, host, extra, progress_callback=progress_callback)
                self.log(job, result.get("output") or f"{title}执行完成", int(5 + 90 * index / max(total, 1)))
                if not result.get("ok"):
                    output = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", str(result.get("output") or "")).strip()
                    detail = output[-2000:].strip()
                    message = f"{title}失败（退出码 {result.get('exit_code')}）"
                    raise RuntimeError(f"{message}：{detail}" if detail else message)
                self.step(job, key, "done")
            job["current_step"] = ""
            job.pop("upload_progress", None)
            job.pop("download_progress", None)
            job.update(status="done", progress=100, finished_at=time.time())
            tools = dict(host.get("tools") or {})
            installed = action == "install_ascend"
            for component in components:
                tools[f"ascend_{component}"] = installed
            stress_hosts.update_status(job["host_id"], "connected", "昇腾脚本执行完成", tools)
            stress_hosts.update_task_status(job["host_id"], "已就绪")
            operation_logs.record("GPU_INSTALL", job["host_id"], 200, int((time.time() - started) * 1000), "昇腾驱动 / CANN 安装完成")
        except Exception as exc:
            failed_step = next((step for step in reversed(job.get("steps", [])) if step["status"] == "running"), None)
            if failed_step:
                self.step(job, failed_step["key"], "failed")
                failed_step["error"] = str(exc)
            job.update(status="failed", error=str(exc), finished_at=time.time())
            self.log(job, str(exc))
            stress_hosts.update_task_status(job["host_id"], "安装失败")
            operation_logs.record("GPU_INSTALL", job["host_id"], 500, int((time.time() - started) * 1000), str(exc))
        self._persist(job)

    def download(self, profile_id: str, component: str, system_version: str = "generic",
                 validate_system: bool = True) -> str:
        if component not in ("driver", "cuda"):
            raise ValueError("安装包类型必须是 driver 或 cuda")
        profile = get_profile(profile_id)
        system = next((item for item in SYSTEMS if item["id"] == system_version), None)
        if not system:
            raise ValueError("不支持的系统版本")
        if validate_system and system_version not in profile.get("systems", []):
            raise ValueError(f"{profile['name']} 未标注适配 {system['label']}")
        existing = self._active_download_for(profile_id, [component])
        if existing:
            return existing["id"]
        job = self._new_job("download", profile=profile, components=[component], system_version=system_version)
        job["url"] = profile[f"{component}_url"]
        job["filename"] = Path(profile[f"{component}_url"]).name
        job["name"] = self._download_target(job)
        self._persist(job)
        threading.Thread(target=self._download, args=(job,), daemon=True).start()
        return job["id"]

    def download_combined(self, profile_id: str, system_version: str = "generic") -> str:
        profile = get_profile(profile_id)
        system = next((item for item in SYSTEMS if item["id"] == system_version), None)
        if not system:
            raise ValueError("不支持的系统版本")
        if system_version not in profile.get("systems", []):
            raise ValueError(f"{profile['name']} 未标注适配 {system['label']}")
        existing = self._active_download_for(profile_id, ["driver", "cuda"])
        if existing:
            return existing["id"]
        if any(
            item.get("kind") == "download"
            and item.get("id") in self._active_downloads
            and (item.get("profile") or {}).get("id") == profile_id
            and set(item.get("components") or []) & {"driver", "cuda"}
            for item in self._jobs.values()
        ):
            raise ValueError("该驱动配置的部分组件正在下载，请等待完成后再操作")
        job = self._new_job("download", profile=profile, components=["driver", "cuda"], system_version=system_version)
        job["name"] = self._download_target(job)
        self._persist(job)
        threading.Thread(target=self._download, args=(job,), daemon=True).start()
        return job["id"]

    def _active_download_for(self, profile_id: str, components: list[str]) -> dict[str, Any] | None:
        required = set(components)
        return next((
            item for item in self._jobs.values()
            if item.get("kind") == "download"
            and item.get("id") in self._active_downloads
            and (item.get("profile") or {}).get("id") == profile_id
            and required.issubset(set(item.get("components") or []))
        ), None)

    def pause_download(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.get("kind") != "download" or job.get("status") != "running":
            downloading = any(
                state.get("status") == "downloading"
                for state in (job.get("component_progress") or {}).values()
            ) if job else False
            if not downloading and job_id not in self._active_downloads:
                return False
        job["pause_requested"] = True
        job["status"] = "running"
        self._persist(job)
        return True

    def pause_install(self, job_id: str) -> bool:
        return False

    def resume_install(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.get("kind") != "install" or job.get("status") not in ("paused", "running"):
            return False
        was_paused = job.get("status") == "paused"
        job.update(status="running", pause_requested=False, stop_requested=False, error="", finished_at=0)
        job.pop("upload_progress", None)
        job.pop("download_progress", None)
        self._persist(job)
        if was_paused:
            if job.get("vendor") == "ascend" or (job.get("profile") or {}).get("vendor") == "ascend":
                threading.Thread(target=self._run_ascend_script, args=(job, "install_ascend"), daemon=True).start()
            elif job.get("paused_phase") == "download":
                threading.Thread(target=self._install, args=(job,), daemon=True).start()
        return True

    def retry_install(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.get("kind") != "install" or job.get("status") != "failed":
            return False
        if any(
            item.get("host_id") == job.get("host_id")
            and item.get("id") != job.get("id")
            and item.get("status") == "running"
            for item in self._jobs.values()
        ):
            return False
        retry_steps = [step for step in job.get("steps", []) if step.get("status") in ("failed", "pending")]
        if not retry_steps:
            return False
        completed = [step.get("title") or step.get("key") for step in job.get("steps", []) if step.get("status") == "done"]
        for step in retry_steps:
            step["status"] = "pending"
            step["finished_at"] = 0
            step.pop("error", None)
            step.pop("download_progress", None)
            step.pop("upload_progress", None)
            step.pop("package_progress", None)
        job.update(
            status="running",
            current_step="",
            error="",
            finished_at=0,
            retry_count=int(job.get("retry_count") or 0) + 1,
        )
        job.pop("upload_progress", None)
        job.pop("download_progress", None)
        skipped = f"；跳过已成功步骤：{'、'.join(completed)}" if completed else ""
        self.log(job, f"重试安装任务，仅执行失败及未完成步骤{skipped}")
        self._persist(job)
        if job.get("vendor") == "ascend" or (job.get("profile") or {}).get("vendor") == "ascend":
            threading.Thread(target=self._run_ascend_script, args=(job, "install_ascend"), daemon=True).start()
        else:
            threading.Thread(target=self._install, args=(job,), daemon=True).start()
        return True

    def stop_download(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.get("kind") != "download" or job.get("status") not in ("running", "paused"):
            return False
        job["stop_requested"] = True
        job["pause_requested"] = False
        if job.get("status") == "paused":
            job["status"] = "stopped"
        self._persist(job)
        return True

    def resume_download(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.get("kind") != "download" or job.get("status") not in ("paused", "stopped", "failed"):
            return False
        job.update(status="running", pause_requested=False, stop_requested=False, error="", finished_at=0)
        self._persist(job)
        if job_id not in self._active_downloads:
            threading.Thread(target=self._download, args=(job,), daemon=True).start()
        return True

    def _new_job(self, kind: str, **extra: Any) -> dict[str, Any]:
        now = time.time()
        job = {
            "id": uuid.uuid4().hex[:12], "kind": kind, "status": "running", "progress": 0,
            "logs": [], "steps": [], "error": "", "created_at": now, "updated_at": now,
            "finished_at": 0, "component_progress": {}, **extra,
        }
        if kind in ("install", "uninstall"):
            job["name"] = self._install_target(job)
        return job

    def _install_target(self, job: dict[str, Any]) -> str:
        profile = job.get("profile") or {}
        components = job.get("components") or []
        vendor = job.get("vendor") or profile.get("vendor") or "nvidia"
        labels = {
            "driver": f"{'昇腾驱动' if vendor == 'ascend' else 'NVIDIA 驱动'} {profile.get('driver_version') or ''}".strip(),
            "cuda": f"CUDA {profile.get('cuda_version') or ''}".strip(),
            "firmware": "昇腾固件",
            "cann": f"昇腾 CANN {profile.get('cann_version') or ''}".strip(),
        }
        names = []
        for component in components:
            if vendor == "ascend" and component == "firmware":
                continue
            label = "昇腾驱动（含固件）" if vendor == "ascend" and component == "driver" else labels.get(component, component)
            if label not in names:
                names.append(label)
        action = "卸载" if job.get("kind") == "uninstall" else "安装"
        return f"{action}：{' + '.join(names) if names else 'GPU'}"

    def _persist(self, job: dict[str, Any]) -> None:
        with self._lock:
            job["updated_at"] = time.time()
            self._jobs[job["id"]] = job
            items = [dict(item) for item in self._jobs.values()]
            _save_setting("jobs", sorted(items, key=lambda item: item.get("created_at", 0))[-100:])

    def log(self, job: dict[str, Any], text: str, progress: int | None = None) -> None:
        with self._lock:
            message = str(text)[-6000:]
            job["logs"].append(f"[{time.strftime('%H:%M:%S')}] {message}")
            current_step = next((step for step in job.get("steps", []) if step.get("key") == job.get("current_step")), None)
            if current_step is not None:
                current_step["output"] = f"{current_step.get('output', '')}\n{message}".strip()[-12000:]
            job["logs"] = job["logs"][-1500:]
            if progress is not None:
                job["progress"] = progress
            self._persist(job)

    def step(self, job: dict[str, Any], key: str, status: str) -> None:
        item = next((step for step in job["steps"] if step["key"] == key), None)
        if not item:
            return
        now = time.time()
        item["status"] = status
        item.setdefault("started_at", now if status == "running" else 0)
        item["finished_at"] = now if status in ("done", "failed", "skipped", "warning") else 0
        if status == "running":
            job["current_step"] = key
        self._persist(job)

    def package_progress(self, job: dict[str, Any], key: str, phase: str, state: dict[str, Any]) -> None:
        step = next((item for item in job.get("steps", []) if item.get("key") == key), None)
        if step:
            field = phase if phase.endswith("_progress") else f"{phase}_progress"
            step[field] = dict(state)
            file_key = str(state.get("file") or state.get("component") or field)
            entry = step.setdefault("package_progress", {}).setdefault(file_key, {
                "file": str(state.get("file") or file_key),
                "component": str(state.get("component") or ""),
            })
            entry["file"] = str(state.get("file") or entry.get("file") or file_key)
            entry["component"] = str(state.get("component") or entry.get("component") or "")
            entry[field] = dict(state)
        self._persist(job)

    def _wait_if_paused(self, job: dict[str, Any]) -> None:
        while job.get("pause_requested") and not job.get("stop_requested"):
            job.update(status="paused", paused_phase="waiting", error="")
            self._persist(job)
            time.sleep(0.2)
        if job.get("status") == "paused":
            job.update(status="running", paused_phase="")
            self._persist(job)

    def _download(self, job: dict[str, Any]) -> None:
        self._active_downloads.add(job["id"])
        try:
            job.update(status="running", pause_requested=False, stop_requested=False, error="")
            downloaded = []
            for component in job["components"]:
                state = job.setdefault("component_progress", {}).setdefault(component, {
                    "downloaded": 0, "total": 0, "percent": 0, "status": "pending",
                })
                if state.get("status") == "done" and state.get("package"):
                    downloaded.append(state["package"])
                    continue
                self.log(job, f"准备{component}安装包：{job['profile'][f'{component}_version']}")
                package = self._fetch_package(
                    job["profile"], component, job.get("system_version") or "generic",
                    lambda text, progress=None: self.log(job, f"[{component}] {text}", progress),
                    job=job, component_name=component,
                )
                downloaded.append(package)
                state.update(status="done", percent=100, package=package)
                self._update_download_progress(job)
            job["packages"] = downloaded
            job["package"] = downloaded[0] if downloaded else None
            job["status"] = "done"
            job["progress"] = 100
            self.log(job, f"{self._download_target(job)} 安装包已保存到项目目录", 100)
            operation_logs.record("GPU_DOWNLOAD", job["id"], 200, 0, f"GPU 安装包下载完成：{self._download_target(job)}")
        except DownloadPaused:
            job["status"] = "stopped" if job.get("stop_requested") else "paused"
            job["error"] = "下载已停止" if job.get("stop_requested") else "下载已暂停"
            self.log(job, job["error"])
        except Exception as exc:
            job.update(status="failed", error=str(exc))
            self.log(job, f"下载失败：{exc}")
            operation_logs.record("GPU_DOWNLOAD", job["id"], 500, 0, f"{self._download_target(job)} 下载失败：{exc}")
        finally:
            self._active_downloads.discard(job["id"])
            self._persist(job)

    def _update_download_progress(self, job: dict[str, Any]) -> None:
        states = list((job.get("component_progress") or {}).values())
        job["progress"] = round(sum(item.get("percent", 0) for item in states) / len(states)) if states else 0
        if any(item.get("status") == "downloading" for item in states):
            job.update(status="running", error="", finished_at=0)
        self._persist(job)

    def _fetch_package(self, profile: dict[str, Any], component: str, system_version: str, log: Any,
                       job: dict[str, Any] | None = None, component_name: str = "") -> dict[str, Any]:
        expected = profile[f"{component}_version"]
        destination_directory = _profile_package_directory(profile)
        destination_directory.mkdir(parents=True, exist_ok=True)
        package = next((item for item in list_packages() if item["kind"] == component and item["version"] == expected), None)
        if package:
            if package.get("valid"):
                destination = destination_directory / Path(package["path"]).name
                if Path(package["path"]).resolve() != destination.resolve():
                    shutil.copy2(package["path"], destination)
                    package = import_package(str(destination))
                log(f"本地已存在 {component} {expected}：{package['path']}")
                return package
            log(f"本地 {component} 安装包无效（{package.get('integrity_error') or '完整性校验失败'}），正在重新下载")
            Path(package["path"]).unlink(missing_ok=True)
        url = profile[f"{component}_url"]
        destination = destination_directory / Path(url).name
        temporary = destination.with_suffix(destination.suffix + ".part")
        existing_size = temporary.stat().st_size if temporary.exists() else 0
        state = ((job or {}).get("component_progress") or {}).get(component_name or component, {})
        state.update(downloaded=existing_size, status="downloading")
        if job:
            self._update_download_progress(job)
        log(f"本地缺少 {component} {expected}，开始下载 {url}", 2)
        try:
            headers = {"User-Agent": "xibmc-gpu-package-manager/1.0"}
            if existing_size:
                headers["Range"] = f"bytes={existing_size}-"
            request = Request(url, headers=headers)
            with urlopen(request, timeout=60) as response, temporary.open("ab" if existing_size else "wb") as target:
                content_length = int(response.headers.get("Content-Length") or 0)
                resumed = bool(existing_size and response.status == 206)
                received = existing_size if resumed else 0
                if not resumed and existing_size:
                    target.seek(0)
                    target.truncate()
                total = existing_size + content_length if resumed else content_length
                state.update(downloaded=received, total=total)
                last_report = 0.0
                while chunk := response.read(1024 * 1024):
                    if job and (job.get("pause_requested") or job.get("stop_requested")):
                        target.flush()
                        raise DownloadPaused()
                    target.write(chunk)
                    received += len(chunk)
                    now = time.monotonic()
                    if now - last_report >= 1:
                        percent = round(received * 100 / total) if total else 0
                        state.update(downloaded=received, total=total, percent=min(percent, 99))
                        if job:
                            self._update_download_progress(job)
                        log(f"已下载 {received / 1048576:.1f} MiB" + (f" / {total / 1048576:.1f} MiB ({percent}%)" if total else ""), min(percent, 99))
                        last_report = now
            temporary.replace(destination)
            package = import_package(str(destination))
            if not package.get("valid"):
                destination.unlink(missing_ok=True)
                raise RuntimeError(f"下载的安装包完整性校验失败：{package.get('integrity_error')}")
            state.update(status="done", percent=100, downloaded=package["size_bytes"], total=package["size_bytes"], package=package)
            if job:
                self._update_download_progress(job)
            return package
        except DownloadPaused:
            state.update(status="paused", downloaded=received)
            if job:
                self._update_download_progress(job)
            raise
        except Exception as exc:
            state.update(status="failed")
            if job:
                self._update_download_progress(job)
            reference = Path("D:/xiaowen_1448/gpu-install-linux/packages/nvidia") / destination.name
            if reference.is_file():
                shutil.copy2(reference, destination)
                log(f"官方地址下载失败，已从本地参考目录导入：{reference}")
                package = import_package(str(destination))
                if not package.get("valid"):
                    destination.unlink(missing_ok=True)
                    raise RuntimeError(f"本地参考安装包完整性校验失败：{package.get('integrity_error')}")
                state.update(status="done", percent=100, package=package)
                if job:
                    self._update_download_progress(job)
                return package
            raise

    def _upload_package(self, job: dict[str, Any], transport: Any, package: dict[str, Any],
                        upload_root: str, remote_root: str, start_progress: int, end_progress: int,
                        progress_key: str = "") -> bool:
        local_path = str(package["path"])
        total = os.path.getsize(local_path)
        filename = Path(local_path).name
        uploaded = f"{upload_root}/{filename}"
        remote = f"{remote_root}/{filename}"
        progress_key = progress_key or job.get("current_step") or "prepare_packages"
        job.pop("download_progress", None)
        job.pop("upload_progress", None)
        progress_step = next((step for step in job.get("steps", []) if step.get("key") == progress_key), None)
        if progress_step:
            progress_step.pop("download_progress", None)
            progress_step.pop("upload_progress", None)
        self._persist(job)
        digest = hashlib.sha256()
        with open(local_path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        local_hash = digest.hexdigest()
        job.pop("download_progress", None)
        remote_hash_result = transport.run(f"sha256sum -- {shlex.quote(remote)}", timeout=120)
        remote_hash = (remote_hash_result.stdout or "").strip().split()[0] if remote_hash_result.exit_code == 0 and (remote_hash_result.stdout or "").strip() else ""
        if remote_hash and remote_hash == local_hash:
            state = {
                "file": filename,
                "remote_path": remote,
                "percent": 100,
                "uploaded": total,
                "total": total,
                "status": "skipped",
                "sha256": local_hash,
            }
            job["upload_progress"] = state
            self.package_progress(job, progress_key, "upload_progress", state)
            self.log(job, f"远端文件已存在且 SHA-256 一致，跳过上传：{filename}", end_progress)
            return False
        state = {
            "file": filename,
            "remote_path": remote,
            "percent": 0,
            "uploaded": 0,
            "total": total,
            "status": "uploading",
            "sha256": local_hash,
        }
        job["upload_progress"] = state
        self.package_progress(job, progress_key, "upload_progress", state)
        self.log(job, f"开始上传 {filename}（{total / 1048576:.1f} MiB）", start_progress)
        last_report = [time.monotonic(), -1]

        def callback(sent: int, total_bytes: int) -> None:
            percent = round(sent * 100 / total_bytes) if total_bytes else 0
            now = time.monotonic()
            if percent - last_report[1] >= 5 or now - last_report[0] >= 2:
                progress = start_progress + round((end_progress - start_progress) * percent / 100)
                state = {
                    "file": filename,
                    "remote_path": remote,
                    "percent": percent,
                    "uploaded": sent,
                    "total": total_bytes,
                    "status": "uploading",
                    "sha256": local_hash,
                }
                job["upload_progress"] = state
                self.package_progress(job, progress_key, "upload_progress", state)
                self.log(job, f"上传 {filename}：{sent / 1048576:.1f} / {total_bytes / 1048576:.1f} MiB（{percent}%）", progress)
                last_report[:] = [now, percent]

        transport.put_file(uploaded, local_path, callback=callback)
        uploaded_hash_result = transport.run(f"sha256sum -- {shlex.quote(uploaded)}", timeout=120)
        uploaded_hash = (uploaded_hash_result.stdout or "").strip().split()[0] if uploaded_hash_result.exit_code == 0 and (uploaded_hash_result.stdout or "").strip() else ""
        if uploaded_hash != local_hash:
            raise RuntimeError(f"安装包上传后 SHA-256 校验失败：{filename}")
        state = {
            "file": filename,
            "remote_path": remote,
            "percent": 100,
            "uploaded": total,
            "total": total,
            "status": "done",
            "sha256": local_hash,
        }
        job["upload_progress"] = state
        self.package_progress(job, progress_key, "upload_progress", state)
        self.log(job, f"上传完成，SHA-256 校验一致：{filename}", end_progress)
        return True

    def _ensure_package_with_download_job(self, install_job: dict[str, Any], component: str) -> None:
        profile = install_job["profile"]
        expected = profile[f"{component}_version"]
        package = next((
            item for item in list_packages()
            if item.get("kind") == component and item.get("version") == expected and item.get("valid")
        ), None)
        if package:
            self.log(install_job, f"{component} {expected} 本地已就绪：{package['path']}")
            install_job.pop("upload_progress", None)
            prepare_step = next((step for step in install_job.get("steps", []) if step.get("key") == "prepare_packages"), None)
            if prepare_step:
                prepare_step.pop("upload_progress", None)
            state = {
                "file": Path(package["path"]).name,
                "percent": 100,
                "downloaded": Path(package["path"]).stat().st_size,
                "total": Path(package["path"]).stat().st_size,
                "status": "done",
            }
            install_job["download_progress"] = state
            self.package_progress(install_job, "prepare_packages", "download_progress", state)
            return

        candidates = [
            item for item in self.list()
            if item.get("kind") == "download"
            and (item.get("profile") or {}).get("id") == profile.get("id")
            and component in (item.get("components") or [component])
        ]
        download_job = next((
            item for item in candidates
            if item.get("id") in self._active_downloads
            and (item.get("status") == "running"
                 or (item.get("component_progress") or {}).get(component, {}).get("status") == "downloading")
        ), None)
        if download_job is None:
            paused_job = next((item for item in candidates if item.get("status") == "paused"), None)
            if paused_job:
                self.resume_download(paused_job["id"])
                download_job = self.get(paused_job["id"])
            else:
                download_id = self.download(
                    profile["id"], component,
                    install_job.get("system_version") or "generic",
                    validate_system=False,
                )
                download_job = self.get(download_id)
        if not download_job:
            raise RuntimeError(f"无法创建 {component} 安装包下载任务")

        self.log(install_job, f"{component} 安装包下载任务已创建：{download_job['id']}")
        install_job.pop("upload_progress", None)
        prepare_step = next((step for step in install_job.get("steps", []) if step.get("key") == "prepare_packages"), None)
        if prepare_step:
            prepare_step.pop("upload_progress", None)
        last_percent = -1
        while True:
            download_job = self.get(download_job["id"])
            if not download_job:
                raise RuntimeError(f"{component} 安装包下载任务丢失")
            status = download_job.get("status")
            component_state = (download_job.get("component_progress") or {}).get(component) or {}
            if status == "done":
                self.log(install_job, f"{component} 安装包下载完成，可使用本地文件", 35)
                state = {
                    "file": (download_job.get("component_progress", {}).get(component) or {}).get("filename") or component,
                    "percent": 100,
                    "downloaded": (download_job.get("component_progress", {}).get(component) or {}).get("downloaded") or 0,
                    "total": (download_job.get("component_progress", {}).get(component) or {}).get("total") or 0,
                    "status": "done",
                }
                install_job["download_progress"] = state
                self.package_progress(install_job, "prepare_packages", "download_progress", state)
                return
            if status in ("failed", "stopped"):
                raise RuntimeError(f"{component} 安装包下载失败：{download_job.get('error') or status}")
            if status == "paused" and component_state.get("status") != "downloading":
                raise RuntimeError(f"{component} 安装包下载已暂停，请在 NVIDIA 驱动管理页继续下载")
            percent = int(component_state.get("percent") or 0)
            if percent != last_percent:
                install_job["download_job_id"] = download_job["id"]
                install_job["download_component"] = component
                state = {
                    "file": (download_job.get("component_progress", {}).get(component) or {}).get("filename") or component,
                    "percent": percent,
                    "downloaded": component_state.get("downloaded") or 0,
                    "total": component_state.get("total") or 0,
                    "status": "downloading",
                }
                install_job["download_progress"] = state
                self.package_progress(install_job, "prepare_packages", "download_progress", state)
                self.log(install_job, f"[{component}] 安装包下载进度 {percent}%", percent)
                last_percent = percent
            time.sleep(1)

    def _run_install_stream(self, job: dict[str, Any], transport: Any, command: str,
                            timeout: int, start_progress: int, end_progress: int) -> Any:
        started = time.monotonic()
        last_report = [started, -1]

        def on_output(line: str) -> None:
            now = time.monotonic()
            elapsed = now - started
            percent = min(99, round(elapsed * 100 / max(timeout, 1)))
            progress = start_progress + round((end_progress - start_progress) * percent / 100)
            if now - last_report[0] >= 1 or percent - last_report[1] >= 5:
                self.log(job, line, progress)
                last_report[:] = [now, percent]

        result = transport.run_privileged_stream(command, timeout=timeout, on_output=on_output)
        if not result.stdout and not result.stderr:
            self.log(job, "命令执行完成，无输出", end_progress)
        return result

    def _install(self, job: dict[str, Any]) -> None:
        from .logpull.transports import SshTransport

        transport = None
        started = time.time()
        try:
            if job.get("vendor") == "ascend" or (job.get("profile") or {}).get("vendor") == "ascend":
                raise ValueError("昇腾安装任务必须使用昇腾安装流程，不能进入 NVIDIA 安装包下载流程")
            host = stress_hosts.get_host(job["host_id"])
            if not host:
                raise ValueError("测试主机不存在")
            connect_done = next((step for step in job.get("steps", []) if step.get("key") == "connect"), {}).get("status") == "done"
            if connect_done:
                self.log(job, "跳过已成功步骤：连接主机并检查系统 / GPU")
            else:
                self.step(job, "connect", "running")
            transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=60)
            transport.connect()
            if transport.os_family == "windows":
                raise ValueError("NVIDIA 安装仅支持 Linux")
            check = transport.run("uname -m; uname -r; cat /etc/os-release; command -v nvidia-smi || true; command -v nvcc || true", timeout=30)
            self.log(job, check.stdout or check.stderr)
            arch = transport.run("uname -m", timeout=15).stdout.strip()
            if arch != job["profile"]["arch"]:
                raise ValueError(f"架构不兼容：配置为 {job['profile']['arch']}，目标机为 {arch}")
            if transport.run("id -u", timeout=15).stdout.strip() != "0":
                transport.run("sudo -n true", timeout=15)
            if not connect_done:
                self.step(job, "connect", "done")
            self.log(job, f"开始安装 {job['profile']['name']}，安装期间请勿关闭页面", 15)
            remote_root = "/tmp/xibmc-gpu-install"
            upload_root = f"/tmp/xibmc-gpu-upload-{job['id']}"
            transport.run(f"mkdir -p {shlex.quote(upload_root)}", timeout=30)
            transport.run_privileged(f"mkdir -p {shlex.quote(remote_root)}", timeout=30)
            prepare_done = next((step for step in job.get("steps", []) if step.get("key") == "prepare_packages"), {}).get("status") == "done"
            if prepare_done:
                self.log(job, "跳过已成功步骤：安装文件进度")
            else:
                self.step(job, "prepare_packages", "running")
                job.pop("download_progress", None)
                job.pop("upload_progress", None)
                for component in job["components"]:
                    component_done = next((step for step in job.get("steps", []) if step.get("key") == component), {}).get("status") == "done"
                    if not component_done:
                        self._ensure_package_with_download_job(job, component)
                for component in job["components"]:
                    component_done = next((step for step in job.get("steps", []) if step.get("key") == component), {}).get("status") == "done"
                    if component_done:
                        continue
                    package = self._job_package(job, component)
                    if self._upload_package(
                        job, transport, package, upload_root, remote_root, 20, 35,
                        progress_key="prepare_packages",
                    ):
                        uploaded = f"{upload_root}/{Path(package['path']).name}"
                        transport.run_privileged(f"mv {shlex.quote(uploaded)} {shlex.quote(remote_root)}/", timeout=60)
                self.step(job, "prepare_packages", "done")
            driver_done = next((step for step in job.get("steps", []) if step.get("key") == "driver"), {}).get("status") == "done"
            if driver_done:
                self.log(job, "跳过已成功步骤：安装 NVIDIA 驱动")
            elif "driver" in job["components"]:
                self.step(job, "driver", "running")
                package = self._job_package(job, "driver")
                remote = f"{remote_root}/{Path(package['path']).name}"
                driver_script = self._driver_script(remote, job["profile"]["driver_version"])
                transport.put_text(f"{upload_root}/install-driver.sh", driver_script)
                transport.run_privileged(f"mv {shlex.quote(upload_root + '/install-driver.sh')} {shlex.quote(remote_root)}/", timeout=30)
                result = self._run_install_stream(job, transport, f"bash {remote_root}/install-driver.sh", 1800, 35, 75)
                if result.exit_code != 0:
                    detail = (result.stderr or result.stdout or "").strip()[-2000:]
                    raise RuntimeError(f"NVIDIA 驱动安装失败：{detail or '请检查 /var/log/nvidia-installer.log'}")
                self.step(job, "driver", "done")
            else:
                self.step(job, "driver", "skipped")
            cuda_done = next((step for step in job.get("steps", []) if step.get("key") == "cuda"), {}).get("status") == "done"
            if cuda_done:
                self.log(job, "跳过已成功步骤：安装 CUDA Toolkit")
            elif "cuda" in job["components"]:
                self.step(job, "cuda", "running")
                package = self._job_package(job, "cuda")
                remote = f"{remote_root}/{Path(package['path']).name}"
                cuda_script = self._cuda_script(remote, job["profile"]["cuda_version"])
                transport.put_text(f"{upload_root}/install-cuda.sh", cuda_script)
                transport.run_privileged(f"mv {shlex.quote(upload_root + '/install-cuda.sh')} {shlex.quote(remote_root)}/", timeout=30)
                result = self._run_install_stream(job, transport, f"bash {remote_root}/install-cuda.sh", 3600, 85, 97)
                if result.exit_code != 0:
                    detail = (result.stderr or result.stdout or "").strip()[-2000:]
                    raise RuntimeError(f"CUDA Toolkit 安装失败：{detail or f'请检查 {remote_root}/cuda-install.log'}")
                self.step(job, "cuda", "done")
            else:
                self.step(job, "cuda", "skipped")
            detected_driver_version = ""
            verify_done = next((step for step in job.get("steps", []) if step.get("key") == "verify"), {}).get("status") == "done"
            if verify_done:
                self.log(job, "跳过已成功步骤：验证 NVIDIA 驱动与 CUDA 环境")
            else:
                self.step(job, "verify", "running")
                self.log(job, "开始验证 NVIDIA 驱动与 CUDA 环境", 97)
                verify_step = next((step for step in job.get("steps", []) if step.get("key") == "verify"), {})
                driver_warning = ""
                if "driver" in job["components"]:
                    verification = transport.run("nvidia-smi --query-gpu=name,driver_version --format=csv,noheader", timeout=60)
                    self.log(job, verification.stdout or verification.stderr)
                    if verification.exit_code == 0:
                        match = re.search(r",\s*([0-9.]+)\s*$", (verification.stdout or "").strip())
                        detected_driver_version = match.group(1) if match else ""
                    else:
                        detected_driver_version = self._installed_nvidia_driver_version(transport)
                        expected_version = job["profile"]["driver_version"]
                        if not detected_driver_version:
                            raise RuntimeError("驱动安装后无法确认版本，请检查 NVIDIA 驱动安装日志")
                        if detected_driver_version != expected_version:
                            raise RuntimeError(f"驱动版本不匹配：期望 {expected_version}，实际 {detected_driver_version}")
                        driver_warning = f"驱动 {detected_driver_version} 已安装，但未检测到 NVIDIA GPU 硬件设备"
                        self.log(job, driver_warning)
                if "cuda" in job["components"]:
                    cuda_verification = transport.run("nvcc --version", timeout=60)
                    self.log(job, cuda_verification.stdout or cuda_verification.stderr)
                    if cuda_verification.exit_code != 0:
                        raise RuntimeError("CUDA nvcc verification failed")
                if detected_driver_version:
                    verify_step["version"] = detected_driver_version
                if driver_warning:
                    verify_step["warning"] = driver_warning
                    self.step(job, "verify", "warning")
                else:
                    self.step(job, "verify", "done")
            tools = dict(stress_hosts.get_host(job["host_id"]).get("tools") or {})
            driver_version = detected_driver_version or job["profile"]["driver_version"]
            tools["gpu_environment"] = {
                "profile_id": job["profile"]["id"], "profile": job["profile"]["name"],
                "driver_version": driver_version,
                "cuda_version": job["profile"]["cuda_version"],
                "installed_at": time.time(), "job_id": job["id"],
            }
            tools["cuda_driver"] = True
            tools["cuda_driver_version"] = driver_version
            if "cuda" in job["components"]:
                tools["cuda_toolkit"] = True
                tools["cuda_toolkit_version"] = job["profile"]["cuda_version"]
            stress_hosts.update_status(job["host_id"], "connected", "NVIDIA GPU 环境已就绪", tools)
            if job.get("reboot_after"):
                self.log(job, "安装完成，3 秒后重启主机；请等待主机恢复后重新登录", 95)
                transport.run_privileged("nohup sh -c 'sleep 3; reboot' >/dev/null 2>&1 &", timeout=10)
            job.update(status="done", progress=100, tools=tools.get("gpu_environment"), finished_at=time.time())
            self.log(job, f"NVIDIA GPU 环境安装完成（耗时 {int(time.time() - started)} 秒）", 100)
            operation_logs.record("GPU_INSTALL", job["host_id"], 200, int((time.time() - started) * 1000), job["profile"]["name"])
        except DownloadPaused:
            job.update(status="paused", paused_phase="download", error="下载已暂停，可继续安装", finished_at=0)
            self._persist(job)
        except Exception as exc:
            failed_step = next((step for step in reversed(job["steps"]) if step["status"] == "running"), None)
            if failed_step:
                self.step(job, failed_step["key"], "failed")
            job.update(status="failed", error=str(exc), finished_at=time.time())
            self.log(job, f"安装失败：{exc}")
            operation_logs.record("GPU_INSTALL", job.get("host_id", ""), 500, int((time.time() - started) * 1000), str(exc))
        finally:
            if transport:
                transport.close()
            stress_hosts.update_task_status(
                job["host_id"],
                "已就绪" if job.get("status") == "done" else "安装已暂停" if job.get("status") == "paused" else "安装失败",
            )
            self._persist(job)

    def _job_package(self, job: dict[str, Any], component: str) -> dict[str, Any]:
        package_id = job.get(f"{component}_id") or ""
        if package_id:
            return package_by_id(package_id)
        return self._fetch_package(
            job["profile"], component, job.get("system_version") or "generic",
            lambda text, progress=None: self.log(job, text, progress),
            job=job, component_name=component,
        )

    def _uninstall(self, job: dict[str, Any]) -> None:
        from .logpull.transports import SshTransport

        transport = None
        try:
            host = stress_hosts.get_host(job["host_id"])
            self.step(job, "connect", "running")
            transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=60)
            transport.connect()
            if transport.os_family == "windows":
                raise ValueError("NVIDIA 卸载仅支持 Linux")
            self.step(job, "connect", "done")
            components = set(job.get("components") or ["driver", "cuda"])
            for key in ("driver", "cuda"):
                if key not in components:
                    self.step(job, key, "skipped")
            if "driver" in components:
                self.step(job, "driver", "running")
                script = """set -euo pipefail
if [ -x /usr/bin/nvidia-uninstall ]; then
  /usr/bin/nvidia-uninstall --silent
elif command -v apt-get >/dev/null; then
  apt-get remove -y 'nvidia-*' || true
elif command -v dnf >/dev/null; then
  dnf remove -y 'nvidia-*' || true
elif command -v yum >/dev/null; then
  yum remove -y 'nvidia-*' || true
fi
rm -f /etc/modprobe.d/blacklist-nouveau.conf /etc/modprobe.d/nvidia-drm-nomodeset.conf
"""
                transport.put_text("/tmp/xibmc-gpu-uninstall.sh", script)
                result = transport.run_privileged("bash /tmp/xibmc-gpu-uninstall.sh", timeout=600)
                self.log(job, (result.stdout or "") + (result.stderr or ""))
                if result.exit_code != 0:
                    raise RuntimeError("NVIDIA 驱动卸载失败")
                self.step(job, "driver", "done")
            if "cuda" in components:
                self.step(job, "cuda", "running")
                cuda_script = """set -euo pipefail
rm -f /usr/local/cuda
rm -f /usr/local/bin/nvcc
rm -f /etc/profile.d/xibmc-cuda-*.sh
for directory in /usr/local/cuda-*; do
  [ -f "$directory/.xibmc-installed" ] && rm -rf "$directory"
done
"""
                transport.put_text("/tmp/xibmc-cuda-uninstall.sh", cuda_script)
                result = transport.run_privileged("bash /tmp/xibmc-cuda-uninstall.sh", timeout=300)
                self.log(job, (result.stdout or "") + (result.stderr or ""))
                if result.exit_code != 0:
                    raise RuntimeError("CUDA Toolkit 卸载失败")
                self.step(job, "cuda", "done")
            self.step(job, "verify", "running")
            verification = transport.run("command -v nvidia-smi || true; command -v nvcc || true; find /usr/local -path '*/lib64/libcuda.so.1' -print -quit 2>/dev/null", timeout=30)
            self.log(job, verification.stdout or verification.stderr)
            self.step(job, "verify", "done")
            tools = dict(host.get("tools") or {})
            tools.pop("gpu_environment", None)
            if "driver" in components:
                tools["cuda_driver"] = False
                tools.pop("cuda_driver_version", None)
            if "cuda" in components:
                tools["cuda_toolkit"] = False
                tools.pop("cuda_toolkit_version", None)
            stress_hosts.update_status(job["host_id"], "connected", "NVIDIA GPU 驱动与 CUDA 已卸载", tools)
            job.update(status="done", progress=100, finished_at=time.time())
            self.log(job, "NVIDIA GPU 驱动与 CUDA 卸载完成", 100)
            operation_logs.record("GPU_UNINSTALL", job["host_id"], 200, 0, "NVIDIA GPU 驱动与 CUDA 已卸载")
        except Exception as exc:
            failed_step = next((step for step in reversed(job["steps"]) if step["status"] == "running"), None)
            if failed_step:
                self.step(job, failed_step["key"], "failed")
            job.update(status="failed", error=str(exc), finished_at=time.time())
            self.log(job, f"卸载失败：{exc}")
            operation_logs.record("GPU_UNINSTALL", job.get("host_id", ""), 500, 0, str(exc))
        finally:
            if transport:
                transport.close()
            stress_hosts.update_task_status(job["host_id"], "已就绪" if job.get("status") == "done" else "安装失败")
            self._persist(job)

    @staticmethod
    def _installed_nvidia_driver_version(transport: Any) -> str:
        checks = [
            ("nvidia-smi --version 2>/dev/null || true", r"NVIDIA-SMI version\s*:\s*([0-9.]+)"),
            ("modinfo nvidia 2>/dev/null || true", r"^version:\s*([0-9.]+)"),
            ("cat /proc/driver/nvidia/version 2>/dev/null || true", r"Kernel Module\s+([0-9.]+)"),
        ]
        for command, pattern in checks:
            result = transport.run(command, timeout=30)
            match = re.search(pattern, result.stdout or "", re.MULTILINE)
            if match:
                return match.group(1)
        return ""

    @staticmethod
    def _driver_script(remote: str, version: str) -> str:
        return f"""set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
if command -v apt-get >/dev/null; then
  apt-get update
  apt-get install -y build-essential dkms "linux-headers-$(uname -r)"
elif command -v dnf >/dev/null; then
  dnf install -y gcc make dkms "kernel-devel-$(uname -r)" elfutils-libelf-devel
elif command -v yum >/dev/null; then
  yum install -y gcc make dkms "kernel-devel-$(uname -r)" elfutils-libelf-devel
else
  echo 'Unsupported package manager' >&2; exit 2
fi
cat > /etc/modprobe.d/blacklist-nouveau.conf <<'EOF'
blacklist nouveau
options nouveau modeset=0
EOF
if command -v update-initramfs >/dev/null; then update-initramfs -u -k "$(uname -r)";
elif command -v dracut >/dev/null; then dracut --force; fi
restore_desktop() {{ systemctl isolate graphical.target 2>/dev/null || true; }}
trap restore_desktop EXIT
systemctl isolate multi-user.target 2>/dev/null || true
sh {shlex.quote(remote)} --silent --accept-license --no-questions --dkms --no-x-check --no-nouveau-check
modprobe nvidia || echo "WARNING: nvidia module could not be loaded; a GPU device may be absent" >&2
modprobe nvidia_uvm || echo "WARNING: nvidia_uvm module could not be loaded; a GPU device may be absent" >&2
modprobe nvidia_modeset || echo "WARNING: nvidia_modeset module could not be loaded; a GPU device may be absent" >&2
cat > /etc/modprobe.d/nvidia-drm-nomodeset.conf <<'EOF'
options nvidia-drm modeset=0
EOF
DRIVER_VERSION="$(nvidia-smi --version 2>/dev/null | sed -n 's/.*NVIDIA-SMI version[[:space:]]*:[[:space:]]*//p' | head -1 || true)"
if [ -z "$DRIVER_VERSION" ]; then
  DRIVER_VERSION="$(modinfo nvidia 2>/dev/null | sed -n 's/^version:[[:space:]]*//p' | head -1 || true)"
fi
if [ -z "$DRIVER_VERSION" ]; then
  DRIVER_VERSION="$(awk '/Kernel Module/ {{for (i = 1; i <= NF; i++) if ($i == "Module") {{print $(i + 1); exit}}}}' /proc/driver/nvidia/version 2>/dev/null | head -1 || true)"
fi
test "$DRIVER_VERSION" = "{version}" || {{ echo "Installed NVIDIA driver version mismatch: expected {version}, got ${{DRIVER_VERSION:-unknown}}" >&2; exit 1; }}
echo "Installed NVIDIA driver version: $DRIVER_VERSION"
if ! nvidia-smi --query-gpu=name,driver_version --format=csv,noheader; then
  echo "WARNING: NVIDIA driver installed but no GPU hardware device detected"
fi
"""

    @staticmethod
    def _cuda_script(remote: str, version: str) -> str:
        prefix = f"/usr/local/cuda-{version}"
        return f"""set -euo pipefail
mkdir -p {shlex.quote(prefix)}
sh {shlex.quote(remote)} --silent --toolkit --toolkitpath={shlex.quote(prefix)} --no-opengl-libs
ln -sfn {shlex.quote(prefix)} /usr/local/cuda
mkdir -p /usr/local/bin
ln -sfn /usr/local/cuda/bin/nvcc /usr/local/bin/nvcc
cat > /etc/profile.d/xibmc-cuda-{version}.sh <<'EOF'
export PATH={prefix}/bin${{PATH:+:${{PATH}}}}
export LD_LIBRARY_PATH={prefix}/lib64${{LD_LIBRARY_PATH:+:${{LD_LIBRARY_PATH}}}}
EOF
/usr/local/bin/nvcc --version
touch {shlex.quote(prefix)}/.xibmc-installed
"""


manager = GpuJobManager()
