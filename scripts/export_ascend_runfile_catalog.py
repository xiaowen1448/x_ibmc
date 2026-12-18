from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parent.parent
CATALOG_DIR = ROOT / "xibmc" / "catalog"
OUTPUT_DIR = CATALOG_DIR / "ascend"


def _load(name: str) -> dict[str, Any]:
    return json.loads((CATALOG_DIR / name).read_text(encoding="utf-8"))


def _section_lines(text: str, title: str) -> list[str]:
    lines = text.splitlines()
    start = next((index + 1 for index, line in enumerate(lines) if title in line), 0)
    if not start:
        return []
    selected: list[str] = []
    for line in lines[start:]:
        if "NNAL" in line or "安装验证" in line:
            break
        if not line or line.startswith("#"):
            continue
        if line.startswith(("wget ", "bash ")):
            selected.append(line)
    return selected


def _firmware_export() -> dict[str, Any]:
    source = _load("ascend_firmware_catalog.json")
    products = []
    for product in source["product_series"]:
        cann_versions = []
        for cann in product["cann_versions"]:
            drivers = []
            for driver in cann["drivers"]:
                architectures = []
                for architecture in driver["architectures"]:
                    method = next((item for item in architecture["install_methods"] if item["id"] == "offline_run_file"), None)
                    if not method:
                        continue
                    lines = _section_lines(method.get("command_text", ""), "获取固件与驱动")
                    wget_lines = [line for line in lines if line.startswith("wget ") and ".run" in line]
                    if not wget_lines:
                        continue
                    relation_url = "https://www.hiascend.com/hardware/firmware-drivers?" + urlencode({
                        "ids": ",".join([product["id"], cann["id"], driver["id"], architecture["name"], "offline_run_file"]),
                    })
                    architectures.append({
                        "id": architecture["id"],
                        "name": architecture["name"],
                        "install_method": {"id": "offline_run_file", "name": "离线安装 (Runfile)"},
                        "source_url": relation_url,
                        "firmware_runfile": next((line.split(" ", 1)[1] for line in wget_lines if "npu-firmware" in line), ""),
                        "driver_runfile": next((line.split(" ", 1)[1] for line in wget_lines if "npu-driver" in line), ""),
                        "command_text": "获取固件与驱动\n" + "\n".join(wget_lines),
                    })
                if architectures:
                    drivers.append({"id": driver["id"], "name": driver["name"], "architectures": architectures})
            if drivers:
                cann_versions.append({"id": cann["id"], "name": cann["name"], "drivers": drivers})
        products.append({"id": product["id"], "name": product["name"], "cann_versions": cann_versions})
    return {
        "schema_version": 1,
        "source_url": "https://www.hiascend.com/hardware/firmware-drivers",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "install_method": {"id": "offline_run_file", "name": "离线安装 (Runfile)"},
        "product_series": products,
    }


def _cann_export() -> dict[str, Any]:
    source = _load("ascend_cann_catalog.json")
    products = []
    for product in source["product_series"]:
        versions = []
        for version in product["versions"]:
            architectures = []
            for architecture in version["architectures"]:
                operating_system = next((item for item in architecture["operating_systems"] if item["id"] == "h0601"), None)
                if not operating_system:
                    continue
                method = next((item for item in operating_system["install_methods"] if item["id"] == "h0703"), None)
                if not method:
                    continue
                lines = _section_lines(method.get("command_text", ""), "Toolkit+算子包")
                if not any(line.startswith("wget ") for line in lines):
                    continue
                pairs = []
                for index in range(0, len(lines) - 1, 2):
                    if lines[index].startswith("wget ") and lines[index + 1].startswith("bash "):
                        pairs.append(f"{lines[index]}\n{lines[index + 1]}")
                relation_url = (
                    f"https://www.hiascend.com/zh/cann/download?versionId={version['id']}&ids="
                    + ",".join([product["id"], architecture["id"], operating_system["id"], "h0703"])
                    + "&currentTab=0"
                )
                architectures.append({
                    "id": architecture["id"],
                    "name": architecture["name"],
                    "operating_system": {"id": operating_system["id"], "name": operating_system["name"]},
                    "install_method": {"id": "h0703", "name": "离线安装 (Runfile)"},
                    "source_url": relation_url,
                    "toolkit_runfile": next((line.split(" ", 1)[1] for line in lines if line.startswith("wget ") and "cann-toolkit" in line), ""),
                    "ops_runfile": next((line.split(" ", 1)[1] for line in lines if line.startswith("wget ") and ("cann-950-ops" in line or "cann-ops" in line)), ""),
                    "command_text": "安装Toolkit+算子包\n" + "\n\n".join(pairs),
                })
            if architectures:
                versions.append({"id": version["id"], "name": version["name"], "architectures": architectures})
        products.append({"id": product["id"], "name": product["name"], "versions": versions})
    return {
        "schema_version": 1,
        "source_url": "https://www.hiascend.com/zh/cann/download",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "install_method": {"id": "h0703", "name": "离线安装 (Runfile)"},
        "product_series": products,
    }


def _write(name: str, payload: dict[str, Any]) -> None:
    path = OUTPUT_DIR / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(path)


def main() -> None:
    _write("ascend_firmware_runfile_catalog.json", _firmware_export())
    _write("ascend_cann_runfile_catalog.json", _cann_export())


if __name__ == "__main__":
    main()
