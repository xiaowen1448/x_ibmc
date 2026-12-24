import json
import time
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from xibmc import storage, stress_hosts
from xibmc.api.app import create_app
from xibmc.stress_runtime import linux_command, manager, normalize_request, selected_kinds
from xibmc.stress_workers import GPU_WORKER, METRICS_WORKER


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "stress.db")
    storage.init_db()


@pytest.fixture
def client(temp_db):
    return TestClient(create_app())


def test_host_password_is_encrypted_and_not_returned(temp_db):
    host = stress_hosts.save_host({
        "name": "GPU-01", "host": "192.168.10.24", "username": "root",
        "password": "secret", "transport": "ssh", "port": 22,
    })
    assert "password" not in host
    raw = storage.get_setting("stress.hosts")
    assert "secret" not in raw
    assert stress_hosts.get_host(host["id"])["password"] == "secret"
    assert stress_hosts.list_hosts()[0]["connection_status"] == "not_logged_in"


def test_disconnected_host_cannot_start_install(temp_db, monkeypatch):
    from xibmc import gpu_profiles

    host = stress_hosts.save_host({
        "name": "disconnected", "host": "192.0.2.71", "username": "root",
        "password": "secret", "transport": "ssh", "port": 22,
    })
    stress_hosts.update_status(host["id"], "disconnected", "SSH 已断开")
    client = TestClient(create_app())
    monkeypatch.setattr(gpu_profiles.manager, "start_auto", lambda *args, **kwargs: pytest.fail("不应启动安装任务"))
    response = client.post(f"/api/stress/hosts/{host['id']}/gpu-auto-install", json={"components": ["driver"]})
    assert response.status_code == 400
    assert response.json()["detail"] == "SSH 服务器无法连接"


def test_list_hosts_recovers_stale_install_status(client):
    host = stress_hosts.save_host({
        "name": "stale-install", "host": "192.0.2.70", "username": "root",
        "password": "secret", "transport": "ssh", "port": 22,
    })
    stress_hosts.update_task_status(host["id"], "安装工具中")
    response = client.get("/api/stress/hosts")
    assert response.status_code == 200
    updated = next(item for item in response.json()["hosts"] if item["id"] == host["id"])
    assert updated["task_status"] == "已就绪"


def test_multi_kind_99_percent_normalization():
    payload = {"kinds": ["cpu", "memory", "gpu"], "percent": 99, "mode": "remote", "host_id": "host-1"}
    params = normalize_request(payload)
    assert params.kind == "all"
    assert params.cpu_percent == 99
    assert params.mem_percent == 99
    assert selected_kinds(params, payload) == ["cpu", "memory", "gpu"]


def test_linux_commands_use_selected_percent_and_tool():
    params = normalize_request({"kinds": ["cpu", "memory", "gpu"], "percent": 99, "duration_min": 10})
    tools = {"cuda_driver": True, "cuda_library": "/usr/local/corex-4.3.6/lib64/libcuda.so.1"}
    assert "--cpu-load 99" in linux_command(params, "cpu", tools, {})
    assert "--vm-bytes 99%" in linux_command(params, "memory", tools, {})
    gpu = linux_command(params, "gpu", tools, {"tool": "cuda-driver"})
    assert "gpu_stress_worker.py" in gpu
    assert "--memory-percent 99" in gpu


def test_cpu_and_memory_use_independent_durations():
    params = normalize_request({"kinds": ["x86cpu", "memory"], "duration_min": 10, "cpu_duration_min": 20, "memory_duration_min": 35})
    assert params.duration_min == 35
    assert "--timeout 1200s" in linux_command(params, "x86cpu", {"stress_ng": True}, {})
    assert "--timeout 2100s" in linux_command(params, "memory", {"stress_ng": True}, {})


def test_custom_command_uses_nproc_for_auto_workers():
    from xibmc.stress_tools import command_for

    params = normalize_request({"kinds": ["cpu"], "workers": 0})
    command = command_for({"command": "{tool} --cpu {workers}"}, "/tmp/stress-ng", 60, "cpu", params)
    assert "--cpu $(nproc)" in command


def test_tool_binary_name_uses_associated_source(monkeypatch):
    from xibmc import stress_sources, stress_runtime

    monkeypatch.setattr(stress_sources, "get_source", lambda source_id: {"name": "stress-ng"})
    assert stress_runtime.tool_binary_name({"id": "custom", "name": "内存cpu测试99%", "source_id": "source-1"}) == "stress-ng"


def test_worker_scripts_are_valid_python():
    compile(GPU_WORKER, "gpu_stress_worker.py", "exec")
    compile(METRICS_WORKER, "stress_metrics.py", "exec")


def test_host_api_lifecycle(client):
    response = client.post("/api/stress/hosts", json={
        "name": "node", "host": "10.0.0.8", "username": "root", "password": "pw",
    })
    assert response.status_code == 200
    host = response.json()["host"]
    listing = client.get("/api/stress/hosts").json()["hosts"]
    assert listing[0]["id"] == host["id"]
    assert "password" not in listing[0]
    assert client.delete(f"/api/stress/hosts/{host['id']}").json()["ok"] is True


def test_create_host_reuses_same_endpoint(client):
    payload = {"name": "node", "host": "10.0.0.14", "username": "root", "password": "pw"}
    first = client.post("/api/stress/hosts", json=payload).json()["host"]
    second_response = client.post("/api/stress/hosts", json=payload)
    assert second_response.status_code == 200
    assert second_response.json()["existing"] is True
    assert second_response.json()["host"]["id"] == first["id"]
    assert len(client.get("/api/stress/hosts").json()["hosts"]) == 1


def test_update_host_rejects_duplicate_endpoint(client):
    first = client.post("/api/stress/hosts", json={"host": "10.0.0.14", "username": "root"}).json()["host"]
    second = client.post("/api/stress/hosts", json={"host": "10.0.0.15", "username": "root"}).json()["host"]
    response = client.put(f"/api/stress/hosts/{second['id']}", json={"host": first["host"]})
    assert response.status_code == 400
    assert "已存在" in response.json()["detail"]
    assert len(client.get("/api/stress/hosts").json()["hosts"]) == 2


def test_host_endpoint_allows_different_users_and_ports(client):
    for payload in (
        {"host": "10.0.0.14", "username": "root", "port": 22},
        {"host": "10.0.0.14", "username": "admin", "port": 22},
        {"host": "10.0.0.14", "username": "root", "port": 2222},
    ):
        assert client.post("/api/stress/hosts", json=payload).status_code == 200
    assert len(client.get("/api/stress/hosts").json()["hosts"]) == 3


def test_reuse_endpoint_is_atomic_under_concurrent_creation(client):
    from concurrent.futures import ThreadPoolExecutor

    payload = {"host": "10.0.0.16", "username": "root", "password": "pw"}

    def create_host(_index):
        return client.post("/api/stress/hosts", json=payload).json()["host"]["id"]

    with ThreadPoolExecutor(max_workers=4) as executor:
        host_ids = list(executor.map(create_host, range(4)))
    assert len(set(host_ids)) == 1
    assert len(client.get("/api/stress/hosts").json()["hosts"]) == 1


def test_detected_gpu_versions_normalize_command_output():
    from xibmc.stress_runtime import detected_gpu_versions

    assert detected_gpu_versions(
        "NVIDIA H20-3e, 580.196.11",
        "Build cuda_12.9.r12.9/compiler.36037853_0",
    ) == ("580.196.11", "12.9")
    assert detected_gpu_versions("580.196.11", "release 13.4, V13.4.0") == ("580.196.11", "13.4")
    assert detected_gpu_versions("", "12.9") == ("", "12.9")
    assert detected_gpu_versions("", "version unknown") == ("", "")


def test_component_detection_only_returns_requested_component(client, monkeypatch):
    from xibmc.logpull import transports

    class Result:
        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.stderr = ""
            self.exit_code = exit_code

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout=0):
            if command == "cat /etc/os-release":
                return Result('ID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04 LTS"\n')
            if "nvcc --version" in command:
                return Result("release 12.9")
            if "driver_version" in command:
                return Result("580.196.11\n")
            if "nvidia-smi" in command:
                return Result("/usr/bin/nvidia-smi")
            if "nvcc" in command:
                return Result("/usr/local/cuda/bin/nvcc")
            return Result("", 1)

        def close(self):
            pass

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    host = client.post("/api/stress/hosts", json={"host": "192.0.2.136", "username": "root"}).json()["host"]
    cuda = client.post(f"/api/stress/hosts/{host['id']}/check-tools", params={"component": "cuda", "vendor": "nvidia"})
    assert cuda.status_code == 200
    assert [item["name"] for item in cuda.json()["display_checks"]] == ["CUDA Toolkit"]
    assert cuda.json()["display_checks"][0]["detail"] == "12.9"
    driver = client.post(f"/api/stress/hosts/{host['id']}/check-tools", params={"component": "driver", "vendor": "nvidia"})
    assert driver.status_code == 200
    assert [item["name"] for item in driver.json()["display_checks"]] == ["NVIDIA 驱动"]
    assert driver.json()["display_checks"][0]["detail"] == "580.196.11"


def test_gpu_uninstall_accepts_single_component(client, monkeypatch):
    from xibmc import gpu_profiles

    calls = []
    monkeypatch.setattr(gpu_profiles.manager, "start_uninstall", lambda host_id, components=None: calls.append(components) or "job-1")
    host = client.post("/api/stress/hosts", json={"host": "192.0.2.137", "username": "root"}).json()["host"]
    response = client.post(f"/api/stress/hosts/{host['id']}/gpu-uninstall", params={"components": "cuda"})
    assert response.status_code == 200
    assert response.json()["job_id"] == "job-1"
    assert calls == [["cuda"]]


def test_runtime_local_run_records_metrics_and_logs(client, monkeypatch):
    def fake_local(run):
        run.metrics.append({"timestamp": time.time(), "cpu_percent": 99, "memory_total_bytes": 100, "memory_used_bytes": 99, "memory_available_bytes": 1, "gpus": []})
        run.result = {"kinds": {"cpu": {"iterations": 1}}}
        manager._log(run, "fake local workload completed")

    monkeypatch.setattr(manager, "_run_local", fake_local)
    response = client.post("/api/stress/v2/run", json={
        "mode": "local", "kinds": ["cpu", "memory", "gpu"], "duration_min": 1, "percent": 99,
    })
    assert response.status_code == 200
    run_id = response.json()["run_id"]
    for _ in range(100):
        detail = client.get(f"/api/stress/v2/runs/{run_id}").json()
        if detail["status"] != "running":
            break
        time.sleep(0.01)
    assert detail["status"] == "done"
    assert detail["metrics"][0]["cpu_percent"] == 99
    assert detail["params"]["password"] == ""
    assert any("fake local workload completed" in line for line in detail["logs"])


def test_preview_contains_per_resource_parameters(client):
    response = client.post("/api/stress/v2/preview", json={
        "mode": "remote", "host_id": "node-1", "kinds": ["cpu", "memory", "gpu"],
        "duration_min": 10, "percent": 99, "tool": "cuda-driver",
    })
    assert response.status_code == 200
    result = response.json()
    assert result["parameter_summary"]["duration_sec"] == 600
    assert result["parameter_summary"]["cpu"]["percent"] == 99
    assert result["parameter_summary"]["memory"]["percent"] == 99
    assert result["parameter_summary"]["gpu"]["memory_percent"] == 99
    assert "--cpu-load 99" in result["commands"]["cpu"]
    assert "--vm-bytes 99%" in result["commands"]["memory"]
    assert "--memory-percent 99" in result["commands"]["gpu"]


def test_remote_linux_launches_all_kinds_and_collects_metrics(monkeypatch, temp_db):
    from xibmc.logpull import transports

    class Result:
        def __init__(self, stdout="", exit_code=0, stderr=""):
            self.stdout, self.exit_code, self.stderr = stdout, exit_code, stderr

    class FakeTransport:
        instances = []

        def __init__(self, *args, **kwargs):
            self.launched = 0
            self.polls = 0
            self.os_family = "linux"
            FakeTransport.instances.append(self)

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            commands.append(command)
            return Result()

        def put_text(self, path, content):
            pass

        def run(self, command, timeout=0):
            if command.startswith("ls "):
                self.polls += 1
                return Result(str(self.launched if self.polls > 1 else 0))
            if command.startswith("stress-ng"):
                return Result("stress-ng completed")
            if command.startswith("python3 /tmp/xibmc-stress-tools/stress_metrics.py"):
                return Result(json.dumps({"timestamp": time.time(), "cpu_percent": 99, "memory_total_bytes": 100, "memory_used_bytes": 99, "memory_available_bytes": 1, "gpus": []}))
            if command.startswith("cat /root/.xibmc-stress-") and ".rc" in command:
                return Result("0")
            if command.startswith("cat /root/.xibmc-stress-"):
                return Result("worker log")
            return Result("/usr/bin/stress-ng")

        def run_privileged(self, command, timeout=0):
            if command.startswith("setsid "):
                self.launched += 1
                return Result(str(1000 + self.launched))
            if command.startswith("id -u"):
                return Result("0")
            if command.startswith("find /usr/local"):
                return Result("/usr/local/corex-4.3.6/lib64/libcuda.so.1")
            return Result("")

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    run_id = manager.start({
        "mode": "remote", "host": "192.0.2.1", "username": "root", "password": "pw",
        "kinds": ["cpu", "memory", "gpu"], "duration_min": 1, "percent": 99,
    })
    for _ in range(100):
        run = manager.get(run_id)
        if run and run.status not in ("pending", "running"):
            break
        time.sleep(0.05)
    assert run.status == "done", run.result
    assert FakeTransport.instances[-1].launched == 3
    assert run.metrics[-1]["cpu_percent"] == 99
    assert set(run.result["kinds"]) == {"cpu", "memory", "gpu"}


def test_remote_disk_waits_for_exit_code_and_captures_metrics(monkeypatch, temp_db):
    from xibmc import stress_runtime, stress_tools
    from xibmc.logpull import transports

    class Result:
        def __init__(self, stdout="", exit_code=0, stderr=""):
            self.stdout, self.exit_code, self.stderr = stdout, exit_code, stderr

    class FakeTransport:
        instances = []

        def __init__(self, *args, **kwargs):
            self.polls = 0
            self.scripts = []
            FakeTransport.instances.append(self)

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command.startswith("if [ -f "):
                self.polls += 1
                return Result("0" if self.polls > 1 else "")
            if command.startswith("python3 /tmp/xibmc-stress-tools/stress_metrics.py"):
                return Result(json.dumps({
                    "timestamp": time.time(), "cpu_percent": 12.5,
                    "memory_total_bytes": 100, "memory_used_bytes": 50,
                    "memory_available_bytes": 50, "gpus": [],
                    "disk_read_bytes_sec": 1024, "disk_write_bytes_sec": 2048,
                }))
            if command.startswith("cat ") and command.endswith(".rc"):
                return Result("0")
            return Result("")

        def read_text(self, path):
            return json.dumps({"jobs": [{
                "jobname": "seq-read", "error": 0,
                "read": {"bw_bytes": 1048576, "iops": 1, "total_ios": 1, "runtime": 1000},
            }]})

        def run_privileged(self, command, timeout=0):
            if command.startswith("setsid "):
                self.scripts.append(command)
                return Result("4321")
            return Result("")

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_runtime, "ensure_linux_tools", lambda *args, **kwargs: {})
    monkeypatch.setattr(stress_runtime, "linux_command", lambda *args, **kwargs: "fio --name=seq-read")
    monkeypatch.setattr(stress_runtime.storage_test, "collect_device_metadata", lambda *args, **kwargs: {})
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: None)

    runtime = stress_runtime.RuntimeManager()
    run_id = runtime.start({
        "mode": "remote", "host": "192.0.2.134", "username": "root", "password": "pw",
        "kinds": ["disk"], "duration_min": 1, "tool": "fio",
        "disk_options": {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read"]},
    })
    for _ in range(100):
        run = runtime.get(run_id)
        if run and run.status not in ("pending", "running"):
            break
        time.sleep(0.02)

    assert run.status == "done", run.result
    assert run.result["kinds"]["disk"]["exit_code"] == 0
    assert run.metrics[-1]["disk_write_bytes_sec"] == 2048
    assert any("{ fio --name=seq-read; } > " in script for script in FakeTransport.instances[0].scripts)
    assert any("printf" in script and "$? > " in script for script in FakeTransport.instances[0].scripts)


def test_task_create_edit_start_and_status(client, monkeypatch):
    def fake_local(run):
        run.result = {"kinds": {"cpu": {"iterations": 1}}}

    monkeypatch.setattr(manager, "_run_local", fake_local)
    response = client.post("/api/stress/tasks", json={
        "name": "本地综合压测", "mode": "local", "kinds": ["cpu", "memory", "gpu"],
        "duration_min": 1, "percent": 99, "tool": "auto",
    })
    assert response.status_code == 200
    task = response.json()["task"]
    updated = client.put(f"/api/stress/tasks/{task['id']}", json={
        "name": "本地综合压测-编辑", "mode": "local", "kinds": ["cpu"],
        "duration_min": 1, "percent": 95, "tool": "stress-ng",
    })
    assert updated.json()["task"]["name"] == "本地综合压测-编辑"
    started = client.post(f"/api/stress/tasks/{task['id']}/start")
    assert started.status_code == 200
    for _ in range(100):
        current = client.get("/api/stress/tasks").json()["tasks"][0]
        if current["last_status"] == "done":
            break
        time.sleep(0.02)
    assert current["last_status"] == "done"
    assert current["last_run_id"]


def test_os_account_resolve_for_password_autofill(client):
    response = client.post("/api/settings/accounts", json={
        "username": "root", "password": "secret", "scope": "os", "note": "GPU node",
        "system_type": "linux", "distro": "openeuler",
    })
    assert response.status_code == 200
    account = response.json()["items"][0]
    resolved = client.get(f"/api/settings/accounts/{account['id']}/resolve").json()["credential"]
    assert resolved["username"] == "root"
    assert resolved["password"] == "secret"
    assert resolved["system_type"] == "linux"
    assert resolved["distro"] == "openeuler"


def test_stress_host_stores_system_category(client):
    response = client.post("/api/stress/hosts", json={
        "name": "openEuler node", "host": "192.0.2.10", "username": "root", "password": "pw",
        "system_type": "linux", "distro": "openeuler", "transport": "ssh",
    })
    assert response.status_code == 200
    host = response.json()["host"]
    assert host["system_type"] == "linux"
    assert host["distro"] == "openeuler"


def test_adaptive_host_system_and_edit_credential(client):
    created = client.post("/api/stress/hosts", json={
        "name": "adaptive node", "host": "192.0.2.12", "username": "root", "password": "saved-secret",
        "system_type": "adaptive", "distro": "adaptive", "transport": "ssh",
    }).json()["host"]
    assert created["system_type"] == "adaptive"
    credential = client.get(f"/api/stress/hosts/{created['id']}/credential")
    assert credential.status_code == 200
    assert credential.json() == {"username": "root", "password": "saved-secret"}
    assert client.get("/api/stress/hosts/missing/credential").status_code == 404


def test_vendor_password_resolve_for_eye_toggle(client):
    response = client.get("/api/settings/credentials/resolve")
    assert response.status_code == 200
    items = response.json()["items"]
    assert items
    assert all("password" in item for item in items)


def test_host_test_parameters_are_editable(client):
    created = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.11", "username": "root", "password": "pw",
        "kinds": ["cpu"], "duration_min": 5, "percent": 80, "tool": "stress-ng",
    }).json()["host"]
    updated = client.put(f"/api/stress/hosts/{created['id']}", json={
        "name": "node", "host": "192.0.2.11", "username": "root",
        "kinds": ["cpu", "memory", "gpu"], "duration_min": 10, "percent": 99, "tool": "auto",
    }).json()["host"]
    assert updated["kinds"] == ["cpu", "memory", "gpu"]
    assert updated["duration_min"] == 10
    assert updated["percent"] == 99
    assert updated["task_status"] == "已就绪"


def test_host_partial_parameter_update_keeps_connection_info(client):
    created = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.73", "username": "root", "password": "pw",
    }).json()["host"]
    response = client.put(f"/api/stress/hosts/{created['id']}", json={"percent": 88, "parameter_id": "param-1"})
    assert response.status_code == 200
    updated = response.json()["host"]
    assert updated["host"] == "192.0.2.73"
    assert updated["username"] == "root"
    assert updated["percent"] == 88
    assert updated["parameter_id"] == "param-1"


def test_host_connection_edit_invalidates_previous_tool_state(client):
    created = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.74", "username": "root", "password": "pw",
    }).json()["host"]
    stress_hosts.update_status(created["id"], "connected", "ready", {"custom_by_kind": {"disk": {"custom_tool": {"id": "fio"}}}})
    response = client.put(f"/api/stress/hosts/{created['id']}", json={"host": "192.0.2.75"})
    assert response.status_code == 200
    updated = response.json()["host"]
    assert updated["connection_status"] == "not_logged_in"
    assert updated["tools"] == {}


def test_custom_stress_tool_registry_and_preview(client, tmp_path, monkeypatch):
    from xibmc import stress_tools

    monkeypatch.setattr(stress_tools, "_ROOT", tmp_path / "stress_tools")
    response = client.post("/api/stress/tools", data={
        "name": "Custom GPU Burn",
        "description": "test tool",
        "system_types": "linux,openeuler",
        "dependencies": "CUDA 10.2",
        "hardware_types": "Iluvatar MR-V100",
        "command": "{tool} -d {duration}",
        "build_command": "",
        "source_text": "print('ok')",
        "kinds": "gpu",
        "gpu_profile_id": "nvidia-570-cuda128",
    })
    assert response.status_code == 200
    tool = response.json()["tool"]
    assert tool["gpu_profile_id"] == "nvidia-570-cuda128"
    configs = client.get("/api/stress/tool-configs").json()["tools"]
    assert any(item["id"] == tool["id"] for item in configs)
    dropdown = client.get("/api/stress/tools").json()["tools"]
    assert any(item["value"] == tool["id"] and item["custom"] for item in dropdown)
    preview = client.post("/api/stress/v2/preview", json={
        "mode": "remote", "host_id": "node", "kinds": ["gpu"], "tool": tool["id"], "percent": 99,
    })
    assert preview.status_code == 200
    assert "custom_" in preview.json()["commands"]["gpu"]
    scripts = client.put(f"/api/stress/tools/{tool['id']}/scripts", json={
        "install_script": "echo {tool}",
        "uninstall_script": "rm -f {tool}",
        "install_timeout": 600,
        "uninstall_timeout": 60,
    })
    assert scripts.status_code == 200
    configured = next(item for item in client.get("/api/stress/tool-configs").json()["tools"] if item["id"] == tool["id"])
    assert configured["install_script"] == "echo {tool}"
    assert configured["uninstall_script"] == "rm -f {tool}"
    assert configured["install_timeout"] == 600
    assert configured["uninstall_timeout"] == 60
    assert client.put(f"/api/stress/tools/{tool['id']}/scripts", json={"install_timeout": 0}).status_code == 400


def test_stress_run_logs_and_metrics_persist(temp_db):
    storage.save_stress_run({
        "id": "run-persist", "host_id": "host-1", "hostname": "node", "status": "done",
        "params": {"kind": "cpu", "password": ""}, "payload": {"kinds": ["cpu"]},
        "logs": ["[12:00:00] finished"], "metrics": [{"cpu_percent": 99}],
        "result": {"iterations": 1}, "started_at": 1, "finished_at": 2,
    })
    restored = storage.get_stress_run("run-persist")
    assert restored["logs"] == ["[12:00:00] finished"]
    assert restored["metrics"][0]["cpu_percent"] == 99
    assert storage.list_stress_runs()[0]["id"] == "run-persist"


def test_runtime_restore_marks_interrupted_run_stopped(temp_db, monkeypatch):
    storage.save_stress_run({
        "id": "run-restart", "host_id": "", "hostname": "local", "status": "running",
        "params": {}, "payload": {}, "logs": ["before restart"], "metrics": [],
        "result": {}, "started_at": 1, "finished_at": 0,
    })
    monkeypatch.setattr(manager, "_restored", False)
    monkeypatch.setattr(manager, "_runs", {})
    monkeypatch.setattr(manager, "_order", [])
    manager.restore()
    restored = manager.get("run-restart")
    assert restored.status == "stopped"
    assert restored.logs == ["before restart"]
    assert "服务重启" in restored.result["error"]


def test_host_task_status_survives_runtime_state_reset(client, monkeypatch):
    from xibmc import stress_hosts

    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.12", "username": "root", "password": "pw",
    }).json()["host"]
    stress_hosts.update_task_status(host["id"], "已完成", "run-1")
    monkeypatch.setattr(stress_hosts, "_STATUS", {})
    restored = client.get("/api/stress/hosts").json()["hosts"][0]
    assert restored["task_status"] == "已完成"
    assert restored["last_run_id"] == "run-1"


def test_builtin_tool_presets_match_measured_logs(client):
    response = client.get("/api/stress/tool-presets")
    assert response.status_code == 200
    presets = {item["id"]: item for item in response.json()["presets"]}
    assert presets["cpu-stress-ng-99"]["sample_result"]["bogo_ops"] == 10507694
    assert presets["memory-stress-ng-99"]["sample_result"]["target_bytes"] == 982829789061
    assert presets["gpu-cuda-driver-99"]["sample_result"]["device_count"] == 6
    assert presets["gpu-cuda-driver-99"]["sample_result"]["max_temperature_c"] == 75
    assert "full-kunpeng920-mrv100-99" not in presets
    assert presets["gpu-cuda-driver-99"]["sample_result"]["device_count"] == 6
    assert "Kunpeng 920" in presets["cpu-stress-ng-99"]["hardware_types"]


def test_adjusted_builtin_tool_uses_engine_without_binary(client, tmp_path, monkeypatch):
    from xibmc import stress_tools

    monkeypatch.setattr(stress_tools, "_ROOT", tmp_path / "stress_tools")
    response = client.post("/api/stress/tools", data={
        "name": "CPU 95% 5min",
        "kinds": "cpu",
        "duration_min": "5",
        "percent": "95",
        "builtin_tool": "stress-ng",
        "command": "stress-ng --cpu {workers} --cpu-load {percent} --timeout {duration}s",
        "result_fields": "exit_code,iterations",
    })
    assert response.status_code == 200
    tool = response.json()["tool"]
    assert tool["builtin_tool"] == "stress-ng"
    preview = client.post("/api/stress/v2/preview", json={
        "mode": "remote", "host_id": "node", "kinds": ["cpu"], "tool": tool["id"], "percent": 95,
    })
    assert preview.status_code == 200
    assert "--cpu-load 95" in preview.json()["commands"]["cpu"]


def test_multi_vendor_presets_and_commands(client):
    presets = {item["id"]: item for item in client.get("/api/stress/tool-presets").json()["presets"]}
    assert presets["gpu-nvidia-gpuburn-30m"]["sample_result"]["device_count"] == 8
    assert presets["gpu-nvidia-gpuburn-30m"]["duration_min"] == 30
    assert presets["gpu-musa-s3000"]["hardware_types"] == ["Moore Threads MTT S3000"]
    memory = client.post("/api/stress/v2/preview", json={
        "mode": "remote", "host_id": "node", "kinds": ["memory"], "tool": "memory-stress-ng-floor", "percent": 95,
    }).json()["commands"]["memory"]
    assert "6291456" in memory
    musa = client.post("/api/stress/v2/preview", json={
        "mode": "remote", "host_id": "node", "kinds": ["gpu"], "tool": "musa-stress", "percent": 90,
    }).json()["commands"]["gpu"]
    assert "musa-stress -d 600" in musa


def test_x86_and_arm_cpu_test_types(client):
    for kind in ["x86cpu", "armcpu"]:
        response = client.post("/api/stress/v2/preview", json={
            "mode": "remote", "host_id": "node", "kinds": [kind], "percent": 99,
        })
        assert response.status_code == 200
        assert "--cpu-load 99" in response.json()["commands"][kind]


def test_explicit_ssh_tool_installation(client, monkeypatch):
    from xibmc.logpull import transports
    from xibmc import stress_runtime

    monkeypatch.setattr(stress_runtime.socket, "create_connection", lambda *args, **kwargs: nullcontext())

    class Result:
        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.stderr = ""
            self.exit_code = exit_code

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            self.os_family = "linux"

        def connect(self):
            pass

        def close(self):
            pass

        def put_text(self, path, content):
            pass

        def run(self, command, timeout=0):
            if command.startswith("find /usr/local"):
                return Result("")
            if command.startswith("command -v gpu_burn"):
                return Result("", 1)
            if command.startswith("id -u"):
                return Result("0")
            return Result("/usr/bin/tool")

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.20", "username": "root", "password": "pw",
    }).json()["host"]
    stress_hosts.update_status(host["id"], "connected", "已连接")
    response = client.post(f"/api/stress/hosts/{host['id']}/install-tools")
    assert response.status_code == 200
    for _ in range(100):
        job = client.get(f"/api/stress/install-jobs/{response.json()['job_id']}").json()
        if job["status"] != "running":
            break
        time.sleep(0.02)
    assert job["status"] == "done"
    assert job["tools"]["stress_ng"] is True
    assert job["tools"]["installed_at"] > 0
    assert job["progress"] == 100


def test_tool_installation_falls_back_without_stress_ng(client, monkeypatch):
    from xibmc.logpull import transports
    from xibmc import stress_runtime

    monkeypatch.setattr(stress_runtime.socket, "create_connection", lambda *args, **kwargs: nullcontext())

    class Result:
        def __init__(self, stdout="", exit_code=0, stderr=""):
            self.stdout = stdout
            self.stderr = stderr
            self.exit_code = exit_code

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            self.os_family = "linux"

        def connect(self):
            pass

        def close(self):
            pass

        def put_text(self, path, content):
            pass

        def run(self, command, timeout=0):
            if command.startswith("command -v stress-ng"):
                return Result("", 1)
            if command.startswith("dnf install"):
                return Result("", 1, "Unable to find a match: stress-ng")
            if command.startswith("find /usr/local"):
                return Result("")
            if command.startswith("command -v gpu_burn"):
                return Result("", 1)
            if command.startswith("id -u"):
                return Result("0")
            return Result("/usr/bin/python3")

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.21", "username": "root", "password": "pw",
    }).json()["host"]
    stress_hosts.update_status(host["id"], "connected", "已连接")
    response = client.post(f"/api/stress/hosts/{host['id']}/install-tools")
    assert response.status_code == 200
    for _ in range(100):
        job = client.get(f"/api/stress/install-jobs/{response.json()['job_id']}").json()
        if job["status"] != "running":
            break
        time.sleep(0.02)
    assert job["status"] == "done"
    assert job["tools"]["stress_ng"] is False
    assert job["tools"]["python_stress"] is True
    assert any("备用" in line for line in job["logs"])
    assert not any("包管理器安装失败" in line for line in job["logs"])
    assert not any("Unable to find a match" in line for line in job["logs"])
    assert all(step["status"] in ("done", "skipped") for step in job["steps"] if step["key"] != "custom_tools")
    assert next(step for step in job["steps"] if step["key"] == "custom_tools")["status"] == "skipped"


def test_install_failure_marks_current_step_and_host(temp_db, monkeypatch):
    from xibmc.logpull import transports
    from xibmc.stress_runtime import InstallManager

    class FailedTransport:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            raise RuntimeError("认证失败")

        def close(self):
            pass

    monkeypatch.setattr(transports, "SshTransport", FailedTransport)
    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.40", "username": "root", "password": "pw",
    })
    installs = InstallManager()
    job_id = installs.start(host["id"])
    for _ in range(100):
        job = installs.get(job_id)
        if job and job.status != "running":
            break
        time.sleep(0.01)
    assert job.status == "failed"
    assert job.steps[0]["key"] == "connect"
    assert job.steps[0]["status"] == "failed"
    assert job.steps[0]["finished_at"] >= job.steps[0]["started_at"] > 0
    assert stress_hosts.list_hosts()[0]["task_status"] == "安装失败"


def test_install_restore_clears_interrupted_host_status(temp_db):
    from xibmc.stress_runtime import InstallManager, INSTALL_STEPS

    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.41", "username": "root", "password": "pw",
    })
    stress_hosts.update_task_status(host["id"], "安装工具中")
    storage.set_setting(InstallManager._KEY, json.dumps([{
        "id": "interrupted", "host_id": host["id"], "status": "running", "progress": 35,
        "logs": ["before restart"], "current_step": "dependencies",
        "steps": [
            {"key": key, "title": title, "status": "running" if key == "dependencies" else "done" if key == "environment" else "pending", "started_at": 1, "finished_at": 0}
            for key, title in INSTALL_STEPS
        ],
    }], ensure_ascii=False))
    installs = InstallManager()
    installs.restore()
    job = installs.get("interrupted")
    assert job.status == "failed"
    assert "服务重启" in job.error
    assert job.steps[2]["status"] == "failed"
    assert job.logs[-1].endswith("可重新执行安装")
    restored_host = stress_hosts.list_hosts()[0]
    assert restored_host["task_status"] == "安装失败"
    assert restored_host["connection_status"] == "disconnected"


def test_install_reuses_compilation_for_same_source(temp_db, monkeypatch):
    from xibmc import stress_runtime, stress_tools
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

        def __init__(self, stdout=""):
            self.stdout = stdout

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            return Result()

    candidates = [
        {"id": "cpu", "name": "stress-ng CPU", "source_id": "source-1", "kinds": ["x86cpu"], "command": "{tool} --cpu"},
        {"id": "memory", "name": "stress-ng memory", "source_id": "source-1", "kinds": ["memory"], "command": "{tool} --vm"},
    ]
    deployed = []

    def fake_deploy(transport, tool, log=None, on_step=None):
        deployed.append(tool["id"])
        return {"custom_tool": tool, "custom_path": f"/tmp/{tool['id']}", "custom_command": tool["command"]}

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_runtime.socket, "create_connection", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(stress_runtime, "ensure_linux_tools", lambda *args, **kwargs: {"python3": True})
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: None)
    monkeypatch.setattr(stress_tools, "get_tool_internal", lambda tool_id: next(item for item in candidates if item["id"] == tool_id))
    monkeypatch.setattr(stress_tools, "list_tools", lambda: candidates)
    monkeypatch.setattr(stress_runtime.manager, "_deploy_custom_tool", fake_deploy)
    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.42", "username": "root", "password": "pw",
        "kinds": ["x86cpu", "memory"], "tool": "auto",
    })
    installs = stress_runtime.InstallManager()
    job = stress_runtime.InstallJob(id="reuse", host_id=host["id"])
    installs._execute(job)
    assert job.status == "done", job.error
    assert deployed == ["cpu"]
    assert set(job.tools["custom_by_kind"]) == {"x86cpu", "memory"}
    assert job.tools["custom_by_kind"]["memory"]["custom_path"] == "/tmp/cpu"


def test_tool_availability_check_uses_associated_host(client, monkeypatch):
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

        def __init__(self, stdout=""):
            self.stdout = stdout

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            return Result()

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.50", "username": "root", "password": "pw",
    }).json()["host"]
    tool = client.post("/api/stress/tools", json={
        "name": "source CPU", "kinds": ["x86cpu"], "source_id": "source-1",
        "command": "{tool} --cpu {workers}",
    }).json()["tool"]
    response = client.post(f"/api/stress/tools/{tool['id']}/check", json={"host_id": host["id"]})
    assert response.status_code == 200
    assert response.json()["available"] is True
    tool_check = next(item for item in response.json()["checks"] if item["name"] == tool["name"])
    assert tool_check["detail"] == f"/usr/local/bin/{tool['id']}"
    check_names = {item["name"] for item in response.json()["checks"]}
    assert {"Python 3 依赖", "gcc 编译依赖", "make 编译依赖"} <= check_names


def test_uninstall_shared_source_keeps_other_tool(temp_db, monkeypatch):
    from xibmc import stress_runtime, stress_tools
    from xibmc.logpull import transports

    commands = []

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            commands.append(command)
            return Result()

        def run_privileged(self, command, timeout=0):
            commands.append(command)
            return Result()

    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.64", "username": "root", "password": "pw",
    })
    tools = {"custom_by_kind": {
        "x86cpu": {"custom_tool": {"id": "cpu", "source_id": "source-1"}, "custom_path": "/tmp/xibmc-stress-tools/custom_cpu"},
        "memory": {"custom_tool": {"id": "memory", "source_id": "source-1"}, "custom_path": "/tmp/xibmc-stress-tools/custom_cpu"},
    }}
    stress_hosts.update_status(host["id"], "connected", "ready", tools)
    monkeypatch.setattr(stress_tools, "get_tool_internal", lambda tool_id: {"id": "memory", "name": "memory", "source_id": "source-1", "kinds": ["memory"], "uninstall_script": "echo uninstall {tool_id}"})
    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    result = stress_runtime.uninstall_host_tool("memory", host["id"])
    assert result["ok"] is True
    assert "echo uninstall memory" in commands
    assert not any("custom_cpu" in path for path in result["removed_paths"])
    assert "/tmp/xibmc-stress-tools/custom_memory_source-1" in result["removed_paths"]
    remaining = stress_hosts.list_hosts()[0]["tools"]["custom_by_kind"]
    assert set(remaining) == {"x86cpu"}


def test_specific_tool_check_does_not_reuse_other_tool_or_host_state(temp_db, monkeypatch):
    from xibmc import stress_runtime, stress_tools
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""

        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.exit_code = exit_code

    transports_by_endpoint = {}

    class FakeTransport:
        os_family = "linux"

        def __init__(self, host, port=22, *args, **kwargs):
            self.installed = host == "192.0.2.90" and port == 22
            self.commands = []
            transports_by_endpoint[f"{host}:{port}"] = self

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            self.commands.append(command)
            if command.startswith("test -x "):
                path = command.removeprefix("test -x ")
                return Result("", 0 if self.installed and path == "/usr/local/bin/memory" else 1)
            return Result()

    memory_tool = {"id": "memory", "name": "memory", "source_id": "source-1", "kinds": ["memory"], "command": "{tool}"}
    cpu_tool = {"id": "cpu", "name": "cpu", "source_id": "source-1", "kinds": ["x86cpu"], "command": "{tool}"}
    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_runtime, "apply_detected_system", lambda host, transport: None)
    monkeypatch.setattr(stress_tools, "get_tool_internal", lambda tool_id: dict(memory_tool if tool_id == "memory" else cpu_tool))
    monkeypatch.setattr(stress_tools, "tool_source_variants", lambda tool: [dict(tool)])

    installed_host = stress_hosts.save_host({"name": "same-ip-a", "host": "192.0.2.90", "username": "root", "password": "pw"})
    clean_host = stress_hosts.save_host({"name": "same-ip-b", "host": "192.0.2.90", "username": "root", "password": "pw", "port": 2222})
    installed_tools = {"custom_by_kind": {
        "memory": {"custom_tool": memory_tool, "custom_path": "/usr/local/bin/memory", "installed_path": "/usr/local/bin/memory"},
        "x86cpu": {"custom_tool": cpu_tool, "custom_path": "/usr/local/bin/memory", "installed_path": "/usr/local/bin/memory"},
    }}
    stress_hosts.update_status(installed_host["id"], "connected", "ready", installed_tools)
    stress_hosts.update_status(clean_host["id"], "connected", "ready", installed_tools)

    installed_result = stress_runtime.check_host_tools(installed_host["id"], "memory", "source-1")
    assert installed_result["tool_states"]["source-1:memory"]["ok"] is True
    assert stress_hosts.get_host(clean_host["id"])["tools"]["custom_by_kind"]["memory"]["custom_tool"]["id"] == "memory"

    clean_result = stress_runtime.check_host_tools(clean_host["id"], "memory", "source-1")
    assert clean_result["tool_states"]["source-1:memory"]["ok"] is False
    clean_tools = stress_hosts.get_host(clean_host["id"])["tools"]["custom_by_kind"]
    assert "memory" not in clean_tools
    assert clean_tools["x86cpu"]["custom_tool"]["id"] == "cpu"
    assert "test -x /usr/local/bin/memory" in transports_by_endpoint["192.0.2.90:2222"].commands


def test_full_tool_check_uses_custom_executable_for_binary_status(client, monkeypatch):
    from xibmc import stress_tools
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""

        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.exit_code = exit_code

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command == "test -x /tmp/xibmc-stress-tools/custom_fio_source-fio":
                return Result()
            if command == "/tmp/xibmc-stress-tools/custom_fio_source-fio --version":
                return Result("fio-3.43")
            if command == "command -v python3":
                return Result("/usr/bin/python3")
            if command == "python3 --version":
                return Result("Python 3.11.0")
            return Result("", 1)

    tool = {"id": "fio", "name": "fio", "source_id": "source-fio", "kinds": ["disk"], "command": "{tool}"}
    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_tools, "list_tools", lambda: [tool])
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: tool if tool_id == "fio" else None)
    monkeypatch.setattr(stress_tools, "tool_source_variants", lambda item: [dict(item)])
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.168.142.134", "username": "root", "password": "pw",
        "kinds": ["disk"], "tool": "fio",
    }).json()["host"]
    response = client.post(f"/api/stress/hosts/{host['id']}/check-tools")
    assert response.status_code == 200
    result = response.json()
    assert result["available"] is True
    assert result["tool_states"]["source-fio:fio"]["ok"] is True
    binary_check = next(item for item in result["checks"] if item["name"] == "fio")
    assert binary_check["ok"] is True
    assert binary_check["detail"] == "fio-3.43"


def test_tool_deployment_paths_isolate_source_variants():
    from xibmc.stress_runtime import tool_deployment_paths

    legacy_path = "/tmp/xibmc-stress-tools/custom_shared"
    installed = {"disk": {
        "custom_tool": {"id": "shared", "source_id": "fio"},
        "custom_path": legacy_path,
        "installed_path": "/usr/local/bin/stress-ng",
    }}
    stress_tool = {"id": "shared", "name": "multi", "source_id": "stress-ng", "kinds": ["disk"]}
    fio_tool = {"id": "shared", "name": "multi", "source_id": "fio", "kinds": ["disk"]}
    stress_paths = tool_deployment_paths(stress_tool, installed)
    fio_paths = tool_deployment_paths(fio_tool, installed)
    assert legacy_path not in stress_paths
    assert legacy_path not in fio_paths
    assert "/usr/local/bin/stress-ng" not in fio_paths
    assert "/tmp/xibmc-stress-tools/custom_shared_stress-ng" in stress_paths
    assert "/tmp/xibmc-stress-tools/custom_shared_fio" in fio_paths


def test_full_check_keeps_source_variant_results_independent(client, monkeypatch):
    from xibmc import stress_sources, stress_tools
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""

        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.exit_code = exit_code

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command == "test -x /usr/local/bin/stress-ng":
                return Result()
            if command == "/usr/local/bin/stress-ng --version":
                return Result("stress-ng, version 0.22.03")
            if command == "command -v python3":
                return Result("/usr/bin/python3")
            if command == "python3 --version":
                return Result("Python 3.11.0")
            return Result("", 1)

    stress_variant = {"id": "shared", "name": "multi", "source_id": "stress-ng", "kinds": ["x86cpu"], "command": "{tool}"}
    fio_variant = {"id": "shared", "name": "multi", "source_id": "fio", "kinds": ["disk"], "command": "{tool}"}
    multi_tool = {"id": "shared", "name": "multi", "source_id": "stress", "kinds": ["x86cpu", "disk"], "command": "{tool}"}
    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_tools, "list_tools", lambda: [multi_tool])
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: multi_tool)
    monkeypatch.setattr(stress_tools, "tool_source_variants", lambda tool: [dict(stress_variant), dict(fio_variant)])
    monkeypatch.setattr(stress_sources, "get_source", lambda source_id: {"name": source_id})
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.168.142.134", "username": "root", "password": "pw",
        "kinds": ["x86cpu", "disk"], "tool": "shared",
    }).json()["host"]
    response = client.post(f"/api/stress/hosts/{host['id']}/check-tools")
    assert response.status_code == 200
    result = response.json()
    assert result["tool_states"]["stress-ng:shared"]["ok"] is True
    assert result["tool_states"]["fio:shared"]["ok"] is False
    assert result["available"] is False
    assert "disk" not in result["host"]["tools"]["custom_by_kind"]
    assert result["host"]["tools"]["custom_by_kind"]["x86cpu"]["installed_path"] == "/usr/local/bin/stress-ng"


def test_install_lock_is_scoped_to_endpoint_and_source(temp_db, monkeypatch):
    from xibmc import stress_runtime, stress_tools

    tools = {
        "fio": {"id": "fio", "source_id": "fio-source"},
        "fio-copy": {"id": "fio-copy", "source_id": "fio-source"},
        "stress": {"id": "stress", "source_id": "stress-source"},
    }
    monkeypatch.setattr(stress_tools, "get_tool_internal", lambda tool_id: tools.get(tool_id))
    first = stress_hosts.save_host({"name": "task-1", "host": "192.0.2.134", "username": "root", "password": "pw"})
    second = stress_hosts.save_host({"name": "task-2", "host": "192.0.2.134", "username": "root", "password": "pw"})
    other = stress_hosts.save_host({"name": "other", "host": "192.0.2.135", "username": "root", "password": "pw"})
    installs = stress_runtime.InstallManager()
    monkeypatch.setattr(installs, "_execute", lambda job: None)
    installs.start(first["id"], "fio", "fio-source")
    with pytest.raises(ValueError, match="已有安装进程"):
        installs.start(second["id"], "fio", "fio-source")
    with pytest.raises(ValueError, match="已有安装进程"):
        installs.start(second["id"], "fio-copy", "fio-source")
    installs.start(second["id"], "stress", "stress-source")
    installs.start(other["id"], "fio", "fio-source")
    assert len(installs.list()) == 3
    for job in installs._jobs.values():
        job.status = "done"


def test_gpu_uninstall_can_target_single_component(temp_db, monkeypatch):
    from xibmc import gpu_profiles

    host = stress_hosts.save_host({"name": "gpu-node", "host": "192.0.2.91", "username": "root", "password": "pw"})
    manager = gpu_profiles.GpuJobManager()
    monkeypatch.setattr(manager, "_uninstall", lambda job: None)
    job_id = manager.start_uninstall(host["id"], ["cuda"])
    job = manager.get(job_id)
    assert job["components"] == ["cuda"]
    assert next(step for step in job["steps"] if step["key"] == "driver")["status"] == "pending"


def test_install_failure_records_failed_step_and_details(temp_db, monkeypatch):
    from xibmc import stress_runtime
    from xibmc.logpull import transports

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

    def fail_compile(transport, log, on_step):
        on_step("compile", "running")
        raise RuntimeError("编译器退出码 2")

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_runtime.socket, "create_connection", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(stress_runtime, "apply_detected_system", lambda host, transport: None)
    monkeypatch.setattr(stress_runtime, "ensure_linux_tools", fail_compile)
    host = stress_hosts.save_host({"name": "node", "host": "192.0.2.134", "username": "root", "password": "pw"})
    installs = stress_runtime.InstallManager()
    job = stress_runtime.InstallJob(id="failed-compile", host_id=host["id"], tool_name="fio", source_name="fio")
    installs._jobs[job.id] = job
    installs._execute(job)
    assert job.status == "failed"
    assert job.failed_step == "compile"
    summary = job.summary()
    assert summary["tool_name"] == "fio"
    assert summary["source_name"] == "fio"
    failed = next(step for step in summary["steps"] if step["key"] == "compile")
    assert failed["status"] == "failed"
    assert failed["error"] == "编译器退出码 2"


def test_specific_tool_install_job_tracks_tool_id(client, monkeypatch):
    from xibmc import stress_runtime
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            return Result()

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_runtime.socket, "create_connection", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(stress_runtime, "ensure_linux_tools", lambda *args, **kwargs: {"python3": True})
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.51", "username": "root", "password": "pw",
    }).json()["host"]
    tool = client.post("/api/stress/tools", json={
        "name": "builtin CPU", "kinds": ["x86cpu"], "builtin_tool": "stress-ng",
        "command": "stress-ng --cpu {workers}",
    }).json()["tool"]
    response = client.post(f"/api/stress/tools/{tool['id']}/install", json={"host_id": host["id"]})
    assert response.status_code == 200
    for _ in range(100):
        job = client.get(f"/api/stress/install-jobs/{response.json()['job_id']}").json()
        if job["status"] != "running":
            break
        time.sleep(0.01)
    assert job["status"] == "done", job["error"]
    assert job["tool_id"] == tool["id"]
    assert next(step for step in job["steps"] if step["key"] == "custom_tools")["status"] == "skipped"


def test_host_installed_tools_check_accepts_python_fallback(client, monkeypatch):
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""

        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.exit_code = exit_code

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command == "command -v stress-ng":
                return Result("", 1)
            if command == "command -v python3":
                return Result("/usr/bin/python3")
            return Result()

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.52", "username": "root", "password": "pw",
        "kinds": ["x86cpu"],
    }).json()["host"]
    response = client.post(f"/api/stress/hosts/{host['id']}/check-tools")
    assert response.status_code == 200
    result = response.json()
    assert result["available"] is True
    stress_check = next(item for item in result["checks"] if item["name"] == "stress-ng")
    assert stress_check["ok"] is False
    assert stress_check["required"] is False
    assert result["tools"] == [{"name": "stress-ng", "ok": False, "detail": "未安装"}]


def test_host_check_detects_existing_tool_and_system_without_installing(client, monkeypatch):
    from xibmc import stress_tools
    from xibmc.logpull import transports

    class Result:
        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.stderr = ""
            self.exit_code = exit_code

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command == "cat /etc/os-release":
                return Result('NAME="openEuler"\nID="openeuler"\nVERSION_ID="22.03"\nPRETTY_NAME="openEuler 22.03 SP4"\n')
            if command == "test -x /tmp/xibmc-stress-tools/custom_old":
                return Result()
            if command == "/tmp/xibmc-stress-tools/custom_old --version":
                return Result("stress-ng, version 0.22.03")
            if command == "command -v stress-ng":
                return Result("/usr/local/bin/stress-ng")
            if command == "stress-ng --version":
                return Result("stress-ng, version 0.22.03")
            if command == "command -v python3":
                return Result("/usr/bin/python3")
            if command == "python3 --version":
                return Result("Python 3.11.0")
            return Result("", 1)

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    tool = {
        "id": "cpu", "name": "stress-ng source x86 CPU", "source_id": "source-1",
        "kinds": ["x86cpu"], "command": "{tool} --cpu", "dependencies": "gcc,make",
    }
    monkeypatch.setattr(stress_tools, "list_tools", lambda: [tool])
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: None)
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.53", "username": "root", "password": "pw",
        "system_type": "adaptive", "distro": "adaptive", "kinds": ["x86cpu"],
    }).json()["host"]
    stress_hosts.update_status(host["id"], "not_logged_in", "", {
        "custom_by_kind": {"x86cpu": {"custom_tool": tool, "custom_path": "/tmp/xibmc-stress-tools/custom_old"}},
    })
    response = client.post(f"/api/stress/hosts/{host['id']}/check-tools")
    assert response.status_code == 200
    assert response.json()["available"] is True
    assert any(item["name"] == "stress-ng" and item["ok"] for item in response.json()["checks"])
    assert [item["name"] for item in response.json()["display_checks"]] == ["stress-ng", "Python 3", "gcc", "make"]
    restored = client.get("/api/stress/hosts").json()["hosts"][0]
    assert restored["connection_status"] == "connected"
    assert restored["system_type"] == "linux"
    assert restored["detected_system"] == "openEuler 22.03 SP4"
    assert restored["tools"]["custom_by_kind"]["x86cpu"]["installed_path"] == "/tmp/xibmc-stress-tools/custom_old"
    assert restored["tools"]["installed_at"]


def test_host_metrics_returns_remote_resources(client, monkeypatch):
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

        def __init__(self, stdout=""):
            self.stdout = stdout

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def put_text(self, remote, content):
            pass

        def run(self, command, timeout=0):
            if command.startswith("python3 /tmp/xibmc-stress-tools/stress_metrics.py"):
                return Result(json.dumps({
                    "timestamp": 123.0,
                    "cpu_percent": 42.5,
                    "memory_total_bytes": 1000,
                    "memory_used_bytes": 400,
                    "memory_available_bytes": 600,
                    "gpus": [],
                }))
            return Result()

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.66", "username": "root", "password": "pw",
    }).json()["host"]
    response = client.get(f"/api/stress/hosts/{host['id']}/metrics")
    assert response.status_code == 200
    assert response.json()["cpu_percent"] == 42.5
    assert response.json()["memory_used_bytes"] == 400


def test_login_system_detection_and_specified_distro_priority(temp_db):
    from xibmc import stress_runtime

    class Result:
        stdout = 'NAME="openEuler"\nID="openeuler"\nVERSION_ID="22.03"\nPRETTY_NAME="openEuler 22.03 SP4"\n'
        stderr = ""
        exit_code = 0

    class Transport:
        os_family = "linux"

        def run(self, command, timeout=0):
            if command == "uname -m":
                return SimpleNamespace(exit_code=0, stdout="x86_64\n", stderr="")
            return Result()

    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.70", "username": "root", "password": "pw",
        "distro": "adaptive",
        "system_type": "adaptive",
    })
    detected = stress_runtime.apply_detected_system(host, Transport())
    assert detected["distro"] == "openeuler"
    assert detected["version"] == "22.03"
    restored = stress_hosts.list_hosts()[0]
    assert restored["distro"] == "openeuler"
    assert restored["detected_distro"] == "openeuler"
    assert restored["os_version"] == "22.03"
    assert restored["system_type"] == "linux"
    assert restored["arch"] == "x86_64"
    stress_hosts.update_status(host["id"], "connected", "登录成功")
    stress_runtime.apply_detected_system(host, Transport())
    assert stress_hosts.list_hosts()[0]["connection_status"] == "connected"

    specified = stress_hosts.save_host({
        "name": "node2", "host": "192.0.2.71", "username": "root", "password": "pw",
        "distro": "ubuntu",
    })
    stress_runtime.apply_detected_system(specified, Transport())
    assert stress_hosts.list_hosts()[1]["distro"] == "ubuntu"


def test_arch_normalization():
    from xibmc import stress_runtime

    assert stress_runtime._normalize_arch("AMD64") == "x86_64"
    assert stress_runtime._normalize_arch("arm64") == "aarch64"
    assert stress_runtime._normalize_arch("aarch64") == "aarch64"


def test_remote_stop_terminates_process_groups(temp_db, monkeypatch):
    from xibmc import stress_runtime
    from xibmc.logpull import transports

    run = stress_runtime.RuntimeRun(
        id="remote-stop",
        params=normalize_request({"mode": "remote", "host": "192.0.2.60", "username": "root", "password": "pw", "kinds": ["cpu"], "duration_min": 1}),
        payload={"kinds": ["cpu"]},
        host_id="",
        hostname="node",
    )
    commands = []

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

        def __init__(self, stdout=""):
            self.stdout = stdout

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command.startswith("ls "):
                return Result("0")
            if command.startswith("python3 /tmp/xibmc-stress-tools/stress_metrics.py"):
                run.stop_event.set()
                return Result(json.dumps({"timestamp": time.time(), "cpu_percent": 99, "memory_total_bytes": 100, "memory_used_bytes": 99, "memory_available_bytes": 1, "gpus": []}))
            return Result()

        def run_privileged(self, command, timeout=0):
            commands.append(command)
            if command.startswith("setsid "):
                return Result("1234")
            return Result()

    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_runtime, "ensure_linux_tools", lambda *args, **kwargs: {"stress_ng": True, "python3": True})
    manager._execute(run)
    assert run.status == "stopped", run.result
    assert any("kill -TERM -- -1234" in command for command in commands)
    assert any("kill -KILL -- -1234" in command for command in commands)


def test_remote_run_reuses_installed_tools(temp_db, monkeypatch):
    from xibmc import stress_runtime, stress_tools
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

        def __init__(self, stdout=""):
            self.stdout = stdout

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command.startswith("ls "):
                return Result("1")
            if command.startswith("cat ") and ".rc" in command:
                return Result("0")
            return Result()

        def run_privileged(self, command, timeout=0):
            if command.startswith("setsid "):
                return Result("1234")
            return Result()

    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.67", "username": "root", "password": "pw",
        "kinds": ["x86cpu"], "tool": "auto",
    })
    candidate = {"id": "cpu", "name": "stress-ng source CPU", "source_id": "source-1", "kinds": ["x86cpu"], "command": "{tool} --cpu"}
    installed = {
        "installed_at": 1,
        "python3": True,
        "python_stress": True,
        "stress_ng": False,
        "custom_by_kind": {"x86cpu": {"custom_tool": candidate, "custom_path": "/tmp/xibmc-stress-tools/custom_cpu"}},
    }
    stress_hosts.update_status(host["id"], "connected", "ready", installed)
    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    monkeypatch.setattr(stress_tools, "list_tools", lambda: [candidate])
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: None)
    monkeypatch.setattr(stress_runtime, "ensure_linux_tools", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("重复安装")))
    monkeypatch.setattr(stress_runtime.manager, "_deploy_custom_tool", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("重复编译")))
    run = stress_runtime.RuntimeRun(
        id="reuse-installed",
        params=normalize_request({"mode": "remote", "host": "192.0.2.67", "username": "root", "password": "pw", "kinds": ["x86cpu"], "duration_min": 1}),
        payload={"kinds": ["x86cpu"], "tool": "auto"},
        host_id=host["id"],
        hostname="node",
    )
    stress_runtime.manager._run_remote_linux(run)
    assert any("跳过重复安装" in line for line in run.logs)
    assert any("复用已安装工具" in line for line in run.logs)


def test_stop_waits_for_worker_thread(temp_db):
    from xibmc.stress_runtime import RuntimeRun, manager

    class Worker:
        def __init__(self):
            self.alive = True
            self.joined = False

        def is_alive(self):
            return self.alive

        def join(self, timeout):
            self.joined = True
            self.alive = False

    run = RuntimeRun(
        id="stop-join",
        params=normalize_request({"mode": "local", "kinds": ["cpu"], "duration_min": 1}),
        payload={"kinds": ["cpu"]},
        host_id="",
        hostname="local",
        status="running",
    )
    worker = Worker()
    run.thread = worker
    manager._runs[run.id] = run
    assert manager.stop(run.id) is True
    assert worker.joined is True
    assert run.stop_event.is_set()


def test_restore_reconciles_stale_running_host(temp_db, monkeypatch):
    from xibmc import stress_runtime

    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.61", "username": "root", "password": "pw",
    })
    stress_hosts.update_task_status(host["id"], "运行中", "finished-run")
    storage.save_stress_run({
        "id": "finished-run", "host_id": host["id"], "hostname": "node", "status": "done",
        "params": {}, "payload": {}, "logs": [], "metrics": [], "result": {},
        "started_at": 1, "finished_at": 2,
    })
    cleaned = []
    monkeypatch.setattr(stress_runtime, "cleanup_host_run", lambda host_id, run_id: cleaned.append((host_id, run_id)))
    restored = stress_runtime.RuntimeManager()
    restored.restore()
    assert stress_hosts.list_hosts()[0]["task_status"] == "已停止"
    for _ in range(100):
        if cleaned:
            break
        time.sleep(0.01)
    assert cleaned == [(host["id"], "finished-run")]


def test_host_check_reuses_same_source_binary(client, monkeypatch):
    from xibmc import stress_tools
    from xibmc.logpull import transports

    class Result:
        stdout = ""
        stderr = ""

        def __init__(self, stdout="", exit_code=0):
            self.stdout = stdout
            self.exit_code = exit_code

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run(self, command, timeout=0):
            if command == "test -x /usr/local/bin/stress-ng":
                return Result()
            if command == "/usr/local/bin/stress-ng --version":
                return Result("stress-ng, version 0.22.03")
            if command == "python3 --version":
                return Result("Python 3.11.0")
            return Result("/usr/bin/python3")

    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.63", "username": "root", "password": "pw",
        "kinds": ["memory"], "tool": "auto",
    }).json()["host"]
    memory_tool = {"id": "memory", "name": "stress-ng source memory", "source_id": "source-1", "kinds": ["memory"], "command": "{tool} --vm"}
    monkeypatch.setattr(stress_tools, "list_tools", lambda: [memory_tool])
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: None)
    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    storage.set_setting("stress.install.jobs", json.dumps([{
        "id": "installed", "host_id": host["id"], "status": "done", "created_at": 1,
        "tools": {"custom_by_kind": {"x86cpu": {"custom_tool": {"id": "cpu", "source_id": "source-1"}, "custom_path": "/tmp/xibmc-stress-tools/custom_cpu"}}},
    }]))
    response = client.post(f"/api/stress/hosts/{host['id']}/check-tools")
    assert response.status_code == 200
    result = response.json()
    assert result["available"] is True
    memory_check = next(item for item in result["checks"] if item["name"] == "stress-ng source memory")
    assert memory_check["detail"] == "stress-ng, version 0.22.03"
    restored = client.get("/api/stress/hosts").json()["hosts"][0]
    assert restored["tools"]["custom_by_kind"]["memory"]["installed_path"] == "/usr/local/bin/stress-ng"


def test_stop_host_cleans_terminal_run(client, monkeypatch):
    from xibmc.api.routes import stress as stress_route

    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.62", "username": "root", "password": "pw",
    }).json()["host"]
    stress_hosts.update_task_status(host["id"], "运行中", "terminal-run")
    storage.save_stress_run({
        "id": "terminal-run", "host_id": host["id"], "hostname": "node", "status": "done",
        "params": {}, "payload": {}, "logs": [], "metrics": [], "result": {},
        "started_at": 1, "finished_at": 2,
    })
    cleaned = []
    monkeypatch.setattr(stress_route, "cleanup_host_run", lambda host_id, run_id: cleaned.append((host_id, run_id)))
    response = client.post(f"/api/stress/hosts/{host['id']}/stop")
    assert response.status_code == 200
    assert cleaned == [(host["id"], "terminal-run")]
    assert client.get("/api/stress/hosts").json()["hosts"][0]["task_status"] == "已停止"


def test_start_host_rejects_missing_tools(client, monkeypatch):
    from xibmc.api.routes import stress as stress_route

    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.68", "username": "root", "password": "pw",
    }).json()["host"]
    monkeypatch.setattr(stress_route, "check_host_tools", lambda host_id: {
        "available": False,
        "checks": [{"name": "Python 3", "ok": False, "required": True}],
    })
    response = client.post(f"/api/stress/hosts/{host['id']}/start")
    assert response.status_code == 409
    assert "请先" in response.json()["detail"]
    assert client.get("/api/stress/v2/runs").json()["runs"] == []


def test_stop_host_does_not_check_tools(client, monkeypatch):
    from xibmc.api.routes import stress as stress_route

    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.69", "username": "root", "password": "pw",
    }).json()["host"]
    stress_hosts.update_task_status(host["id"], "运行中", "stop-only-run")
    storage.save_stress_run({
        "id": "stop-only-run", "host_id": host["id"], "hostname": "node", "status": "done",
        "params": {}, "payload": {}, "logs": [], "metrics": [], "result": {},
        "started_at": 1, "finished_at": 2,
    })
    monkeypatch.setattr(stress_route, "check_host_tools", lambda host_id: (_ for _ in ()).throw(AssertionError("停止任务不应检测工具")))
    monkeypatch.setattr(stress_route, "cleanup_host_run", lambda host_id, run_id: {"ok": True})
    response = client.post(f"/api/stress/hosts/{host['id']}/stop")
    assert response.status_code == 200


def test_cancel_install_marks_failed_and_cleans_remote(temp_db, monkeypatch):
    from xibmc import stress_runtime, stress_tools
    from xibmc.logpull import transports

    commands = []

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

        def run_privileged(self, command, timeout=0):
            commands.append(command)
            return Result()

    host = stress_hosts.save_host({
        "name": "node", "host": "192.0.2.65", "username": "root", "password": "pw",
    })
    stress_hosts.update_task_status(host["id"], "安装工具中")
    monkeypatch.setattr(stress_tools, "get_tool_internal", lambda tool_id: {"id": tool_id, "source_id": "source-1"})
    monkeypatch.setattr(transports, "SshTransport", FakeTransport)
    installs = stress_runtime.InstallManager()
    job = stress_runtime.InstallJob(id="cancel-install", host_id=host["id"], tool_id="cpu", current_step="custom_tools")
    installs._jobs[job.id] = job
    assert installs.cancel(job.id) is True
    assert job.status == "failed"
    assert job.error == "用户取消安装"
    assert job.stop_event.is_set()
    assert stress_hosts.list_hosts()[0]["task_status"] == "安装失败"
    assert any("kill -KILL" in command for command in commands)


def test_deploy_tool_stops_previous_build_and_retries_cleanup(temp_db, tmp_path, monkeypatch):
    from xibmc import stress_runtime, stress_sources

    source = tmp_path / "source"
    source.mkdir()
    cleanup_calls = []
    privileged_commands = []

    class Result:
        stdout = ""
        stderr = ""

        def __init__(self, stdout="", exit_code=0, stderr=""):
            self.stdout = stdout
            self.exit_code = exit_code
            self.stderr = stderr

    class FakeTransport:
        def run(self, command, timeout=0):
            if command.startswith("rm -rf "):
                cleanup_calls.append(command)
                return Result("", 1 if len(cleanup_calls) == 1 else 0, "directory not empty")
            return Result()

        def run_privileged(self, command, timeout=0):
            privileged_commands.append(command)
            if command.startswith("rm -rf "):
                cleanup_calls.append(command)
                return Result("", 1 if len(cleanup_calls) == 1 else 0, "directory not empty")
            return Result()

        def put_dir(self, remote, local, log=None):
            pass

    monkeypatch.setattr(stress_sources, "get_source", lambda source_id: {"name": "stress-ng", "path": str(source)})
    tool = {
        "id": "cpu", "name": "stress-ng source CPU", "source_id": "source-1",
        "command": "{tool} --cpu", "build_command": "make -C {source} && cp {source}/stress-ng {tool}",
    }
    steps = []
    result = stress_runtime.manager._deploy_custom_tool(FakeTransport(), tool, on_step=lambda key, status: steps.append((key, status)))
    assert result["custom_path"] == "/tmp/xibmc-stress-tools/custom_cpu"
    assert result["installed_path"] == "/usr/local/bin/stress-ng"
    assert len(cleanup_calls) == 2
    assert any("kill -KILL" in command for command in privileged_commands)
    assert any("install -m 0755" in command for command in privileged_commands)
    assert ("source_upload", "done") in steps
    assert ("compile", "done") in steps
    assert ("install_script", "skipped") in steps
    assert ("publish", "done") in steps


def test_deploy_tool_runs_configured_install_script(temp_db):
    from xibmc import stress_runtime

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

    class FakeTransport:
        def __init__(self):
            self.commands = []

        def run(self, command, timeout=0):
            self.commands.append(command)
            return Result()

        def run_privileged(self, command, timeout=0):
            self.commands.append(command)
            return Result()

        def put_file(self, remote, local):
            pass

    transport = FakeTransport()
    tool = {
        "id": "gpu", "name": "gpu_burn source GPU", "binary_path": "/tmp/gpu_burn",
        "command": "{tool} -d {duration}", "install_script": "echo {tool_id} {tool}",
        "install_timeout": 60,
    }
    steps = []
    result = stress_runtime.manager._deploy_custom_tool(transport, tool, on_step=lambda key, status: steps.append((key, status)))
    assert result["installed_path"] == "/usr/local/bin/gpu_burn"
    assert "echo gpu /tmp/xibmc-stress-tools/custom_gpu" in transport.commands
    assert ("install_script", "done") in steps


def test_fio_source_profile_and_build(temp_db, tmp_path, monkeypatch):
    from xibmc import stress_runtime, stress_sources, stress_tools

    profile = stress_sources.infer_source_profile("fio")
    assert profile["kinds"] == ["disk"]
    assert "./configure" in profile["build_command"]
    tool = stress_tools._with_source_profile({
        "id": "fio", "name": "fio", "source_id": "source-fio",
        "command": "{tool} -d {duration}", "build_command": "", "kind_commands": {},
    })
    assert "--name=stress" in tool["command"]
    assert "./configure" in tool["build_command"]

    class Result:
        stdout = ""
        stderr = ""
        exit_code = 0

    class FakeTransport:
        def __init__(self):
            self.commands = []

        def run(self, command, timeout=0):
            self.commands.append(command)
            return Result()

        def run_privileged(self, command, timeout=0):
            return Result()

        def put_dir(self, remote, local, log=None):
            pass

    source = tmp_path / "fio"
    source.mkdir()
    monkeypatch.setattr(stress_sources, "get_source", lambda source_id: {"name": "fio", "path": str(source)})
    transport = FakeTransport()
    deployed = stress_runtime.manager._deploy_custom_tool(transport, tool)
    assert deployed["installed_path"] == "/usr/local/bin/fio"
    assert any("./configure" in command for command in transport.commands)


def test_fio_storage_parameters_round_trip_and_command(temp_db):
    from xibmc import stress_runtime, stress_tools

    options = {"benchmark_mode": "custom", "filename": "/data/fio test.dat", "size": "8G", "rw": "randread", "bs": "4k", "numjobs": 4, "iodepth": 32, "ioengine": "libaio", "direct": True}
    saved = stress_tools.save_tool({"name": "fio", "kinds": ["disk"], "source_id": "fio-source", "command": "{tool} --time_based", "disk_options": options})
    assert saved["disk_options"] == options
    assert stress_tools.get_tool(saved["id"])["disk_options"] == options
    params = stress_runtime.normalize_request({"kinds": ["disk"], "duration_min": 2, "disk_options": options})
    command = stress_tools.command_for(saved, "/usr/local/bin/fio", 120, "disk", params)
    assert "filename='/data/fio test.dat'" in command
    assert "--size=8G" in command
    assert "--rw=randread" in command
    assert "--numjobs=4" in command
    assert "--iodepth=32" in command
    assert "--direct=1" in command
    assert "--runtime=120" in command
    assert stress_runtime.parameter_summary(params, {"kinds": ["disk"], "tool": saved["id"]})["disk"]["size"] == "8G"


def test_storage_suite_enforces_minimum_duration(temp_db):
    from xibmc import stress_runtime

    params = stress_runtime.normalize_request({
        "kinds": ["disk"],
        "duration_min": 1,
        "disk_options": {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read"]},
    })
    assert params.duration_min == 10
    assert stress_runtime.parameter_summary(params, {"kinds": ["disk"]})["duration_sec"] == 600


def test_multi_source_tool_round_trip_and_resolution(temp_db, monkeypatch):
    from xibmc import stress_runtime, stress_sources, stress_tools

    source_map = {
        "cpu-src": {"id": "cpu-src", "name": "cpu-source", "kinds": ["x86cpu"]},
        "disk-src": {"id": "disk-src", "name": "disk-source", "kinds": ["disk"]},
    }
    monkeypatch.setattr(stress_sources, "get_source", lambda source_id: source_map.get(source_id))
    saved = stress_tools.save_tool({
        "name": "multi-source",
        "kinds": ["x86cpu", "disk"],
        "source_ids": ["cpu-src", "disk-src"],
        "command": "{tool} --duration={duration}",
    })
    assert saved["source_ids"] == ["cpu-src", "disk-src"]
    assert saved["result_template_id"] == "result-cpu"
    assert saved["result_template_ids"] == ["result-cpu", "result-storage"]
    variants = stress_tools.tool_source_variants(saved)
    assert [item["kinds"] for item in variants] == [["x86cpu"], ["disk"]]
    resolved = stress_runtime.resolve_host_tools({"tool": saved["id"], "kinds": ["x86cpu", "disk"]})
    assert [item["source_id"] for item in resolved] == ["cpu-src", "disk-src"]


def test_runtime_progress_tracks_selected_disk_menu(monkeypatch):
    import time
    from xibmc import stress_runtime

    params = stress_runtime.normalize_request({
        "kinds": ["disk"], "duration_min": 10,
        "disk_options": {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read", "random-read"]},
    })
    run = stress_runtime.RuntimeRun(id="run-progress", params=params, payload={"kinds": ["disk"]}, status="running", started_at=time.time() - 700)
    manager = stress_runtime.RuntimeManager()
    run.steps = manager._build_run_steps(run)
    manager._update_run_progress(run)
    assert [step["label"] for step in run.steps] == ["顺序读取", "4K 随机读取高队列"]
    assert run.steps[0]["status"] == "done"
    assert run.steps[1]["status"] == "running"
    assert run.current_step == "4K 随机读取高队列"


def test_runtime_progress_keeps_non_disk_menus_queued(monkeypatch):
    from xibmc import stress_runtime
    from xibmc.stress import StressParams
    params = StressParams(kind="all", duration_min=55).normalized()
    run = stress_runtime.RuntimeRun(id="run-queue", params=params, payload={"kinds": ["x86cpu", "armcpu", "memory"]}, status="running", started_at=time.time() - 60)
    run.steps = stress_runtime.manager._build_run_steps(run)
    stress_runtime.manager._update_run_progress(run)
    assert [step["status"] for step in run.steps] == ["running", "pending", "pending"]
    assert run.current_step == "x86 CPU 测试"
    assert run.summary()["progress"] == run.progress


def test_storage_preview_and_export_include_parameters(client, monkeypatch):
    from types import SimpleNamespace
    from xibmc.api.routes import stress as stress_route

    response = client.post("/api/stress/v2/preview", json={
        "kinds": ["disk"], "duration_min": 2, "tool": "fio",
        "disk_options": {"size": "4G", "rw": "randwrite"},
    })
    assert response.status_code == 200
    assert response.json()["parameter_summary"]["disk"]["size"] == "4G"
    run = SimpleNamespace(status="done", host_id="", logs=[], metrics=[], result={}, payload={}, kinds=["disk"], summary=lambda: {"id": "run-fio", "status": "done", "kinds": ["disk"]}, params=SimpleNamespace(password="secret"))
    monkeypatch.setattr(stress_route.runtime_manager, "get", lambda run_id: run if run_id == "run-fio" else None)
    exported = client.get("/api/stress/v2/runs/run-fio/export?format=html")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/html")
    assert "run-fio" in exported.text
    assert "secret" not in exported.text


def test_gpu_burn_requires_cuda_toolkit_before_upload(temp_db, tmp_path, monkeypatch):
    from xibmc import stress_runtime, stress_sources

    class Result:
        stdout = ""
        stderr = ""

        def __init__(self, exit_code=0):
            self.exit_code = exit_code

    class FakeTransport:
        def __init__(self):
            self.uploaded = False

        def run(self, command, timeout=0):
            if "nvcc" in command:
                return Result(1)
            return Result()

        def run_privileged(self, command, timeout=0):
            return Result()

        def put_dir(self, remote, local, log=None):
            self.uploaded = True

    source = tmp_path / "gpu-burn"
    source.mkdir()
    monkeypatch.setattr(stress_sources, "get_source", lambda source_id: {"name": "gpu-burn", "path": str(source)})
    transport = FakeTransport()
    tool = {"id": "gpu", "name": "gpu-burn", "source_id": "source-gpu", "command": "{tool} -d {duration}"}
    try:
        stress_runtime.manager._deploy_custom_tool(transport, tool)
    except RuntimeError as exc:
        assert "CUDA Toolkit" in str(exc)
    else:
        raise AssertionError("gpu-burn 缺少 CUDA 时应提前失败")
    assert transport.uploaded is False


def test_source_import_and_tool_association(client, tmp_path, monkeypatch):
    from xibmc import stress_sources

    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    source_dir = tmp_path / "stress-ng"
    source_dir.mkdir()
    (source_dir / "Makefile").write_text("all:\n\ttrue\n", encoding="utf-8")
    response = client.post("/api/stress/sources", json={
        "name": "stress-ng", "type": "local", "location": str(source_dir),
        "kinds": ["x86cpu", "memory"],
    })
    assert response.status_code == 200
    source = response.json()["source"]
    assert source["kinds"] == ["x86cpu", "memory"]
    tool = client.post("/api/stress/tools", data={
        "name": "stress-ng source", "kinds": "x86cpu,memory", "builtin_tool": "stress-ng",
        "source_id": source["id"], "command": "stress-ng --cpu {workers}",
    })
    assert tool.status_code == 200
    assert tool.json()["tool"]["source_id"] == source["id"]
    assert tool.json()["tool"]["kinds"] == ["x86cpu", "memory"]


def test_source_profile_and_kind_commands(client, tmp_path, monkeypatch):
    from xibmc import stress_sources, stress_tools

    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    source_dir = tmp_path / "stress-ng"
    source_dir.mkdir()
    source = client.post("/api/stress/sources", json={
        "name": "stress-ng", "type": "local", "location": str(source_dir),
    }).json()["source"]
    assert source["system_types"]
    assert source["dependencies"] == "gcc, make"
    assert "memory" in source["kind_commands"]
    tool = client.post("/api/stress/tools", json={
        "name": "stress-ng combined", "kinds": ["x86cpu", "memory"],
        "source_id": source["id"], "command": "{tool} --cpu",
        "kind_commands": source["kind_commands"],
    }).json()["tool"]
    params = normalize_request({"kinds": ["x86cpu", "memory"], "workers": 0})
    assert "--cpu $(nproc)" in stress_tools.command_for(tool, "/tmp/stress-ng", 60, "x86cpu", params)
    assert "--vm 1" in stress_tools.command_for(tool, "/tmp/stress-ng", 60, "memory", params)


def test_delete_builtin_preset_hides_it(client):
    preset = client.get("/api/stress/tool-presets").json()["presets"][0]
    response = client.delete(f"/api/stress/tool-presets/{preset['id']}")
    assert response.status_code == 200
    remaining = client.get("/api/stress/tool-presets").json()["presets"]
    assert all(item["id"] != preset["id"] for item in remaining)


def test_import_local_source_archive(client, tmp_path, monkeypatch):
    import tarfile
    from xibmc import stress_sources

    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "Makefile").write_text("all:\n\ttrue\n", encoding="utf-8")
    archive = tmp_path / "source.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        handle.add(source_dir, arcname="source")
    response = client.post("/api/stress/sources", json={
        "name": "stress-ng archive", "type": "archive", "location": str(archive),
        "kinds": ["x86cpu", "disk"],
    })
    assert response.status_code == 200
    assert response.json()["source"]["kinds"] == ["x86cpu", "disk"]


def test_edit_source_test_types(client, tmp_path, monkeypatch):
    from xibmc import stress_sources

    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    source = client.post("/api/stress/sources", json={
        "name": "custom", "type": "local", "location": str(source_dir), "kinds": ["x86cpu"],
    }).json()["source"]
    response = client.put(f"/api/stress/sources/{source['id']}", json={"kinds": ["memory", "disk"]})
    assert response.status_code == 200
    assert response.json()["source"]["kinds"] == ["memory", "disk"]


def test_stress_host_scan_uses_only_configured_ports(monkeypatch):
    import asyncio
    from xibmc import stress_runtime

    attempted = []

    class Writer:
        def close(self):
            pass

        async def wait_closed(self):
            pass

        def write(self, data):
            pass

        async def drain(self):
            pass

    class Reader:
        async def read(self, size):
            return b"SSH-2.0-OpenSSH_8.8\r\n"

    async def fake_connect(host, port):
        attempted.append((host, port))
        if host == "192.0.2.80" and port == 22:
            return Reader(), Writer()
        raise OSError("closed")

    monkeypatch.setattr(stress_runtime.asyncio, "open_connection", fake_connect)
    result = asyncio.run(stress_runtime.scan_stress_hosts(
        [{"mode": "cidr", "cidr": "192.0.2.80/32"}], [22, 5985], 0.1,
    ))
    assert result == [{"host": "192.0.2.80", "open_ports": [22], "transport": "ssh", "port": 22}]
    assert attempted == [("192.0.2.80", 22), ("192.0.2.80", 5985)]


def test_stress_host_scan_rejects_tcp_only_false_positives(monkeypatch):
    import asyncio
    from xibmc import stress_runtime

    class Writer:
        def close(self):
            pass

        async def wait_closed(self):
            pass

        def write(self, data):
            pass

        async def drain(self):
            pass

    class Reader:
        async def read(self, size):
            return b""

    async def fake_connect(host, port):
        return Reader(), Writer()

    monkeypatch.setattr(stress_runtime.asyncio, "open_connection", fake_connect)
    result = asyncio.run(stress_runtime.scan_stress_hosts(
        [{"mode": "cidr", "cidr": "192.0.2.81/32"}], [22, 5985], 0.1,
    ))
    assert result == []


def test_export_requires_completed_run_and_saves_file(client, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from xibmc import config
    from xibmc.api.routes import stress as stress_route

    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.72", "username": "root", "password": "pw",
    }).json()["host"]
    stress_hosts.update_task_status(host["id"], "已完成", "export-run")
    fake = SimpleNamespace(
        id="export-run",
        status="done",
        logs=["finished"],
        metrics=[{"cpu_percent": 99}],
        params=SimpleNamespace(password=""),
        summary=lambda: {"id": "export-run", "status": "done", "result": {"exit_code": 0}},
    )
    monkeypatch.setattr(stress_route.runtime_manager, "get", lambda run_id: fake)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    response = client.get(f"/api/stress/hosts/{host['id']}/export")
    assert response.status_code == 200
    assert list((tmp_path / "stress_results").glob("*.json"))

    fake.status = "running"
    response = client.get(f"/api/stress/hosts/{host['id']}/export")
    assert response.status_code == 409


def test_tool_json_create_and_edit(client):
    response = client.post("/api/stress/tools", json={
        "name": "JSON tool", "kinds": ["x86cpu"], "source_id": "",
        "command": "{tool} --cpu {workers}", "builtin_tool": "stress-ng",
    })
    assert response.status_code == 200
    tool_id = response.json()["tool"]["id"]
    updated = client.put(f"/api/stress/tools/{tool_id}", json={
        "name": "JSON tool edited", "kinds": ["armcpu"], "source_id": "",
        "command": "{tool} --cpu {workers}", "builtin_tool": "stress-ng",
    })
    assert updated.status_code == 200
    assert updated.json()["tool"]["name"] == "JSON tool edited"


def test_operation_logs_record_mutations(client):
    client.post("/api/stress/hosts", json={
        "name": "logged node", "host": "192.0.2.30", "username": "root", "password": "pw",
    })
    logs = client.get("/api/stress/operation-logs").json()["logs"]
    assert any(item["path"] == "/api/stress/hosts" and item["method"] == "POST" for item in logs)


def test_resolve_host_tools_matches_checked_kinds(monkeypatch):
    from xibmc import stress_runtime, stress_tools

    tools = [
        {"id": "cpu", "name": "stress-ng source x86 CPU", "kinds": ["x86cpu"], "source_id": "s1", "builtin_tool": ""},
        {"id": "mem", "name": "stress-ng source memory", "kinds": ["memory"], "source_id": "s1", "builtin_tool": ""},
        {"id": "gpu", "name": "gpu-burn source GPU", "kinds": ["gpu"], "source_id": "s2", "builtin_tool": ""},
    ]
    monkeypatch.setattr(stress_tools, "list_tools", lambda: tools)
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: None)
    resolved = stress_runtime.resolve_host_tools({"tool": "auto", "kinds": ["x86cpu", "memory", "gpu"]})
    assert [item["id"] for item in resolved] == ["cpu", "mem", "gpu"]


def test_start_host_uses_latest_managed_parameter(client, monkeypatch):
    from xibmc.api.routes import stress as stress_route

    host = client.post("/api/stress/hosts", json={
        "name": "node", "host": "192.0.2.69", "username": "root", "password": "pw",
    }).json()["host"]
    monkeypatch.setattr(stress_route, "check_host_tools", lambda host_id: {"available": True, "checks": []})
    captured = {}

    def fake_start(payload):
        captured.update(payload)
        return "run-parameter"

    monkeypatch.setattr(stress_route.runtime_manager, "start", fake_start)
    response = client.post(f"/api/stress/hosts/{host['id']}/start", json={"parameter_id": "memory-stress-ng-99"})
    assert response.status_code == 200
    assert captured["kinds"] == ["memory"]
    assert captured["tool"] == "memory-stress-ng"
    assert captured["duration_min"] == 10
