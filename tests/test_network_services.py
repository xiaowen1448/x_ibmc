from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage
from xibmc.api.app import create_app
from xibmc.dhcp_server import DhcpServerManager, validate_config, validate_static_bindings
from xibmc.pxe_local.dhcp import DHCPService
from xibmc.tftp_server import TftpServerManager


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


def _dhcp_config(**over):
    data = {
        "bind_ip": "192.168.50.10",
        "port": 67,
        "pool_start": "192.168.50.200",
        "pool_end": "192.168.50.250",
        "subnet_mask": "255.255.255.0",
        "router": "192.168.50.1",
        "dns_servers": ["8.8.8.8"],
        "domain_name": "lan.local",
        "ntp_servers": ["192.168.50.1"],
        "lease_seconds": 43200,
    }
    data.update(over)
    return data


def test_dhcp_config_validation():
    assert validate_config(_dhcp_config())["bind_ip"] == "192.168.50.10"
    with pytest.raises(ValueError):
        validate_config(_dhcp_config(pool_start="192.168.51.200"))
    with pytest.raises(ValueError):
        validate_config(_dhcp_config(pool_start="192.168.50.250", pool_end="192.168.50.200"))
    with pytest.raises(ValueError):
        validate_config(_dhcp_config(lease_seconds=30))


def test_static_binding_validation():
    assert validate_static_bindings({"00-11-22-33-44-55": "192.168.50.10"}) == {
        "00:11:22:33:44:55": "192.168.50.10"
    }
    with pytest.raises(ValueError):
        validate_static_bindings({"bad-mac": "192.168.50.10"})


def test_standalone_dhcp_only_listens_on_configured_port():
    service = DHCPService(bind_ip="192.168.50.10", port=67, mode="dhcp", extra_ports=[])
    assert service.listen_ports() == [67]


def test_dhcp_manager_saves_isolated_config(temp_db, monkeypatch):
    from xibmc import config

    monkeypatch.setattr(config, "_detect_lan_ip", lambda: "192.168.50.10")
    manager = DhcpServerManager()
    saved = manager.save_config(_dhcp_config())
    assert saved["port"] == 67
    assert manager.config()["pool_start"] == "192.168.50.200"
    assert manager.static_bindings() == {}


def test_dhcp_rejects_pxe_same_nic(temp_db, monkeypatch):
    from xibmc.pxe_local import backend

    class RunningPxe:
        running = True

        def config(self):
            return {"nic_ip": "192.168.50.10"}

    monkeypatch.setattr(backend, "select_backend", lambda: RunningPxe())
    assert "同一网卡" in DhcpServerManager().pxe_conflict("192.168.50.10")
    assert DhcpServerManager().pxe_conflict("192.168.60.10") == ""


def test_tftp_manager_saves_isolated_root(temp_db, monkeypatch):
    from xibmc import config

    monkeypatch.setattr(config, "_detect_lan_ip", lambda: "192.168.50.10")
    manager = TftpServerManager()
    saved = manager.save_config({"bind_ip": "192.168.50.10", "port": 1069, "root": "D:/tftp-independent"})
    assert saved["port"] == 1069
    assert "tftp-independent" in saved["root"]


def test_network_service_api(client):
    assert client.get("/api/dhcp-server/status").status_code == 200
    assert client.get("/api/dhcp-server/config").status_code == 200
    assert client.get("/api/tftp-server/status").status_code == 200
    assert client.get("/api/tftp-server/config").status_code == 200
