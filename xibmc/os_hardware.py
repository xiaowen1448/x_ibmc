from __future__ import annotations

import csv
import io
import re
from typing import Any

from .hardware import normalize_hardware


def _blocks(text: str) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in (text or "").splitlines():
        if line.startswith("Handle "):
            if current:
                blocks.append(current)
            current = {"_dmi_type": line}
            continue
        if current is None:
            continue
        if ":" not in line:
            if line.strip():
                current["_dmi_name"] = line.strip()
            continue
        key, value = line.split(":", 1)
        current[key.strip()] = value.strip()
    if current:
        blocks.append(current)
    return blocks


def _number(value: str) -> int | float | None:
    match = re.search(r"\d+(?:\.\d+)?", value or "")
    return float(match.group()) if match else None


def _size_gb(value: str) -> float | None:
    match = re.search(r"([\d.]+)\s*(KB|MB|GB|TB)", value or "", re.IGNORECASE)
    if not match:
        return None
    amount = float(match.group(1))
    return round(amount / {"KB": 1024**2, "MB": 1024, "GB": 1, "TB": 1024}[match.group(2).upper()], 3)


def build_hardware(system: dict[str, Any], ipmi: dict[str, Any] | None = None) -> dict[str, Any]:
    ipmi = ipmi or {}
    state: dict[str, Any] = {"hostname": system.get("hostname") or ""}
    inventory: dict[str, Any] = {"processors": [], "dimms": [], "disks": [], "gpus": [], "pci_devices": [], "network_adapters": [], "motherboards": [], "firmware": []}
    hardware_text = str(system.get("hardware") or "")
    for block in _blocks(hardware_text):
        if "Base Board Information" in block.get("_dmi_name", ""):
            inventory["motherboards"].append({
                "manufacturer": block.get("Manufacturer"), "model": block.get("Product Name"),
                "name": block.get("Product Name"), "serial": block.get("Serial Number"),
                "part_number": block.get("Part Number"), "version": block.get("Version"),
                "asset_tag": block.get("Asset Tag"), "location": block.get("Location In Chassis"),
            })
            state.update({
                "mainboard_vendor": block.get("Manufacturer"), "mainboard_model": block.get("Product Name"),
                "mainboard_name": block.get("Product Name"), "mainboard_serial": block.get("Serial Number"),
                "mainboard_part_number": block.get("Part Number"), "board_id": block.get("Version"),
            })
        elif "System Information" in block.get("_dmi_name", ""):
            state.update({
                "manufacturer": block.get("Manufacturer"), "product_name": block.get("Product Name"),
                "model": block.get("Product Name"), "serial": block.get("Serial Number"),
                "uuid": block.get("UUID"), "part_number": block.get("SKU Number"),
                "asset_tag": block.get("Asset Tag"), "product_location": block.get("Location In Chassis"),
            })
        elif "BIOS Information" in block.get("_dmi_name", ""):
            state["bios_version"] = block.get("Version")
            state["bios_vendor"] = block.get("Vendor")
            state["bios_release_date"] = block.get("Release Date")
            inventory["firmware"].append({"name": "BIOS", "version": block.get("Version"), "vendor": block.get("Vendor")})
    for block in _blocks(str(system.get("cpu") or "")):
        if "Processor Information" not in block.get("_dmi_name", ""):
            continue
        inventory["processors"].append({
            "socket": block.get("Socket Designation"), "manufacturer": block.get("Manufacturer"),
            "model": block.get("Version"), "name": block.get("Version"), "serial": block.get("Serial Number"),
            "asset_tag": block.get("Asset Tag"), "part_number": block.get("Part Number"),
            "cores": _number(block.get("Core Count", "")), "threads": _number(block.get("Thread Count", "")),
            "max_speed_mhz": _number(block.get("Max Speed", "")), "current_speed_mhz": _number(block.get("Current Speed", "")),
            "health": "OK" if block.get("Status") == "Present" else block.get("Status"),
        })
    for block in _blocks(str(system.get("memory") or "")):
        if "Memory Device" not in block.get("_dmi_name", "") or block.get("Size") in {"No Module Installed", "Not Installed", ""}:
            continue
        inventory["dimms"].append({
            "name": block.get("Locator"), "slot": block.get("Locator"), "bank": block.get("Bank Locator"),
            "manufacturer": block.get("Manufacturer"), "model": block.get("Part Number"),
            "serial": block.get("Serial Number"), "asset_tag": block.get("Asset Tag"),
            "part_number": block.get("Part Number"), "capacity_gb": _size_gb(block.get("Size", "")),
            "speed_mt_s": _number(block.get("Speed", "")), "configured_speed_mt_s": _number(block.get("Configured Memory Speed", "")),
            "type": block.get("Type"), "form_factor": block.get("Form Factor"), "health": "OK",
        })
    for line in str(system.get("disk") or "").splitlines():
        match = re.match(r"^(\S+)\s+(disk|loop|rom)\s+(.*?)\s+(\S+)\s+(\d+)\s+([01])\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$", line)
        if not match:
            continue
        inventory["disks"].append({
            "name": match.group(1), "model": match.group(3).strip(), "serial": match.group(4),
            "capacity_gb": round(float(match.group(5)) / 1024**3, 3),
            "rotational": match.group(6) == "1", "transport": match.group(7),
            "vendor": match.group(8), "revision": match.group(9), "scheduler": match.group(10), "wwn": match.group(11),
        })
    gpu_csv = str(system.get("gpu") or "")
    for line in gpu_csv.splitlines():
        if not re.match(r"^\s*\d+\s*,", line):
            continue
        row = next(csv.reader(io.StringIO(line)))
        values = [value.strip() for value in row]
        if len(values) >= 8:
            inventory["gpus"].append({
                "index": int(values[0]), "model": values[1], "name": values[1], "serial": values[2],
                "uuid": values[3], "pcie": values[4], "driver_version": values[5], "vbios_version": values[6],
                "memory_mib": _number(values[7]), "health": "OK",
            })
    for source_key, target in (("pci", "pci_devices"), ("network", "network_adapters")):
        text = "\n".join(str((ipmi.get("sections") or {}).get(source_key, {}).get("output") or "") for _ in [0])
        if not text:
            text = str(system.get(source_key) or "")
        for line in text.splitlines():
            match = re.match(r"^([0-9a-fA-F:.]+)\s+(.+?):\s+(.+)$", line)
            if not match:
                continue
            item = {"path": match.group(1), "class": match.group(2), "model": match.group(3).strip(), "name": match.group(3).strip()}
            ids = re.search(r"\[([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\]", line)
            if ids:
                item.update({"vendor_id": ids.group(1), "device_id": ids.group(2)})
            inventory[target].append(item)
    for section in (ipmi.get("sections") or {}).values():
        output = str(section.get("output") or "")
        for key, target in (("Product Name", "product_name"), ("Product Serial Number", "serial"), ("Board Serial Number", "mainboard_serial"), ("System UUID", "uuid")):
            match = re.search(rf"^{re.escape(key)}\s*:\s*(.+)$", output, re.MULTILINE)
            if match and not state.get(target):
                state[target] = match.group(1).strip()
    memory_total = sum(float(item.get("capacity_gb") or 0) for item in inventory["dimms"])
    inventory["memory"] = {"total_gb": memory_total or None, "dimm_count": len(inventory["dimms"]), "health": "OK" if memory_total else ""}
    inventory["cpu"] = {
        "count": len(inventory["processors"]) or None,
        "model": inventory["processors"][0].get("model") if inventory["processors"] else "",
        "total_cores": sum(int(item.get("cores") or 0) for item in inventory["processors"]) or None,
        "total_threads": sum(int(item.get("threads") or 0) for item in inventory["processors"]) or None,
    }
    return normalize_hardware(state, inventory)
