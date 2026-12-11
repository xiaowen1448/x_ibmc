"""内置模拟器：无需真机即可跑通全链路（开发/演示/CI）。

按 host 维护一份内存状态，进程重启即重置。
"""

from __future__ import annotations

from typing import Any

from .base import (
    BmcAdapter,
    C_BIOS,
    C_BOOT,
    C_BOOT_ORDER,
    C_FIRMWARE,
    C_INFO,
    C_INVENTORY,
    C_KVM,
    C_MEDIA,
    C_POWER,
    C_RAID,
    C_SCREENSHOT,
)

_STATE: dict[str, dict[str, Any]] = {}


class MockAdapter(BmcAdapter):
    vendor = "mock"
    capabilities = (C_INFO, C_INVENTORY, C_POWER, C_BOOT, C_MEDIA, C_RAID, C_FIRMWARE,
                    C_BIOS, C_BOOT_ORDER, C_KVM, C_SCREENSHOT)

    def _state(self) -> dict[str, Any]:
        return _STATE.setdefault(
            self.host,
            {
                "power_state": "Off",
                "model": "Mock-Server-X1",
                "serial": "MOCK-0001",
                "bios_version": "1.0.0-mock",
                "bmc_version": "3.0.0-mock",
                "boot": "none",
                "boot_order": ["Pxe", "Cd", "Hdd"],
                "media": None,
                "raid": [],
                "hostname": "mock-server-x1.local",
                "uuid": "12345678-1234-5678-1234-567812345678",
                "part_number": "02311ABC",
                "inventory": {
                    "cpu": {"count": 2, "model": "Mock Xeon Gold 6248R",
                            "total_cores": 48, "total_threads": 96,
                            "max_speed_mhz": 2600, "summary": {"Count": 2}},
                    "memory": {"total_gb": 256, "health": "OK", "dimm_count": 8},
                    "dimms": [
                        {"name": f"DIMM{i}", "capacity_gb": 32, "type": "DDR4",
                         "speed_mhz": 2933, "manufacturer": "Mock",
                         "part_number": "MOCK-32G", "serial": f"D{i:04d}",
                         "health": "OK"}
                        for i in range(8)
                    ],
                    "controllers": [{"name": "RAID Controller 0", "model": "MockRAID 1000",
                                     "firmware": "5.0-mock"}],
                    "drives": [
                        {"name": "Disk 0", "model": "MOCK SSD 960G", "capacity_gb": 960,
                         "media": "SSD", "protocol": "SAS", "health": "OK"},
                        {"name": "Disk 1", "model": "MOCK SSD 960G", "capacity_gb": 960,
                         "media": "SSD", "protocol": "SAS", "health": "OK"},
                        {"name": "Disk 2", "model": "MOCK HDD 4T", "capacity_gb": 3726,
                         "media": "HDD", "protocol": "SATA", "health": "OK"},
                        {"name": "Disk 3", "model": "MOCK HDD 4T", "capacity_gb": 3726,
                         "media": "HDD", "protocol": "SATA", "health": "OK"},
                    ],
                    "nics": [
                        {"id": "NIC0", "name": "X710 10GE", "mac": "00:1B:21:00:00:01",
                         "speed_mbps": 10000, "link_status": "LinkUp",
                         "enabled": True, "health": "OK"},
                        {"id": "NIC1", "name": "X710 10GE", "mac": "00:1B:21:00:00:02",
                         "speed_mbps": 10000, "link_status": "LinkDown",
                         "enabled": True, "health": "OK"},
                    ],
                    "pci_devices": [
                        {"name": "MockRAID 1000", "model": "MR1000",
                         "manufacturer": "Mock Inc.", "device_type": "PCIe",
                         "health": "OK"},
                        {"name": "X710 10GE", "model": "X710",
                         "manufacturer": "Intel", "device_type": "PCIe",
                         "health": "OK"},
                    ],
                    "psus": [
                        {"name": "PSU1", "model": "MockPSU 800", "manufacturer": "Mock",
                         "capacity_w": 800, "output_w": 120, "input_v": 220,
                         "health": "OK"},
                        {"name": "PSU2", "model": "MockPSU 800", "manufacturer": "Mock",
                         "capacity_w": 800, "output_w": 118, "input_v": 220,
                         "health": "OK"},
                    ],
                    # 固件清单：BMC / BIOS / RAID 卡 / 背板各一条，覆盖前端展示
                    "firmware": [
                        {"id": "BMC", "name": "BMC Firmware", "version": "3.0.0-mock",
                         "updateable": True, "health": "OK", "release_date": "2026-01-01"},
                        {"id": "BIOS", "name": "BIOS", "version": "1.0.0-mock",
                         "updateable": True, "health": "OK", "release_date": "2026-01-01"},
                        {"id": "RAID", "name": "RAID Controller 0 Firmware",
                         "version": "5.0-mock", "updateable": True, "health": "OK",
                         "release_date": "2026-01-01"},
                        {"id": "Backplane", "name": "Disk Backplane", "version": "2.1-mock",
                         "updateable": False, "health": "OK", "release_date": None},
                    ],
                    "sensors": {
                        "temperatures": [
                            {"name": "CPU0 Temp", "celsius": 42, "health": "OK"},
                            {"name": "CPU1 Temp", "celsius": 44, "health": "OK"},
                            {"name": "Inlet Temp", "celsius": 25, "health": "OK"},
                        ],
                        "fans": [
                            {"name": "FAN1", "reading": 7200, "unit": "RPM", "health": "OK"},
                            {"name": "FAN2", "reading": 7100, "unit": "RPM", "health": "OK"},
                            # 留一条异常：验证扫描结果"健康"列能标红
                            {"name": "FAN3", "reading": 0, "unit": "RPM", "health": "Warning"},
                        ],
                    },
                    "warnings": [],
                },
            },
        )

    async def get_info(self) -> dict[str, Any]:
        st = self._state()
        return {
            "power_state": st["power_state"],
            "model": st["model"],
            "manufacturer": "Mock Inc.",
            "serial": st["serial"],
            "bios_version": st["bios_version"],
            "bmc_version": st["bmc_version"],
            "bmc_firmware": st["bmc_version"],
            "hostname": st.get("hostname", ""),
            "uuid": st.get("uuid", ""),
            "part_number": st.get("part_number", ""),
            "total_memory_gb": (st.get("inventory") or {}).get("memory", {}).get("total_gb"),
            "processor_count": (st.get("inventory") or {}).get("cpu", {}).get("count"),
            "raw": {"mock": True},
        }

    async def get_inventory(self) -> dict[str, Any]:
        return dict(self._state()["inventory"])

    async def get_power(self) -> str:
        return self._state()["power_state"]

    async def set_power(self, action: str) -> None:
        st = self._state()
        if action == "off":
            st["power_state"] = "Off"
        else:
            st["power_state"] = "On"

    async def set_boot(self, device: str, once: bool = True) -> None:
        self._state()["boot"] = device if once else f"{device}(persist)"

    async def mount_media(
        self,
        iso_url: str,
        transfer_protocol: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        from .redfish import infer_transfer_protocol

        st = self._state()
        st["media"] = iso_url
        # 记录本次挂载实际下发的协议与凭据形态，供无真机时断言参数链路
        st["media_detail"] = {
            "image": iso_url,
            "transfer_protocol": transfer_protocol or infer_transfer_protocol(iso_url),
            "has_username": bool(username),
            "has_password": bool(password),
        }

    async def unmount_media(self) -> None:
        st = self._state()
        st["media"] = None
        st.pop("media_detail", None)

    async def list_storage(self) -> list[dict[str, Any]]:
        return self._state()["raid"]

    async def create_raid(self, spec: Any) -> None:
        self._state()["raid"].append(spec.model_dump() if hasattr(spec, "model_dump") else dict(spec))

    async def update_firmware(self, url: str) -> None:
        self._state()["bmc_version"] = f"updated-from:{url}"

    async def get_bios(self) -> dict[str, Any]:
        st = self._state()
        return {
            "version": st["bios_version"],
            "attributes": {
                "BootMode": "UEFI",
                "QuietBoot": "Enabled",
                "PowerOnAfterPowerFail": "LastState",
                "VTdSupport": "Enabled",
            },
        }

    async def set_bios(self, attributes: dict[str, Any]) -> None:
        st = self._state()
        st.setdefault("bios_attributes", {}).update(attributes)

    async def get_console_url(self) -> str:
        return f"https://{self.host}/kvm/"

    async def get_boot_order(self) -> list[str]:
        return list(self._state().get("boot_order", []))

    async def set_boot_order(self, order: list[str]) -> None:
        self._state()["boot_order"] = list(order)

    async def get_screenshot(self) -> dict[str, Any]:
        """返回占位 PNG（1x1 透明像素的 base64），模拟截图成功。"""
        import base64
        # 1x1 透明 PNG
        png_b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        )
        return {"format": "png", "data": png_b64}
