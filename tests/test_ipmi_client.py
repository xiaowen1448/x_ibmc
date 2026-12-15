from fastapi.testclient import TestClient

from xibmc import ipmi_client, storage
from xibmc.api.app import create_app


def test_ipmi_client_defaults_and_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "ipmi.db")
    storage.init_db()
    settings = ipmi_client.get_settings()
    assert settings["source_url"] == "https://github.com/ipmitool/ipmitool"
    assert settings["branch"] == "master"
    assert "autogen.sh" in settings["configure_command"]
    try:
        ipmi_client.save_settings({"source_url": "http://github.com/ipmitool/ipmitool"})
    except ValueError:
        pass
    else:
        raise AssertionError("insecure source URL must be rejected")


def test_ipmi_client_detect_binary(tmp_path, monkeypatch):
    binary = tmp_path / "ipmitool"
    binary.write_text("binary")
    monkeypatch.setattr(ipmi_client.shutil, "which", lambda name: str(binary))
    monkeypatch.setattr(ipmi_client.subprocess, "run", lambda *args, **kwargs: type("Result", (), {"returncode": 0, "stdout": "ipmitool 1.8.19", "stderr": ""})())
    result = ipmi_client.detect()
    assert result["available"] is True
    assert result["version"] == "ipmitool 1.8.19"


def test_ipmi_client_api(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "ipmi-api.db")
    storage.init_db()
    client = TestClient(create_app())
    response = client.get("/api/ipmi-client")
    assert response.status_code == 200
    assert response.json()["settings"]["source_url"].endswith("/ipmitool/ipmitool")
    saved = client.put("/api/ipmi-client", json={"branch": "IPMITOOL_1_8_19"})
    assert saved.status_code == 200
    assert saved.json()["settings"]["branch"] == "IPMITOOL_1_8_19"
    assert client.post("/api/ipmi-client/detect").status_code == 200
