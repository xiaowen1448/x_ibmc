from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage
from xibmc.api.app import create_app
from xibmc.discovery.fingerprint import match_vendor
from xibmc.hardware import normalize_hardware
from xibmc.pxe_local.menu import direct_iso_menu


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def client(temp_db):
    from fastapi.testclient import TestClient

    return TestClient(create_app())


@pytest.mark.parametrize(
    ("vendor", "product", "expected"),
    [
        ("Lenovo", "ThinkSystem SR650", "lenovo"),
        ("H3C", "HDM", "h3c"),
        ("Dell", "PowerEdge R750", "dell"),
        ("Huawei", "FusionServer", "huawei"),
    ],
)
def test_vendor_fingerprint(vendor, product, expected):
    assert match_vendor(vendor, product) == expected


def test_normalize_hardware_contract():
    state = {"model": "SR650", "serial": "SN1", "processor_count": 2}
    inventory = {
        "cpu": {"count": 2, "model": "Intel Xeon", "total_cores": 32, "total_threads": 64},
        "memory": {},
        "dimms": [{"name": "DIMM1", "capacity_gb": 32}],
        "disks": [{"name": "Disk0", "capacity_gb": 1024}],
        "controllers": [{"name": "RAID0", "model": "MegaRAID"}],
        "psus": [{"name": "PSU0", "capacity_w": 750}],
        "sensors": {"fans": [{"name": "Fan0", "reading": 3000, "unit": "RPM"}]},
        "nics": [{"name": "NIC0", "mac": "00:11:22:33:44:55"}],
    }
    result = normalize_hardware(state, inventory)
    assert result["serial"] == "SN1"
    assert result["cpu"]["total_threads"] == 64
    assert result["memory"]["total_gb"] == 32
    assert result["raid_controllers"][0]["model"] == "MegaRAID"
    assert result["fans"][0]["reading"] == 3000


def test_direct_iso_menu_uses_filename_and_full_iso_url():
    menu = direct_iso_menu(
        media_base_url="http://10.0.0.1:8787",
        isos=[{"id": 7, "filename": "Ubuntu 24.04 Live.iso"}],
    )
    assert "item iso-7 Ubuntu 24.04 Live.iso" in menu
    assert "sanboot http://10.0.0.1:8787/media/iso/Ubuntu%2024.04%20Live.iso" in menu
    assert "unattended" not in menu.lower()
    assert "kernel " not in menu


def test_implementation_crud_and_excel_export(client):
    response = client.post(
        "/api/implementation/records",
        json={"project_name": "项目A", "device_model": "SR650", "serial_number": "SN-A"},
    )
    assert response.status_code == 200, response.text
    record = response.json()["item"]
    assert record["project_name"] == "项目A"
    response = client.put(
        f"/api/implementation/records/{record['id']}",
        json={"project_name": "项目B", "status": "已完成"},
    )
    assert response.json()["item"]["status"] == "已完成"
    assert client.get("/api/implementation/records").json()["items"][0]["project_name"] == "项目B"
    exported = client.get("/api/implementation/export.xlsx")
    assert exported.status_code == 200
    assert exported.content.startswith(b"PK")


def test_implementation_excel_import_preview(client):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["项目名称", "设备型号", "序列号", "状态"])
    sheet.append(["导入项目", "R750", "SN-750", "实施中"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    response = client.post(
        "/api/implementation/import/preview",
        files={"file": ("records.xlsx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["serial_number"] == "SN-750"


def test_implementation_word_attachment_preview(client):
    from docx import Document

    created = client.post("/api/implementation/records", json={"project_name": "Word项目"}).json()["item"]
    document = Document()
    document.add_paragraph("实施完成，数据库运行正常。")
    buffer = io.BytesIO()
    document.save(buffer)
    uploaded = client.post(
        f"/api/implementation/records/{created['id']}/files?kind=word",
        files={"file": ("report.docx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert uploaded.status_code == 200, uploaded.text
    preview = client.get(f"/api/implementation/records/{created['id']}/preview").json()
    assert "数据库运行正常" in preview["word"]
