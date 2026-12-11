from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import crypto, storage
from xibmc.api.app import create_app
from xibmc.opengauss_install import (
    build_download_url,
    render_install_script,
    validate_password,
    validate_version,
)


@pytest.mark.parametrize(
    ("version", "arch", "os_version", "expected"),
    [
        (
            "6.0.2(LTS)",
            "x86_64",
            "22.03",
            "https://opengauss.obs.cn-south-1.myhuaweicloud.com/6.0.2/openEuler22.03/x86/openGauss-All-6.0.2-openEuler22.03-x86_64.tar.gz",
        ),
        (
            "6.0.2(LTS)",
            "aarch64",
            "20.03",
            "https://opengauss.obs.cn-south-1.myhuaweicloud.com/6.0.2/openEuler20.03/arm/openGauss-All-6.0.2-openEuler20.03-aarch64.tar.gz",
        ),
        (
            "5.0.3(LTS)",
            "x86_64",
            "22.03",
            "https://opengauss.obs.cn-south-1.myhuaweicloud.com/5.0.3/x86_openEuler_2203/openGauss-5.0.3-openEuler-64bit-all.tar.gz",
        ),
        (
            "6.0.0-RC1",
            "aarch64",
            "20.03",
            "https://opengauss.obs.cn-south-1.myhuaweicloud.com/6.0.0-RC1/arm/openGauss-6.0.0-RC1-openEuler-64bit-all.tar.gz",
        ),
    ],
)
def test_build_download_url(version, arch, os_version, expected):
    assert build_download_url(version, arch, os_version) == expected


def test_validation_rejects_unsupported_values():
    with pytest.raises(ValueError):
        validate_version("9.9.9")
    with pytest.raises(ValueError):
        validate_password("short")
    with pytest.raises(ValueError):
        validate_password("bad password")


def test_render_install_script_is_parameterized_and_non_interactive():
    script = render_install_script("6.0.2(LTS)", "Admin@2025", "db-node-01")
    assert "SELECTED_VERSION='6.0.2(LTS)'" in script
    assert "DEFAULT_PASSWORD=Admin@2025" in script
    assert "HOSTNAME=db-node-01" in script
    assert "read choice" not in script
    assert "gs_preinstall" in script
    assert "gs_install" in script
    assert "XIBMC_OPENGAUSS_INSTALL_OK" in script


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


def test_meta_endpoint(client):
    response = client.get("/api/opengauss/meta")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["requirements"]["port"] == 15400
    assert any(item["recommended"] for item in data["versions"])


def test_database_deep_link_uses_spa_fallback(client, tmp_path, monkeypatch):
    from xibmc import config

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>x_ibmc</body></html>", encoding="utf-8")
    monkeypatch.setattr(config, "WEB_DIST", dist)
    response = client.get("/xibmc/database")
    assert response.status_code == 200
    assert "x_ibmc" in response.text


def test_install_creates_task_without_plaintext_passwords(client, monkeypatch):
    from xibmc.api.routes import opengauss

    monkeypatch.setattr(opengauss, "_spawn", lambda *args: None)
    response = client.post(
        "/api/opengauss/install",
        json={
            "host": "192.168.10.20",
            "username": "root",
            "password": "Ssh@12345",
            "version": "6.0.2(LTS)",
            "hostname": "db-node-01",
            "db_password": "Admin@2025",
        },
    )
    assert response.status_code == 200, response.text
    task = response.json()["task"]
    params = task["params"]
    assert task["kind"] == "opengauss_install"
    assert params["host"] == "192.168.10.20"
    assert "Ssh@12345" not in str(params)
    assert "Admin@2025" not in str(params)
    assert crypto.decrypt(params["password_enc"]) == "Ssh@12345"
    assert crypto.decrypt(params["db_password_enc"]) == "Admin@2025"


def test_install_rejects_invalid_password(client):
    response = client.post(
        "/api/opengauss/install",
        json={
            "host": "192.168.10.20",
            "version": "6.0.2(LTS)",
            "db_password": "short",
        },
    )
    assert response.status_code == 400
