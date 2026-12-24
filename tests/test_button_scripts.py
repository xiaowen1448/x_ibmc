import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from xibmc import storage, stress_button_scripts, stress_hosts
from xibmc.api.app import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "buttons.db")
    storage.init_db()
    storage.set_setting(stress_button_scripts._KEY, "{}")
    return TestClient(create_app())


def test_all_host_buttons_have_default_function_scripts(client):
    response = client.get("/api/stress/button-scripts")
    assert response.status_code == 200
    configs = response.json()["configs"]
    assert [item["action"] for item in configs] == [
        "install", "uninstall", "check", "stop_install", "start", "stop",
        "install_gpu_burn", "uninstall_gpu_burn", "install_nvidia", "uninstall_nvidia",
        "ascend_install_driver", "ascend_install_cann", "ascend_uninstall_cann",
        "ascend_uninstall_driver", "check_ascend", "check_nvidia_driver", "check_nvidia_cuda",
    ]
    assert all(not item["enabled"] for item in configs[:6])
    assert all(item["enabled"] for item in configs[6:])
    assert all(item["script"].startswith("set -euo pipefail") for item in configs)
    install = next(item for item in configs if item["action"] == "install")
    uninstall = next(item for item in configs if item["action"] == "uninstall")
    assert "apt-get" in install["script"] and "dnf" in install["script"]
    assert "gpu_burn" in install["script"] and "nvcc" in install["script"]
    assert "remove_package" in uninstall["script"] and "/usr/local/bin" in uninstall["script"]
    checks = {item["action"]: item for item in configs if item["action"].startswith("check_")}
    assert "nvidia-smi" in checks["check_nvidia_driver"]["script"]
    assert '"$NVIDIA_SMI" topo -m' in checks["check_nvidia_driver"]["script"]
    assert '"$NVIDIA_SMI" nvlink -s' in checks["check_nvidia_driver"]["script"]
    assert '"$NVIDIA_SMI" nvlink -c' in checks["check_nvidia_driver"]["script"]
    assert '--format=csv,noheader 2>/dev/null || true' in checks["check_nvidia_driver"]["script"]
    assert 'modinfo -F version nvidia' in checks["check_nvidia_driver"]["script"]
    assert '/proc/driver/nvidia/version' in checks["check_nvidia_driver"]["script"]
    assert "lsmod" in checks["check_nvidia_driver"]["script"]
    assert "nvcc" in checks["check_nvidia_cuda"]["script"]
    assert checks["check_nvidia_driver"]["target"] == "操作系统配置 / 主机列表 / GPU 驱动 / NVIDIA 驱动"
    assert checks["check_nvidia_cuda"]["target"] == "操作系统配置 / 主机列表 / GPU 驱动 / CUDA"
    by_action = {item["action"]: item for item in configs}
    assert by_action["ascend_install_driver"]["target"] == "压力测试 / 测试主机 / GPU 驱动 / 昇腾驱动"
    assert by_action["ascend_install_cann"]["target"] == "压力测试 / 测试主机 / GPU 驱动 / 昇腾 CANN"
    assert by_action["check_ascend"]["target"] == "压力测试 / 测试主机 / GPU 驱动 / 昇腾环境检测"
    assert "driver.run --full" in by_action["ascend_install_driver"]["script"]
    assert "groupadd" in by_action["ascend_install_driver"]["script"]
    assert "useradd" in by_action["ascend_install_driver"]["script"]
    assert by_action["ascend_install_driver"]["script"].index("ensure_ascend_user") < by_action["ascend_install_driver"]["script"].index("driver.run --full")
    assert "firmware.run --full" in by_action["ascend_install_driver"]["script"]
    assert by_action["ascend_install_driver"]["script"].index("driver.run --full") < by_action["ascend_install_driver"]["script"].index("firmware.run --full")
    assert "net-tools" in by_action["ascend_install_driver"]["script"]
    assert "pciutils" in by_action["ascend_install_driver"]["script"]
    assert "require_ascend_device" in by_action["ascend_install_driver"]["script"]
    assert "npu-smi info" in stress_button_scripts.get_config("check_ascend_driver")["script"]
    assert "python3-pip" in stress_button_scripts.get_config("ascend_install_dependencies")["script"]
    assert "install_cann_ops" in by_action["ascend_install_cann"]["script"]
    assert "--install --quiet" in by_action["ascend_install_cann"]["script"]
    assert "require_ascend_driver" in by_action["ascend_install_cann"]["script"]
    assert "import acl" in stress_button_scripts.get_config("ascend_verify_cann")["script"]
    assert "uninstall.sh" in by_action["ascend_uninstall_driver"]["script"]
    assert "npu-firmware/uninstall.sh" in by_action["ascend_uninstall_driver"]["script"]
    assert "npu-smi" in stress_button_scripts.get_config("ascend_verify_uninstall")["script"]
    assert "fetching Ascend driver" in stress_button_scripts.get_config("ascend_fetch_packages")["script"]
    assert "groupadd" in stress_button_scripts.get_config("ascend_configure_user")["script"]
    assert "install_ascend" not in by_action
    assert "uninstall_ascend" not in by_action
    assert "ascend_fetch_packages" not in by_action
    assert "ascend_configure_user" not in by_action
    assert "ascend_install_dependencies" not in by_action
    assert "ascend_verify_cann" not in by_action
    assert "ascend_verify_uninstall" not in by_action
    assert "check_ascend_driver" not in by_action
    assert "check_ascend_cann" not in by_action
    assert "ascend_install_firmware" not in by_action
    assert "ascend_uninstall_firmware" not in by_action
    assert "ascend_verify" not in by_action


def test_button_script_crud_and_reset(client):
    payload = {"enabled": True, "script": "set -e\necho '{host} {tool}'", "timeout": 42}
    saved = client.put("/api/stress/button-scripts/check", json=payload)
    assert saved.status_code == 200
    config = saved.json()["config"]
    assert config["enabled"] is True and config["timeout"] == 42
    assert config["customized"] is True
    assert client.post("/api/stress/button-scripts/check/reset").json()["config"]["customized"] is False
    assert client.put("/api/stress/button-scripts/missing", json=payload).status_code == 400
    assert client.put("/api/stress/button-scripts/check", json={"script": ""}).status_code == 400


def test_placeholders_are_shell_quoted():
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tool": "custom", "tools": {}}
    script, timeout = stress_button_scripts.render_script("check", host, {"tool": "name with spaces"})
    assert "'name with spaces'" in script
    assert timeout == 120


def test_gpu_button_scripts_use_profile_versions_and_urls(client, monkeypatch):
    from xibmc import gpu_profiles

    monkeypatch.setattr(gpu_profiles, "get_profile", lambda profile_id: {
        "driver_version": "620.85.02",
        "cuda_version": "13.4",
        "driver_url": "https://example.test/driver.run",
        "cuda_url": "https://example.test/cuda.run",
    })
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tool": "gpu-burn", "gpu_profile_id": "profile-1", "tools": {}}
    script, timeout = stress_button_scripts.render_script("install_nvidia", host)
    assert "620.85.02" in script and "13.4" in script
    assert "https://example.test/driver.run" in script and "https://example.test/cuda.run" in script
    assert "ln -sfn /usr/local/cuda/bin/nvcc /usr/local/bin/nvcc" in script
    assert "command -v nvcc" in script
    assert timeout == 7200
    gpu_script, _ = stress_button_scripts.render_script("install_gpu_burn", host)
    assert "github.com/gpu-burn/gpu_burn.git" in gpu_script


def test_ascend_install_script_installs_driver_before_firmware():
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tools": {}}
    script, _ = stress_button_scripts.render_script("install_ascend", host, {
        "components": "driver,firmware,cann",
        "ascend_user": "HwHiAiUser",
        "ascend_group": "HwHiAiUser",
        "cann_ops_url": "https://example.test/Ascend-cann-950-ops.run",
    })
    assert script.index('log "phase: fetch driver and firmware"') < script.index('log "phase: install driver"') < script.index('log "phase: install firmware"') < script.index('log "phase: install CANN Toolkit and operators"')
    assert script.index("groupadd") < script.index('log "phase: install driver"')
    assert script.index("useradd") < script.index('log "phase: install driver"')
    assert script.count("verify_driver") >= 4
    assert "installing Ascend CANN operator package" in script
    assert "net-tools" in script and "pciutils" in script
    assert "require_ascend_device" in script
    assert "require_ascend_driver" in script
    assert script.count("--install --quiet") >= 2
    assert "import acl" in script
    assert "{cann_url}" not in script
    assert "{cann_ops_url}" not in script


def test_ascend_driver_script_checks_device_and_installs_tools():
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tools": {}}
    script, _ = stress_button_scripts.render_script("ascend_install_driver", host, {
        "components": "driver,firmware",
    })
    assert "install_packages net-tools pciutils" in script
    assert script.index("require_ascend_device") < script.index("driver.run --full")
    assert "未检测到昇腾 NPU 设备" in script


def test_ascend_driver_dependencies_script_detects_and_installs():
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tools": {}}
    script, _ = stress_button_scripts.render_script("ascend_install_driver_dependencies", host)
    assert "checking Ascend driver dependencies" in script
    assert "for cmd in ifconfig lspci gcc make dkms" in script
    assert "net-tools pciutils build-essential dkms" in script
    assert "kernel-devel-$(uname -r)" in script
    assert "verifying Ascend driver dependencies" in script
    assert "Ascend driver dependencies are ready" in script


def test_ascend_cann_script_uses_quiet_mode_and_driver_preflight():
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tools": {}}
    script, _ = stress_button_scripts.render_script("ascend_install_cann", host, {
        "components": "cann",
        "cann_url": "https://example.test/Ascend-cann-toolkit.run",
        "cann_ops_url": "https://example.test/Ascend-cann-ops.run",
    })
    assert script.index("require_ascend_driver") < script.index("cann.run --install --quiet")
    assert '"$target" --install --quiet' in script


def test_ascend_hardware_preflight_only_runs_in_install_steps():
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tools": {}}
    configure_script, _ = stress_button_scripts.render_script("ascend_configure_user", host)
    dependencies_script, _ = stress_button_scripts.render_script("ascend_install_dependencies", host)
    driver_script, _ = stress_button_scripts.render_script("ascend_install_driver", host, {"components": "driver,firmware"})
    cann_script, _ = stress_button_scripts.render_script("ascend_install_cann", host, {"components": "cann"})
    assert "\nrequire_ascend_device\n" not in configure_script
    assert "\nrequire_ascend_device\n" not in dependencies_script
    assert "\nrequire_ascend_device\n" in driver_script
    assert "\nrequire_ascend_device\n" in cann_script


def test_ascend_stage_scripts_are_independent_and_shell_quoted():
    host = {"host": "10.0.0.8", "port": 22, "username": "root", "tools": {}}
    for action in (
        "ascend_fetch_packages", "ascend_install_driver_dependencies", "ascend_configure_user", "ascend_install_driver",
        "ascend_install_dependencies", "ascend_install_cann", "ascend_verify_cann",
        "ascend_uninstall_cann", "ascend_uninstall_driver", "ascend_verify_uninstall",
    ):
        script, _ = stress_button_scripts.render_script(action, host, {"components": "driver,firmware,cann"})
        assert script.startswith("set -euo pipefail")
        assert "{components}" not in script
        assert "{ascend_user}" not in script
        assert "{cann_url}" not in script


def test_ascend_context_includes_user_group_and_ops(monkeypatch):
    from xibmc import domestic_gpu_profiles

    monkeypatch.setattr(domestic_gpu_profiles, "get_profile", lambda profile_id: {
        "driver_url": "https://example.test/driver.run",
        "firmware_url": "https://example.test/firmware.run",
        "cann_url": "https://example.test/toolkit.run",
        "cann_ops_url": "https://example.test/ops.run",
        "ascend_user": "custom-user",
        "ascend_group": "custom-group",
    })
    values = stress_button_scripts.context_for({"host": "10.0.0.8", "tools": {}}, {"ascend_profile_id": "profile-1"})
    assert values["ascend_user"] == "custom-user"
    assert values["ascend_group"] == "custom-group"
    assert values["cann_ops_url"] == "https://example.test/ops.run"


def test_gpu_button_action_endpoint_starts_job(client, monkeypatch):
    host = client.post("/api/stress/hosts", json={"name": "node", "host": "10.0.0.8", "username": "root"}).json()["host"]
    stress_hosts.update_status(host["id"], "connected", "已连接")
    monkeypatch.setattr(stress_button_scripts.manager, "_execute", lambda job: None)
    response = client.post(f"/api/stress/hosts/{host['id']}/button-scripts/install_gpu_burn")
    assert response.status_code == 200
    assert client.get(f"/api/stress/install-jobs/{response.json()['job_id']}").json()["action"] == "install_gpu_burn"


def test_ascend_upload_skips_file_with_matching_sha256(tmp_path, monkeypatch):
    from xibmc import gpu_profiles

    driver = tmp_path / "Ascend-driver.run"
    driver.write_bytes(b"driver-package")
    driver_hash = stress_button_scripts._file_sha256(str(driver))
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [
        {"kind": "ascend_driver", "name": driver.name, "valid": True, "path": str(driver)},
    ])
    uploads = []
    progress = []

    class FakeTransport:
        def run(self, command, timeout):
            if command.startswith("sha256sum"):
                return SimpleNamespace(exit_code=0, stdout=f"{driver_hash}  {driver.name}\n", stderr="")
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def put_file(self, remote_path, local_path, callback=None):
            uploads.append((remote_path, local_path))

    result = stress_button_scripts._upload_local_ascend_packages(
        FakeTransport(),
        {"host": "10.0.0.8", "tools": {}},
        {"driver_url": f"https://example.test/{driver.name}", "components": "driver"},
        progress.append,
    )
    assert result["driver_local_path"] == f"/tmp/xibmc-ascend-packages/{driver.name}"
    assert uploads == []
    assert progress[0]["phase"] == "download_progress"
    assert progress[0]["status"] == "done"
    assert progress[0]["percent"] == 100
    assert progress[-1]["phase"] == "upload_progress"
    assert progress[-1]["status"] == "skipped"
    assert progress[-1]["sha256"] == driver_hash


def test_ascend_upload_reports_progress_and_verifies_hash(tmp_path, monkeypatch):
    from xibmc import gpu_profiles

    driver = tmp_path / "Ascend-driver.run"
    driver.write_bytes(b"driver-package")
    driver_hash = stress_button_scripts._file_sha256(str(driver))
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [
        {"kind": "ascend_driver", "name": driver.name, "valid": True, "path": str(driver)},
    ])
    state = {"hash": ""}
    progress = []

    class FakeTransport:
        def run(self, command, timeout):
            if command.startswith("sha256sum"):
                return SimpleNamespace(exit_code=0, stdout=f"{state['hash']}  {driver.name}\n" if state["hash"] else "", stderr="")
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def put_file(self, remote_path, local_path, callback=None):
            state["hash"] = driver_hash
            if callback:
                callback(driver.stat().st_size // 2, driver.stat().st_size)
                callback(driver.stat().st_size, driver.stat().st_size)

    stress_button_scripts._upload_local_ascend_packages(
        FakeTransport(),
        {"host": "10.0.0.8", "tools": {}},
        {"driver_url": f"https://example.test/{driver.name}", "components": "driver"},
        progress.append,
    )
    assert [item["status"] for item in progress][-1] == "done"
    assert any(item["status"] == "uploading" and item["percent"] == 50 for item in progress)
    assert progress[-1]["percent"] == 100
    assert progress[0]["phase"] == "download_progress"
    assert progress[0]["status"] == "done"
    assert progress[-1]["phase"] == "upload_progress"


def test_ascend_upload_processes_firmware_and_driver(tmp_path, monkeypatch):
    from xibmc import gpu_profiles

    firmware = tmp_path / "Ascend-firmware.run"
    driver = tmp_path / "Ascend-driver.run"
    firmware.write_bytes(b"firmware-package")
    driver.write_bytes(b"driver-package")
    hashes = {
        firmware.name: stress_button_scripts._file_sha256(str(firmware)),
        driver.name: stress_button_scripts._file_sha256(str(driver)),
    }
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [
        {"kind": "ascend_firmware", "name": firmware.name, "valid": True, "path": str(firmware)},
        {"kind": "ascend_driver", "name": driver.name, "valid": True, "path": str(driver)},
    ])
    remote_hashes = {}
    uploads = []
    progress = []

    class FakeTransport:
        def run(self, command, timeout):
            if command.startswith("sha256sum"):
                filename = command.split()[-1].rsplit("/", 1)[-1]
                value = remote_hashes.get(filename)
                return SimpleNamespace(exit_code=0 if value else 1, stdout=f"{value}  {filename}\n" if value else "", stderr="")
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def put_file(self, remote_path, local_path, callback=None):
            filename = remote_path.rsplit("/", 1)[-1]
            uploads.append(filename)
            remote_hashes[filename] = hashes[filename]
            if callback:
                callback(100, 100)

    result = stress_button_scripts._upload_local_ascend_packages(
        FakeTransport(),
        {"host": "10.0.0.8", "tools": {}},
        {
            "components": "driver,firmware",
            "driver_url": f"https://example.test/{driver.name}",
            "firmware_url": f"https://example.test/{firmware.name}",
        },
        progress.append,
    )

    assert uploads == [firmware.name, driver.name]
    assert result["firmware_local_path"].endswith(firmware.name)
    assert result["driver_local_path"].endswith(driver.name)
    assert {item["component"] for item in progress} == {"firmware", "driver"}
    assert {item["file"] for item in progress} == {firmware.name, driver.name}


def test_ascend_upload_only_processes_selected_components(tmp_path, monkeypatch):
    from xibmc import gpu_profiles

    driver = tmp_path / "Ascend-driver.run"
    cann = tmp_path / "Ascend-cann.run"
    driver.write_bytes(b"driver-package")
    cann.write_bytes(b"cann-package")
    driver_hash = stress_button_scripts._file_sha256(str(driver))
    cann_hash = stress_button_scripts._file_sha256(str(cann))
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [
        {"kind": "ascend_driver", "name": driver.name, "valid": True, "path": str(driver)},
        {"kind": "ascend_cann", "name": cann.name, "valid": True, "path": str(cann)},
    ])
    progress = []

    class FakeTransport:
        def run(self, command, timeout):
            hash_value = cann_hash if cann.name in command else driver_hash
            return SimpleNamespace(exit_code=0, stdout=f"{hash_value}  package.run\n", stderr="")

        def put_file(self, remote_path, local_path, callback=None):
            raise AssertionError("哈希一致时不应上传")

    result = stress_button_scripts._upload_local_ascend_packages(
        FakeTransport(),
        {"host": "10.0.0.8", "tools": {}},
        {
            "components": "cann",
            "driver_url": f"https://example.test/{driver.name}",
            "cann_url": f"https://example.test/{cann.name}",
        },
        progress.append,
    )
    assert "driver_local_path" not in result
    assert result["cann_local_path"].endswith(cann.name)
    assert {item["file"] for item in progress} == {cann.name}


def test_ascend_upload_downloads_missing_local_package(tmp_path, monkeypatch):
    from xibmc import domestic_gpu_packages, domestic_gpu_profiles, gpu_profiles

    cann = tmp_path / "Ascend-cann.run"
    cann.write_bytes(b"cann-package")
    package = {"kind": "ascend_cann", "name": cann.name, "valid": True, "path": str(cann)}
    state = {"ready": False}
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [package] if state["ready"] else [])
    monkeypatch.setattr(domestic_gpu_profiles, "get_profile", lambda profile_id: {"id": profile_id, "name": "A2"})

    def start_download(profile, component, url=""):
        state["ready"] = True
        return {"id": "download-1", "status": "success", "progress": 100, "path": str(cann)}

    monkeypatch.setattr(domestic_gpu_packages, "start_download", start_download)
    progress = []
    remote_hash = {"value": ""}

    class FakeTransport:
        def run(self, command, timeout):
            if command.startswith("sha256sum"):
                return SimpleNamespace(exit_code=0, stdout=f"{remote_hash['value']}  {cann.name}\n" if remote_hash["value"] else "", stderr="")
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def put_file(self, remote_path, local_path, callback=None):
            remote_hash["value"] = stress_button_scripts._file_sha256(local_path)
            if callback:
                callback(cann.stat().st_size, cann.stat().st_size)

    result = stress_button_scripts._upload_local_ascend_packages(
        FakeTransport(),
        {"host": "10.0.0.8", "tools": {}},
        {
            "components": "cann",
            "ascend_profile_id": "profile-1",
            "cann_url": f"https://example.test/{cann.name}",
        },
        progress.append,
    )
    assert result["cann_local_path"].endswith(cann.name)
    assert any(item["status"] == "downloading" for item in progress)
    assert any(item["phase"] == "download_progress" and item["status"] == "done" for item in progress)


def test_ascend_install_driver_reuses_remote_packages_without_upload(client, monkeypatch):
    from xibmc.logpull import transports

    scripts = []

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def put_text(self, path, content):
            scripts.append(content)

        def run_privileged(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

        def run(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(
        stress_button_scripts,
        "_upload_local_ascend_packages",
        lambda *args, **kwargs: pytest.fail("安装驱动步骤不应重复上传安装包"),
    )

    result = stress_button_scripts.execute(
        "ascend_install_driver",
        {
            "id": "node", "host": "10.0.0.8", "port": 22, "username": "root", "password": "pw",
            "tools": {}, "transport": "ssh", "system_type": "linux",
        },
        {
            "components": "driver,firmware",
            "driver_url": "https://example.test/Ascend-driver.run",
            "firmware_url": "https://example.test/Ascend-firmware.run",
        },
    )

    assert result["ok"] is True
    assert "DRIVER_LOCAL=/tmp/xibmc-ascend-packages/Ascend-driver.run" in scripts[0]
    assert "FIRMWARE_LOCAL=/tmp/xibmc-ascend-packages/Ascend-firmware.run" in scripts[0]


def test_nvidia_install_uploads_local_packages_first(client, monkeypatch, tmp_path):
    from xibmc import gpu_profiles
    from xibmc.logpull import transports

    driver = tmp_path / "NVIDIA-Linux-x86_64-620.85.02.run"
    cuda = tmp_path / "cuda_13.4_620.85.02_linux.run"
    driver.write_text("driver")
    cuda.write_text("cuda")
    monkeypatch.setattr(gpu_profiles, "get_profile", lambda profile_id: {
        "driver_version": "620.85.02", "cuda_version": "13.4",
        "driver_url": "https://example.test/driver.run", "cuda_url": "https://example.test/cuda.run",
    })
    monkeypatch.setattr(gpu_profiles, "list_packages", lambda: [
        {"kind": "driver", "version": "620.85.02", "valid": True, "path": str(driver)},
        {"kind": "cuda", "version": "13.4", "valid": True, "path": str(cuda)},
    ])
    uploads = []
    scripts = []

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def put_file(self, remote_path, local_path):
            uploads.append((remote_path, local_path))

        def put_text(self, path, content):
            scripts.append(content)

        def run_privileged(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

        def run(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def close(self):
            pass

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    result = stress_button_scripts.execute("install_nvidia", {
        "id": "node", "host": "10.0.0.8", "port": 22, "username": "root", "password": "pw",
        "tool": "gpu-burn", "gpu_profile_id": "profile-1", "tools": {}, "transport": "ssh",
    })
    assert result["ok"] is True
    assert len(uploads) == 2
    assert any("NVIDIA-Linux-x86_64-620.85.02.run" in remote for remote, _ in uploads)
    assert any("cuda_13.4_620.85.02_linux.run" in remote for remote, _ in uploads)
    assert "DRIVER_LOCAL=/tmp/xibmc-gpu-button-" in scripts[0]
    assert "CUDA_LOCAL=/tmp/xibmc-gpu-button-" in scripts[0]


def test_legacy_example_script_is_upgraded_to_detailed_default(client):
    storage.set_setting(stress_button_scripts._KEY, json.dumps({
        "install": {"enabled": True, "script": "set -euo pipefail\n# 示例：验证工具已由自定义脚本安装\ncommand -v {tool}\n", "timeout": 30},
    }))
    config = stress_button_scripts.get_config("install")
    assert "apt-get" in config["script"]
    assert config["enabled"] is True and config["timeout"] == 30


def test_execute_uploads_script_and_uses_privileged_shell(client, monkeypatch):
    from xibmc.logpull import transports

    client.put("/api/stress/button-scripts/check", json={"enabled": True, "script": "command -v {tool}", "timeout": 30})
    calls = []

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            calls.append("connect")

        def put_text(self, path, content):
            calls.append(("upload", content))

        def run_privileged(self, command, timeout):
            calls.append(("run", command, timeout))
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

        def run(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def close(self):
            calls.append("close")

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    result = stress_button_scripts.execute("check", {"id": "node", "host": "10.0.0.8", "port": 22, "username": "root", "password": "pw", "tool": "stress-ng", "tools": {}, "transport": "ssh"})
    assert result["ok"] is True and result["output"] == "ok"
    assert calls[0] == "connect" and calls[-1] == "close"
    assert calls[2][0] == "run" and calls[2][2] == 30


def test_start_hook_failure_blocks_runtime(client, monkeypatch):
    from xibmc.api.routes import stress as route

    host = client.post("/api/stress/hosts", json={"name": "node", "host": "10.0.0.8", "username": "root"}).json()["host"]
    client.put("/api/stress/button-scripts/start", json={"enabled": True, "script": "exit 3", "timeout": 10})
    monkeypatch.setattr(stress_button_scripts, "execute", lambda *args, **kwargs: {"ok": False, "output": "space low", "exit_code": 3})
    monkeypatch.setattr(route.runtime_manager, "start", lambda payload: pytest.fail("runtime must not start"))
    response = client.post(f"/api/stress/hosts/{host['id']}/start")
    assert response.status_code == 400
    assert "启动功能脚本失败" in response.json()["detail"]


def test_custom_install_job_is_listed_and_stoppable(client, monkeypatch):
    host = client.post("/api/stress/hosts", json={"name": "node", "host": "10.0.0.8", "username": "root"}).json()["host"]
    client.put("/api/stress/button-scripts/install", json={"enabled": True, "script": "set -e\necho install", "timeout": 30})
    monkeypatch.setattr(stress_button_scripts.manager, "_execute", lambda job: None)
    job_id = stress_button_scripts.manager.start(host["id"])
    assert client.get(f"/api/stress/install-jobs/{job_id}").status_code == 200
    assert client.get("/api/stress/install-jobs").json()["jobs"][0]["kind"] == "button_install"
    monkeypatch.setattr(stress_button_scripts.manager, "cancel", lambda job_id: True)
    assert client.post(f"/api/stress/install-jobs/{job_id}/stop").json()["ok"] is True
