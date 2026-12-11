"""硬件详情 Excel 导出回归测试。"""

from __future__ import annotations

import asyncio
from io import BytesIO

from openpyxl import load_workbook

from xibmc import report
from xibmc.api.routes import reports


def _record() -> dict:
    return {
        "bmc_id": "bmc-1",
        "name": "node-1",
        "host": "192.0.2.10",
        "vendor": "generic",
        "ok": True,
        "info": {"model": "KunLun G5580", "serial": "SN-001"},
        "inventory": {
            "processors": [{"name": "CPU0"}, {"name": "NVIDIA A100", "device_type": "GPU"}],
            "gpus": [{"name": "NVIDIA A100", "device_type": "GPU", "serial": "GPU-SN"}],
            "psus": [{"name": "PSU1", "input_power_w": 168, "output_power_w": 146}],
            "controllers": [{"name": "SAS3908 4GB", "serial": "RAID-SN"}],
            "pci_devices": [{"name": "mainboardRAIDCard1", "serial": "RAID-SN", "product_name": "XC470C-M-8i 4G"}],
            "drives": [{
                "name": "Disk8", "model": "NVME-1", "capacity_gb": 3576.982,
                "protocol": "PCIe", "capable_speed_gbs": 64,
                "associated_resource": "PCIeSwitch",
            }],
            "boards": [{
                "name": "mainboardRAIDCard1", "product_name": "XC470C-M-8i 4G",
                "device_type": "RAIDCard", "device_model": "SAS3908",
                "raw": {"ProductName": "XC470C-M-8i 4G"},
            }],
            "sensors": {"temperatures": [{"name": "CPU1", "celsius": 42, "health": "OK"}]},
            "slots": {"cpu": 2, "memory": 32},
            "bmc_config": {
                "host": "192.0.2.10", "username": "admin", "password": "pw",
                "ipv4_address": "192.0.2.10",
                "network_interfaces": [{
                    "name": "BMC NIC", "mac": "00:11:22:33:44:55",
                    "ipv4_addresses": [{"Address": "192.0.2.10", "SubnetMask": "255.255.255.0", "Gateway": "192.0.2.1"}],
                }],
            },
        },
    }


def test_hardware_detail_filename_uses_model_and_serial():
    assert report.hardware_detail_filename(_record()) == "KunLun_G5580_SN-001.xlsx"


def test_hardware_detail_workbook_contains_all_sections():
    workbook = load_workbook(BytesIO(report.hardware_detail_workbook_bytes(_record())))
    assert "硬件详情" in workbook.sheetnames
    assert "硬盘明细" in workbook.sheetnames
    assert "板卡明细" in workbook.sheetnames
    assert "传感器明细" in workbook.sheetnames
    assert "槽位信息" in workbook.sheetnames
    assert "GPU明细" in workbook.sheetnames
    assert "iBMC配置" in workbook.sheetnames
    assert "iBMC网络" in workbook.sheetnames
    assert workbook["硬件详情"]["A1"].value.startswith("服务器硬件详细配置")
    disk_headers = [cell.value for cell in workbook["硬盘明细"][1]]
    assert "支持速率(Gbps)" in disk_headers
    assert "资源归属" in disk_headers
    board_headers = [cell.value for cell in workbook["板卡明细"][1]]
    assert "产品名称" in board_headers
    assert "原始参数" in board_headers
    assert workbook["传感器明细"]["B2"].value == "CPU1"
    assert workbook["槽位信息"]["B2"].value == 2
    assert workbook["CPU明细"].max_row - 1 == 1
    assert workbook["GPU明细"]["C2"].value == "NVIDIA A100"
    assert workbook["RAID卡明细"]["C2"].value == "XC470C-M-8i 4G"
    power_headers = [cell.value for cell in workbook["电源明细"][1]]
    power_values = [cell.value for cell in workbook["电源明细"][2]]
    assert power_values[power_headers.index("输入功率(W)")] == 168
    assert power_values[power_headers.index("输出功率(W)")] == 146


def test_hardware_export_endpoint_returns_named_xlsx(monkeypatch):
    monkeypatch.setattr(reports.storage, "get_bmc", lambda bmc_id: {"id": bmc_id})
    monkeypatch.setattr(reports, "_collect_one", lambda record: asyncio.sleep(0, result=_record()))
    async def run():
        response = await reports.export_hardware_detail("bmc-1")
        return response, b"".join([chunk async for chunk in response.body_iterator])

    response, data = asyncio.run(run())
    assert response.media_type == report.XLSX_MEDIA_TYPE
    assert "KunLun_G5580_SN-001.xlsx" in response.headers["content-disposition"]
    assert data.startswith(b"PK")
