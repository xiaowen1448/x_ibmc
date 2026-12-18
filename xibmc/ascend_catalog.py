from __future__ import annotations

import json
import html
import re
import threading
import time
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

_BASE = "https://www.hiascend.com/ascendgateway/ascendservice"
_LOCK = threading.RLock()
_CACHE: dict[str, tuple[float, Any]] = {}
_TTL = 600
_PRODUCT_CANN_MAX_VERSION = {"d806": "9.2.3", "d802": "9.2.1"}
_PRODUCT_SERIES_ORDER = ("d806", "d803", "d802", "d801", "d500", "d105")
_PRODUCT_DEFAULT_DRIVER_ID = {"d500": "28"}
_HARDWARE_COMPATIBILITY = {
    "d802": {"aarch64": ("4", "26"), "x86_64": ("4", "9")},
    "d803": {"aarch64": ("4", "34"), "x86_64": ("4", "35")},
    "d801": {"aarch64": ("4", "10"), "x86_64": ("4", "11")},
    "d806": {"aarch64": ("4", "61"), "x86_64": ("4", "61")},
}
_COMPAT_MODEL_FIRMWARE = {
    "8": "d802", "9": "d802", "26": "d802", "32": "d802",
    "13": "d802", "23": "d802", "25": "d802", "27": "d802",
    "28": "d802", "30": "d802", "31": "d802",
    "34": "d803", "35": "d803", "10": "d801", "11": "d801", "61": "d806",
    "2": "d500", "3": "d500", "4": "d500", "14": "d500", "20": "d500",
    "15": "d105", "17": "d105",
}
_LEGACY_PRODUCT_MODELS = {
    "1": {"4": "d500", "20": "d500", "23": "d802", "30": "d802", "36": "d803"},
    "2": {"2": "d500", "3": "d500", "13": "d802", "15": "d105", "17": "d105", "28": "d802"},
    "3": {"1": "d500", "24": "d803"},
    "4": {"8": "d801", "9": "d801", "10": "d801", "11": "d801", "14": "d500", "26": "d802", "32": "d802", "34": "d803", "35": "d803"},
    "5": {"25": "d802"},
    "6": {"21": "d802", "27": "d802", "31": "d802", "33": "d803", "61": "d806"},
}
_LEGACY_MODEL_NAMES = {
    "1": "Atlas 500 智能小站（型号：3000）", "2": "Atlas 300I 推理卡（型号：3000）",
    "3": "Atlas 300I 推理卡（型号：3010）", "4": "Atlas 200 AI加速模块（型号：3000）",
    "8": "Atlas 800 推理服务器（型号：3000）", "9": "Atlas 800 推理服务器（型号：3010）",
    "10": "Atlas 800 训练服务器（型号：9000）", "11": "Atlas 800 训练服务器（型号：9010）",
    "13": "Atlas 300T 训练卡（型号：9000）", "14": "Atlas 500 Pro 智能边缘服务器（型号：3000）",
    "15": "Atlas 300I Pro 推理卡", "17": "Atlas 300I Duo 推理卡",
    "20": "Atlas 200I SoC A1", "21": "Atlas 900T PoD Lite", "23": "Atlas 200I A2 加速模块",
    "24": "Atlas 500 A2 智能小站", "25": "Atlas 200I DK A2 开发者套件",
    "26": "Atlas 800T A2 训练服务器", "27": "Atlas 900 A2 PoD", "28": "Atlas 300T A2 训练卡",
    "30": "Atlas 200T A2 Box16", "31": "Atlas 900 A2 PoDc", "32": "Atlas 800I A2 推理服务器",
    "33": "Atlas 900 A3 SuperPoD", "34": "Atlas 800T A3", "35": "Atlas 800I A3",
    "36": "A200T A3 Box8", "61": "Atlas 950 SuperPoD",
}


def _get(path: str, params: dict[str, Any], referer: str) -> Any:
    url = f"{_BASE}{path}?{urlencode(params)}"
    key = url
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and time.time() - cached[0] < _TTL:
            return cached[1]
    request = Request(url, headers={"Referer": referer, "User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("code") != 200 or not payload.get("success"):
        raise RuntimeError(payload.get("msg") or "昇腾官方接口请求失败")
    with _LOCK:
        _CACHE[key] = (time.time(), payload.get("data"))
    return payload.get("data")


def refresh_catalog() -> None:
    with _LOCK:
        _CACHE.clear()


def _arch(value: str) -> str:
    return "aarch64" if "arm" in value.lower() or "aarch" in value.lower() else "x86_64"


def _hardware_id(value: str) -> str:
    if value.startswith("compat-"):
        parts = value.split("-")
        if len(parts) == 3:
            for models in _LEGACY_PRODUCT_MODELS.values():
                if parts[1] in models:
                    return models[parts[1]]
        for alias, firmware_id in _compatibility_hardware_aliases().items():
            if alias == value:
                return firmware_id
    return value


def _compatibility_hardware_aliases() -> dict[str, str]:
    rows = _get("/os/compatibility/getProductType", {"lang": "zh"}, "https://www.hiascend.com/hardware/compatibility") or []
    aliases: dict[str, str] = {}
    for series in rows:
        for model in series.get("modelList") or []:
            firmware_id = _COMPAT_MODEL_FIRMWARE.get(str(model.get("modelId")))
            if not firmware_id:
                continue
            for index, npu in enumerate(model.get("npu") or []):
                aliases[f"compat-{model.get('modelId')}-{index}"] = firmware_id
    return aliases


def _cann_versions() -> list[dict[str, Any]]:
    rows = _get("/cannDownload/version/list", {"lang": "zh"}, "https://www.hiascend.com/cann/download") or []
    return [{**item, "versionName": item.get("versionName") or ""} for item in rows if item.get("versionName") != "preview"]


def _cann_versions_for_hardware(versions: list[dict[str, Any]], hardware_id: str) -> list[dict[str, Any]]:
    maximum = _PRODUCT_CANN_MAX_VERSION.get(_hardware_id(hardware_id))
    if not maximum:
        return versions
    maximum_key = _version_sort_key(maximum)
    return [item for item in versions if _version_sort_key(str(item.get("versionName") or "")) <= maximum_key]


def _cann_tree(version_id: int | str) -> list[dict[str, Any]]:
    return _get("/cannDownload/downloadTree", {"versionId": version_id, "lang": "zh"}, "https://www.hiascend.com/cann/download") or []


def _firmware_tree() -> list[dict[str, Any]]:
    return _get("/firmware/community/downloadTree", {"lang": "zh"}, "https://www.hiascend.com/hardware/firmware-drivers") or []


def _legacy_product_models() -> list[dict[str, Any]]:
    rows = []
    for product_id, models in _LEGACY_PRODUCT_MODELS.items():
        for model_id, hardware_id in models.items():
            rows.append({"product_id": product_id, "model_id": model_id, "hardware_id": hardware_id})
    return rows


def _legacy_models(hardware_id: str) -> list[dict[str, Any]]:
    if hardware_id.startswith("compat-"):
        parts = hardware_id.split("-")
        if len(parts) == 3:
            return [item for item in _legacy_product_models() if item["model_id"] == parts[1]]
    return [item for item in _legacy_product_models() if item["hardware_id"] == hardware_id]


def _legacy_cann_versions(hardware_id: str) -> list[dict[str, Any]]:
    versions: dict[str, dict[str, Any]] = {}
    has_versions = False
    for model in _legacy_models(hardware_id):
        rows = _get("/softwareCenter/getCannVersion", {
            "lang": "zh", "type": "community", "modelId": model["model_id"],
        }, "https://www.hiascend.com/hardware/firmware-drivers/old/community") or []
        for item in rows:
            version_name = str(item.get("cannVersion") or "")
            if not version_name or version_name.lower() == "all":
                continue
            has_versions = True
            versions.setdefault(version_name, {
                "versionId": str(item.get("cannId") or ""), "versionName": version_name, "legacy": True,
            })
    all_versions = [{"versionId": "all", "versionName": "All", "legacy": True}] if has_versions else []
    return all_versions + list(versions.values())


def _merge_cann_versions(versions: list[dict[str, Any]], legacy_versions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = list(versions)
    known_names = {str(item.get("versionName") or "") for item in merged}
    known_ids = {str(item.get("versionId") or "") for item in merged}
    for item in legacy_versions:
        if item["versionName"] in known_names or item["versionId"] in known_ids:
            continue
        merged.append(item)
        known_names.add(item["versionName"])
        known_ids.add(item["versionId"])
    return merged


def _legacy_driver_options(hardware_id: str, arch: str, cann_version_id: str = "", cann_version_name: str = "") -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    for model in _legacy_models(hardware_id):
        cann_versions = _get("/softwareCenter/getCannVersion", {
            "lang": "zh", "type": "community", "modelId": model["model_id"],
        }, "https://www.hiascend.com/hardware/firmware-drivers/old/community") or []
        if cann_version_name.lower() == "all":
            selected_canns = [item for item in cann_versions if str(item.get("cannVersion") or "").lower() != "all"]
        else:
            selected_canns = [item for item in cann_versions if str(item.get("cannVersion") or "") == cann_version_name]
        firmware_hardware_id = _hardware_id(hardware_id)
        hardware_name = next((item["name"] for item in _firmware_tree() if str(item.get("id")) == firmware_hardware_id), firmware_hardware_id)
        for cann in selected_canns:
            cann_id = str(cann.get("cannId") or cann_version_id)
            firmware_versions = _get("/softwareCenter/getFirmwareVersion", {
                "lang": "zh", "type": "community", "modelId": model["model_id"], "cannId": cann_id,
            }, "https://www.hiascend.com/hardware/firmware-drivers/old/community") or []
            for firmware_version in firmware_versions:
                resources = _get("/softwareCenter/queryResourceCenterList", {
                    "lang": "zh", "type": "community", "productId": model["product_id"],
                    "modelId": model["model_id"], "cannId": cann_id,
                    "version": firmware_version, "getData": "true",
                }, "https://www.hiascend.com/hardware/firmware-drivers/old/community") or []
                firmware_url = next((str(resource.get("downloadUrl") or "") for resource in resources if resource.get("softwareType") == "run" and "npu-firmware" in str(resource.get("packageName") or "")), "")
                for resource in resources:
                    package_name = str(resource.get("packageName") or "")
                    resource_arch = str(resource.get("cpuArchitecture") or "")
                    if resource.get("softwareType") != "run" or "npu-driver" not in package_name:
                        continue
                    if arch and _arch(resource_arch) != arch:
                        continue
                    options.append({
                        "hardware_id": hardware_id, "hardware_name": hardware_name,
                        "cann_id": cann_id, "cann_name": str(cann.get("cannVersion") or cann_version_name),
                        "driver_id": str(resource.get("packageId") or ""),
                        "driver_name": firmware_version, "package_name": package_name,
                        "arch": _arch(resource_arch), "source": "legacy",
                        "product_id": model["product_id"], "model_id": model["model_id"],
                        "url": str(resource.get("downloadUrl") or ""), "firmware_url": firmware_url,
                    })
    return options


def _hardware_options(tree: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {"id": str(item.get("id") or ""), "name": str(item.get("name") or ""), "has_run_files": _has_run_file(item)}
        for item in tree if item.get("type") == "hardware"
    ]


def _has_run_file(node: dict[str, Any]) -> bool:
    if any(str(method.get("id")) == "offline_run_file" for method in node.get("children") or []):
        return True
    return any(_has_run_file(child) for child in node.get("children") or [] if isinstance(child, dict))


def _catalog_hardware_options(tree: list[dict[str, Any]]) -> list[dict[str, str]]:
    options = {item["id"]: item for item in _hardware_options(tree)}
    return [options[hardware_id] for hardware_id in _PRODUCT_SERIES_ORDER if hardware_id in options]


def _hardware_supports_os(tree: list[dict[str, Any]], hardware_id: str, arch: str, os_name: str) -> bool:
    hardware = next((item for item in tree if str(item.get("id")) == hardware_id), None)
    architecture = next((item for item in (hardware or {}).get("children") or [] if _arch(str(item.get("name") or "")) == arch), None)
    lowered = os_name.lower()
    family = "kylin" if "kylin" in lowered else "openeuler" if "openeuler" in lowered else "ubuntu" if "ubuntu" in lowered else ""
    return bool(family and any(family in str(item.get("name") or "").lower() for item in (architecture or {}).get("children") or []))


def _os_options(tree: list[dict[str, Any]], hardware_id: str, arch: str) -> list[dict[str, str]]:
    hardware = next((item for item in tree if str(item.get("id")) == hardware_id), None)
    architecture = next((item for item in (hardware or {}).get("children") or [] if _arch(str(item.get("name") or "")) == arch), None)
    return [
        {"id": str(item.get("id") or ""), "name": str(item.get("name") or ""), "install_method_id": "h0703"}
        for item in (architecture or {}).get("children") or []
        if any(str(method.get("id")) == "h0703" for method in item.get("children") or [])
    ]


def _compatibility_os_options(hardware_id: str, arch: str) -> list[dict[str, str]]:
    mapping = (_HARDWARE_COMPATIBILITY.get(hardware_id) or {}).get(arch)
    if not mapping:
        return []
    series_id, model_id = mapping
    rows = _get("/os/compatibility/getOs", {
        "lang": "zh", "seriesId": series_id, "modelId": model_id,
        "scenarios": "1", "hardwareIds": "",
    }, "https://www.hiascend.com/hardware/compatibility") or []
    options = []
    seen_names: set[str] = set()
    for item in rows:
        name = str(item.get("name") or "").replace("\u200b", "").strip()
        if name in seen_names:
            continue
        lowered = name.lower()
        if not any(family in lowered for family in ("kylin", "openeuler", "ubuntu")):
            continue
        if arch == "aarch64" and "aarch64" not in lowered:
            continue
        if arch == "x86_64" and "aarch64" in lowered:
            continue
        options.append({
            "id": str(item.get("id") or ""), "name": name,
            "install_method_id": "h0703",
            "download_os_id": "h0605" if "kylin" in lowered else "h0602" if "ubuntu" in lowered else "h0601",
        })
        seen_names.add(name)
    return options


def _driver_options(hardware_id: str = "", arch: str = "", cann_version_name: str = "") -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    for hardware in _firmware_tree():
        if hardware_id and str(hardware.get("id")) != hardware_id:
            continue
        for cann in hardware.get("children") or []:
            if cann_version_name and str(cann.get("name") or "") != cann_version_name:
                continue
            for driver in cann.get("children") or []:
                for architecture in driver.get("children") or []:
                    if arch and _arch(str(architecture.get("name") or "")) != arch:
                        continue
                    if not any(str(method.get("id")) == "offline_run_file" for method in architecture.get("children") or []):
                        continue
                    options.append({
                        "hardware_id": str(hardware.get("id") or ""), "hardware_name": str(hardware.get("name") or ""),
                        "cann_id": str(cann.get("id") or ""), "cann_name": str(cann.get("name") or ""),
                        "driver_id": str(driver.get("id") or ""), "driver_name": str(driver.get("name") or ""),
                        "arch": _arch(str(architecture.get("name") or "")),
                    })
    return options


def _version_sort_key(value: str) -> tuple[tuple[int, Any], ...]:
    return tuple((0, int(part)) if part.isdigit() else (1, part.lower()) for part in re.split(r"(\d+)", value or ""))


def catalog() -> dict[str, Any]:
    versions = _cann_versions()
    tree = _cann_tree(versions[0]["versionId"]) if versions else []
    with _LOCK:
        updated_at = int(max((cached_at for cached_at, _ in _CACHE.values()), default=0))
    return {"cann_versions": versions, "hardware_options": _catalog_hardware_options(tree), "os_options": [], "driver_options": [], "updated_at": updated_at}


def options(cann_version_id: int | str, hardware_id: str = "", arch: str = "", os_id: str = "") -> dict[str, Any]:
    requested_hardware_id = hardware_id
    hardware_id = _hardware_id(hardware_id)
    versions = _cann_versions()
    selectable_versions = _cann_versions_for_hardware(versions, requested_hardware_id)
    version_id = cann_version_id or (selectable_versions[0]["versionId"] if selectable_versions else "")
    current_ids = {str(item.get("versionId")) for item in versions}
    selectable_ids = {str(item.get("versionId")) for item in selectable_versions}
    if str(version_id).isdigit() and str(version_id) not in selectable_ids and selectable_versions:
        version_id = selectable_versions[0]["versionId"]
    is_current_version = str(version_id) in current_ids
    requested_version_name = next((item.get("versionName") for item in selectable_versions if str(item.get("versionId")) == str(version_id)), "")
    compatible_cann_names: set[str] = set()
    latest_driver_name = ""
    if is_current_version and hardware_id:
        available_drivers = _driver_options(hardware_id, arch)
        default_driver_id = _PRODUCT_DEFAULT_DRIVER_ID.get(hardware_id, "")
        preferred_drivers = [item for item in available_drivers if item["driver_id"] == default_driver_id] if default_driver_id else []
        if preferred_drivers:
            available_drivers = preferred_drivers
        latest_driver_name = max((item["driver_name"] for item in available_drivers), key=_version_sort_key, default="")
        compatible_cann_names = {item["cann_name"] for item in available_drivers if item["driver_name"] == latest_driver_name}
    if is_current_version and hardware_id and requested_version_name not in compatible_cann_names:
        fallback = next((item for item in selectable_versions if item.get("versionName") in compatible_cann_names), None)
        if fallback:
            version_id = fallback["versionId"]
            requested_version_name = fallback["versionName"]
    tree = _cann_tree(version_id if is_current_version else versions[0]["versionId"] if versions else version_id)
    os_options = []
    hardware_options = _catalog_hardware_options(tree)
    version_name = next((item.get("versionName") for item in versions if str(item.get("versionId")) == str(version_id)), "")
    cann_versions = _merge_cann_versions(versions, _legacy_cann_versions(requested_hardware_id)) if requested_hardware_id else versions
    cann_versions = _cann_versions_for_hardware(cann_versions, requested_hardware_id)
    if not version_name:
        version_name = next((item["versionName"] for item in cann_versions if str(item["versionId"]) == str(version_id)), "")
    driver_options = _driver_options(hardware_id, arch, version_name) if is_current_version else _legacy_driver_options(requested_hardware_id, arch, str(version_id), version_name)
    driver_options = sorted(driver_options, key=lambda item: _version_sort_key(item["driver_name"]), reverse=True)
    if latest_driver_name:
        driver_options = [item for item in driver_options if item["driver_name"] == latest_driver_name]
        cann_versions = [item for item in cann_versions if item.get("versionName") in compatible_cann_names]
    return {
        "cann_versions": cann_versions,
        "hardware_options": hardware_options,
        "os_options": os_options,
        "selected_cann_version_id": str(version_id),
        "driver_options": driver_options,
    }


def _runfiles(html: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"https?://[^\s\"'<>]+?\.run", html or "")))


def resolve(payload: dict[str, Any]) -> dict[str, Any]:
    cann_version_id = str(payload.get("cann_version_id") or payload.get("cann_version") or "")
    requested_hardware_id = str(payload.get("hardware_id") or "")
    hardware_id = _hardware_id(requested_hardware_id)
    arch = str(payload.get("arch") or "")
    os_id = str(payload.get("os_id") or "h0601")
    if not all((cann_version_id, hardware_id, arch)):
        raise ValueError("请完整选择 CANN 版本、硬件型号和架构")
    current_versions = _cann_versions()
    selectable_versions = _cann_versions_for_hardware(current_versions, requested_hardware_id)
    cann_match = next((item for item in selectable_versions if str(item.get("versionId")) == cann_version_id or str(item.get("versionName")) == cann_version_id), None)
    if not cann_match:
        legacy_versions = _legacy_cann_versions(requested_hardware_id)
        cann_match = next((item for item in legacy_versions if str(item.get("versionId")) == cann_version_id or str(item.get("versionName")) == cann_version_id), None)
    if not cann_match and selectable_versions:
        cann_match = selectable_versions[0]
    if cann_match:
        cann_version_id = str(cann_match["versionId"])
    selected_driver_id = str(payload.get("driver_id") or "")
    selected_driver_name = str(payload.get("driver_version") or "")
    version_name = next((item.get("versionName") for item in current_versions if str(item.get("versionId")) == str(cann_version_id)), "")
    if not version_name:
        version_name = next((item["versionName"] for item in _legacy_cann_versions(requested_hardware_id) if item["versionId"] == str(cann_version_id)), "")
    is_current_version = any(str(item.get("versionId")) == str(cann_version_id) for item in current_versions)
    drivers = _driver_options(hardware_id, arch, version_name) if is_current_version else []
    if not is_current_version:
        drivers = _legacy_driver_options(requested_hardware_id, arch, str(cann_version_id), version_name)
    if selected_driver_id:
        driver = next((item for item in drivers if item["driver_id"] == selected_driver_id), None)
    elif selected_driver_name:
        driver = next((item for item in drivers if item["driver_name"] == selected_driver_name), None)
    else:
        driver = next((item for item in drivers if item["cann_name"] == version_name), None)
    if not driver:
        raise RuntimeError("官方暂未提供该硬件、架构和 CANN 版本的驱动 Runfile")
    version_name = driver["cann_name"]
    if driver.get("source") == "legacy":
        if not driver.get("url"):
            raise RuntimeError("官方暂未提供该历史驱动包的下载地址")
        return {
            "driver_url": driver["url"], "firmware_url": driver.get("firmware_url", ""), "cann_url": "", "cann_ops_url": "", "driver_version": driver["driver_name"],
            "cann_version": version_name, "driver_id": driver["driver_id"],
            "hardware_id": hardware_id, "hardware_name": driver["hardware_name"],
            "os_id": os_id, "arch": arch, "package_name": driver["package_name"],
            "source": "legacy",
        }
    download_os_id = "h0601" if os_id == "h0601" else os_id
    cann_html = _get("/cannDownload/downloadCommand", {
        "versionId": cann_version_id, "hardwareId": hardware_id,
        "cpuArchitectureId": "h0501" if arch == "aarch64" else "h0502",
        "operateSystemId": download_os_id, "installMethodId": "h0703", "lang": "zh",
    }, "https://www.hiascend.com/cann/download")
    firmware_html = _get("/firmware/community/downloadCommand", {
        "productSeriesId": hardware_id, "cannVersionId": driver["cann_id"],
        "firmwareDriverVersionId": driver["driver_id"],
        "cpuArchitectureId": "AArch64" if arch == "aarch64" else "X86_64",
        "installMethodId": "offline_run_file", "lang": "zh",
    }, "https://www.hiascend.com/hardware/firmware-drivers")
    cann_links = _runfiles(cann_html)
    driver_links = _runfiles(firmware_html)
    cann_url = next((url for url in cann_links if "cann-toolkit" in url), cann_links[0] if cann_links else "")
    cann_ops_url = next((url for url in cann_links if "cann-950-ops" in url or "cann-ops" in url), "")
    driver_url = next((url for url in driver_links if "npu-driver" in url), driver_links[0] if driver_links else "")
    firmware_url = next((url for url in driver_links if "npu-firmware" in url), "")
    if not cann_url or not driver_url:
        raise RuntimeError("官方安装命令中未找到 Runfile 下载地址")
    return {
        "driver_url": driver_url, "firmware_url": firmware_url, "cann_url": cann_url,
        "cann_ops_url": "\n".join(dict.fromkeys(url for url in (cann_url, cann_ops_url) if url)),
        "driver_version": driver["driver_name"], "cann_version": version_name,
        "driver_id": driver["driver_id"], "hardware_id": hardware_id,
        "hardware_name": driver["hardware_name"], "os_id": os_id, "arch": arch,
    }


def _plain_text(value: str) -> str:
    text = re.sub(r"<[^>]+>", "\n", html.unescape(value or ""))
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _section_text(value: str, title: str) -> str:
    text = html.unescape(value or "")
    start = text.find(title)
    if start < 0 and title == "安装Toolkit+算子包":
        start = text.find("Toolkit+算子包")
    if start < 0:
        return ""
    end = text.find("<h1", start + len(title))
    return _plain_text(text[start:end if end >= 0 else len(text)])


def quick_install(payload: dict[str, Any]) -> dict[str, Any]:
    hardware_id = _hardware_id(str(payload.get("hardware_id") or ""))
    arch = str(payload.get("arch") or "")
    firmware_cann_version_id = str(payload.get("firmware_cann_version_id") or "")
    cann_version_id = str(payload.get("cann_version_id") or "")
    if not all((hardware_id, arch, firmware_cann_version_id, cann_version_id)):
        raise ValueError("请完整选择产品系列、固件驱动 CANN 版本、CANN 版本和 CPU 架构")
    firmware_options = options(firmware_cann_version_id, hardware_id, arch)
    if not firmware_options["driver_options"]:
        raise RuntimeError("官方暂未提供该产品系列、CANN 版本和架构的驱动 Runfile")
    driver = firmware_options["driver_options"][0]
    firmware_html = _get("/firmware/community/downloadCommand", {
        "productSeriesId": hardware_id, "cannVersionId": driver["cann_id"],
        "firmwareDriverVersionId": driver["driver_id"],
        "cpuArchitectureId": "AArch64" if arch == "aarch64" else "X86_64",
        "installMethodId": "offline_run_file", "lang": "zh",
    }, "https://www.hiascend.com/hardware/firmware-drivers")
    cann_html = _get("/cannDownload/downloadCommand", {
        "versionId": cann_version_id, "hardwareId": hardware_id,
        "cpuArchitectureId": "h0501" if arch == "aarch64" else "h0502",
        "operateSystemId": "h0601", "installMethodId": "h0703", "lang": "zh",
    }, "https://www.hiascend.com/zh/cann/download")
    firmware_section = _section_text(firmware_html, "获取固件与驱动")
    cann_section = _section_text(cann_html, "安装Toolkit+算子包")
    firmware_lines = [line for line in firmware_section.splitlines() if line.startswith("wget ") and ".run" in line]
    cann_lines = [line for line in cann_section.splitlines() if line.startswith(("wget ", "bash "))]
    if not firmware_lines or not cann_lines:
        raise RuntimeError("官方安装命令中未找到完整的 Runfile 下载或安装文本")
    firmware_text = "获取固件与驱动\n" + "\n".join(firmware_lines)
    cann_text = "安装Toolkit+算子包\n" + "\n\n".join(
        f"{wget}\n{bash_line}" for wget, bash_line in zip(cann_lines[::2], cann_lines[1::2])
    )
    firmware_ids = [hardware_id, driver["cann_id"], driver["driver_id"], "AArch64" if arch == "aarch64" else "X86_64", "offline_run_file"]
    cann_ids = [hardware_id, "h0501" if arch == "aarch64" else "h0502", "h0601", "h0703"]
    firmware_links = _runfiles(firmware_text)
    cann_links = _runfiles(cann_text)
    result = {
        "firmware_text": firmware_text,
        "cann_text": cann_text,
        "firmware_download_url": next((url for url in firmware_links if "npu-firmware" in url), ""),
        "driver_download_url": next((url for url in firmware_links if "npu-driver" in url), ""),
        "cann_download_url": next((url for url in cann_links if "cann-toolkit" in url), cann_links[0] if cann_links else ""),
        "cann_ops_url": "\n".join(cann_links),
        "firmware_url": "https://www.hiascend.com/hardware/firmware-drivers?" + urlencode({"ids": ",".join(firmware_ids)}),
        "cann_url": f"https://www.hiascend.com/zh/cann/download?versionId={cann_version_id}&ids={','.join(cann_ids)}&currentTab=0",
        "driver_version": driver["driver_name"],
        "driver_id": driver["driver_id"],
        "firmware_cann_version": driver["cann_name"],
        "cann_version": next((item.get("versionName") for item in _cann_versions() if str(item.get("versionId")) == cann_version_id), cann_version_id),
        "hardware_id": hardware_id,
        "hardware_name": driver["hardware_name"],
        "arch": arch,
    }
    from . import config
    output_dir = config.DATA_DIR / "ascend_quick_install"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{hardware_id}_{arch}_{driver['cann_id']}_{cann_version_id}.txt"
    output_path.write_text(
        f"产品系列：{result['hardware_name']}\nCPU 架构：{arch}\n固件驱动 CANN：{result['firmware_cann_version']}\nCANN：{result['cann_version']}\n\n{firmware_text}\n\n{cann_text}\n",
        encoding="utf-8",
    )
    result["saved_file"] = str(output_path)
    return result
