"""BMC 硬件信息标准化。"""

from __future__ import annotations

from typing import Any


def _list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _is_gpu(item: dict[str, Any]) -> bool:
    text = " ".join(str(item.get(key) or "") for key in (
        "name", "model", "description", "device_type", "chip_model",
    )).lower()
    return any(word in text for word in ("gpu", "nvidia", "amd radeon", "tesla", "a100", "h100"))


def normalize_hardware(state: dict[str, Any], inventory: dict[str, Any]) -> dict[str, Any]:
    inv = inventory if isinstance(inventory, dict) else {}
    cpu = inv.get("cpu") if isinstance(inv.get("cpu"), dict) else {}
    memory = inv.get("memory") if isinstance(inv.get("memory"), dict) else {}
    dimms = _list(inv.get("dimms"))
    pci_devices = _list(inv.get("pci_devices"))
    processors: list[dict[str, Any]] = []
    gpus = list(_list(inv.get("gpus")))
    for item in _list(inv.get("processors")):
        if _is_gpu(item):
            gpus.append(item)
        else:
            processors.append(item)
    for device in pci_devices:
        if _is_gpu(device) and not any(
            (device.get("path") and device["path"] == gpu.get("path"))
            or (device.get("serial") and device["serial"] == gpu.get("serial"))
            for gpu in gpus
        ):
            gpus.append(device)
    drives = _list(inv.get("disks") or inv.get("drives"))
    controllers = _list(
        inv.get("storage") or inv.get("raid_controllers") or inv.get("controllers")
    )
    psus = _list(inv.get("power_supplies") or inv.get("psus"))
    motherboards = _list(inv.get("motherboards"))
    boards = _list(inv.get("boards"))
    network_adapters = _list(inv.get("network_adapters"))
    network_ports = _list(inv.get("network_ports"))
    bbus = _list(inv.get("bbus"))
    volumes = _list(inv.get("volumes"))
    nics = _list(inv.get("nics"))
    firmware = _list(inv.get("firmware"))
    sensors = inv.get("sensors") if isinstance(inv.get("sensors"), dict) else {}
    fans = _list(sensors.get("fans") or inv.get("fans"))
    temperatures = _list(sensors.get("temperatures"))

    raid_controllers = [dict(item) for item in controllers]
    for controller in raid_controllers:
        for device in pci_devices:
            matched = (
                (controller.get("serial") and controller["serial"] == device.get("serial"))
                or (controller.get("board_path") and controller["board_path"] == device.get("path"))
            )
            if matched and (device.get("product_name") or device.get("model")):
                controller["controller_name"] = controller.get("name")
                controller["name"] = device.get("product_name") or device.get("model")
                break
    for device in pci_devices:
        text = " ".join(str(device.get(key) or "") for key in ("name", "model")).lower()
        if any(word in text for word in ("raid", "megaraid", "lsi", "smart array", "p408i")):
            if any(
                (device.get("serial") and device["serial"] == controller.get("serial"))
                or (device.get("path") and device["path"] == controller.get("board_path"))
                for controller in raid_controllers
            ):
                continue
            raid_controllers.append(device)

    if not memory.get("total_gb") and dimms:
        memory = {**memory, "total_gb": sum(float(d.get("capacity_gb") or 0) for d in dimms)}

    return {
        "model": state.get("product_name") or state.get("model") or "",
        "manufacturer": state.get("manufacturer") or "",
        "serial": state.get("serial") or "",
        "hostname": state.get("hostname") or "",
        "uuid": state.get("uuid") or "",
        "part_number": state.get("part_number") or "",
        "power_state": state.get("power_state") or "",
        "bios_version": state.get("bios_version") or "",
        "bmc_version": state.get("bmc_version") or "",
        "product_name": state.get("product_name") or state.get("model") or "",
        "asset_tag": state.get("asset_tag") or "",
        "product_location": state.get("product_location") or "",
        "board_id": state.get("board_id") or "",
        "mainboard_vendor": state.get("mainboard_vendor") or "",
        "mainboard_model": state.get("mainboard_model") or "",
        "mainboard_name": state.get("mainboard_name") or "",
        "cpld_version": state.get("cpld_version") or "",
        "psu_version": state.get("psu_version") or "",
        "bmc_oem_version": state.get("bmc_oem_version") or "",
        "mainboard_serial": state.get("mainboard_serial") or "",
        "mainboard_part_number": state.get("mainboard_part_number") or "",
        "pcb_version": state.get("pcb_version") or "",
        "mainboard_manufacture_date": state.get("mainboard_manufacture_date") or "",
        "ibmc_main_uboot": state.get("ibmc_main_uboot") or "",
        "ibmc_backup_uboot": state.get("ibmc_backup_uboot") or "",
        "cpu": {
            "count": cpu.get("count") or state.get("processor_count"),
            "model": cpu.get("model") or "",
            "total_cores": cpu.get("total_cores"),
            "total_threads": cpu.get("total_threads"),
            "max_speed_mhz": cpu.get("max_speed_mhz"),
        },
        "processors": processors,
        "gpus": gpus,
        "memory": {
            "total_gb": memory.get("total_gb") or state.get("total_memory_gb"),
            "dimm_count": memory.get("dimm_count") or len(dimms),
            "health": memory.get("health") or "",
        },
        "dimms": dimms,
        "disks": drives,
        "raid_controllers": raid_controllers,
        "power_supplies": psus,
        "motherboards": motherboards,
        "boards": boards,
        "network_adapters": network_adapters,
        "network_ports": network_ports,
        "bbus": bbus,
        "volumes": volumes,
        "fans": fans,
        "temperatures": temperatures,
        "nics": nics,
        "pci_devices": pci_devices,
        "firmware": firmware,
        "bmc_config": inv.get("bmc_config") if isinstance(inv.get("bmc_config"), dict) else {},
        "warnings": inv.get("warnings") if isinstance(inv.get("warnings"), list) else [],
        "slots": inv.get("slots") if isinstance(inv.get("slots"), dict) else {},
    }
