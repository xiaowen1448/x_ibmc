import json
import time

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


def test_remote_linux_launches_all_kinds_and_collects_metrics(monkeypatch):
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
            if command.startswith("cat /tmp/xibmc-stress-") and ".rc" in command:
                return Result("0")
            if command.startswith("cat /tmp/xibmc-stress-"):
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
    })
    assert response.status_code == 200
    account = response.json()["items"][0]
    resolved = client.get(f"/api/settings/accounts/{account['id']}/resolve").json()["credential"]
    assert resolved["username"] == "root"
    assert resolved["password"] == "secret"
