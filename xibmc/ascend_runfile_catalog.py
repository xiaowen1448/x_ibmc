from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from . import ascend_catalog, catalog_paths, storage


PACKAGE_ASCEND_DIR = catalog_paths.package_catalog_dir() / "ascend"
WRITABLE_ASCEND_DIR = catalog_paths.writable_catalog_dir() / "ascend"
FIRMWARE_PATH = WRITABLE_ASCEND_DIR / "ascend_firmware_runfile_catalog.json"
CANN_PATH = WRITABLE_ASCEND_DIR / "ascend_cann_runfile_catalog.json"


def _runfile_lines(html: str, title: str) -> list[str]:
    section = ascend_catalog._section_text(html, title)
    return [line for line in section.splitlines() if line.startswith("wget ") and ".run" in line]


def _install_blocks(html: str) -> list[list[str]]:
    blocks = re.findall(r"<pre\b[^>]*>(.*?)</pre>", html or "", flags=re.IGNORECASE | re.DOTALL)
    return [
        [line for line in ascend_catalog._plain_text(block).splitlines() if line.startswith(("wget ", "bash "))]
        for block in blocks
    ]


def _firmware_block(html: str) -> list[str]:
    for lines in _install_blocks(html):
        urls = [line.split(" ", 1)[1] for line in lines if line.startswith("wget ")]
        if any("npu-firmware" in url for url in urls) and any("npu-driver" in url for url in urls):
            return lines
    return []


def _cann_block(html: str) -> list[str]:
    for lines in _install_blocks(html):
        urls = [line.split(" ", 1)[1] for line in lines if line.startswith("wget ")]
        if len(urls) >= 2 and not any("nnal" in url.lower() for url in urls) and not any(token in urls[0].lower() for token in ("ops", "kernels")):
            return lines
    return []


def _get_html(path: str, params: dict[str, Any], referer: str) -> str:
    for attempt in range(3):
        try:
            return ascend_catalog._get(path, params, referer)
        except Exception:
            if attempt == 2:
                return ""
            time.sleep(1 + attempt)
    return ""


def _cann_tree(version_id: str) -> list[dict[str, Any]]:
    for attempt in range(3):
        try:
            return ascend_catalog._cann_tree(version_id)
        except Exception:
            if attempt == 2:
                return []
            time.sleep(1 + attempt)
    return []


def _firmware_task(product: dict[str, Any], cann: dict[str, Any], driver: dict[str, Any], architecture: dict[str, Any]) -> dict[str, Any]:
    html = _get_html("/firmware/community/downloadCommand", {
        "productSeriesId": product["id"], "cannVersionId": cann["id"],
        "firmwareDriverVersionId": driver["id"], "cpuArchitectureId": architecture["name"],
        "installMethodId": "offline_run_file", "lang": "zh",
    }, "https://www.hiascend.com/hardware/firmware-drivers")
    lines = [line for line in _firmware_block(html) if line.startswith("wget ")]
    firmware = next((line.split(" ", 1)[1] for line in lines if "npu-firmware" in line), "")
    driver_url = next((line.split(" ", 1)[1] for line in lines if "npu-driver" in line), "")
    return {
        "id": architecture["id"], "name": architecture["name"],
        "install_method": {"id": "offline_run_file", "name": "离线安装 (Runfile)"},
        "source_url": "https://www.hiascend.com/hardware/firmware-drivers?" + urlencode({
            "ids": ",".join([product["id"], cann["id"], driver["id"], architecture["name"], "offline_run_file"]),
        }),
        "firmware_runfile": firmware, "driver_runfile": driver_url,
        "command_text": "获取固件与驱动\n" + "\n".join(lines),
    }


def _cann_task(product: dict[str, Any], version: dict[str, Any], architecture: dict[str, Any], operating_system: dict[str, Any]) -> dict[str, Any]:
    html = _get_html("/cannDownload/downloadCommand", {
        "versionId": version["id"], "hardwareId": product["id"],
        "cpuArchitectureId": architecture["id"], "operateSystemId": operating_system["id"],
        "installMethodId": "h0703", "lang": "zh",
    }, "https://www.hiascend.com/zh/cann/download")
    lines = _cann_block(html)
    pairs = [f"{lines[index]}\n{lines[index + 1]}" for index in range(0, len(lines) - 1, 2) if lines[index].startswith("wget ") and lines[index + 1].startswith("bash ")]
    wget_urls = [line.split(" ", 1)[1] for line in lines if line.startswith("wget ")]
    toolkit = next((url for url in wget_urls if "cann-toolkit" in url), wget_urls[0] if wget_urls else "")
    ops = next((url for url in wget_urls if "ops" in url.lower() or "kernels" in url.lower()), wget_urls[1] if len(wget_urls) > 1 else "")
    return {
        "id": architecture["id"], "name": architecture["name"],
        "operating_system": {"id": operating_system["id"], "name": operating_system["name"]},
        "install_method": {"id": "h0703", "name": "离线安装 (Runfile)"},
        "source_url": f"https://www.hiascend.com/zh/cann/download?versionId={version['id']}&ids={product['id']},{architecture['id']},{operating_system['id']},h0703&currentTab=0",
        "toolkit_runfile": toolkit, "ops_runfile": ops,
        "command_text": "安装Toolkit+算子包\n" + "\n\n".join(pairs),
    }


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_catalog() -> dict[str, Any]:
    cached = storage.get_setting("ascend.runfile_catalog", "")
    if cached:
        try:
            payload = json.loads(cached)
            if payload.get("firmware") and payload.get("cann"):
                return payload
        except (TypeError, ValueError):
            pass
    for directory in (WRITABLE_ASCEND_DIR, PACKAGE_ASCEND_DIR):
        firmware_path = directory / FIRMWARE_PATH.name
        cann_path = directory / CANN_PATH.name
        if firmware_path.is_file() and cann_path.is_file():
            return {
                "firmware": json.loads(firmware_path.read_text(encoding="utf-8")),
                "cann": json.loads(cann_path.read_text(encoding="utf-8")),
            }
    raise FileNotFoundError("未找到昇腾 Runfile 目录 JSON")


def refresh_catalog() -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc).isoformat()
    firmware_products: dict[str, dict[str, Any]] = {}
    cann_products: dict[str, dict[str, Any]] = {}
    firmware_tasks = []
    cann_tasks = []
    for hardware in ascend_catalog._firmware_tree():
        product_id = str(hardware.get("id") or "")
        if product_id not in ascend_catalog._PRODUCT_SERIES_ORDER:
            continue
        product = {"id": product_id, "name": str(hardware.get("name") or ""), "cann_versions": []}
        firmware_products[product_id] = product
        for cann in hardware.get("children") or []:
            cann_node = {"id": str(cann.get("id") or ""), "name": str(cann.get("name") or ""), "drivers": []}
            product["cann_versions"].append(cann_node)
            for driver in cann.get("children") or []:
                driver_node = {"id": str(driver.get("id") or ""), "name": str(driver.get("name") or ""), "architectures": []}
                cann_node["drivers"].append(driver_node)
                for architecture in driver.get("children") or []:
                    if not any(str(method.get("id")) == "offline_run_file" for method in architecture.get("children") or []):
                        continue
                    firmware_tasks.append((product, cann_node, driver_node, architecture, driver_node["architectures"]))
    for version in ascend_catalog._cann_versions():
        for hardware in _cann_tree(version["versionId"]):
            product_id = str(hardware.get("id") or "")
            if product_id not in ascend_catalog._PRODUCT_SERIES_ORDER:
                continue
            product = cann_products.setdefault(product_id, {"id": product_id, "name": str(hardware.get("name") or ""), "versions": []})
            version_node = {"id": str(version.get("versionId") or ""), "name": str(version.get("versionName") or ""), "architectures": []}
            product["versions"].append(version_node)
            for architecture in hardware.get("children") or []:
                operating_system = next((item for item in architecture.get("children") or [] if str(item.get("id")) == "h0601"), None)
                if not operating_system or not any(str(method.get("id")) == "h0703" for method in operating_system.get("children") or []):
                    continue
                cann_tasks.append((product, version_node, architecture, operating_system, version_node["architectures"]))
    with ThreadPoolExecutor(max_workers=8) as executor:
        firmware_futures = {
            executor.submit(_firmware_task, product, cann, driver, architecture): task
            for task in firmware_tasks
            for product, cann, driver, architecture, _ in [task]
        }
        for future in as_completed(firmware_futures):
            node = future.result()
            if node["firmware_runfile"] or node["driver_runfile"]:
                firmware_futures[future][4].append(node)
        cann_futures = {
            executor.submit(_cann_task, product, version, architecture, operating_system): task
            for task in cann_tasks
            for product, version, architecture, operating_system, _ in [task]
        }
        for future in as_completed(cann_futures):
            node = future.result()
            if node["toolkit_runfile"] or node["ops_runfile"]:
                cann_futures[future][4].append(node)
    for product in firmware_products.values():
        for cann in product["cann_versions"]:
            for driver in cann["drivers"]:
                driver["architectures"] = [item for item in driver["architectures"] if item["firmware_runfile"] or item["driver_runfile"]]
            cann["drivers"] = [item for item in cann["drivers"] if item["architectures"]]
        product["cann_versions"] = [item for item in product["cann_versions"] if item["drivers"]]
    for product in cann_products.values():
        for version in product["versions"]:
            version["architectures"] = [item for item in version["architectures"] if item["toolkit_runfile"] or item["ops_runfile"]]
        product["versions"] = [item for item in product["versions"] if item["architectures"]]
    firmware_payload = {
        "schema_version": 1, "source_url": "https://www.hiascend.com/hardware/firmware-drivers",
        "generated_at": generated_at, "install_method": {"id": "offline_run_file", "name": "离线安装 (Runfile)"},
        "product_series": [firmware_products[key] for key in ascend_catalog._PRODUCT_SERIES_ORDER if key in firmware_products],
    }
    cann_payload = {
        "schema_version": 1, "source_url": "https://www.hiascend.com/zh/cann/download",
        "generated_at": generated_at, "install_method": {"id": "h0703", "name": "离线安装 (Runfile)"},
        "product_series": [cann_products[key] for key in ascend_catalog._PRODUCT_SERIES_ORDER if key in cann_products],
    }
    _write(FIRMWARE_PATH, firmware_payload)
    _write(CANN_PATH, cann_payload)
    result = {"firmware": firmware_payload, "cann": cann_payload, "generated_at": generated_at}
    storage.set_setting("ascend.runfile_catalog", json.dumps(result, ensure_ascii=False))
    return result
