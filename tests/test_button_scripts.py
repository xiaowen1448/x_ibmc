import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from xibmc import storage, stress_button_scripts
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
    assert [item["action"] for item in configs] == ["install", "uninstall", "check", "stop_install", "start", "stop", "install_gpu_burn", "uninstall_gpu_burn", "install_nvidia", "uninstall_nvidia", "install_ascend", "uninstall_ascend", "check_ascend", "check_nvidia_driver", "check_nvidia_cuda", "check_ascend_driver", "check_ascend_cann"]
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
    assert "nvidia-smi topo -m" in checks["check_nvidia_driver"]["script"]
    assert "nvidia-smi nvlink -s" in checks["check_nvidia_driver"]["script"]
    assert "nvidia-smi nvlink -c" in checks["check_nvidia_driver"]["script"]
    assert "lsmod" in checks["check_nvidia_driver"]["script"]
    assert "nvcc" in checks["check_nvidia_cuda"]["script"]
    assert "npu-smi" in checks["check_ascend_driver"]["script"]
    assert "ccec" in checks["check_ascend_cann"]["script"]
    assert checks["check_nvidia_driver"]["target"] == "远端 Linux NVIDIA GPU 主机"
    assert checks["check_ascend_cann"]["target"] == "远端 Linux 昇腾 GPU 主机"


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
    assert timeout == 7200
    gpu_script, _ = stress_button_scripts.render_script("install_gpu_burn", host)
    assert "github.com/gpu-burn/gpu_burn.git" in gpu_script


def test_gpu_button_action_endpoint_starts_job(client, monkeypatch):
    host = client.post("/api/stress/hosts", json={"name": "node", "host": "10.0.0.8", "username": "root"}).json()["host"]
    monkeypatch.setattr(stress_button_scripts.manager, "_execute", lambda job: None)
    response = client.post(f"/api/stress/hosts/{host['id']}/button-scripts/install_gpu_burn")
    assert response.status_code == 200
    assert client.get(f"/api/stress/install-jobs/{response.json()['job_id']}").json()["action"] == "install_gpu_burn"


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
