from fastapi.testclient import TestClient

from xibmc import dism_client, storage
from xibmc.api.app import create_app


def test_dism_defaults_and_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "dism.db")
    storage.init_db()
    settings = dism_client.get_settings()
    assert settings["source_url"] == "https://github.com/Chuyu-Team/Dism-Multi-language"
    assert settings["architecture"] == "x64"
    try:
        dism_client.save_settings({"architecture": "mips"})
    except ValueError:
        pass
    else:
        raise AssertionError("invalid architecture must be rejected")


def test_dism_detect_binary(tmp_path, monkeypatch):
    binary = tmp_path / "Dism.exe"
    binary.write_text("binary")
    monkeypatch.setattr(dism_client.shutil, "which", lambda name: str(binary))
    monkeypatch.setattr(dism_client.subprocess, "run", lambda *args, **kwargs: type("Result", (), {"returncode": 0, "stdout": "DISM tool version output", "stderr": ""})())
    result = dism_client.detect()
    assert result["available"] is True
    assert result["version"] == "DISM tool version output"


def test_dism_api(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "dism-api.db")
    storage.init_db()
    client = TestClient(create_app())
    response = client.get("/api/dism-client")
    assert response.status_code == 200
    assert "Dism-Multi-language" in response.json()["settings"]["source_url"]
    saved = client.put("/api/dism-client", json={"architecture": "arm64", "log_path": "C:/Logs/dism.log"})
    assert saved.status_code == 200
    assert saved.json()["settings"]["architecture"] == "arm64"
    assert client.post("/api/dism-client/detect").status_code == 200
