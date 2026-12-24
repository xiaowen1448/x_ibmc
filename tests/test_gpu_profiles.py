import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from xibmc import gpu_profiles, os_config, storage, stress_hosts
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
    gpu_profiles.manager._active_downloads = set()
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


def test_step_logs_keep_output_for_detail_view():
    job = {
        "id": "step-output-test",
        "logs": [],
        "current_step": "driver",
        "steps": [{"key": "driver", "title": "安装过程", "status": "running"}],
    }

    gpu_profiles.manager.log(job, "installer output line 1")
    gpu_profiles.manager.log(job, "installer output line 2")

    assert job["steps"][0]["output"] == "installer output line 1\ninstaller output line 2"
    assert "installer output line 2" in job["logs"][-1]


def test_gpu_installation_scripts_preserve_reference_options():
    driver = gpu_profiles.manager._driver_script("/tmp/driver.run", "570.148.08")
    assert "--dkms" in driver and "blacklist nouveau" in driver
    assert "nvidia-drm modeset=0" in driver
    assert "nvidia-smi --version" in driver
    assert "modinfo nvidia" in driver
    assert "no GPU hardware device detected" in driver
    cuda = gpu_profiles.manager._cuda_script("/tmp/cuda.run", "12.8")
    assert "--toolkit" in cuda and "/usr/local/cuda-12.8/bin" in cuda
    assert "ln -sfn /usr/local/cuda/bin/nvcc /usr/local/bin/nvcc" in cuda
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
    stress_hosts.update_status(host["id"], "connected", "已连接")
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


def test_nvidia_driver_install_steps_exclude_cuda(monkeypatch, tmp_path):
    driver = tmp_path / "NVIDIA-Linux-x86_64-570.148.08.run"
    driver.write_bytes(b"nvidia-driver")
    package = gpu_profiles.import_package(str(driver))
    host = stress_hosts.save_host({
        "host": "10.0.0.13", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())

    job_id = gpu_profiles.manager.start(
        host["id"], "nvidia-570-cuda128", package["id"], "", ["driver"],
    )
    job = gpu_profiles.manager.get(job_id)

    assert [step["key"] for step in job["steps"]] == ["connect", "prepare_packages", "driver", "verify"]
    assert job["steps"][1]["title"] == "安装文件进度"
    assert job["steps"][-1]["title"] == "验证 NVIDIA 驱动并记录版本"


def test_nvidia_auto_driver_install_steps_exclude_cuda(monkeypatch):
    host = stress_hosts.save_host({
        "host": "10.0.0.14", "username": "root", "transport": "ssh", "system_type": "linux",
        "distro": "kylin", "os_version": "V10",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())

    job_id = gpu_profiles.manager.start_auto(host["id"], ["driver"])
    job = gpu_profiles.manager.get(job_id)

    assert [step["key"] for step in job["steps"]] == ["connect", "prepare_packages", "driver", "verify"]


def test_restore_nvidia_driver_job_removes_unselected_cuda_step(monkeypatch):
    store = {"jobs": [{
        "id": "legacy-driver-install",
        "kind": "install",
        "status": "done",
        "vendor": "nvidia",
        "components": ["driver"],
        "profile": {"name": "NVIDIA", "driver_version": "570.148.08", "cuda_version": "12.8"},
        "steps": [
            {"key": "connect", "title": "连接主机并检查系统 / GPU", "status": "done"},
            {"key": "driver", "title": "安装 NVIDIA 驱动 570.148.08", "status": "done", "upload_progress": {"file": "driver.run", "status": "skipped", "percent": 100}},
            {"key": "cuda", "title": "安装 CUDA Toolkit 12.8", "status": "pending"},
            {"key": "verify", "title": "验证 nvidia-smi / nvcc 并记录版本", "status": "done"},
        ],
    }]}
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: store.get(name, default))

    gpu_profiles.manager.restore()
    job = gpu_profiles.manager.get("legacy-driver-install")

    assert [step["key"] for step in job["steps"]] == ["connect", "prepare_packages", "driver", "verify"]
    assert job["steps"][1]["title"] == "安装文件进度"
    assert job["steps"][1]["status"] == "done"
    assert job["steps"][1]["upload_progress"]["status"] == "skipped"
    assert "upload_progress" not in job["steps"][2]
    assert job["steps"][-1]["title"] == "验证 NVIDIA 驱动并记录版本"


def test_restore_nvidia_job_accepts_legacy_integer_progress(monkeypatch):
    store = {"jobs": [{
        "id": "legacy-integer-progress",
        "kind": "install",
        "status": "done",
        "vendor": "nvidia",
        "components": ["driver"],
        "profile": {"name": "NVIDIA", "driver_version": "580.196.11", "cuda_version": "12.9"},
        "steps": [
            {"key": "connect", "title": "连接主机并检查系统 / GPU", "status": "done"},
            {"key": "driver", "title": "安装 NVIDIA 驱动 580.196.11", "status": "done", "download_progress": 100},
            {"key": "verify", "title": "验证 NVIDIA 驱动并记录版本", "status": "done"},
        ],
    }]}
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: store.get(name, default))

    gpu_profiles.manager.restore()
    job = gpu_profiles.manager.get("legacy-integer-progress")

    prepare_step = next(step for step in job["steps"] if step["key"] == "prepare_packages")
    assert prepare_step["download_progress"]["status"] == "done"
    assert prepare_step["download_progress"]["percent"] == 100


def test_ascend_install_adds_driver_and_orders_components(client, monkeypatch):
    host = stress_hosts.save_host({
        "host": "10.0.0.12", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["firmware"])
    job = gpu_profiles.manager.get(job_id)
    assert job["components"] == ["driver", "firmware"]
    assert [step["key"] for step in job["steps"]] == [
        "fetch_packages", "install_driver_dependencies", "configure_user", "install_driver", "verify_driver",
    ]


def test_ascend_driver_install_always_includes_firmware(client, monkeypatch):
    host = stress_hosts.save_host({
        "host": "10.0.0.15", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["driver"])
    job = gpu_profiles.manager.get(job_id)
    assert job["components"] == ["driver", "firmware"]


def test_ascend_cann_install_does_not_chain_driver(client, monkeypatch):
    from xibmc import stress_button_scripts

    host = stress_hosts.save_host({
        "host": "10.0.0.16", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["cann"])
    job = gpu_profiles.manager.get(job_id)
    assert job["components"] == ["cann"]
    assert [step["key"] for step in job["steps"]] == [
        "install_dependencies", "install_cann", "verify_cann",
    ]
    calls = []

    def fake_execute(action, host, extra=None, use_default=False, progress_callback=None):
        calls.append(action)
        return {"ok": True, "exit_code": 0, "output": f"{action} ok", "action": action}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    gpu_profiles.manager._run_ascend_script(job, "install_ascend")
    assert calls == ["ascend_install_dependencies", "ascend_install_cann", "ascend_verify_cann"]
    assert all(step["status"] == "done" for step in job["steps"])


def test_ascend_install_executes_stage_scripts_in_order(client, monkeypatch):
    from xibmc import stress_button_scripts

    host = stress_hosts.save_host({
        "host": "10.0.0.13", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["driver", "firmware", "cann"])
    job = gpu_profiles.manager.get(job_id)
    calls = []

    def fake_execute(action, host, extra=None, use_default=False, progress_callback=None):
        calls.append((action, extra or {}))
        return {"ok": True, "exit_code": 0, "output": f"{action} ok", "action": action}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    gpu_profiles.manager._run_ascend_script(job, "install_ascend")
    assert [action for action, _ in calls] == [
        "ascend_fetch_packages", "ascend_install_driver_dependencies", "ascend_configure_user", "ascend_install_driver",
        "check_ascend_driver", "ascend_install_dependencies", "ascend_install_cann", "ascend_verify_cann",
    ]
    assert job["status"] == "done"
    assert job["progress"] == 100
    assert all(step["status"] == "done" for step in job["steps"])
    assert calls[0][1]["components"] == "driver,firmware,cann"


def test_ascend_retry_skips_completed_steps(client, monkeypatch):
    from xibmc import stress_button_scripts

    host = stress_hosts.save_host({
        "host": "10.0.0.17", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["driver"])
    job = gpu_profiles.manager.get(job_id)
    job["status"] = "failed"
    gpu_profiles.manager._persist(job)
    job["steps"][0]["status"] = "done"
    job["steps"][1]["status"] = "done"
    job["steps"][2]["status"] = "done"
    job["steps"][3]["status"] = "failed"
    calls = []

    def fake_execute(action, host, extra=None, use_default=False, progress_callback=None):
        calls.append(action)
        return {"ok": True, "exit_code": 0, "output": f"{action} ok", "action": action}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    assert gpu_profiles.manager.retry_install(job_id) is True
    assert [step["status"] for step in job["steps"]] == ["done", "done", "done", "pending", "pending"]
    gpu_profiles.manager._run_ascend_script(job, "install_ascend")
    assert calls == ["ascend_install_driver", "check_ascend_driver"]
    assert all(step["status"] == "done" for step in job["steps"])
    assert any("跳过已成功步骤" in line for line in job["logs"])


def test_ascend_step_records_download_and_upload_progress(client, monkeypatch):
    from xibmc import stress_button_scripts

    host = stress_hosts.save_host({
        "host": "10.0.0.18", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["cann"])
    job = gpu_profiles.manager.get(job_id)

    def fake_execute(action, host, extra=None, use_default=False, progress_callback=None):
        if action == "ascend_install_cann" and progress_callback:
            progress_callback({"file": "cann.run", "status": "downloading", "percent": 40, "downloaded": 40, "total": 100})
            progress_callback({"file": "cann.run", "status": "uploading", "percent": 70, "uploaded": 70, "total": 100})
        return {"ok": True, "exit_code": 0, "output": "ok", "action": action}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    gpu_profiles.manager._run_ascend_script(job, "install_ascend")
    step = next(item for item in job["steps"] if item["key"] == "install_cann")
    assert step["download_progress"]["percent"] == 40
    assert step["upload_progress"]["percent"] == 70


def test_ascend_install_failure_includes_real_output(client, monkeypatch):
    from xibmc import stress_button_scripts

    recorded = []
    monkeypatch.setattr(gpu_profiles.operation_logs, "record", lambda *args, **kwargs: recorded.append(args))
    host = stress_hosts.save_host({
        "host": "10.0.0.20", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["cann"])
    job = gpu_profiles.manager.get(job_id)

    def fake_execute(action, host, extra=None, use_default=False, progress_callback=None):
        return {"ok": False, "exit_code": 1, "output": "real installer error: NPU device missing", "action": action}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    gpu_profiles.manager._run_ascend_script(job, "install_ascend")

    assert "real installer error: NPU device missing" in job["error"]
    failed_step = next(step for step in job["steps"] if step["status"] == "failed")
    assert "real installer error: NPU device missing" in failed_step["error"]
    assert any(args[0] == "GPU_INSTALL" and args[2] == 500 and "real installer error" in args[4] for args in recorded)


def test_ascend_driver_progress_stays_on_fetch_step(client, monkeypatch):
    from xibmc import stress_button_scripts

    host = stress_hosts.save_host({
        "host": "10.0.0.19", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_ascend(host["id"], "ascend-910b-cann7-ubuntu-x86", ["driver"])
    job = gpu_profiles.manager.get(job_id)

    def fake_execute(action, host, extra=None, use_default=False, progress_callback=None):
        if action == "ascend_fetch_packages":
            assert progress_callback is not None
            progress_callback({"component": "firmware", "file": "firmware.run", "phase": "download_progress", "status": "done", "percent": 100, "downloaded": 100, "total": 100})
            progress_callback({"component": "firmware", "file": "firmware.run", "phase": "upload_progress", "status": "skipped", "percent": 100, "uploaded": 100, "total": 100})
            progress_callback({"component": "driver", "file": "driver.run", "phase": "download_progress", "status": "done", "percent": 100, "downloaded": 200, "total": 200})
            progress_callback({"component": "driver", "file": "driver.run", "phase": "upload_progress", "status": "done", "percent": 100, "uploaded": 200, "total": 200})
        elif action == "ascend_install_driver":
            assert progress_callback is None
        return {"ok": True, "exit_code": 0, "output": "ok", "action": action}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    gpu_profiles.manager._run_ascend_script(job, "install_ascend")

    fetch_step = next(item for item in job["steps"] if item["key"] == "fetch_packages")
    install_step = next(item for item in job["steps"] if item["key"] == "install_driver")
    assert fetch_step["download_progress"]["status"] == "done"
    assert fetch_step["upload_progress"]["status"] == "done"
    assert set(fetch_step["package_progress"]) == {"firmware.run", "driver.run"}
    assert fetch_step["package_progress"]["firmware.run"]["component"] == "firmware"
    assert fetch_step["package_progress"]["firmware.run"]["download_progress"]["percent"] == 100
    assert fetch_step["package_progress"]["firmware.run"]["upload_progress"]["status"] == "skipped"
    assert fetch_step["package_progress"]["driver.run"]["component"] == "driver"
    assert fetch_step["package_progress"]["driver.run"]["download_progress"]["percent"] == 100
    assert fetch_step["package_progress"]["driver.run"]["upload_progress"]["status"] == "done"
    assert "download_progress" not in install_step
    assert "upload_progress" not in install_step
    assert "package_progress" not in install_step
    assert install_step["status"] == "done"


def test_restore_ascend_install_moves_progress_to_fetch_step(monkeypatch):
    store = {"jobs": [{
        "id": "legacy-ascend-install",
        "kind": "install",
        "status": "failed",
        "vendor": "ascend",
        "components": ["driver", "firmware"],
        "profile": {"name": "Ascend"},
        "steps": [
            {"key": "fetch_packages", "title": "获取固件与驱动", "status": "done"},
            {"key": "configure_user", "title": "配置用户属组", "status": "done"},
            {
                "key": "install_driver", "title": "安装驱动（含固件）", "status": "failed",
                "upload_progress": {"file": "driver.run", "status": "skipped", "percent": 100},
            },
            {"key": "verify_driver", "title": "安装后验证", "status": "pending"},
        ],
    }]}
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: store.get(name, default))

    gpu_profiles.manager.restore()
    job = gpu_profiles.manager.get("legacy-ascend-install")

    fetch_step = next(item for item in job["steps"] if item["key"] == "fetch_packages")
    install_step = next(item for item in job["steps"] if item["key"] == "install_driver")
    assert fetch_step["download_progress"]["status"] == "done"
    assert fetch_step["download_progress"]["percent"] == 100
    assert fetch_step["upload_progress"]["status"] == "skipped"
    assert "download_progress" not in install_step
    assert "upload_progress" not in install_step


def test_restore_ascend_install_adds_driver_dependency_step(monkeypatch):
    store = {"jobs": [{
        "id": "legacy-ascend-driver",
        "kind": "install",
        "status": "failed",
        "vendor": "ascend",
        "components": ["driver", "firmware"],
        "profile": {"name": "Ascend"},
        "steps": [
            {"key": "fetch_packages", "title": "获取固件与驱动", "status": "done"},
            {"key": "configure_user", "title": "配置用户属组", "status": "done"},
            {"key": "install_driver", "title": "安装驱动（含固件）", "status": "failed"},
            {"key": "verify_driver", "title": "安装后验证", "status": "pending"},
        ],
    }]}
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: store.get(name, default))

    gpu_profiles.manager.restore()
    job = gpu_profiles.manager.get("legacy-ascend-driver")

    assert [step["key"] for step in job["steps"]] == [
        "fetch_packages", "install_driver_dependencies", "configure_user", "install_driver", "verify_driver",
    ]
    assert job["steps"][1]["status"] == "pending"


def test_nvidia_upload_skips_remote_file_with_matching_hash(tmp_path):
    from types import SimpleNamespace

    driver = tmp_path / "NVIDIA-Linux-x86_64-580.196.11.run"
    driver.write_bytes(b"nvidia-driver")
    driver_hash = hashlib.sha256(driver.read_bytes()).hexdigest()
    job = gpu_profiles.manager._new_job("install", profile={"name": "NVIDIA"}, components=["driver"])
    job["steps"] = [{"key": "prepare_packages", "title": "安装文件进度", "status": "running"}]
    job["current_step"] = "prepare_packages"

    class FakeTransport:
        def run(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout=f"{driver_hash}  /tmp/xibmc-gpu-install/{driver.name}\n", stderr="")

        def put_file(self, remote_path, local_path, callback=None):
            pytest.fail("远端哈希一致时不应重复上传")

    uploaded = gpu_profiles.manager._upload_package(
        job,
        FakeTransport(),
        {"path": str(driver)},
        "/tmp/xibmc-gpu-upload-test",
        "/tmp/xibmc-gpu-install",
        20,
        35,
    )
    assert uploaded is False
    assert job["steps"][0]["upload_progress"]["status"] == "skipped"
    assert job["steps"][0]["upload_progress"]["percent"] == 100


def test_nvidia_upload_clears_stale_skipped_state(tmp_path):
    from types import SimpleNamespace

    driver = tmp_path / "NVIDIA-Linux-x86_64-580.196.11.run"
    driver.write_bytes(b"nvidia-driver")
    driver_hash = hashlib.sha256(driver.read_bytes()).hexdigest()
    job = gpu_profiles.manager._new_job("install", profile={"name": "NVIDIA"}, components=["driver"])
    job["steps"] = [{
        "key": "prepare_packages",
        "title": "安装文件进度",
        "status": "running",
        "upload_progress": {"file": driver.name, "status": "skipped", "percent": 100},
    }]
    job["current_step"] = "prepare_packages"
    job["upload_progress"] = {"file": driver.name, "status": "skipped", "percent": 100}
    uploads = []

    class FakeTransport:
        def run(self, command, timeout):
            if "xibmc-gpu-upload-test" in command:
                return SimpleNamespace(exit_code=0, stdout=f"{driver_hash}  {command.split()[-1]}\n", stderr="")
            return SimpleNamespace(exit_code=1, stdout="", stderr="missing")

        def put_file(self, remote_path, local_path, callback=None):
            uploads.append(remote_path)
            assert job["upload_progress"]["status"] == "uploading"
            assert job["upload_progress"]["percent"] == 0
            callback(50, 100)

    uploaded = gpu_profiles.manager._upload_package(
        job,
        FakeTransport(),
        {"path": str(driver)},
        "/tmp/xibmc-gpu-upload-test",
        "/tmp/xibmc-gpu-install",
        20,
        35,
        progress_key="prepare_packages",
    )

    assert uploaded is True
    assert uploads == [f"/tmp/xibmc-gpu-upload-test/{driver.name}"]
    assert job["steps"][0]["upload_progress"]["status"] == "done"
    assert job["steps"][0]["upload_progress"]["percent"] == 100
    assert any("开始上传" in line for line in job["logs"])
    assert not any("跳过上传" in line for line in job["logs"])


def test_nvidia_install_prepares_packages_before_driver_step(monkeypatch, tmp_path):
    from types import SimpleNamespace

    driver = tmp_path / "NVIDIA-Linux-x86_64-580.196.11.run"
    driver.write_bytes(b"nvidia-driver")
    host = stress_hosts.save_host({
        "host": "10.0.0.15", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    profile = {
        "id": "nvidia-test", "name": "NVIDIA test", "arch": "x86_64",
        "driver_version": "580.196.11", "cuda_version": "12.9",
    }
    job = gpu_profiles.manager._new_job(
        "install", host_id=host["id"], profile=profile, components=["driver"], driver_id="driver-id",
    )
    job["steps"] = gpu_profiles.manager._nvidia_install_steps(profile, ["driver"])
    calls = []

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout):
            stdout = "x86_64" if command == "uname -m" else "0" if command == "id -u" else "ok"
            return SimpleNamespace(exit_code=0, stdout=stdout, stderr="")

        def run_privileged(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def put_text(self, remote_path, content):
            pass

        def run_privileged_stream(self, command, timeout, on_output):
            return SimpleNamespace(exit_code=0, stdout="installed", stderr="")

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(gpu_profiles.manager, "_ensure_package_with_download_job", lambda current, component: calls.append(("download", component, current.get("current_step"))))
    monkeypatch.setattr(gpu_profiles.manager, "_job_package", lambda current, component: {"path": str(driver)})
    monkeypatch.setattr(gpu_profiles.manager, "_upload_package", lambda current, transport, package, upload_root, remote_root, start, end, progress_key="": calls.append(("upload", progress_key, current.get("current_step"))) or False)
    monkeypatch.setattr(gpu_profiles.manager, "_run_install_stream", lambda current, transport, command, timeout, start, end: calls.append(("install", current.get("current_step"))) or SimpleNamespace(exit_code=0, stdout="", stderr=""))
    monkeypatch.setattr(stress_hosts, "update_status", lambda *args, **kwargs: None)
    monkeypatch.setattr(gpu_profiles.operation_logs, "record", lambda *args, **kwargs: None)

    gpu_profiles.manager._install(job)

    assert job["status"] == "done", job.get("error")
    assert [step["status"] for step in job["steps"]] == ["done", "done", "done", "done"]
    assert calls == [
        ("download", "driver", "prepare_packages"),
        ("upload", "prepare_packages", "prepare_packages"),
        ("install", "driver"),
    ]


def test_installed_nvidia_driver_version_falls_back_to_modinfo():
    from types import SimpleNamespace

    class FakeTransport:
        def run(self, command, timeout):
            if command.startswith("nvidia-smi --version"):
                return SimpleNamespace(exit_code=1, stdout="", stderr="unavailable")
            if command.startswith("modinfo nvidia"):
                return SimpleNamespace(exit_code=0, stdout="version: 580.196.11\n", stderr="")
            return SimpleNamespace(exit_code=1, stdout="", stderr="")

    assert gpu_profiles.manager._installed_nvidia_driver_version(FakeTransport()) == "580.196.11"


def test_nvidia_install_without_gpu_marks_verification_warning(monkeypatch, tmp_path):
    from types import SimpleNamespace

    driver = tmp_path / "NVIDIA-Linux-x86_64-580.196.11.run"
    driver.write_bytes(b"nvidia-driver")
    host = stress_hosts.save_host({
        "host": "10.0.0.16", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    profile = {
        "id": "nvidia-test", "name": "NVIDIA test", "arch": "x86_64",
        "driver_version": "580.196.11", "cuda_version": "12.9",
    }
    job = gpu_profiles.manager._new_job(
        "install", host_id=host["id"], profile=profile, components=["driver"], driver_id="driver-id",
    )
    job["steps"] = gpu_profiles.manager._nvidia_install_steps(profile, ["driver"])

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout):
            if command == "uname -m":
                return SimpleNamespace(exit_code=0, stdout="x86_64", stderr="")
            if command == "id -u":
                return SimpleNamespace(exit_code=0, stdout="0", stderr="")
            if command.startswith("nvidia-smi --query-gpu=name,driver_version"):
                return SimpleNamespace(exit_code=1, stdout="", stderr="No devices were found")
            if command.startswith("nvidia-smi --version"):
                return SimpleNamespace(exit_code=0, stdout="NVIDIA-SMI version : 580.196.11\n", stderr="")
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

        def run_privileged(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def put_text(self, remote_path, content):
            pass

        def run_privileged_stream(self, command, timeout, on_output):
            return SimpleNamespace(exit_code=0, stdout="installed", stderr="")

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(gpu_profiles.manager, "_ensure_package_with_download_job", lambda current, component: None)
    monkeypatch.setattr(gpu_profiles.manager, "_job_package", lambda current, component: {"path": str(driver)})
    monkeypatch.setattr(gpu_profiles.manager, "_upload_package", lambda *args, **kwargs: False)
    monkeypatch.setattr(gpu_profiles.manager, "_run_install_stream", lambda *args, **kwargs: SimpleNamespace(exit_code=0, stdout="", stderr=""))
    monkeypatch.setattr(stress_hosts, "update_status", lambda *args, **kwargs: None)
    monkeypatch.setattr(gpu_profiles.operation_logs, "record", lambda *args, **kwargs: None)

    gpu_profiles.manager._install(job)

    assert job["status"] == "done", job.get("error")
    verify_step = next(step for step in job["steps"] if step["key"] == "verify")
    assert verify_step["status"] == "warning"
    assert verify_step["version"] == "580.196.11"
    assert "未检测到 NVIDIA GPU 硬件设备" in verify_step["warning"]
    assert job["tools"]["driver_version"] == "580.196.11"


def test_install_jobs_cannot_be_paused(client):
    job = gpu_profiles.manager._new_job("install", profile={"name": "Ascend"}, components=["cann"], vendor="ascend")
    gpu_profiles.manager._persist(job)
    assert gpu_profiles.manager.pause_install(job["id"]) is False
    assert gpu_profiles.manager.get(job["id"])["status"] == "running"


def test_resume_paused_ascend_install_restarts_worker(client, monkeypatch):
    started = []

    class FakeThread:
        def __init__(self, target, args=(), daemon=False):
            started.append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(gpu_profiles.threading, "Thread", FakeThread)
    job = gpu_profiles.manager._new_job("install", profile={"name": "Ascend"}, components=["cann"], vendor="ascend")
    job["status"] = "paused"
    gpu_profiles.manager._persist(job)
    assert gpu_profiles.manager.resume_install(job["id"]) is True
    assert started == [(gpu_profiles.manager._run_ascend_script, (job, "install_ascend"))]


def test_ascend_uninstall_executes_stage_scripts_in_order(client, monkeypatch):
    from xibmc import stress_button_scripts

    host = stress_hosts.save_host({
        "host": "10.0.0.14", "username": "root", "transport": "ssh", "system_type": "linux",
    })
    monkeypatch.setattr(gpu_profiles.threading, "Thread", lambda **kwargs: type("Thread", (), {"start": lambda self: None})())
    job_id = gpu_profiles.manager.start_uninstall_ascend(host["id"], ["cann", "driver", "firmware"])
    job = gpu_profiles.manager.get(job_id)
    calls = []

    def fake_execute(action, host, extra=None, use_default=False, progress_callback=None):
        calls.append(action)
        return {"ok": True, "exit_code": 0, "output": f"{action} ok", "action": action}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    gpu_profiles.manager._run_ascend_script(job, "uninstall_ascend")
    assert calls == [
        "ascend_uninstall_cann", "ascend_uninstall_driver", "ascend_verify_uninstall",
    ]
    assert job["status"] == "done"
    assert all(step["status"] == "done" for step in job["steps"])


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
    gpu_profiles.manager._active_downloads.add(driver_id)
    assert gpu_profiles.manager.download("nvidia-570-cuda128", "driver", "ubuntu2204") == driver_id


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


def test_gpu_detection_falls_back_to_installed_driver_path_and_module(client, monkeypatch):
    from types import SimpleNamespace

    host = stress_hosts.save_host({"host": "10.0.0.13", "username": "root"})

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            if "command -v nvidia-smi" in command or "test -x /usr/bin/nvidia-smi" in command:
                return SimpleNamespace(exit_code=1, stdout="", stderr="")
            if "/usr/bin/nvidia-smi --query-gpu" in command:
                return SimpleNamespace(exit_code=1, stdout="", stderr="unavailable")
            if "modinfo" in command:
                return SimpleNamespace(exit_code=0, stdout="580.196.11\n", stderr="")
            if "lspci" in command:
                return SimpleNamespace(exit_code=0, stdout="NVIDIA L20", stderr="")
            return SimpleNamespace(exit_code=1, stdout="", stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    result = gpu_profiles.detect_host_gpu(host["id"])
    driver = next(item for item in result["checks"] if item["name"] == "NVIDIA 驱动")
    assert driver["ok"] is True
    assert driver["detail"] == "580.196.11"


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


def test_delete_gpu_job_clears_os_config_reference(client):
    job = gpu_profiles.manager._new_job("install", profile={"name": "NVIDIA"}, components=["driver"])
    gpu_profiles.manager._persist(job)
    storage.set_setting(os_config._RECORDS_KEY, json.dumps([{
        "id": "os-config-1",
        "gpu_info": {"last_job_id": job["id"], "stress_host_id": "host-1"},
    }], ensure_ascii=False))

    assert gpu_profiles.manager.delete_job(job["id"]) is True

    records = json.loads(storage.get_setting(os_config._RECORDS_KEY, "[]"))
    assert "last_job_id" not in records[0]["gpu_info"]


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


@pytest.mark.parametrize("status", ["running", "paused"])
def test_restore_resets_interrupted_install_and_restarts_worker(client, monkeypatch, status):
    started = []

    class FakeThread:
        def __init__(self, target, args=(), daemon=False):
            started.append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(gpu_profiles.threading, "Thread", FakeThread)
    job = gpu_profiles.manager._new_job("install", profile={"name": "Ascend"}, components=["cann"], vendor="ascend")
    job["status"] = status
    job["progress"] = 67
    job["current_step"] = "install_cann"
    job["steps"] = [
        {"key": "install_dependencies", "title": "安装依赖", "status": "done"},
        {"key": "install_cann", "title": "安装 Toolkit+算子包", "status": "running", "upload_progress": {"file": "cann.run", "status": "uploading", "percent": 67}},
        {"key": "verify_cann", "title": "安装后验证", "status": "pending"},
    ]
    monkeypatch.setattr(gpu_profiles, "_save_setting", lambda name, value: storage.set_setting(
        f"stress.gpu.{name}", json.dumps(value, ensure_ascii=False),
    ))
    gpu_profiles.manager._persist(job)
    monkeypatch.setattr(gpu_profiles, "_setting", lambda name, default: json.loads(
        storage.get_setting(f"stress.gpu.{name}", json.dumps(default)),
    ))
    restored = gpu_profiles.GpuJobManager()
    restored.restore()
    restored_job = restored.get(job["id"])
    assert restored_job["status"] == "running"
    assert restored_job["progress"] == 0
    assert restored_job["current_step"] == ""
    assert [step["status"] for step in restored_job["steps"]] == ["pending", "pending", "pending"]
    assert "upload_progress" not in restored_job["steps"][1]
    assert any("已清零并重新开始" in line for line in restored_job["logs"])
    assert started == [(restored._run_ascend_script, (restored_job, "install_ascend"))]


def test_install_reuses_downloaded_package_without_downloading(monkeypatch, tmp_path):
    driver = tmp_path / "driver.run"
    driver.write_bytes(b"driver")
    package = {"id": "driver-local", "kind": "driver", "version": "580.196.11", "path": str(driver), "valid": True}
    job = {"id": "install-local", "profile": {"id": "profile-1", "driver_version": "580.196.11", "cuda_version": "12.9"}, "logs": []}
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [package])
    monkeypatch.setattr(gpu_profiles.manager, "download", lambda *args, **kwargs: pytest.fail("已下载安装包不应重复下载"))
    gpu_profiles.manager._ensure_package_with_download_job(job, "driver")
    assert "本地已就绪" in job["logs"][-1]


@pytest.mark.parametrize(("vendor", "components", "expected"), [
    ("nvidia", ["driver"], "安装：NVIDIA 驱动 580.196.11"),
    ("nvidia", ["cuda"], "安装：CUDA 12.9"),
    ("nvidia", ["driver", "cuda"], "安装：NVIDIA 驱动 580.196.11 + CUDA 12.9"),
    ("ascend", ["cann"], "安装：昇腾 CANN 9.2.1"),
    ("ascend", ["driver"], "安装：昇腾驱动（含固件）"),
    ("ascend", ["firmware", "driver", "cann"], "安装：昇腾驱动（含固件） + 昇腾 CANN 9.2.1"),
])
def test_gpu_install_names_distinguish_vendors_and_components(vendor, components, expected):
    profile = {"driver_version": "580.196.11", "cuda_version": "12.9", "cann_version": "9.2.1"}
    job = gpu_profiles.manager._new_job("install", profile=profile, components=components, vendor=vendor)
    assert job["name"] == expected
