"""装机方案与安装脚本的通用接口回归测试。"""

from fastapi.testclient import TestClient
import pytest

from xibmc.api.app import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    from xibmc import storage

    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "test.db")
    storage.init_db()
    return TestClient(create_app())


def test_install_plan_crud_and_binding(client):
    created = client.post("/api/install-plans", json={
        "name": "ubuntu-default",
        "os_type": "ubuntu",
        "partition_plan": {"method": "automatic"},
    })
    assert created.status_code == 200
    plan_id = created.json()["plan"]["id"]
    listed = client.get("/api/install-plans").json()
    assert listed["items"][0]["id"] == plan_id
    bound = client.put("/api/provision/plan-bindings", json={"ubuntu": plan_id})
    assert bound.json()["bindings"] == {"ubuntu": plan_id}
    assert client.delete(f"/api/install-plans/{plan_id}").status_code == 200
    assert client.get("/api/install-plans").json()["items"] == []


def test_install_script_preview_and_save(client, tmp_path, monkeypatch):
    from xibmc import unattended

    monkeypatch.setattr(unattended, "UNATTENDED_ROOT", tmp_path / "unattended")
    payload = {
        "os_id": "centos-7.9",
        "hostname": "node1",
        "admin_password": "S3cret!Pass",
    }
    preview = client.post("/api/install-script/preview", json=payload)
    assert preview.status_code == 200
    assert preview.json()["config_type"] == "kickstart"
    assert "S3cret!Pass" not in preview.json()["content"]
    saved = client.post("/api/install-script/save", json=payload)
    assert saved.status_code == 200
    assert (tmp_path / "unattended" / saved.json()["filename"]).is_file()


def test_raid_preview(client):
    response = client.post("/api/raid/preview", json={
        "level": "1",
        "drives": ["0:0", "0:1"],
    })
    assert response.status_code == 200
    assert response.json()["errors"] == []
    assert "storcli" in response.json()["pre_script"]


def test_pxe_routes_are_removed(client):
    assert client.get("/api/pxe-local/status").status_code == 404
    assert client.get("/api/pxe-local/clients").status_code == 404
    assert client.post("/api/pxe-install", json={}).status_code in (404, 405)
    assert client.post("/api/three-stage-install", json={}).status_code in (404, 405)
