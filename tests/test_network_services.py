from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage
from xibmc.api.app import create_app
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


def test_tftp_manager_saves_isolated_root(temp_db, monkeypatch):
    from xibmc import config

    monkeypatch.setattr(config, "_detect_lan_ip", lambda: "192.168.50.10")
    manager = TftpServerManager()
    saved = manager.save_config({"bind_ip": "192.168.50.10", "port": 1069, "root": "D:/tftp-independent"})
    assert saved["port"] == 1069
    assert "tftp-independent" in saved["root"]


def test_tftp_service_api(client):
    assert client.get("/api/tftp-server/status").status_code == 200
    assert client.get("/api/tftp-server/config").status_code == 200
