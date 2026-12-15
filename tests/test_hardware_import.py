"""硬件详情 Excel 识别与实施记录保存回归测试。"""

import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from xibmc.api.app import create_app
from xibmc.hardware_import import parse_hardware_workbook


def _workbook_bytes() -> bytes:
    workbook = Workbook()
    summary = workbook.active
    summary.title = "硬件详情"
    summary["A1"] = "服务器硬件详细配置　（机型 KunLun G5580，序列号 SN-001；生成时间 2026-12-11 12:21:49）"
    summary.append(["设备型号", "设备SN", "iBMC IP"])
    summary.append(["KunLun G5580", "SN-001", "192.0.2.10"])

    cpu = workbook.create_sheet("CPU明细")
    cpu.append(["主机", "SN", "插槽/名称", "型号"])
    cpu.append(["192.0.2.10", "SN-001", "CPU1", "Kunpeng 920"])

    memory = workbook.create_sheet("内存条明细")
    memory.append(["主机", "SN", "插槽/名称", "容量(GB)"])
    memory.append(["192.0.2.10", "SN-001", "DIMM000", 32])
    memory.append(["192.0.2.10", "SN-001", "DIMM001", 32])

    bmc = workbook.create_sheet("iBMC配置")
    bmc.append(["配置项", "值"])
    bmc.append(["host", "192.0.2.10"])
    bmc.append(["password", "do-not-store-me"])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_parse_hardware_workbook_summarizes_and_redacts():
    hardware = parse_hardware_workbook(_workbook_bytes())
    assert hardware is not None
    assert hardware["summary"] == {
        "model": "KunLun G5580",
        "serial": "SN-001",
        "host": "192.0.2.10",
        "cpu_count": 1,
        "memory_gb": 64,
        "disk_count": 0,
        "gpu_count": 0,
        "counts": {"CPU明细": 1, "内存条明细": 2, "iBMC配置": 2},
    }
    memory_sheet = next(sheet for sheet in hardware["sheets"] if sheet["name"] == "内存条明细")
    assert memory_sheet["headers"] == [
        "主机", "SN", "插槽/名称", "设备定位", "容量(GB)", "容量(MB)", "类型",
        "频率(MHz)", "配置速度(MT/s)", "最大频率(MHz)", "最大速度(MT/s)", "Rank数",
        "数据宽度(bit)", "制造商", "型号", "序列号", "固件", "电压(mV)", "类型详细",
        "BOM编码", "制造时间", "位置", "ECC计数", "健康",
    ]
    bmc_rows = next(sheet["rows"] for sheet in hardware["sheets"] if sheet["name"] == "iBMC配置")
    assert bmc_rows[-1]["值"] == "***"
    assert "do-not-store-me" not in str(hardware)


def test_implementation_preview_and_save_hardware(tmp_path, monkeypatch):
    from xibmc import storage

    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "test.db")
    storage.init_db()
    client = TestClient(create_app())

    preview = client.post(
        "/api/implementation/import/preview",
        files={"file": ("hardware.xlsx", _workbook_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["hardware"]["summary"]["memory_gb"] == 64
    assert body["items"][0]["serial_number"] == "SN-001"

    saved = client.post("/api/implementation/import/save", json={"items": body["items"]})
    assert saved.status_code == 200
    record = client.get(f"/api/implementation/records/{saved.json()['items'][0]['id']}").json()["item"]
    assert record["hardware"]["summary"]["model"] == "KunLun G5580"
    assert record["hardware"]["sheets"]
