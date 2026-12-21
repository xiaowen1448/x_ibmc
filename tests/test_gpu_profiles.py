import json

import pytest
from fastapi.testclient import TestClient

from xibmc import gpu_profiles, storage, stress_hosts
from xibmc.api.app import create_app


@pytest.fixture(autouse=True)
def isolate_gpu_settings(monkeypatch, tmp_path):
    package_root = tmp_path / "packages"
    package_root.mkdir()
    monkeypatch.setattr(gpu_profiles, "PACKAGE_ROOT", package_root)
    store = {}
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: store.get(name, default))
    monkeypatch.setattr(gpu_profiles, "_save_setting", lambda name, value: store.__setitem__(name, value))
    gpu_profiles.manager._jobs = {}
    gpu_profiles.manager._restored = False


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "gpu.db")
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


def test_common_profiles_cover_architectures_and_multiple_gpu_models():
    profiles = gpu_profiles.list_profiles()
    assert {item["arch"] for item in profiles} == {"x86_64", "aarch64"}
    assert any(item["cuda_version"] == "11.8" for item in profiles)
    assert any(item["cuda_version"] == "13.0" and item["arch"] == "aarch64" for item in profiles)
    assert any(item["driver_version"] == "580.178.04" and item["cuda_version"] == "13.0" and "NVIDIA L40" in item["gpu_models"] for item in profiles)
    assert all(len(item["gpu_models"]) >= 2 for item in profiles)
    assert all(item["driver_url"].startswith("https://") and item["cuda_url"].startswith("https://") for item in profiles)


def test_driver_cuda_compatibility_rules():
    assert gpu_profiles.check_compatibility("550.54.15", "12.8")["compatible"] is True
    mismatch = gpu_profiles.check_compatibility("520.61.05", "12.8")
    assert mismatch["compatible"] is False
    assert mismatch["minimum_driver"] == "525.60.13"
    assert gpu_profiles.check_compatibility("620.85.02", "13.5")["compatible"] is True


def test_official_system_catalog_and_cache():
    html = "<a href='ubuntu2204/'>ubuntu2204</a><a href='rhel9/'>rhel9</a><a href='debian12/'>debian12</a>"
    catalog = gpu_profiles._parse_system_catalog(html)
    ubuntu = next(item for item in catalog if item["id"] == "ubuntu")
    assert ubuntu["versions"][0]["label"] == "22.04"
    cache = {"driver_versions": ["570.211.01"], "cuda_versions": ["12.8"], "systems": catalog}
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: cache if name == "official_cache" else default)
    monkeypatch.setattr(gpu_profiles, "_fetch_text", lambda url: (_ for _ in ()).throw(AssertionError("network should not be used")))
    try:
        assert gpu_profiles.official_versions(False) is cache
    finally:
        monkeypatch.undo()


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


def test_package_integrity_validation(tmp_path):
    invalid = tmp_path / "NVIDIA-Linux-x86_64-570.148.08.run"
    invalid.write_bytes(b"x" * 2048)
    assert gpu_profiles._package_validity(invalid, "driver")[0] is False
    valid = tmp_path / "valid.run"
    with valid.open("wb") as handle:
        handle.write(b"#!/bin/sh\nNVIDIA driver installer\n")
        handle.truncate(11 * 1024 * 1024)
    assert gpu_profiles._package_validity(valid, "driver")[0] is True


def test_cuda_package_version_uses_major_minor(tmp_path, monkeypatch):
    package = tmp_path / "cuda_13.4.3_linux.run"
    package.write_bytes(b"#!/bin/sh\nCUDA installer\n")
    monkeypatch.setattr(gpu_profiles, "_package_validity", lambda path, kind: (True, ""))
    assert gpu_profiles._package(package, tmp_path)["version"] == "13.4"


def test_package_folder_uses_profile_name(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu_profiles, "PACKAGE_ROOT", tmp_path / "packages")
    folder = gpu_profiles._profile_package_directory({"name": "NVIDIA 570/CUDA 12.8"})
    assert folder.parent == gpu_profiles.PACKAGE_ROOT
    assert "/" not in folder.name and "\\" not in folder.name
    folder.mkdir(parents=True)
    package = folder / "NVIDIA-Linux-x86_64-570.148.08.run"
    with package.open("wb") as handle:
        handle.write(b"#!/bin/sh\nNVIDIA installer\n")
        handle.truncate(11 * 1024 * 1024)
    imported = gpu_profiles.import_package(str(package))
    assert imported["path"] == str(package)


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


def test_auto_install_selects_system_profile(client, monkeypatch):
    host = stress_hosts.save_host({"host": "10.0.0.11", "username": "root", "distro": "kylin", "os_version": "V10"})
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_auto(host["id"])
    job = gpu_profiles.manager.get(job_id)
    assert job["system_version"] == "kylin-v10"
    assert job["profile"]["id"] == "nvidia-570-cuda128"
    assert job["auto_download"] is True


def test_combined_download_creates_two_component_job(client, monkeypatch):
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.download_combined("nvidia-570-cuda128", "ubuntu2204")
    job = gpu_profiles.manager.get(job_id)
    assert job["components"] == ["driver", "cuda"]
    assert job["kind"] == "download"


def test_component_downloads_create_independent_jobs(client, monkeypatch):
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    driver_id = gpu_profiles.manager.download("nvidia-570-cuda128", "driver", "ubuntu2204")
    cuda_id = gpu_profiles.manager.download("nvidia-570-cuda128", "cuda", "ubuntu2204")
    driver_job = gpu_profiles.manager.get(driver_id)
    cuda_job = gpu_profiles.manager.get(cuda_id)
    assert driver_id != cuda_id
    assert driver_job["components"] == ["driver"]
    assert cuda_job["components"] == ["cuda"]
    assert driver_job["name"] == "NVIDIA 570.148.08"
    assert cuda_job["name"] == "CUDA 12.8"
    with pytest.raises(ValueError, match="已有下载任务"):
        gpu_profiles.manager.download("nvidia-570-cuda128", "driver", "ubuntu2204")


def test_clean_component_download_keeps_other_component_files(client, monkeypatch):
    profile = {"id": "custom-test", "name": "Test Combo", "driver_url": "https://example.com/driver.run", "cuda_url": "https://example.com/cuda.run"}
    folder = gpu_profiles._profile_package_directory(profile)
    folder.mkdir(parents=True)
    driver = folder / "driver.run"
    cuda = folder / "cuda.run"
    driver.write_bytes(b"driver")
    cuda.write_bytes(b"cuda")
    driver_job = gpu_profiles.manager._new_job("download", profile=profile, components=["driver"], packages=[{"path": str(driver)}])
    cuda_job = gpu_profiles.manager._new_job("download", profile=profile, components=["cuda"], packages=[{"path": str(cuda)}])
    gpu_profiles.manager._jobs[driver_job["id"]] = driver_job
    gpu_profiles.manager._jobs[cuda_job["id"]] = cuda_job
    assert gpu_profiles.manager.clean_download_files(driver_job["id"]) is True
    assert not driver.exists()
    assert cuda.exists()


def test_download_passes_component_name_without_duplicate_argument(client, monkeypatch):
    job = gpu_profiles.manager._new_job("download", profile={"name": "test", "driver_version": "620.85.02", "cuda_version": "13.5"}, components=["driver", "cuda"])
    calls = []

    def fake_fetch(profile, component, system_version, log, job=None, component_name=""):
        calls.append((component, component_name))
        return {"name": component, "path": component, "size_bytes": 1, "valid": True}

    monkeypatch.setattr(gpu_profiles.manager, "_fetch_package", fake_fetch)
    gpu_profiles.manager._download(job)
    assert calls == [("driver", "driver"), ("cuda", "cuda")]
    assert job["status"] == "done"


def test_delete_download_job_removes_package_and_partial_files(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu_profiles, "PACKAGE_ROOT", tmp_path / "packages")
    profile = {"id": "custom-test", "name": "Test Combo", "driver_url": "https://example.com/driver.run", "cuda_url": "https://example.com/cuda.run"}
    folder = gpu_profiles._profile_package_directory(profile)
    folder.mkdir(parents=True)
    package = folder / "driver.run"
    package.write_bytes(b"x")
    partial = folder / "cuda.run.part"
    partial.write_bytes(b"partial")
    job = gpu_profiles.manager._new_job("download", profile=profile, components=["driver", "cuda"], packages=[{"path": str(package)}])
    gpu_profiles.manager._jobs[job["id"]] = job
    assert gpu_profiles.manager.delete_job(job["id"], True) is True
    assert not package.exists() and not partial.exists()
    assert gpu_profiles.manager.get(job["id"]) is None


def test_gpu_detection_checks_device_driver_and_cuda(client, monkeypatch):
    from types import SimpleNamespace

    host = stress_hosts.save_host({"host": "10.0.0.12", "username": "root"})

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            if "lspci" in command:
                return SimpleNamespace(exit_code=0, stdout="NVIDIA L20", stderr="")
            if "nvidia-smi" in command:
                return SimpleNamespace(exit_code=0, stdout="L20, 570.148.08", stderr="")
            if "nvcc" in command:
                return SimpleNamespace(exit_code=0, stdout="release 12.8", stderr="")
            return SimpleNamespace(exit_code=0, stdout="/usr/local/cuda/lib64/libcuda.so.1", stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    result = gpu_profiles.detect_host_gpu(host["id"])
    assert result["available"] is True
    assert [item["name"] for item in result["checks"]] == [
        "GPU 设备", "NVIDIA 驱动", "CUDA Toolkit", "CUDA 运行库",
        "Ascend 驱动 / 固件", "Ascend CANN",
    ]


def test_custom_profile_validation(client, monkeypatch):
    store = {}
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: store.get(name, default))
    monkeypatch.setattr(gpu_profiles, "_save_setting", lambda name, value: store.__setitem__(name, value))
    payload = {
        "name": "custom", "driver_version": "570.148.08", "cuda_version": "12.8",
        "minimum_driver": "525.60.13", "arch": "x86_64",
        "driver_url": "https://example.com/driver.run",
        "cuda_url": "https://example.com/cuda.run",
    }
    created = client.post("/api/stress/gpu/profiles", json=payload)
    assert created.status_code == 200
    assert created.json()["profile"]["id"].startswith("custom-")
    assert "generic" in created.json()["profile"]["systems"]
    assert client.post("/api/stress/gpu/profiles", json=payload).status_code == 400
    profile_id = created.json()["profile"]["id"]
    updated = client.put(f"/api/stress/gpu/profiles/{profile_id}", json={**payload, "name": "renamed"})
    assert updated.status_code == 200
    assert updated.json()["profile"]["name"] == "renamed"
    assert client.delete(f"/api/stress/gpu/profiles/{profile_id}").json()["ok"] is True
    payload["driver_url"] = "http://example.com/driver.run"
    assert client.post("/api/stress/gpu/profiles", json=payload).status_code == 400


def test_builtin_profile_can_be_overridden_and_deleted(client, monkeypatch):
    store = {}
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: store.get(name, default))
    monkeypatch.setattr(gpu_profiles, "_save_setting", lambda name, value: store.__setitem__(name, value))
    profile = gpu_profiles.get_profile("nvidia-570-cuda128")
    updated = client.put("/api/stress/gpu/profiles/nvidia-570-cuda128", json={**profile, "name": "Builtin renamed"})
    assert updated.status_code == 200
    assert gpu_profiles.get_profile("nvidia-570-cuda128")["name"] == "Builtin renamed"
    assert client.delete("/api/stress/gpu/profiles/nvidia-570-cuda128").json()["ok"] is True
    assert all(item["id"] != "nvidia-570-cuda128" for item in gpu_profiles.list_profiles())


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
    assert restored.get(job["id"])["status"] == "paused"
    assert "服务重启" in restored.get(job["id"])["error"]
