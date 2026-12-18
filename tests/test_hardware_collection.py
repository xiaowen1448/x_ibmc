"""iBMC 硬件信息采集的回归测试。

覆盖这条链路上的四个环节：

1. ``RedfishAdapter.get_info`` —— 主机名 / UUID / 部件号 / 装机内存 / 处理器颗数 /
   BMC 固件版本是否真的取到（老固件的 "NA" 占位值要被归一成 None）；
2. ``RedfishAdapter.get_inventory`` —— 固件清单（FirmwareInventory）采集、
   内存总量与 CPU 颗数的兜底、以及"为什么某个分区是空的"告警；
3. ``discovery.deep`` —— 采集到的字段能不能透到扫描结果的 ``config`` / ``status``
   （传感器摘要、BMC 固件、主机名、告警）；
4. 接口层 —— ``/bmcs/{id}/identify`` 与 ``/test/inventory`` 是否把新字段带出去。

这些都是"数据采到了但前端取不到"的回归点：字段名对不齐时接口照样返回 200，
只有断言具体值才能发现。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.adapters.mock import MockAdapter                       # noqa: E402
from xibmc.adapters.redfish import RedfishAdapter                 # noqa: E402
from xibmc.adapters.vendors import InspurAdapter, XfusionAdapter  # noqa: E402
from xibmc.discovery import deep                                  # noqa: E402
from xibmc.models import ServerState                              # noqa: E402


def test_inventory_members_use_bounded_concurrency(monkeypatch):
    """慢速 BMC 的成员请求必须有界并发，不能逐个串行等待。"""
    from xibmc import config

    class _SlowAdapter(RedfishAdapter):
        def __init__(self):
            super().__init__({"host": "192.0.2.1", "vendor": "inspur"})
            self.active = 0
            self.max_active = 0

        async def _get(self, path):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await asyncio.sleep(0.02)
                return {"Id": path}
            finally:
                self.active -= 1

    monkeypatch.setattr(config, "INVENTORY_CONCURRENCY", 3)
    adapter = _SlowAdapter()
    docs = asyncio.run(adapter._get_members([f"/item/{index}" for index in range(12)]))
    assert all(docs)
    assert [doc["Id"] for doc in docs] == [f"/item/{index}" for index in range(12)]
    assert adapter.max_active == 3


def test_inspur_bmc_oem_hardware_fields():
    """浪潮 Oem.BMC 的主板、Rank 和槽位必须进入统一硬件数据。"""
    class _InspurFake(InspurAdapter):
        def __init__(self):
            super().__init__({"host": "192.0.2.25", "vendor": "inspur"})
            self.docs = {
                "/redfish/v1/Systems/1": {
                    "Processors": {"@odata.id": "/redfish/v1/Systems/1/Processors"},
                    "Memory": {"@odata.id": "/redfish/v1/Systems/1/Memory"},
                    "MemorySummary": {"TotalSystemMemoryGiB": 32},
                },
                "/redfish/v1/Systems/1/Memory": {
                    "Members": [{"@odata.id": "/redfish/v1/Systems/1/Memory/1"}],
                },
                "/redfish/v1/Systems/1/Memory/1": {
                    "Name": "CPU0_DIMMA0", "CapacityMiB": 32768,
                    "MemoryDeviceType": "DDR4", "Manufacturer": "Micron",
                    "Oem": {"BMC": {"Rank": "2Rx8"}},
                },
                "/redfish/v1/Chassis/1": {
                    "Oem": {"BMC": {
                        "DeviceMaxNum": {"MemoryNum": 32, "DiskNum": 4},
                        "Mainboard": {
                            "BoardName": "CS5280H2", "SerialNumber": "MB-SN",
                            "Manufacturer": "Inspur", "BoardPartNum": "MB-PN",
                        },
                    }},
                },
            }

        async def _system_doc(self):
            return self.docs["/redfish/v1/Systems/1"]

        async def _chassis_id(self):
            return "/redfish/v1/Chassis/1"

        async def _get(self, path):
            value = self.docs.get(path)
            if value is None:
                raise KeyError(path)
            return value

    adapter = _InspurFake()
    inventory = asyncio.run(adapter.get_inventory())
    assert inventory["dimms"][0]["rank"] == "2Rx8"
    assert inventory["dimms"][0]["installed"] is True
    assert inventory["memory"]["installed_dimm_count"] == 1
    assert inventory["slots"]["memory"] == 32
    assert inventory["motherboards"][0]["serial"] == "MB-SN"
    assert any("未通过 Redfish 返回硬盘成员" in warning for warning in inventory["warnings"])


# --------------------------- 假 Redfish 文档 ---------------------------

_ROOT = {
    "Systems": {"@odata.id": "/redfish/v1/Systems"},
    "Managers": {"@odata.id": "/redfish/v1/Managers"},
    "Chassis": {"@odata.id": "/redfish/v1/Chassis"},
    "UpdateService": {"@odata.id": "/redfish/v1/UpdateService"},
}

_SYSTEM = {
    "Id": "1",
    "Model": "2288H V5",
    "Manufacturer": "Huawei",
    "SerialNumber": "SN001",
    "HostName": "node01.local",
    "UUID": "uuid-001",
    "PartNumber": "02311ABC",
    "PowerState": "On",
    "BiosVersion": "0.30",
    "MemorySummary": {"TotalSystemMemoryGiB": 256, "Status": {"Health": "OK"}},
    "ProcessorSummary": {"Count": 2, "Model": "Intel Xeon Gold 6248R"},
    "Processors": {"@odata.id": "/redfish/v1/Systems/1/Processors"},
    "Memory": {"@odata.id": "/redfish/v1/Systems/1/Memory"},
    "Storage": {"@odata.id": "/redfish/v1/Systems/1/Storages"},
    "EthernetInterfaces": {"@odata.id": "/redfish/v1/Systems/1/EthernetInterfaces"},
}

DOCS: dict[str, dict[str, Any]] = {
    "/redfish/v1/": _ROOT,
    "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
    "/redfish/v1/Managers": {"Members": ["/redfish/v1/Managers/1"]},
    "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
    "/redfish/v1/Systems/1": _SYSTEM,
    "/redfish/v1/Managers/1": {"FirmwareVersion": "3.11"},
    "/redfish/v1/Chassis/1": {"Id": "1", "Oem": {"Huawei": {"DeviceMaxNum": {"PCIeNum": 8, "BackupBatteryUnitNum": 1}}}},
    "/redfish/v1/Systems/1/Processors": {"Members": ["/redfish/v1/Systems/1/Processors/1"]},
    "/redfish/v1/Systems/1/Processors/1": {
        "Id": "1", "Model": "Intel Xeon Gold 6248R",
        "TotalCores": 24, "TotalThreads": 48, "MaxSpeedMHz": 2600,
        "TotalEnabledCores": 24, "TotalEnabledThreads": 48,
        "ProcessorId": {"IdentificationRegisters": "CPU-ID-001"},
        "Oem": {"xFusion": {"SerialNumber": "CPU-SN-001", "PartNumber": "CPU-PN-001",
                             "L1CacheKiB": 128, "L2CacheKiB": 1024, "L3CacheKiB": 2048,
                             "OtherParameters": "64-bit Capable"}},
    },
    "/redfish/v1/Systems/1/Memory": {
        "Members": ["/redfish/v1/Systems/1/Memory/1"],
        "MemorySummary": {"TotalSystemMemoryGiB": 256, "Status": {"Health": "OK"}},
    },
    "/redfish/v1/Systems/1/Memory/1": {
        "Id": "1", "Name": "DIMM0", "CapacityMiB": 32768, "MemoryDeviceType": "DDR4",
        "OperatingSpeedMhz": 2933, "Manufacturer": "Hynix", "PartNumber": "HMA82G",
        "AllowedSpeedsMHz": [2933, 2666],
        "SerialNumber": "D0001", "Status": {"Health": "OK"},
    },
    "/redfish/v1/Systems/1/Storages": {
        "Members": ["/redfish/v1/Systems/1/Storages/1"],
    },
    "/redfish/v1/Systems/1/Storages/1": {
        "Id": "1", "Name": "RAID Controller 0",
        "StorageControllers": [{"Model": "MR1000", "FirmwareVersion": "5.0",
                                "SerialNumber": "RAID-SN-001", "PartNumber": "RAID-PN-001",
                                "Manufacturer": "Broadcom",
                                "Oem": {"xFusion": {"SupportedRAIDLevels": ["RAID0", "RAID1"],
                                                     "Mode": "RAID", "SASAddress": "0x1234",
                                                     "CopyBackState": True, "JBODState": True}}}],
        "Volumes": {"@odata.id": "/redfish/v1/Systems/1/Storages/1/Volumes"},
        "Drives": ["/redfish/v1/Systems/1/Storages/1/Drives/1"],
    },
    "/redfish/v1/Systems/1/Storages/1/Volumes": {
        "Members": ["/redfish/v1/Systems/1/Storages/1/Volumes/1"],
    },
    "/redfish/v1/Systems/1/Storages/1/Volumes/1": {
        "Id": "1", "Name": "LD0", "RAIDType": "RAID1", "VolumeType": "RawDeviceMap",
        "CapacityBytes": 960 * 1024 ** 3, "OptimumIOSizeBytes": 64 * 1024,
        "ReadCachePolicy": "ReadAhead", "WriteCachePolicy": "WriteBack",
        "Links": {"Drives": ["/redfish/v1/Systems/1/Storages/1/Drives/1"]},
        "Status": {"Health": "OK", "State": "Enabled"},
    },
    "/redfish/v1/Systems/1/Storages/1/Drives/1": {
        "Id": "1", "Name": "Disk 0", "Model": "MOCK SSD 960G",
        "CapacityBytes": 960 * 1024 ** 3, "MediaType": "SSD", "Protocol": "SAS",
        "SerialNumber": "DISK-SN-001", "PartNumber": "DISK-PN-001",
        "Oem": {"Huawei": {"DriveID": 0, "FirmwareStatus": "UnconfiguredGood",
                            "TemperatureCelsius": 35, "SlotNumber": 0,
                            "RebuildState": "Idle", "PatrolState": "Stopped"}},
        "Status": {"Health": "OK"},
    },
    "/redfish/v1/Systems/1/EthernetInterfaces": {
        "Members": ["/redfish/v1/Systems/1/EthernetInterfaces/1"],
    },
    "/redfish/v1/Systems/1/EthernetInterfaces/1": {
        "Id": "1", "Name": "NIC0", "PermanentMACAddress": "00:1B:21:00:00:01",
        "SpeedMbps": 10000, "LinkStatus": "LinkUp", "InterfaceEnabled": True,
        "SerialNumber": "NIC-SN-001", "PartNumber": "NIC-PN-001",
        "Status": {"Health": "OK"},
    },
    "/redfish/v1/UpdateService/FirmwareInventory": {
        "Members": ["/redfish/v1/UpdateService/FirmwareInventory/BMC",
                    "/redfish/v1/UpdateService/FirmwareInventory/BIOS",
                    "/redfish/v1/UpdateService/FirmwareInventory/Empty"],
    },
    "/redfish/v1/UpdateService/FirmwareInventory/BMC": {
        "Id": "BMC", "Name": "BMC Firmware", "Version": "3.11", "Updateable": True,
        "ReleaseDate": "2026-01-01", "Status": {"Health": "OK"},
    },
    "/redfish/v1/UpdateService/FirmwareInventory/BIOS": {
        "Id": "BIOS", "Name": "BIOS", "Version": "0.30",
        "Status": {"Health": "OK"},
    },
    # 既无版本也无名称的占位成员：应被过滤掉
    "/redfish/v1/UpdateService/FirmwareInventory/Empty": {"Id": "Empty"},
    "/redfish/v1/Chassis/1/Power": {
        "PowerSupplies": [{
            "Name": "PSU1", "Model": "PS-800", "PowerCapacityWatts": 800,
            "LastPowerOutputWatts": 120, "LineInputVoltage": 220,
            "SerialNumber": "PSU-SN-001", "PartNumber": "PSU-PN-001",
            "PowerSupplyType": "AC", "MemberId": "1",
            "Oem": {"Huawei": {
                "SlotNumber": 1, "PowerInputWatts": 150, "PowerOutputWatts": 120,
                "OutputVoltage": 12, "InputAmperage": 0.7, "OutputAmperage": 10,
            }},
            "Status": {"Health": "OK"},
        }],
    },
    "/redfish/v1/Chassis/1/Thermal": {
        "Temperatures": [
            {"Name": "CPU0 Temp", "ReadingCelsius": 42, "Status": {"Health": "OK"}},
            {"Name": "Inlet Temp", "ReadingCelsius": 25, "Status": {"Health": "OK"}},
        ],
        "Fans": [
            {"Name": "FAN1", "Reading": 7200, "ReadingUnits": "RPM",
             "Status": {"Health": "OK"}},
            # 读数为 0 是合法值（风扇停转），不能因为 0 被判成"没有读数"
            {"Name": "FAN3", "Reading": 0, "ReadingUnits": "RPM",
             "Status": {"Health": "Warning"}},
        ],
    },
    "/redfish/v1/Chassis/1/Drives": {"Members": []},
    "/redfish/v1/Chassis/1/PCIeDevices": {
        "Members": ["/redfish/v1/Chassis/1/PCIeDevices/1"],
    },
    "/redfish/v1/Chassis/1/PCIeDevices/1": {
        "Id": "1", "Name": "X710 10GE", "Model": "X710", "Manufacturer": "Intel",
        "SerialNumber": "PCI-SN-001", "PartNumber": "PCI-PN-001",
        "Description": "X710 10GbE Network Adapter",
        "PCIeInterface": {"LanesInUse": 8, "Maxlanes": 8},
        "Oem": {"xFusion": {"ProductName": "X710-Card", "PCBVersion": "B",
                             "RootBDF": "0000:01:00.0", "SlotNumber": 1,
                             "AssociatedResource": "CPU0", "BomNumber": "BOM-001",
                             "ManufacturerID": "0x8086", "DeviceID": "0x10f5",
                             "SubsystemVendorID": "0x0001", "SubsystemDeviceID": "0x0002"}},
        "DeviceType": "PCIe", "Status": {"Health": "OK"},
    },
}


class _FakeRedfish(RedfishAdapter):
    """按 DOCS 字典应答的假适配器：不发真实网络请求。"""

    async def _get(self, path: str) -> dict[str, Any]:
        if path not in DOCS:
            raise KeyError(path)
        return DOCS[path]


def _adapter() -> _FakeRedfish:
    return _FakeRedfish({"host": "192.168.1.10", "vendor": "huawei",
                         "username": "admin"}, "pw")


# --------------------------- get_info ---------------------------

async def test_get_info_collects_full_hardware_fields():
    ad = _adapter()
    await ad.connect()
    info = await ad.get_info()
    assert info["model"] == "2288H V5"
    assert info["serial"] == "SN001"
    assert info["manufacturer"] == "Huawei"
    assert info["bios_version"] == "0.30"
    # BMC 固件版本必须同时给出 bmc_version 与 bmc_firmware 两个名字：
    # 扫描摘要与"设备详情"读的是后者，只给一个必然有一边取不到
    assert info["bmc_version"] == "3.11"
    assert info["bmc_firmware"] == "3.11"
    assert info["hostname"] == "node01.local"
    assert info["uuid"] == "uuid-001"
    assert info["part_number"] == "02311ABC"
    assert info["total_memory_gb"] == 256
    assert info["processor_count"] == 2
    await ad.close()


async def test_get_info_normalizes_na_placeholders():
    """老固件用 "NA" 表示未实现，不能当成真实版本号透出去。"""
    doc = dict(_SYSTEM)
    doc["BiosVersion"] = "NA"
    doc["SerialNumber"] = "N/A"
    doc["HostName"] = ""
    DOCS["/redfish/v1/Systems/1"] = doc
    DOCS["/redfish/v1/Managers/1"] = {"FirmwareVersion": "NA"}
    try:
        ad = _adapter()
        await ad.connect()
        info = await ad.get_info()
        assert info["bios_version"] is None
        assert info["serial"] is None
        assert info["hostname"] is None
        assert info["bmc_version"] is None
        assert info["bmc_firmware"] is None
        await ad.close()
    finally:
        DOCS["/redfish/v1/Systems/1"] = _SYSTEM
        DOCS["/redfish/v1/Managers/1"] = {"FirmwareVersion": "3.11"}


async def test_get_info_memory_mib_fallback():
    """只给 TotalSystemMemoryMiB 的机型要换算成 GB。"""
    doc = dict(_SYSTEM)
    doc["MemorySummary"] = {"TotalSystemMemoryMiB": 262144}
    DOCS["/redfish/v1/Systems/1"] = doc
    try:
        ad = _adapter()
        await ad.connect()
        info = await ad.get_info()
        assert info["total_memory_gb"] == 256
        await ad.close()
    finally:
        DOCS["/redfish/v1/Systems/1"] = _SYSTEM


# --------------------------- get_inventory ---------------------------

async def test_get_inventory_collects_firmware_list():
    ad = _adapter()
    await ad.connect()
    inv = await ad.get_inventory()
    fw = {f["name"]: f["version"] for f in inv["firmware"]}
    assert fw["BMC Firmware"] == "3.11"
    assert fw["BIOS"] == "0.30"
    # 既无版本又无名称的占位成员要过滤掉
    assert "Empty" not in fw
    assert len(inv["firmware"]) == 2
    await ad.close()


async def test_get_inventory_firmware_collection_absent_is_quiet():
    """没有 FirmwareInventory 的机型不报错，firmware 为空列表。"""
    saved = DOCS.pop("/redfish/v1/UpdateService/FirmwareInventory")
    try:
        ad = _adapter()
        await ad.connect()
        inv = await ad.get_inventory()
        assert inv["firmware"] == []
        await ad.close()
    finally:
        DOCS["/redfish/v1/UpdateService/FirmwareInventory"] = saved


async def test_get_inventory_memory_total_falls_back_to_dimms():
    """Summary 没给总量时用逐条 DIMM 累加，内存行不能空着。"""
    doc = dict(_SYSTEM)
    doc["MemorySummary"] = {}
    mem = dict(DOCS["/redfish/v1/Systems/1/Memory"])
    mem["MemorySummary"] = {}
    DOCS["/redfish/v1/Systems/1"] = doc
    DOCS["/redfish/v1/Systems/1/Memory"] = mem
    try:
        ad = _adapter()
        await ad.connect()
        inv = await ad.get_inventory()
        # 1 条 32GiB DIMM
        assert inv["memory"]["total_gb"] == 32
        assert inv["memory"]["dimm_count"] == 1
        await ad.close()
    finally:
        DOCS["/redfish/v1/Systems/1"] = _SYSTEM
        DOCS["/redfish/v1/Systems/1/Memory"] = mem


async def test_get_inventory_warns_why_partitions_are_empty():
    """采集不到的分区必须留痕，否则无法区分"没采到"与"设备没有"。"""
    saved = DOCS.pop("/redfish/v1/Systems/1/EthernetInterfaces")
    saved_nic = DOCS.pop("/redfish/v1/Systems/1/EthernetInterfaces/1")
    try:
        ad = _adapter()
        await ad.connect()
        inv = await ad.get_inventory()
        assert inv["nics"] == []
        assert any("网卡资源不可用" in w for w in inv["warnings"])
        await ad.close()
    finally:
        DOCS["/redfish/v1/Systems/1/EthernetInterfaces"] = saved
        DOCS["/redfish/v1/Systems/1/EthernetInterfaces/1"] = saved_nic


async def test_get_inventory_warns_when_no_drives_found():
    """主路径与回退都没读到盘时要留痕（本 fixture 默认有盘，先抹掉）。"""
    saved = DOCS.pop("/redfish/v1/Systems/1/Storages")
    saved_drive = DOCS.pop("/redfish/v1/Systems/1/Storages/1")
    saved_d1 = DOCS.pop("/redfish/v1/Systems/1/Storages/1/Drives/1")
    try:
        ad = _adapter()
        await ad.connect()
        inv = await ad.get_inventory()
        assert inv["drives"] == []
        assert any("未采集到硬盘" in w for w in inv["warnings"])
        await ad.close()
    finally:
        DOCS["/redfish/v1/Systems/1/Storages"] = saved
        DOCS["/redfish/v1/Systems/1/Storages/1"] = saved_drive
        DOCS["/redfish/v1/Systems/1/Storages/1/Drives/1"] = saved_d1


async def test_get_inventory_warns_cpu_count_mismatch():
    """读到的 CPU 颗数与摘要声明不符时要提示，避免核数偏小还看不出原因。"""
    doc = dict(_SYSTEM)
    doc["ProcessorSummary"] = {"Count": 2}
    DOCS["/redfish/v1/Systems/1"] = doc
    try:
        ad = _adapter()
        await ad.connect()
        inv = await ad.get_inventory()
        assert inv["cpu"]["count"] == 1
        assert any("CPU 明细不全" in w for w in inv["warnings"])
        await ad.close()
    finally:
        DOCS["/redfish/v1/Systems/1"] = _SYSTEM


async def test_get_inventory_collects_drives_controllers_pci_psu():
    ad = _adapter()
    await ad.connect()
    inv = await ad.get_inventory()
    assert [d["name"] for d in inv["drives"]] == ["Disk 0"]
    assert inv["drives"][0]["capacity_gb"] == 960
    assert inv["controllers"][0]["model"] == "MR1000"
    assert inv["controllers"][0]["serial"] == "RAID-SN-001"
    assert inv["controllers"][0]["copyback"] is True
    assert [p["name"] for p in inv["pci_devices"]] == ["X710 10GE"]
    assert inv["psus"][0]["capacity_w"] == 800
    assert inv["processors"][0]["serial"] == "CPU-SN-001"
    assert inv["processors"][0]["processor_id"] == "CPU-ID-001"
    assert inv["drives"][0]["serial"] == "DISK-SN-001"
    assert inv["volumes"][0]["name"] == "LD0"
    assert inv["volumes"][0]["raid_type"] == "RAID1"
    assert inv["volumes"][0]["member_count"] == 1
    assert inv["nics"][0]["serial"] == "NIC-SN-001"
    assert inv["psus"][0]["serial"] == "PSU-SN-001"
    assert inv["psus"][0]["slot_number"] == 1
    assert inv["psus"][0]["input_power_w"] == 150
    assert inv["psus"][0]["output_power_w"] == 120
    assert inv["psus"][0]["output_v"] == 12
    assert inv["dimms"][0]["capacity_mb"] == 32768
    assert inv["dimms"][0]["configured_speed_mts"] == 2933
    assert inv["dimms"][0]["max_speed_mts"] == 2933
    assert inv["pci_devices"][0]["bus"] == "0000:01:00.0"
    assert inv["pci_devices"][0]["lanes_in_use"] == 8
    assert inv["pci_devices"][0]["manufacturer_id"] == "0x8086"
    assert inv["pci_devices"][0]["device_id"] == "0x10f5"
    assert inv["pci_devices"][0]["subsystem_vendor_id"] == "0x0001"
    assert inv["pci_devices"][0]["subsystem_device_id"] == "0x0002"
    assert inv["slots"]["pcie"] == 8
    assert inv["slots"]["bbu"] == 1
    await ad.close()


async def test_get_inventory_includes_chassis_nvme_drives():
    """NVMe 常挂在机箱而非 RAID 控制器下，不能因为控制器有盘就跳过。"""
    nvme_path = "/redfish/v1/Chassis/1/Drives/NVMeDisk8"
    saved_chassis = DOCS.get("/redfish/v1/Chassis/1")
    saved_collection = DOCS["/redfish/v1/Chassis/1/Drives"]
    DOCS["/redfish/v1/Chassis/1"] = {
        "Links": {"Drives": [{"@odata.id": nvme_path}]},
    }
    DOCS["/redfish/v1/Chassis/1/Drives"] = {"Members": []}
    DOCS[nvme_path] = {
        "Name": "Disk8",
        "Model": "HWE6AP443T8L00LN",
        "CapacityBytes": 3840755630080,
        "Protocol": "PCIe",
        "MediaType": "SSD",
        "CapableSpeedGbs": 64,
        "SerialNumber": "NVME-SN-008",
        "Oem": {"Huawei": {
            "NVMeSmartInformation": {"MediaErrorCount": 0},
            "AssociatedResource": "PCIeSwitch", "BootEnable": False,
        }},
    }
    try:
        ad = _adapter()
        await ad.connect()
        inv = await ad.get_inventory()
        nvme = next(d for d in inv["drives"] if d["path"] == nvme_path)
        assert len(inv["drives"]) == 2
        assert nvme["capacity_gb"] == 3576.982
        assert nvme["capable_speed_gbs"] == 64
        assert nvme["nvme_media_error_count"] == 0
        assert nvme["serial"] == "NVME-SN-008"
        assert nvme["associated_resource"] == "PCIeSwitch"
        assert nvme["boot_enable"] is False
        await ad.close()
    finally:
        DOCS.pop(nvme_path)
        DOCS["/redfish/v1/Chassis/1/Drives"] = saved_collection
        if saved_chassis is None:
            DOCS.pop("/redfish/v1/Chassis/1", None)
        else:
            DOCS["/redfish/v1/Chassis/1"] = saved_chassis


def test_generic_controller_maps_oem_details():
    controller = _FakeRedfish._map_controller(
        {
            "Name": "RAID Card1 Controller",
            "Oem": {"Huawei": {
                "Type": "SAS3908", "Mode": "RAID", "SASAddress": "534737970e0077330",
                "MemorySizeMiB": 4096, "ConfigurationVersion": "5.3300.00-0827",
                "SupportedRAIDLevels": ["RAID0", "RAID1", "RAID5"],
            }},
        },
        [{"Name": "RAID Card1 Controller", "Manufacturer": "Broadcom"}],
    )
    assert controller["device_model"] == "SAS3908"
    assert controller["controller_type"] == "SAS3908"
    assert controller["memory_size_mib"] == 4096
    assert controller["configuration_version"] == "5.3300.00-0827"
    assert controller["sas_address"] == "534737970e0077330"


def test_generic_volume_reads_oem_raid_level():
    volume = _FakeRedfish._map_volume({
        "Name": "LD0",
        "Oem": {"Huawei": {"VolumeRaidLevel": "RAID10"}},
    }, "/redfish/v1/Systems/1/Storages/1/Volumes/1")
    assert volume["raid_type"] == "RAID10"


def test_board_product_name_searches_all_oem_namespaces():
    from xibmc.adapters.redfish import _board_product_name

    assert _board_product_name({
        "Oem": {
            "BMC": {"Unrelated": True},
            "Huawei": {"CardModel": "XC470C-M-8i 4G"},
        },
    }) == "XC470C-M-8i 4G"
    assert _board_product_name({"CardModel": "XC470C-M-8i 4G"}) == "XC470C-M-8i 4G"


async def test_raid_board_product_name_falls_back_to_part_number():
    board_path = "/redfish/v1/Chassis/1/Boards/raid"
    saved_chassis = DOCS.get("/redfish/v1/Chassis/1")
    saved_boards = DOCS.get("/redfish/v1/Chassis/1/Boards")
    DOCS["/redfish/v1/Chassis/1"] = {"Oem": {"Huawei": {"Boards": {"@odata.id": "/redfish/v1/Chassis/1/Boards"}}}}
    DOCS["/redfish/v1/Chassis/1/Boards"] = {"Members": [board_path]}
    DOCS[board_path] = {
        "Id": "raid", "DeviceType": "RAIDCard", "Description": "SAS3908",
        "PartNumber": "0302Y201",
    }
    inv = {"controllers": [], "boards": [], "motherboards": [], "nics": [], "pci_devices": []}
    try:
        await _adapter()._collect_boards(inv)
        assert inv["boards"][0]["product_name"] == "XC470C-M-8i 4G"
        assert inv["boards"][0]["model"] == "XC470C-M-8i 4G"
        assert inv["boards"][0]["device_model"] == "SAS3908"
    finally:
        DOCS.pop(board_path)
        if saved_chassis is None:
            DOCS.pop("/redfish/v1/Chassis/1", None)
        else:
            DOCS["/redfish/v1/Chassis/1"] = saved_chassis
        if saved_boards is None:
            DOCS.pop("/redfish/v1/Chassis/1/Boards", None)
        else:
            DOCS["/redfish/v1/Chassis/1/Boards"] = saved_boards


async def test_boards_fill_generic_raid_identity():
    board_path = "/redfish/v1/Chassis/1/Boards/raid"
    saved_chassis = DOCS.get("/redfish/v1/Chassis/1")
    saved_boards = DOCS.get("/redfish/v1/Chassis/1/Boards")
    DOCS["/redfish/v1/Chassis/1"] = {
        "Oem": {"Huawei": {"Boards": {"@odata.id": "/redfish/v1/Chassis/1/Boards"}}},
    }
    DOCS["/redfish/v1/Chassis/1/Boards"] = {"Members": [board_path]}
    DOCS[board_path] = {
        "@odata.id": board_path, "Id": "raid", "Name": "mainboardRAIDCard1",
        "DeviceType": "RAIDCard", "Description": "SAS3908",
        "ProductName": "XC470C-M-8i 4G",
        "Manufacturer": "XFUSION", "SerialNumber": "RAID-BOARD-SN",
        "PartNumber": "0302Y201", "PCBVersion": ".A",
        "Location": "mainboard", "PositionId": "U100",
    }
    inv = {
        "controllers": [{
            "name": "RAID Card1 Controller", "board_path": board_path,
            "device_model": None, "memory_size_mib": 4096,
        }],
        "boards": [], "motherboards": [], "nics": [], "pci_devices": [],
    }
    try:
        await _adapter()._collect_boards(inv)
        controller = inv["controllers"][0]
        assert controller["model"] == "SAS3908"
        assert controller["name"] == "SAS3908 4GB"
        assert controller["serial"] == "RAID-BOARD-SN"
        assert controller["part_number"] == "0302Y201"
        assert len(inv["pci_devices"]) == 1
        assert inv["pci_devices"][0]["device_model"] == "SAS3908"
        assert inv["pci_devices"][0]["controller_name"] == "SAS3908 4GB"
        assert inv["pci_devices"][0]["name"] == "mainboardRAIDCard1"
        assert inv["pci_devices"][0]["model"] == "XC470C-M-8i 4G"
        assert inv["boards"][0]["position"] == "mainboard"
        assert inv["boards"][0]["slot_number"] == "U100"
        assert inv["boards"][0]["raw"]["Description"] == "SAS3908"
    finally:
        DOCS.pop(board_path)
        if saved_chassis is None:
            DOCS.pop("/redfish/v1/Chassis/1", None)
        else:
            DOCS["/redfish/v1/Chassis/1"] = saved_chassis
        if saved_boards is None:
            DOCS.pop("/redfish/v1/Chassis/1/Boards", None)
        else:
            DOCS["/redfish/v1/Chassis/1/Boards"] = saved_boards


async def test_controller_bbu_absence_is_reported():
    inv = {
        "bbus": [],
        "controllers": [{"name": "SAS3908 4GB", "bbu_name": "", "bbu_state": "Absent"}],
    }
    await _adapter()._collect_bbus(inv)
    assert inv["bbus"][0]["name"] == "--"
    assert inv["bbus"][0]["state"] == "Absent"


async def test_bmc_config_collects_network_and_credentials():
    manager_path = "/redfish/v1/Managers/1"
    eth_path = f"{manager_path}/EthernetInterfaces"
    nic_path = f"{eth_path}/1"
    saved_manager = DOCS[manager_path]
    saved_eth = DOCS.get(eth_path)
    saved_nic = DOCS.get(nic_path)
    DOCS[manager_path] = {
        "ManagerType": "BMC", "FirmwareVersion": "3.11",
        "EthernetInterfaces": {"@odata.id": eth_path},
    }
    DOCS[eth_path] = {"Members": [nic_path]}
    DOCS[nic_path] = {
        "Id": "1", "Name": "BMC NIC", "PermanentMACAddress": "00:11:22:33:44:55",
        "IPv4Addresses": [{"Address": "192.0.2.10", "SubnetMask": "255.255.255.0", "Gateway": "192.0.2.1"}],
    }
    inv = {"bmc_config": {}, "controllers": []}
    try:
        await _adapter()._collect_bmc_config(inv)
        assert inv["bmc_config"]["ipv4_address"] == "192.0.2.10"
        assert inv["bmc_config"]["network_interfaces"][0]["mac"] == "00:11:22:33:44:55"
        assert inv["bmc_config"]["username"] == "admin"
        assert inv["bmc_config"]["password"] == "pw"
    finally:
        DOCS[manager_path] = saved_manager
        if saved_eth is None:
            DOCS.pop(eth_path, None)
        else:
            DOCS[eth_path] = saved_eth
        if saved_nic is None:
            DOCS.pop(nic_path, None)
        else:
            DOCS[nic_path] = saved_nic


async def test_bbu_member_data_is_preferred_over_controller_fallback():
    bbu_path = "/redfish/v1/Chassis/1/BackupBatteryUnits/1"
    saved_chassis = DOCS.get("/redfish/v1/Chassis/1")
    saved_collection = DOCS.get("/redfish/v1/Chassis/1/BackupBatteryUnits")
    DOCS["/redfish/v1/Chassis/1"] = {
        "Oem": {"Huawei": {"BackupBatteryUnits": {"@odata.id": "/redfish/v1/Chassis/1/BackupBatteryUnits"}}},
    }
    DOCS["/redfish/v1/Chassis/1/BackupBatteryUnits"] = {"Members": [bbu_path]}
    DOCS[bbu_path] = {
        "Id": "1", "Name": "BBU1", "Model": "BBU-MODEL",
        "SerialNumber": "BBU-SN", "RatedCapacity": "96Wh",
        "Status": {"State": "Enabled", "Health": "OK"},
        "Oem": {"Huawei": {"RemainingCapacity": "80%", "TemperatureCelsius": 25}},
    }
    inv = {"bbus": [], "controllers": [{"bbu_name": "", "bbu_state": "Absent"}]}
    try:
        await _adapter()._collect_bbus(inv)
        assert len(inv["bbus"]) == 1
        assert inv["bbus"][0]["name"] == "BBU1"
        assert inv["bbus"][0]["serial"] == "BBU-SN"
        assert inv["bbus"][0]["remaining_capacity"] == "80%"
        assert inv["bbus"][0]["temperature_celsius"] == 25
    finally:
        DOCS.pop(bbu_path)
        if saved_collection is None:
            DOCS.pop("/redfish/v1/Chassis/1/BackupBatteryUnits", None)
        else:
            DOCS["/redfish/v1/Chassis/1/BackupBatteryUnits"] = saved_collection
        DOCS["/redfish/v1/Chassis/1"] = saved_chassis


async def test_board_oem_product_name_is_used_for_raid_display():
    board_path = "/redfish/v1/Chassis/1/Boards/raid"
    saved_chassis = DOCS.get("/redfish/v1/Chassis/1")
    saved_boards = DOCS.get("/redfish/v1/Chassis/1/Boards")
    DOCS["/redfish/v1/Chassis/1"] = {"Oem": {"Huawei": {"Boards": {"@odata.id": "/redfish/v1/Chassis/1/Boards"}}}}
    DOCS["/redfish/v1/Chassis/1/Boards"] = {"Members": [board_path]}
    DOCS[board_path] = {
        "Id": "raid", "DeviceType": "RAIDCard", "Description": "SAS3908",
        "Oem": {"Huawei": {"CardModel": "XC470C-M-8i 4G"}},
    }
    inv = {"controllers": [], "boards": [], "motherboards": [], "nics": [], "pci_devices": []}
    try:
        await _adapter()._collect_boards(inv)
        assert inv["boards"][0]["product_name"] == "XC470C-M-8i 4G"
        assert inv["boards"][0]["model"] == "XC470C-M-8i 4G"
        assert inv["boards"][0]["device_model"] == "SAS3908"
    finally:
        DOCS.pop(board_path)
        if saved_chassis is None:
            DOCS.pop("/redfish/v1/Chassis/1", None)
        else:
            DOCS["/redfish/v1/Chassis/1"] = saved_chassis
        if saved_boards is None:
            DOCS.pop("/redfish/v1/Chassis/1/Boards", None)
        else:
            DOCS["/redfish/v1/Chassis/1/Boards"] = saved_boards


async def test_cpu_board_slot_uses_card_number():
    board_path = "/redfish/v1/Chassis/1/Boards/cpu"
    saved_chassis = DOCS.get("/redfish/v1/Chassis/1")
    saved_boards = DOCS.get("/redfish/v1/Chassis/1/Boards")
    DOCS["/redfish/v1/Chassis/1"] = {"Oem": {"Huawei": {"Boards": {"@odata.id": "/redfish/v1/Chassis/1/Boards"}}}}
    DOCS["/redfish/v1/Chassis/1/Boards"] = {"Members": [board_path]}
    DOCS[board_path] = {
        "Id": "cpu", "DeviceType": "CPUBoard", "CardNo": 1,
        "PositionId": "U6288", "BoardName": "BC82AMDV",
    }
    inv = {"controllers": [], "boards": [], "motherboards": [], "nics": [], "pci_devices": []}
    try:
        await _adapter()._collect_boards(inv)
        assert inv["boards"][0]["slot_number"] == 1
        assert inv["boards"][0]["position_id"] == "U6288"
    finally:
        DOCS.pop(board_path)
        if saved_chassis is None:
            DOCS.pop("/redfish/v1/Chassis/1", None)
        else:
            DOCS["/redfish/v1/Chassis/1"] = saved_chassis
        if saved_boards is None:
            DOCS.pop("/redfish/v1/Chassis/1/Boards", None)
        else:
            DOCS["/redfish/v1/Chassis/1/Boards"] = saved_boards


def test_normalize_hardware_does_not_duplicate_board_raid_controller():
    from xibmc.hardware import normalize_hardware

    hardware = normalize_hardware({}, {
        "controllers": [{"name": "SAS3908 4GB", "serial": "RAID-SN"}],
        "pci_devices": [{"name": "mainboardRAIDCard1", "serial": "RAID-SN"}],
    })
    assert len(hardware["raid_controllers"]) == 1


def test_normalize_hardware_separates_gpu_and_uses_pci_raid_name():
    from xibmc.hardware import normalize_hardware

    hardware = normalize_hardware({}, {
        "processors": [{"name": "CPU0"}, {"name": "NVIDIA A100", "device_type": "GPU"}],
        "controllers": [{"name": "SAS3908 4GB", "serial": "RAID-SN"}],
        "pci_devices": [{
            "name": "mainboardRAIDCard1", "serial": "RAID-SN",
            "product_name": "XC470C-M-8i 4G",
        }],
    })
    assert len(hardware["processors"]) == 1
    assert hardware["gpus"][0]["name"] == "NVIDIA A100"
    assert hardware["raid_controllers"][0]["name"] == "XC470C-M-8i 4G"
    assert hardware["raid_controllers"][0]["controller_name"] == "SAS3908 4GB"


# --------------------------- deep：传感器归一 ---------------------------

def test_sensor_summary_reads_nested_redfish_shape():
    """Redfish 库存的 sensors 是 {temperatures, fans} 嵌套形态，要能归一。"""
    inv = {
        "sensors": {
            "temperatures": [
                {"name": "CPU0 Temp", "celsius": 42, "health": "OK"},
                {"name": "Inlet Temp", "celsius": 25, "health": "OK"},
            ],
            "fans": [
                {"name": "FAN1", "reading": 7200, "unit": "RPM", "health": "OK"},
                {"name": "FAN3", "reading": 0, "unit": "RPM", "health": "Warning"},
            ],
        }
    }
    out = deep._sensor_summary(inv)
    assert out["total"] == 4
    assert out["abnormal"] == 1
    item = out["abnormal_items"][0]
    assert item["name"] == "FAN3"
    assert item["reading"] == 0            # 0 是合法读数，不能丢
    assert item["status"] == "Warning"
    assert item["unit"] == "RPM"


def test_sensor_summary_reads_flat_list_shape():
    """扁平列表形态（其他适配器/夹具）也要认。"""
    out = deep._sensor_summary({"sensors": [
        {"name": "CPU0 Temp", "reading": 42, "status": "ok"},
        {"name": "Fan1", "reading": 0, "status": "critical"},
    ]})
    assert out["total"] == 2
    assert out["abnormal"] == 1
    assert out["abnormal_items"][0]["name"] == "Fan1"


def test_sensor_summary_empty_for_missing_sensors():
    assert deep._sensor_summary({}) == {}
    assert deep._sensor_summary({"sensors": {"temperatures": [], "fans": []}}) == {}
    assert deep._flatten_sensors(None) == []


def test_summarize_inventory_reports_sensor_and_firmware_counts():
    inv = {
        "cpu": {"count": 2, "model": "Xeon", "total_cores": 48, "total_threads": 96},
        "memory": {"total_gb": 256, "dimm_count": 8},
        "dimms": [{"capacity_gb": 32} for _ in range(8)],
        "drives": [{"capacity_gb": 960}, {"capacity_gb": 3726}],
        "nics": [{"name": "eth0"}],
        "psus": [{"name": "PSU1"}],
        "controllers": [{"name": "RAID0"}],
        "firmware": [{"name": "BMC", "version": "3.11"}, {"name": "BIOS", "version": "0.30"}],
        "sensors": {"temperatures": [{"name": "T", "celsius": 1, "health": "OK"}],
                    "fans": [{"name": "F", "reading": 1, "health": "Critical"}]},
    }
    out = deep._summarize_inventory(inv)
    assert out["cpu_count"] == 2
    assert out["memory_gb"] == 256
    assert out["dimm_count"] == 8
    assert out["disk_total_gb"] == 4686.0
    assert out["firmware_count"] == 2
    assert out["sensor_total"] == 2
    assert out["sensor_abnormal"] == 1
    assert out["firmware_summary"] == "BMC 3.11；BIOS 0.30"


def test_summarize_inventory_falls_back_to_dimm_total():
    """Summary 没给内存总量时，摘要里也要用 DIMM 累加值。"""
    out = deep._summarize_inventory({
        "memory": {},
        "dimms": [{"capacity_gb": 32}, {"capacity_gb": 16}],
    })
    assert out["memory_gb"] == 48
    assert out["dimm_count"] == 2


def test_summarize_inventory_tolerates_empty():
    assert deep._summarize_inventory({}) == {}
    assert deep._summarize_inventory(None) == {}


# --------------------------- deep_probe 端到端 ---------------------------

class _DeepFake(RedfishAdapter):
    """deep_probe 用的假适配器：直接复用 DOCS。"""

    async def _get(self, path: str) -> dict[str, Any]:
        if path not in DOCS:
            raise KeyError(path)
        return DOCS[path]


def _patch_deep(monkeypatch) -> None:
    monkeypatch.setattr("xibmc.registry.build",
                        lambda record, password="": _DeepFake(record, password))
    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("admin", "pw")])
    monkeypatch.setattr(deep.credentials, "remember", lambda *a, **k: None)


def test_deep_probe_surfaces_bmc_firmware_and_sensors(monkeypatch):
    """采集到的字段必须透到扫描结果的 config / status，不能只活在库存里。"""
    _patch_deep(monkeypatch)
    out = asyncio.run(deep.deep_probe("192.168.1.10", "huawei", 443))
    assert out["login"]["ok"] is True
    # BMC 固件：get_info 返回 bmc_version，摘要读 bmc_firmware
    assert out["config"]["bmc_firmware"] == "3.11"
    assert out["config"]["hostname"] == "node01.local"
    assert out["config"]["uuid"] == "uuid-001"
    assert out["config"]["part_number"] == "02311ABC"
    assert out["config"]["memory_gb"] == 256
    assert out["config"]["firmware_count"] == 2
    assert out["config"]["firmware_summary"] == "BMC Firmware 3.11；BIOS 0.30"
    assert out["status"]["hostname"] == "node01.local"
    assert out["status"]["sensors"]["total"] == 4
    assert out["status"]["sensors"]["abnormal"] == 1
    # 采集告警：本 fixture 只读到 1 颗 CPU 而摘要声明 2 颗，要说明原因
    assert any("CPU 明细不全" in w for w in out["warnings"])


def test_deep_probe_warnings_default_to_empty_list(monkeypatch):
    """没有告警时也要给空列表，前端不必判断键是否存在。"""
    _patch_deep(monkeypatch)
    monkeypatch.setattr(deep, "_fill_inventory_summary",
                        lambda adapter, out: asyncio.sleep(0))
    out = asyncio.run(deep.deep_probe("192.168.1.10", "huawei", 443))
    assert out["warnings"] == []


def test_xfusion_info_uses_oem_product_and_mainboard_serial():
    class _XfusionFake(XfusionAdapter):
        async def manager_path(self):
            return ""

        async def _chassis_id(self):
            return "/redfish/v1/Chassis/1"

        async def _get(self, path):
            return {
                "Oem": {"xFusion": {"Mainboard": {"SerialNumber": "MB-SN-001"}}}
            }

    adapter = _XfusionFake({"host": "192.168.10.5", "vendor": "xfusion"}, "")
    adapter._system_path = "/redfish/v1/Systems/1"
    adapter._system_cache = {
        "Name": "Computer System",
        "Manufacturer": "XFUSION",
        "Oem": {"xFusion": {"ProductName": "2288H V6", "SystemSerialNumber": None}},
    }
    info = asyncio.run(adapter.get_info())
    assert info["model"] == "2288H V6"
    assert info["serial"] == "MB-SN-001"


def test_xfusion_storage_maps_xfusion_oem_fields():
    adapter = XfusionAdapter({"host": "192.168.10.5", "vendor": "xfusion"}, "")
    drive = adapter._map_drive({
        "Name": "Disk0",
        "Oem": {"xFusion": {"DriveID": 0, "FirmwareStatus": "UnconfiguredGood",
                             "TemperatureCelsius": 35, "RebuildState": "Idle"}},
    }, "/redfish/v1/Chassis/1/Drives/Disk0")
    assert drive["firmware_status"] == "UnconfiguredGood"
    assert drive["temperature_celsius"] == 35
    volume = adapter._map_volume({
        "Name": "LD0",
        "Oem": {"xFusion": {"VolumeName": "LD0", "VolumeRaidLevel": "RAID1",
                             "CurrentWritePolicy": "WriteBack"}},
    }, "/redfish/v1/Systems/1/Storages/1/Volumes/1")
    assert volume["name"] == "LD0"
    assert volume["raid_type"] == "RAID1"
    assert volume["write_cache_policy"] == "WriteBack"


def test_product_info_collects_mainboard_and_uboot():
    class _ProductFake(RedfishAdapter):
        async def manager_path(self):
            return ""

        async def _chassis_id(self):
            return "/redfish/v1/Chassis/1"

        async def _get(self, path):
            docs = {
                "/redfish/v1/Chassis/1": {
                    "AssetTag": "ASSET-001",
                    "Oem": {"Huawei": {"Boards": {"@odata.id": "/redfish/v1/Chassis/1/Boards"}}},
                },
                "/redfish/v1/Chassis/1/Boards": {
                    "Members": ["/redfish/v1/Chassis/1/Boards/mainboard"],
                },
                "/redfish/v1/Chassis/1/Boards/mainboard": {
                    "Id": "mainboard", "DeviceType": "MainBoard",
                    "Manufacturer": "Huawei", "ProductName": "5104-00697",
                    "BoardName": "MB-001", "BoardId": "0x00a1",
                    "CPLDVersion": "2.09(U6076)", "SerialNumber": "MB-SN-001",
                    "PartNumber": "06411443", "PCBVersion": ".B",
                },
                "/redfish/v1/UpdateService/FirmwareInventory": {
                    "Members": ["/redfish/v1/UpdateService/FirmwareInventory/1",
                                "/redfish/v1/UpdateService/FirmwareInventory/2"],
                },
                "/redfish/v1/UpdateService/FirmwareInventory/1": {
                    "Name": "ActiveUboot", "Version": "20.5.20.0",
                },
                "/redfish/v1/UpdateService/FirmwareInventory/2": {
                    "Name": "BackupUboot", "Version": "19.5.20.0",
                },
            }
            return docs[path]

    adapter = _ProductFake({"host": "192.168.1.10", "vendor": "huawei"}, "")
    adapter._system_path = "/redfish/v1/Systems/1"
    adapter._system_cache = {
        "Model": "TaiShan 200 (Model 2280)(VE)",
        "Manufacturer": "Huawei",
        "SerialNumber": "2102314UJFN0S3100380",
        "PartNumber": "02314UJF",
        "BiosVersion": "7.44(U75)",
    }
    info = asyncio.run(adapter.get_info())
    assert info["product_name"] == "TaiShan 200 (Model 2280)(VE)"
    assert info["asset_tag"] == "ASSET-001"
    assert info["board_id"] == "0x00a1"
    assert info["mainboard_model"] == "5104-00697"
    assert info["mainboard_serial"] == "MB-SN-001"
    assert info["ibmc_main_uboot"] == "20.5.20.0"
    assert info["ibmc_backup_uboot"] == "19.5.20.0"


def test_huawei_oem_product_name_overrides_board_model():
    from xibmc.adapters.redfish import _system_product_name

    doc = {
        "Model": "Kunpeng Server Board S920S00",
        "Oem": {"Huawei": {
            "ProductName": "TaiShan 200 (Model 2280)",
            "ProductAlias": "VE",
        }},
    }
    assert _system_product_name(doc) == "TaiShan 200 (Model 2280)(VE)"


# --------------------------- mock 适配器（无真机自测） ---------------------------

async def test_mock_adapter_reports_full_hardware_profile():
    ad = MockAdapter({"host": "mock-host", "vendor": "mock", "username": "admin"}, "")
    await ad.connect()
    info = await ad.get_info()
    inv = await ad.get_inventory()
    assert info["hostname"] == "mock-server-x1.local"
    assert info["uuid"]
    assert info["total_memory_gb"] == 256
    assert info["processor_count"] == 2
    assert len(inv["firmware"]) == 4
    assert len(inv["dimms"]) == 8
    assert len(inv["psus"]) == 2
    assert len(inv["pci_devices"]) == 2
    assert inv["nics"][0]["mac"]
    # 留一条异常风扇：验证健康摘要能标出来
    assert deep._sensor_summary(inv)["abnormal"] == 1
    await ad.close()


# --------------------------- 接口层 ---------------------------

def test_identify_api_returns_new_state_fields():
    """/identify 要把新字段带出去（ServerState 少定义字段就会被 pydantic 丢掉）。"""
    from fastapi.testclient import TestClient

    from xibmc import storage
    from xibmc.api.app import create_app

    db = Path(__file__).resolve().parent / ".tmp-hardware-collection.db"
    old = storage.DB_PATH
    storage.DB_PATH = db
    storage.init_db()
    try:
        rec = storage.add_bmc({"name": "mock-hw", "host": "mock-host",
                               "vendor": "mock", "username": "admin"})
        client = TestClient(create_app())
        res = client.post(f"/api/bmcs/{rec['id']}/identify")
        assert res.status_code == 200, res.text
        body = res.json()
        state = body["state"]
        assert state["hostname"] == "mock-server-x1.local"
        assert state["uuid"]
        assert state["part_number"] == "02311ABC"
        assert state["total_memory_gb"] == 256
        assert state["processor_count"] == 2
        inv = body["inventory"]
        assert len(inv["firmware"]) == 4
        assert inv["memory"]["total_gb"] == 256
        assert inv["sensors"]["fans"]
        assert inv["warnings"] == []
    finally:
        storage.DB_PATH = old
        if db.exists():
            db.unlink()


def test_test_inventory_api_returns_firmware_and_sensors():
    """接口自测的库存采集要返回固件清单与传感器。"""
    from fastapi.testclient import TestClient

    from xibmc import storage
    from xibmc.api.app import create_app

    db = Path(__file__).resolve().parent / ".tmp-hardware-collection.db"
    old = storage.DB_PATH
    storage.DB_PATH = db
    storage.init_db()
    try:
        client = TestClient(create_app())
        res = client.post("/api/test/inventory", json={
            "host": "mock-host", "vendor": "mock", "username": "admin",
            "password": "x",
        })
        assert res.status_code == 200, res.text
        inv = res.json()["inventory"]
        assert {f["name"] for f in inv["firmware"]} >= {"BMC Firmware", "BIOS"}
        assert len(inv["sensors"]["fans"]) == 3
    finally:
        storage.DB_PATH = old
        if db.exists():
            db.unlink()


def test_server_state_accepts_new_hardware_fields():
    """ServerState 必须声明新字段，否则接口会静默丢弃。"""
    state = ServerState(hostname="h", uuid="u", part_number="p",
                        total_memory_gb=256, processor_count=2)
    assert state.hostname == "h"
    assert state.total_memory_gb == 256
    # 缺省值：老适配器不给这些键时不报错
    assert ServerState().hostname is None
