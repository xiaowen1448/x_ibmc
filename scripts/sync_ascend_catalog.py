from __future__ import annotations

import json
import argparse
import html
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from xibmc import ascend_catalog


OUTPUT_DIR = ROOT / "xibmc" / "catalog"
PRODUCT_SERIES = tuple(ascend_catalog._PRODUCT_SERIES_ORDER)


def _command_text(value: str) -> str:
    text = re.sub(r"<[^>]+>", "\n", html.unescape(value or ""))
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _runfiles(value: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"https?://[^\s\"'<>]+?\.run", value or "")))


def _fetch_command(path: str, params: dict[str, Any], referer: str) -> str:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            return _command_text(ascend_catalog._get(path, params, referer))
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(1 + attempt)
    raise RuntimeError(f"{path} {params}: {last_error}")


def _attach_commands(tasks: list[tuple[dict[str, Any], str, dict[str, Any], str]]) -> None:
    with ThreadPoolExecutor(max_workers=16) as executor:
        futures = {
            executor.submit(_fetch_command, path, params, referer): (node, "firmware" if "firmware" in path else "cann")
            for node, path, params, referer in tasks
        }
        for completed, future in enumerate(as_completed(futures), 1):
            node, kind = futures[future]
            command = future.result()
            links = _runfiles(command)
            node["command_text"] = command
            node["runfile_urls"] = links
            if kind == "firmware":
                node["firmware_runfile"] = next((url for url in links if "npu-firmware" in url), "")
                node["driver_runfile"] = next((url for url in links if "npu-driver" in url), "")
            else:
                node["toolkit_ops_runfiles"] = [url for url in links if "cann-toolkit" in url or "cann-950-ops" in url or "cann-ops" in url]
            if completed % 100 == 0:
                print(f"commands: {completed}/{len(tasks)}", flush=True)


def _name(node: dict[str, Any]) -> str:
    return str(node.get("name") or "")


def _children(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in node.get("children") or [] if isinstance(item, dict)]


def _firmware_catalog(with_commands: bool) -> dict[str, Any]:
    products = []
    tasks: list[tuple[dict[str, Any], str, dict[str, Any], str]] = []
    for hardware in ascend_catalog._firmware_tree():
        hardware_id = str(hardware.get("id") or "")
        if hardware_id not in PRODUCT_SERIES:
            continue
        cann_versions = []
        for cann in _children(hardware):
            drivers = []
            for driver in _children(cann):
                architectures = []
                for architecture in _children(driver):
                    architecture_node = {
                        "id": str(architecture.get("id") or ""),
                        "name": _name(architecture),
                        "install_methods": [],
                    }
                    for method in _children(architecture):
                        method_node = {"id": str(method.get("id") or ""), "name": _name(method)}
                        architecture_node["install_methods"].append(method_node)
                        if with_commands:
                            tasks.append((method_node, "/firmware/community/downloadCommand", {
                                "productSeriesId": hardware_id,
                                "cannVersionId": str(cann.get("id") or ""),
                                "firmwareDriverVersionId": str(driver.get("id") or ""),
                                "cpuArchitectureId": _name(architecture),
                                "installMethodId": str(method.get("id") or ""),
                                "lang": "zh",
                            }, "https://www.hiascend.com/hardware/firmware-drivers"))
                    architectures.append(architecture_node)
                drivers.append({
                    "id": str(driver.get("id") or ""),
                    "name": _name(driver),
                    "architectures": architectures,
                })
            cann_versions.append({
                "id": str(cann.get("id") or ""),
                "name": _name(cann),
                "drivers": drivers,
            })
        products.append({
            "id": hardware_id,
            "name": _name(hardware),
            "cann_versions": cann_versions,
        })
    products.sort(key=lambda item: PRODUCT_SERIES.index(item["id"]))
    if with_commands:
        _attach_commands(tasks)
    return {
        "schema_version": 1,
        "source_url": "https://www.hiascend.com/hardware/firmware-drivers",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "product_series": products,
    }


def _cann_catalog(with_commands: bool) -> dict[str, Any]:
    products: dict[str, dict[str, Any]] = {
        product_id: {"id": product_id, "name": "", "versions": []}
        for product_id in PRODUCT_SERIES
    }
    tasks: list[tuple[dict[str, Any], str, dict[str, Any], str]] = []
    for version in ascend_catalog._cann_versions():
        tree = ascend_catalog._cann_tree(version["versionId"])
        for hardware in tree:
            hardware_id = str(hardware.get("id") or "")
            if hardware_id not in products:
                continue
            products[hardware_id]["name"] = _name(hardware)
            architectures = []
            for architecture in _children(hardware):
                operating_systems = []
                for operating_system in _children(architecture):
                    operating_system_node = {
                        "id": str(operating_system.get("id") or ""),
                        "name": _name(operating_system),
                        "install_methods": [],
                    }
                    for method in _children(operating_system):
                        method_node = {"id": str(method.get("id") or ""), "name": _name(method)}
                        operating_system_node["install_methods"].append(method_node)
                        if with_commands:
                            tasks.append((method_node, "/cannDownload/downloadCommand", {
                                "versionId": str(version.get("versionId") or ""),
                                "hardwareId": hardware_id,
                                "cpuArchitectureId": str(architecture.get("id") or ""),
                                "operateSystemId": str(operating_system.get("id") or ""),
                                "installMethodId": str(method.get("id") or ""),
                                "lang": "zh",
                            }, "https://www.hiascend.com/zh/cann/download"))
                    operating_systems.append(operating_system_node)
                architectures.append({
                    "id": str(architecture.get("id") or ""),
                    "name": _name(architecture),
                    "operating_systems": operating_systems,
                })
            products[hardware_id]["versions"].append({
                "id": str(version.get("versionId") or ""),
                "name": str(version.get("versionName") or ""),
                "architectures": architectures,
            })
    if with_commands:
        _attach_commands(tasks)
    return {
        "schema_version": 1,
        "source_url": "https://www.hiascend.com/zh/cann/download",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "product_series": [products[product_id] for product_id in PRODUCT_SERIES],
    }


def _write(name: str, payload: dict[str, Any]) -> None:
    path = OUTPUT_DIR / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-commands", action="store_true")
    args = parser.parse_args()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    _write("ascend_firmware_catalog.json", _firmware_catalog(args.with_commands))
    _write("ascend_cann_catalog.json", _cann_catalog(args.with_commands))


if __name__ == "__main__":
    main()
