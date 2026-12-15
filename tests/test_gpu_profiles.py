import json

import pytest
from fastapi.testclient import TestClient

from xibmc import gpu_profiles, storage, stress_hosts
from xibmc.api.app import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "gpu.db")
    monkeypatch.setattr(gpu_profiles, "PACKAGE_ROOT", tmp_path / "packages")
    gpu_profiles.PACKAGE_ROOT.mkdir()
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: default)
    monkeypatch.setattr(gpu_profiles, "_save_setting", lambda name, value: None)
    storage.init_db()
    return TestClient(create_app())


def test_default_profiles_cover_reference_driver_and_cuda():
    profiles = gpu_profiles.list_profiles()
    combo = next(item for item in profiles if item["id"] == "nvidia-570-cuda128")
    assert combo["driver_version"] == "570.148.08"
    assert combo["cuda_version"] == "12.8"
    assert combo["minimum_driver"] == "525.60.13"
    assert "kylin-v10" in combo["systems"]
    assert "NVIDIA L20" in combo["gpu_models"]


def test_package_detection_and_compatibility_validation(tmp_path, monkeypatch):
    driver = tmp_path / "NVIDIA-Linux-x86_64-570.148.08.run"
    driver.write_bytes(b"x" * 2048)
    wrong = tmp_path / "NVIDIA-Linux-x86_64-580.167.08.run"
    wrong.write_bytes(b"x" * 2048)
    package = gpu_profiles.import_package(str(driver))
    wrong_package = gpu_profiles._package(wrong, tmp_path)
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [package, wrong_package])
    assert package["kind"] == "driver"
    assert package["version"] == "570.148.08"
    profile = gpu_profiles.get_profile("nvidia-570-cuda128")
    gpu_profiles.validate_selection(profile, package["id"], "", ["driver"])
    with pytest.raises(ValueError, match="版本不兼容"):
        gpu_profiles.validate_selection(profile, wrong_package["id"], "", ["driver"])


def test_gpu_installation_scripts_preserve_reference_options():
    driver = gpu_profiles.manager._driver_script("/tmp/driver.run", "570.148.08")
    assert "--dkms" in driver and "blacklist nouveau" in driver
    assert "nvidia-drm modeset=0" in driver
    cuda = gpu_profiles.manager._cuda_script("/tmp/cuda.run", "12.8")
    assert "--toolkit" in cuda and "/usr/local/cuda-12.8/bin" in cuda
    assert "nvcc --version" in cuda


def test_host_gpu_flag_and_profile_api(client):
    created = client.post("/api/stress/hosts", json={
        "name": "gpu-node", "host": "10.0.0.9", "username": "root",
        "gpu_install_enabled": True, "gpu_profile_id": "nvidia-580-cuda130",
    })
    assert created.status_code == 200
    host = created.json()["host"]
    assert host["gpu_install_enabled"] is True
    assert host["gpu_profile_id"] == "nvidia-580-cuda130"
    listing = client.get("/api/stress/hosts").json()["hosts"]
    assert listing[0]["gpu_install_enabled"] is True


def test_gpu_routes_validate_host_and_selection(client):
    profiles = client.get("/api/stress/gpu/profiles")
    assert profiles.status_code == 200
    assert len(profiles.json()["profiles"]) >= 3
    missing = client.post("/api/stress/hosts/missing/gpu-install", json={
        "profile_id": "nvidia-570-cuda128", "components": ["driver"],
    })
    assert missing.status_code == 400
    host = stress_hosts.save_host({"host": "10.0.0.10", "username": "root"})
    missing_package = client.post(f"/api/stress/hosts/{host['id']}/gpu-install", json={
        "profile_id": "nvidia-570-cuda128", "components": ["driver"], "driver_id": "missing",
    })
    assert missing_package.status_code == 400
    assert "安装包不存在" in missing_package.json()["detail"]


def test_download_rejects_system_not_marked_compatible(client):
    response = client.post("/api/stress/gpu/download", json={
        "profile_id": "nvidia-580-cuda130", "component": "driver", "system_version": "kylin-v10",
    })
    assert response.status_code == 400
    assert "未标注适配" in response.json()["detail"]


def test_custom_profile_validation(client):
    payload = {
        "name": "custom", "driver_version": "570.148.08", "cuda_version": "12.8",
        "minimum_driver": "525.60.13", "arch": "x86_64",
        "driver_url": "https://example.com/driver.run",
        "cuda_url": "https://example.com/cuda.run",
    }
    created = client.post("/api/stress/gpu/profiles", json=payload)
    assert created.status_code == 200
    assert created.json()["profile"]["id"].startswith("custom-")
    payload["driver_url"] = "http://example.com/driver.run"
    assert client.post("/api/stress/gpu/profiles", json=payload).status_code == 400


def test_job_records_survive_manager_restore(client, monkeypatch):
    job = gpu_profiles.manager._new_job("download", profile={"name": "test"})
    job["status"] = "running"
    monkeypatch.setattr(gpu_profiles, "_save_setting", lambda name, value: storage.set_setting(
        f"stress.gpu.{name}", json.dumps(value, ensure_ascii=False),
    ))
    gpu_profiles.manager._persist(job)
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: json.loads(
        storage.get_setting(f"stress.gpu.{name}", json.dumps(default)),
    ))
    restored = gpu_profiles.GpuJobManager()
    restored.restore()
    assert restored.get(job["id"])["status"] == "failed"
    assert "服务重启" in restored.get(job["id"])["error"]
