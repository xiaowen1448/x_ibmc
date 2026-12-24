import json
import time
import zipfile

import pytest
from pathlib import Path
from types import SimpleNamespace

from xibmc import crypto, gpu_profiles, os_config, storage


def test_scan_expands_and_probes(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os.db")
    storage.init_db()

    class FakeSocket:
        def __init__(self, banner=b"SSH-2.0-OpenSSH_9.0"):
            self.banner = banner

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def settimeout(self, timeout):
            pass

        def recv(self, size):
            return self.banner

    monkeypatch.setattr(os_config.socket, "create_connection", lambda *args, **kwargs: FakeSocket())
    result = os_config.scan_hosts([{"mode": "range", "start": "192.0.2.1", "end": "192.0.2.2"}], 22, 0.1)
    assert [item["host"] for item in result] == ["192.0.2.1", "192.0.2.2"]


def test_scan_supports_multiple_ports_and_reports_open_ports(monkeypatch):
    calls = []

    class FakeSocket:
        def __init__(self, banner=b"SSH-2.0-OpenSSH_9.0"):
            self.banner = banner

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def settimeout(self, timeout):
            pass

        def recv(self, size):
            return self.banner

    def connect(address, timeout):
        calls.append(address)
        if address[1] == 22:
            return FakeSocket()
        raise OSError("closed")

    monkeypatch.setattr(os_config.socket, "create_connection", connect)
    result = os_config.scan_hosts([{"mode": "range", "start": "192.0.2.1", "end": "192.0.2.1"}], timeout=0.1, ports=[22, 2222])
    assert result == [{"host": "192.0.2.1", "port": 22, "transport": "ssh", "open": True, "open_ports": [22]}]
    assert calls == [("192.0.2.1", 22), ("192.0.2.1", 2222)]


def test_gpu_profile_matches_detected_model(monkeypatch):
    monkeypatch.setattr(gpu_profiles, "list_profiles", lambda: [
        {"id": "gpu-a100", "name": "A100", "gpu_models": ["NVIDIA A100", "NVIDIA A800"]},
        {"id": "gpu-h20", "name": "H20", "gpu_models": ["NVIDIA H20-3e"]},
    ])
    assert os_config._match_gpu_profile(["NVIDIA H20-3e"])["id"] == "gpu-h20"
    assert os_config._match_gpu_profile(["NVIDIA A100-SXM4-40GB"])["id"] == "gpu-a100"


def test_gpu_component_detection_selects_vendor_script(monkeypatch):
    from xibmc import stress_button_scripts

    calls = []

    def fake_execute(action, host, extra=None, use_default=False):
        calls.append((action, use_default))
        return {"ok": True, "output": "CUDA_VERSION=13.4\n", "exit_code": 0}

    monkeypatch.setattr(stress_button_scripts, "execute", fake_execute)
    result = os_config._detect_gpu_component({"id": "node"}, "nvidia", "cuda")
    assert result["action"] == "check_nvidia_cuda"
    assert result["version"] == "13.4"
    assert result["ok"] is True
    assert calls == [("check_nvidia_cuda", False)]


def test_gpu_profiles_require_matching_system_and_architecture(monkeypatch):
    monkeypatch.setattr(gpu_profiles, "list_profiles", lambda: [
        {"id": "ubuntu-x86", "name": "Ubuntu x86", "systems": ["ubuntu2204"], "arch": "x86_64", "gpu_models": ["NVIDIA H20"]},
        {"id": "ubuntu-arm", "name": "Ubuntu ARM", "systems": ["ubuntu2204"], "arch": "aarch64", "gpu_models": ["NVIDIA H20"]},
    ])
    record = {"system": {"distro": "ubuntu", "version_id": "22.04", "arch": "x86_64"}}
    assert [item["id"] for item in os_config.compatible_gpu_profiles(record)] == ["ubuntu-x86"]


def test_record_ssh_connection_state_is_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-ssh.db")
    storage.init_db()
    os_config._save(os_config._RECORDS_KEY, [{
        "id": "ssh-record", "name": "node", "host": "192.0.2.60", "port": 22,
        "username": "root", "password_enc": crypto.encrypt("secret"), "status": "collected",
    }])

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    connected = os_config.set_record_connection("ssh-record", "connect")["record"]
    assert connected["connection_status"] == "connected"
    assert connected["status"] == "collected"
    disconnected = os_config.set_record_connection("ssh-record", "disconnect")["record"]
    assert disconnected["connection_status"] == "disconnected"
    assert disconnected["status"] == "collected"


def test_detect_gpu_populates_record_and_matches_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-gpu.db")
    storage.init_db()
    record = {
        "id": "record-1", "name": "gpu-node", "host": "192.0.2.50", "port": 22,
        "username": "root", "password_enc": crypto.encrypt("secret"),
        "connection_status": "connected",
        "system": {"pretty_name": "openEuler 22.03 LTS", "distro": "openeuler", "version_id": "22.03", "arch": "x86_64"},
    }
    os_config._save(os_config._RECORDS_KEY, [record])

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            output = "NVIDIA H20-3e\n" if "nvidia-smi" in command else ""
            return SimpleNamespace(exit_code=0, stdout=output, stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(gpu_profiles, "list_profiles", lambda: [
        {"id": "gpu-h20", "name": "H20 组合", "gpu_models": ["NVIDIA H20-3e"], "driver_version": "620.85.02", "cuda_version": "13.4", "systems": ["openeuler2203sp3"], "arch": "x86_64"},
    ])
    monkeypatch.setattr(gpu_profiles, "detect_host_gpu", lambda host_id: {
        "checks": [
            {"name": "NVIDIA 驱动", "ok": False},
            {"name": "CUDA Toolkit", "ok": False},
        ],
    })
    result = os_config.detect_gpu("record-1")
    assert result["gpu_info"]["models"] == ["NVIDIA H20-3e"]
    assert result["gpu_info"]["profile_id"] == "gpu-h20"
    assert [item["id"] for item in result["gpu_info"]["profiles"]] == ["gpu-h20"]
    assert result["gpu_info"]["driver_installed"] is False
    assert result["record"]["gpu_info"]["stress_host_id"]

    calls = []
    monkeypatch.setattr(gpu_profiles, "get_profile", lambda profile_id: {"id": profile_id, "name": "H20 组合", "driver_version": "620.85.02", "cuda_version": "13.4", "systems": ["openeuler2203sp3"], "arch": "x86_64"})
    monkeypatch.setattr(gpu_profiles.manager, "start_auto", lambda host_id, components, profile_id="": calls.append((host_id, components, profile_id)) or "job-1")
    installed = os_config.install_gpu("record-1", "gpu-h20", ["cuda"])
    assert installed["job_id"] == "job-1"
    assert calls[0][1:] == (["cuda"], "gpu-h20")
    assert installed["gpu_info"]["cuda_version"] == "13.4"
    assert installed["gpu_info"]["stress_host_id"]


def test_gpu_driver_install_does_not_require_stress_profile_match(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-gpu-install.db")
    storage.init_db()
    record = {
        "id": "record-1",
        "name": "gpu-node",
        "host": "192.0.2.51",
        "port": 22,
        "username": "root",
        "password_enc": crypto.encrypt("secret"),
        "connection_status": "connected",
        "system": {"distro": "ubuntu", "version_id": "24.04", "arch": "x86_64"},
        "gpu_info": {"models": ["NVIDIA H20"], "profile_id": "manual-profile"},
    }
    os_config._save(os_config._RECORDS_KEY, [record])
    profile = {
        "id": "manual-profile",
        "name": "手动驱动组合",
        "vendor": "nvidia",
        "driver_version": "620.85.02",
        "cuda_version": "13.4",
        "systems": ["rhel9"],
        "arch": "aarch64",
    }
    monkeypatch.setattr(os_config, "compatible_gpu_profiles", lambda *args, **kwargs: [])
    monkeypatch.setattr(os_config, "_get_gpu_profile", lambda profile_id: profile)
    monkeypatch.setattr(os_config, "_ensure_gpu_host", lambda record: {
        "id": "host-1", "host": record["host"], "port": 22, "username": "root", "password": "secret",
    })
    monkeypatch.setattr(gpu_profiles.manager, "start_auto", lambda host_id, components, profile_id="": "job-1")

    installed = os_config.install_gpu("record-1", "manual-profile", ["driver"])
    assert installed["job_id"] == "job-1"
    assert installed["gpu_info"]["profile_id"] == "manual-profile"
    selected = os_config.select_gpu_profile("record-1", "manual-profile")
    assert selected["gpu_info"]["profile_id"] == "manual-profile"


def test_component_detection_preserves_other_gpu_component_states(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-gpu-detect.db")
    storage.init_db()
    os_config._save(os_config._RECORDS_KEY, [{
        "id": "record-1", "name": "gpu-node", "host": "192.0.2.53", "port": 22,
        "username": "root", "password_enc": crypto.encrypt("secret"),
        "gpu_info": {"driver_installed": True, "cuda_installed": False},
    }])
    monkeypatch.setattr(os_config, "_ensure_gpu_host", lambda record: {
        "id": "host-1", "host": record["host"], "port": 22, "username": "root", "password": "secret",
    })
    monkeypatch.setattr(os_config, "compatible_gpu_profiles", lambda *args, **kwargs: [])
    monkeypatch.setattr(os_config, "_match_gpu_profile", lambda models: None)
    monkeypatch.setattr(os_config, "_detect_gpu_component", lambda *args: {
        "check_name": "NVIDIA 驱动", "ok": True, "version": "580.196.11", "detail": "ok",
    })

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="NVIDIA H20\n" if "nvidia-smi" in command else "", stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    result = os_config.detect_gpu("record-1", "nvidia", "driver")
    assert result["gpu_info"]["driver_installed"] is True
    assert result["gpu_info"]["cuda_installed"] is False
    assert result["gpu_info"]["nvidia_driver_version"] == "580.196.11"


def test_driver_detection_uses_cached_version_when_smi_fails(monkeypatch):
    from xibmc import stress_button_scripts

    monkeypatch.setattr(stress_button_scripts, "get_config", lambda action: {"enabled": True})
    monkeypatch.setattr(stress_button_scripts, "execute", lambda *args, **kwargs: {
        "ok": False, "output": "NVIDIA-SMI failed to communicate with the NVIDIA driver",
    })
    result = os_config._detect_gpu_component(
        {"tools": {"cuda_driver_version": "580.196.11"}}, "nvidia", "driver",
    )
    assert result["ok"] is True
    assert result["version"] == "580.196.11"
    assert "最近一次成功检测" in result["detail"]


def test_ascend_install_accepts_profile_without_cuda_version(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-ascend.db")
    storage.init_db()
    os_config._save(os_config._RECORDS_KEY, [{
        "id": "record-ascend", "name": "ascend-node", "host": "192.0.2.52",
        "port": 22, "username": "root", "password_enc": crypto.encrypt("secret"),
        "connection_status": "connected",
    }])
    profile = {
        "id": "domestic-a2", "name": "Ascend A2", "driver_version": "25.0.RC1",
        "cann_version": "8.2.RC1", "firmware_url": "https://example.test/npu-firmware_7.7.0.2.220.run",
    }
    monkeypatch.setattr(os_config, "_get_gpu_profile", lambda profile_id: profile)
    monkeypatch.setattr(os_config, "_ensure_gpu_host", lambda record: {"id": "host-ascend"})
    monkeypatch.setattr(gpu_profiles.manager, "start_ascend", lambda host_id, profile_id, components: "ascend-job")

    installed = os_config.install_gpu("record-ascend", profile["id"], ["cann"])
    assert installed["job_id"] == "ascend-job"
    assert installed["gpu_info"]["vendor"] == "ascend"
    assert installed["gpu_info"]["cann_version"] == "8.2.RC1"
    assert installed["gpu_info"]["ascend_cann_version"] == "8.2.RC1"
    assert installed["gpu_info"]["cuda_version"] == ""
    assert installed["gpu_info"]["nvidia_cuda_version"] == ""
    selected = os_config.select_gpu_profile("record-ascend", profile["id"])
    assert selected["gpu_info"]["vendor"] == "ascend"
    assert selected["gpu_info"]["ascend_firmware_version"] == "7.7.0.2.220"


def test_gpu_install_ignores_stale_disconnected_status(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-disconnected.db")
    storage.init_db()
    os_config._save(os_config._RECORDS_KEY, [{
        "id": "record-disconnected", "name": "node", "host": "192.0.2.53",
        "port": 22, "username": "root", "password_enc": crypto.encrypt("secret"),
        "connection_status": "disconnected",
    }])
    monkeypatch.setattr(os_config, "_ensure_gpu_host", lambda record: {"id": "host-disconnected"})
    monkeypatch.setattr(gpu_profiles.manager, "start_auto", lambda *args, **kwargs: "job-disconnected")
    installed = os_config.install_gpu("record-disconnected", "nvidia-570-cuda128", ["driver"])
    assert installed["job_id"] == "job-disconnected"


def test_scan_rejects_open_non_ssh_ports(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-scan.db")
    storage.init_db()

    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def settimeout(self, timeout):
            pass

        def recv(self, size):
            return b"HTTP/1.1 200 OK\r\n"

    monkeypatch.setattr(os_config.socket, "create_connection", lambda *args, **kwargs: FakeSocket())
    assert os_config.scan_hosts([{"mode": "cidr", "cidr": "192.0.2.1"}], 22, 0.1) == []


def test_collect_creates_record_and_temporary_template(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-collect.db")
    storage.init_db()

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            if "os-release" in command:
                output = 'NAME="Ubuntu"\nVERSION_ID="22.04"\nPRETTY_NAME="Ubuntu 22.04 LTS"\nID=ubuntu'
            elif "hostname" in command:
                output = "node-1"
            elif "uname -r" in command:
                output = "5.15.0"
            elif "uname -m" in command:
                output = "x86_64"
            else:
                output = "ok"
            return SimpleNamespace(exit_code=0, stdout=output, stderr="")

        def run_privileged(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(os_config, "collect_ipmi", lambda transport, log=None, full=True: {"binary": "/usr/sbin/ipmitool", "sections": {"fru": {"ok": True, "output": "FRU data"}}})
    record = os_config.collect_record({"host": "192.0.2.10", "username": "root", "password": "secret", "use_ipmi": True})
    assert record["system"]["os_name"] == "Ubuntu"
    assert record["template"]["temporary"] is True
    assert "secret" not in str(record)
    assert os_config.update_record(record["id"], {"name": "renamed-host"})["name"] == "renamed-host"
    assert os_config.get_record(record["id"])["host"] == "192.0.2.10"
    assert any(item["record_id"] == record["id"] for item in os_config.list_templates())
    template = os_config.update_template(record["template"]["id"], " renamed template ")
    assert template["name"] == "renamed template"
    template = os_config.update_template(template["id"], collection_config={"cpu": False, "gpu": True})
    assert template["collection_config"]["cpu"] is False
    assert template["collection_config"]["gpu"] is True
    assert template["name"] == "renamed template"
    _, filename, content = os_config.export_template(template["id"], "json")
    assert filename.endswith(".json") and "Ubuntu" in content
    assert os_config.delete_template(template["id"]) is True
    media_type, filename, content = os_config.export_record(record["id"], "md")
    assert media_type.startswith("text/markdown")
    assert filename.endswith(".md") and "Ubuntu 22.04" in content


def test_collect_job_reports_progress_and_completion(monkeypatch):
    monkeypatch.setattr(os_config, "_COLLECT_JOBS", {})

    def fake_collect(payload, log=None, progress=None):
        log("正在连接主机")
        progress(25)
        log("采集完成")
        progress(90)
        return {"id": "record-1", "status": "collected"}

    monkeypatch.setattr(os_config, "collect_record", fake_collect)
    started = os_config.start_collect_job({"name": "node-1", "host": "192.0.2.10"})
    deadline = time.time() + 5
    while time.time() < deadline:
        job = os_config.get_collect_job(started["job_id"])
        if job["status"] != "running":
            break
        time.sleep(0.02)

    assert job["status"] == "done"
    assert job["progress"] == 100
    assert job["logs"] == ["采集任务已启动", "正在连接主机", "采集完成"]
    assert job["result"]["id"] == "record-1"
    assert os_config.list_collect_jobs()[0]["id"] == started["job_id"]


def test_collect_job_keeps_failure_details(monkeypatch):
    monkeypatch.setattr(os_config, "_COLLECT_JOBS", {})

    def fake_collect(payload, log=None, progress=None):
        raise RuntimeError("SSH 连接失败")

    monkeypatch.setattr(os_config, "collect_record", fake_collect)
    started = os_config.start_collect_job({"name": "node-1", "host": "192.0.2.10"})
    deadline = time.time() + 5
    while time.time() < deadline:
        job = os_config.get_collect_job(started["job_id"])
        if job["status"] != "running":
            break
        time.sleep(0.02)

    assert job["status"] == "failed"
    assert job["error"] == "SSH 连接失败"
    assert job["logs"][-1] == "采集失败：SSH 连接失败"


def test_ipmi_injection_requires_connection_and_returns_binary(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "ipmi.db")
    storage.init_db()
    connected = []

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            connected.append(True)

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(os_config, "ensure_ipmitool", lambda transport: "/usr/sbin/ipmitool")
    monkeypatch.setattr(os_config, "_run", lambda transport, command, timeout=30: "ipmitool 1.8.19")
    result = os_config.install_ipmitool({"host": "192.0.2.20", "username": "root", "password": "pw"})
    assert connected == [True]
    assert result["ok"] is True
    assert result["binary"] == "/usr/sbin/ipmitool"


def test_connect_only_logs_in_then_collect_updates_same_record(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-connect.db")
    storage.init_db()
    commands = []

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            commands.append(command)
            return SimpleNamespace(exit_code=0, stdout='PRETTY_NAME="Ubuntu 22.04 LTS"\nID=ubuntu', stderr="")

        def run_privileged(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    os_config.save_default_template({"name": "默认模板", "collection_config": {"ipmi_version": True}})
    connected = os_config.connect_record({"name": "node", "host": "192.0.2.30", "username": "root", "password": "pw"})
    assert connected["status"] == "connected"
    assert connected["ipmi_enabled"] is False
    assert connected["system"]["pretty_name"] == "Ubuntu 22.04 LTS"
    assert connected["system"]["distro"] == "ubuntu"
    assert any("os-release" in command for command in commands)
    assert any("uname -m" in command for command in commands)
    default = os_config.get_default_template()
    assert connected["template_id"] == "default"
    assert connected["template_name"] == default["name"]
    assert connected["collection_config"] == default["collection_config"]
    assert "pw" not in str(connected)
    assert connected["has_password"] is True
    assert os_config.get_record_credential(connected["id"])["password"] == "pw"
    selected_template = os_config.update_record(connected["id"], {"template_id": "default"})
    assert selected_template["ipmi_enabled"] is False
    captured_configs = []
    def fake_collect_system(transport, config, username):
        captured_configs.append(config)
        return {"pretty_name": "Ubuntu 22.04 LTS", "os_name": "Ubuntu"}

    monkeypatch.setattr(os_config, "collect_system", fake_collect_system)
    os_config.save_default_template({"name": "默认模板", "collection_config": {"cpu": False, "gpu": True}})
    stale_config = os_config.os_template.default_config()
    stale_config["cpu"] = True
    collected = os_config.collect_record({"record_id": connected["id"], "password": "pw", "use_ipmi": False, "collection_config": stale_config})
    assert collected["id"] == connected["id"]
    assert collected["status"] == "collected"
    assert collected["system"]["pretty_name"] == "Ubuntu 22.04 LTS"
    assert any("系统识别" in line for line in collected["logs"])
    assert os_config.get_record(connected["id"])["system"]["os_name"] == "Ubuntu"
    assert captured_configs[0]["cpu"] is False
    assert captured_configs[0]["gpu"] is True
    assert Path(collected["json_path"]).is_file()
    assert Path(collected["json_path"]).parent.name == "node_192.0.2.30"
    assert json.loads(Path(collected["json_path"]).read_text(encoding="utf-8"))["id"] == connected["id"]
    os_config.save_collection_json({**collected, "system": {"pretty_name": "updated"}})
    assert json.loads(Path(collected["json_path"]).read_text(encoding="utf-8"))["system"]["pretty_name"] == "updated"
    assert len(os_config.list_records()) == 1
    assert any(item["record_id"] == connected["id"] for item in os_config.list_templates())
    assert next(item for item in os_config.list_templates() if item["record_id"] == connected["id"])["json_path"] == collected["json_path"]


def test_ipmi_client_check_install_uninstall_and_record_update(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-ipmi.db")
    storage.init_db()
    installed = False
    removed = False

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            if command == "command -v ipmitool":
                output = "/usr/sbin/ipmitool" if installed else ""
            else:
                output = "ipmitool 1.8.19"
            return SimpleNamespace(exit_code=0, stdout=output, stderr="")

        def run_privileged(self, command, timeout):
            nonlocal installed, removed
            if "remove -y" in command:
                installed = False
                removed = True
            else:
                installed = True
            return SimpleNamespace(exit_code=0, stdout="", stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    record = os_config.connect_record({"name": "node", "host": "192.0.2.40", "username": "root", "password": "pw", "ipmi_enabled": True})
    payload = {"record_id": record["id"]}
    assert os_config.manage_ipmitool(payload, "check")["installed"] is False
    assert os_config.manage_ipmitool(payload, "install")["installed"] is True
    assert os_config.get_record(record["id"])["ipmi_client"]["installed"] is True
    assert os_config.manage_ipmitool(payload, "uninstall")["installed"] is False
    assert removed is True
    updated = os_config.update_record(record["id"], {
        "name": "renamed", "host": "192.0.2.41", "port": 2222, "username": "admin",
        "password": "new-pw", "collection_config": {"cpu": False, "gpu": True},
    })
    assert updated["host"] == "192.0.2.41"
    assert updated["username"] == "admin"
    assert updated["collection_config"]["cpu"] is False
    assert updated["collection_config"]["gpu"] is True
    assert "new-pw" not in str(updated)
    assert os_config.get_record_credential(record["id"])["password"] == "new-pw"
    assert "password_enc" not in os_config.list_records()[0]
    default = os_config.save_default_template({"name": "默认采集", "collection_config": {"cpu": False}})
    assert default["name"] == "默认采集"
    assert os_config.get_default_template()["collection_config"]["cpu"] is False
    disabled = os_config.update_record(record["id"], {"ipmi_enabled": False})
    assert disabled["ipmi_enabled"] is False
    try:
        os_config.manage_ipmitool({"record_id": record["id"]}, "check")
    except ValueError as exc:
        assert "未开启" in str(exc)
    else:
        raise AssertionError("disabled IPMI should reject client operations")


def test_ipmi_job_history_is_listed_and_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-ipmi-jobs.db")
    storage.init_db()
    monkeypatch.setattr(os_config, "_IPMI_JOBS", {})
    monkeypatch.setattr(os_config, "_IPMI_JOBS_LOADED", False)
    record = {
        "id": "record-1",
        "name": "node-1",
        "host": "192.0.2.50",
        "port": 22,
        "username": "root",
        "ipmi_enabled": True,
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    os_config._save(os_config._RECORDS_KEY, [record])

    def fake_manage(payload, action, log=None, progress=None):
        if log:
            log("SSH 连接成功")
            log("ipmitool 安装完成")
        if progress:
            progress(100)
        return {"ok": True, "installed": True, "binary": "/usr/bin/ipmitool", "version": "ipmitool 1.8.19", "checked_at": time.time(), "ibmc": None}

    monkeypatch.setattr(os_config, "manage_ipmitool", fake_manage)
    started = os_config.start_ipmi_job({"record_id": record["id"], "password": "pw"}, "install")
    for _ in range(100):
        job = os_config.get_ipmi_job(started["job_id"])
        if job["status"] != "running":
            break
        time.sleep(0.01)

    assert job["status"] == "done"
    assert job["record_id"] == record["id"]
    assert job["host"] == record["host"]
    assert job["logs"] == ["SSH 连接成功", "ipmitool 安装完成"]
    assert os_config.list_ipmi_jobs()[0]["id"] == started["job_id"]
    persisted = json.loads(storage.get_setting(os_config._IPMI_JOBS_KEY, "[]"))
    assert persisted[0]["id"] == started["job_id"]
    assert persisted[0]["status"] == "done"


def test_collect_users_lists_all_accounts_without_password_hashes(monkeypatch):
    config = os_config.os_template.default_config()
    for key in config:
        config[key] = key == "users"

    class FakeTransport:
        def run(self, command, timeout):
            if "getent passwd" in command:
                output = "root|0|0|/root|/bin/bash|P\nadmin|1000|1000|/home/admin|/bin/bash|L\ndaemon|1|1|/usr/sbin|/usr/sbin/nologin|L\n"
            else:
                output = "ok"
            return SimpleNamespace(exit_code=0, stdout=output, stderr="")

    result = os_config.collect_system(FakeTransport(), config, "root")
    assert [item["username"] for item in result["users"]] == ["root", "admin"]
    assert result["users"][0]["password_status"] == "已设置"
    assert result["users"][1]["password_status"] == "已锁定"
    assert all("password" not in item for item in result["users"])


def test_detect_ibmc_chip_and_firmware_version():
    class FakeTransport:
        def run_privileged(self, command, timeout):
            output = "Manufacturer: Huawei\nFirmware Revision: 7.25.00.00\n" if "fru print" in command else "Device ID: 0x21\n"
            return SimpleNamespace(exit_code=0, stdout=output, stderr="")

    assert os_config.detect_ibmc(FakeTransport(), "/usr/sbin/ipmitool") == {"present": True, "version": "7.25.00.00"}


def test_detect_no_ibmc_chip():
    class FakeTransport:
        def run_privileged(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="Device ID: 0x21\n", stderr="")

    assert os_config.detect_ibmc(FakeTransport(), "/usr/sbin/ipmitool") == {"present": False, "version": ""}


def test_detect_ibmc_without_ipmitool():
    class FakeTransport:
        def run_privileged(self, command, timeout):
            output = "Manufacturer: Huawei\nVersion: iBMC 7.25\n" if "dmidecode" in command else ""
            return SimpleNamespace(exit_code=0, stdout=output, stderr="")

    assert os_config.detect_ibmc(FakeTransport(), "") == {"present": True, "version": "iBMC 7.25"}


def test_collect_detailed_hardware_commands():
    config = os_config.os_template.default_config()
    for key in config:
        config[key] = key in {"disk", "cpu", "memory", "network", "gpu"}
    commands = []

    class FakeTransport:
        def run(self, command, timeout):
            commands.append(command)
            return SimpleNamespace(exit_code=0, stdout="basic output", stderr="")

        def run_privileged(self, command, timeout):
            commands.append(command)
            if "nvidia-smi topo -m" in command:
                output = "GPU0 GPU1\nGPU0 NV18\nGPU1 NV18"
            elif "nvidia-smi nvlink -s" in command:
                output = "GPU 0: Link 0: Active\nGPU 0: Link 1: Active"
            elif "nvidia-smi nvlink -c" in command:
                output = "GPU 0: Link 0: 0 errors"
            elif "lsmod" in command:
                output = "nvidia 580.167.08\nnvidia_nvlink 580.167.08"
            else:
                output = "detailed output"
            return SimpleNamespace(exit_code=0, stdout=output, stderr="")

    result = os_config.collect_system(FakeTransport(), config, "root")
    assert "SMART" in result["disk"] and "NVMe" in result["disk"]
    assert any("dmidecode -t processor" in command for command in commands)
    assert any("dmidecode -t memory" in command for command in commands)
    assert any("ethtool -i" in command for command in commands)
    assert any("nvidia-smi -q" in command for command in commands)
    assert any("nvidia-smi topo -m" in command for command in commands)
    assert any("nvidia-smi nvlink -s" in command for command in commands)
    assert result["gpu_nvlink"]["available"] is True
    assert result["gpu_nvlink"]["active_links"] == 2
    assert "nvidia_nvlink" in result["gpu_nvlink"]["kernel_modules"]
    assert any("smartctl -i -A" in command for command in commands)


def test_template_config_and_detailed_preview(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "template.db")
    storage.init_db()
    config = os_config.os_template.default_config()
    config["ibmc_supported"] = True
    config["ibmc"] = True
    assert os_config.os_template.save_config(config) == config
    assert os_config.os_template.get_config()["ibmc"] is True
    preview = os_config.os_template.build_preview(config, "GPU 服务器临时模板")
    assert preview["template_name"] == "GPU 服务器临时模板"
    assert set(preview["sections"]) == {
        "system", "ip_address", "analysis", "disk", "partitions", "cpu",
        "memory", "network", "gpu", "users", "ipmi_version", "ipmi_hardware", "ibmc",
    }
    assert preview["sections"]["gpu"]["gpus"][0]["model"] == "NVIDIA H20-3e"
    assert preview["sections"]["gpu"]["nvlink_detail"]["active_links"] == 144
    assert preview["sections"]["ibmc"]["model"] == "2288H V5"
    config["ibmc_supported"] = False
    assert "ibmc" not in os_config.os_template.build_preview(config)["sections"]


def test_collection_export_zip_contains_json_and_log_filenames(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-export.db")
    monkeypatch.setattr(os_config.config, "DATA_DIR", tmp_path / "data")
    storage.init_db()
    record = {
        "id": "record-export", "name": "node-01", "host": "192.0.2.80",
        "port": 22, "username": "root", "system": {"pretty_name": "Ubuntu 24.04"},
        "ipmi": {"sections": {}}, "status": "collected",
    }
    os_config._save(os_config._RECORDS_KEY, [record])
    os_config.attach_log_job("record-export", "job-1", [
        {"path": "system/messages"}, {"path": "system/secure"},
    ])
    folder = os_config.collection_json_path(record).parent
    log_file = folder / "logs" / "job-1" / "files" / "system" / "messages"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_file.write_text("kernel log", encoding="utf-8")
    archive = os_config.export_record_zip("record-export")
    assert archive.name.startswith("node-01_") and archive.suffix == ".zip"
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
    assert any(name.startswith("node-01/") and name.endswith(".json") for name in names)
    assert "node-01/collection.log" in names
    assert "node-01/logs/job-1/files/system/messages" in names
    listed = os_config.get_record("record-export")
    assert listed["log_files"] == ["collection.log", "messages", "secure"]


def test_saved_template_can_be_set_as_default(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-default-template.db")
    storage.init_db()
    os_config._save(os_config._TEMPLATES_KEY, [{
        "id": "template-a", "name": "GPU 服务器模板", "record_id": "", "host": "",
        "system": {}, "collection_config": {"gpu": True, "log_collect": True},
        "hardware_summary": {}, "created_at": time.time(), "is_default": False,
    }])
    default = os_config.set_default_template("template-a")
    assert default["id"] == "template-a"
    assert default["name"] == "GPU 服务器模板"
    assert default["is_default"] is True
    assert default["collection_config"]["log_collect"] is True
    templates = os_config.list_templates()
    assert all(item["id"] != "default" for item in templates)
    assert os_config.get_default_template()["id"] == "template-a"
    broken = os_config._load(os_config._TEMPLATES_KEY)
    broken.append({
        "id": "default", "name": "默认模板", "record_id": "", "host": "默认",
        "system": {}, "collection_config": {}, "hardware_summary": {},
        "created_at": 0, "is_default": False,
    })
    next(item for item in broken if item["id"] == "default")["is_default"] = True
    os_config._save(os_config._TEMPLATES_KEY, broken)
    assert sum(bool(item.get("is_default")) for item in os_config.list_templates()) == 1
    with pytest.raises(ValueError):
        os_config.delete_template("template-a")
    templates = os_config._load(os_config._TEMPLATES_KEY)
    templates.append({
        "id": "system-default-copy", "name": "系统默认", "record_id": "", "host": "",
        "system": {}, "collection_config": {}, "hardware_summary": {},
        "created_at": time.time(), "is_default": False,
    })
    os_config._save(os_config._TEMPLATES_KEY, templates)
    assert os_config.delete_template("system-default-copy") is True
    assert os_config.delete_template("default") is True
    assert all(item["id"] != "default" for item in os_config.list_templates())


def test_collection_template_can_start_log_collection(tmp_path, monkeypatch):
    from xibmc import logpull

    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-auto-log.db")
    monkeypatch.setattr(os_config.config, "DATA_DIR", tmp_path / "data")
    storage.init_db()
    os_config._save(os_config._RECORDS_KEY, [{
        "id": "record-auto-log", "name": "node", "host": "192.0.2.90", "port": 22,
        "username": "root", "password_enc": crypto.encrypt("secret"), "status": "connected",
        "collection_config": {"log_collect": True}, "system": {}, "ipmi": {"sections": {}},
    }])
    enqueued = []
    monkeypatch.setattr(logpull, "enqueue", lambda job_id: enqueued.append(job_id))

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(os_config, "collect_system", lambda transport, config, username: {"pretty_name": "openEuler"})
    record = os_config.collect_record({"record_id": "record-auto-log"})
    assert record["last_log_job_id"]
    assert "collection.log" in record["log_files"]
    job = storage.get_log_pull_job(record["last_log_job_id"])
    assert job["record_id"] == "record-auto-log"
    assert enqueued == [job["id"]]


def test_log_collection_category_config_controls_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-log-config.db")
    storage.init_db()
    config = os_config.get_log_collection_config()
    assert config["categories"] and config["sources"]
    saved = os_config.save_log_collection_config({
        "categories": {category["key"]: category["key"] == "系统日志" for category in config["categories"]}
    })
    assert saved["sources"]
    assert all(item.startswith("linux-") for item in saved["sources"])
    disabled = os_config.save_log_collection_config({"categories": {category["key"]: False for category in config["categories"]}})
    assert disabled["sources"] == []
    preview = os_config.os_template.build_preview({"log_collect": True}, "日志模板")
    assert preview["sections"]["log_collect"]["enabled"] is True


def test_ipmi_hardware_collection_respects_selected_fields(monkeypatch):
    commands = []

    class FakeTransport:
        def run(self, command, timeout=0):
            return SimpleNamespace(exit_code=0, stdout="/usr/sbin/ipmitool", stderr="")

        def run_privileged(self, command, timeout=0):
            commands.append(command)
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

    monkeypatch.setattr(os_config, "ensure_ipmitool", lambda transport, log=None: "/usr/sbin/ipmitool")
    result = os_config.collect_ipmi(FakeTransport(), full=False, sections=["fru", "chassis", "cpu", "pci"])
    assert set(result["sections"]) == {"fru", "chassis", "cpu", "pci"}
    assert any("fru print" in command for command in commands)
    assert "lscpu" in commands
    assert "lspci -nnk" in commands
    assert not any("sensor list" in command for command in commands)


def test_ipmi_collection_supports_complete_hardware_inventory(monkeypatch):
    commands = []

    class FakeTransport:
        def run(self, command, timeout=0):
            return SimpleNamespace(exit_code=0, stdout="ipmitool version 1.8.19", stderr="")

        def run_privileged(self, command, timeout=0):
            commands.append(command)
            return SimpleNamespace(exit_code=0, stdout="ok", stderr="")

    monkeypatch.setattr(os_config, "ensure_ipmitool", lambda transport, log=None: "/usr/sbin/ipmitool")
    fields = [key.removeprefix("ipmi_") for key in os_config.os_template.default_config() if key.startswith("ipmi_") and key != "ipmi_version"]
    result = os_config.collect_ipmi(FakeTransport(), full=False, sections=fields)
    assert set(result["sections"]) == set(fields)
    assert any("mc info" in command for command in commands)
    assert any("dmidecode -t memory" in command for command in commands)
    assert any("lspci -nnk" in command for command in commands)
    assert any("nvidia-smi" in command for command in commands)


def test_template_preview_includes_disabled_item_samples():
    config = os_config.os_template.default_config()
    config["system"] = False
    config["ipmi_cpu"] = False
    preview = os_config.os_template.build_preview(config, "预览", include_disabled=True)
    assert "system" not in preview["sections"]
    assert "system" in preview["available_sections"]
    assert "cpu" not in preview["sections"]["ipmi_hardware"]
    assert "cpu" in preview["available_sections"]["ipmi_hardware"]


def test_ipmi_version_template_option_triggers_hardware_collection(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os-ipmi-collect.db")
    storage.init_db()
    os_config._save(os_config._RECORDS_KEY, [{
        "id": "ipmi-record", "name": "node", "host": "192.0.2.61", "port": 22,
        "username": "root", "password_enc": crypto.encrypt("secret"), "status": "connected",
        "ipmi_enabled": True, "template_id": "default", "system": {}, "ipmi": {"sections": {}},
    }])
    calls = []

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(os_config, "collect_system", lambda transport, config, username: {"pretty_name": "openEuler"})
    monkeypatch.setattr(os_config, "collect_ipmi", lambda transport, log=None, full=True, sections=None: calls.append((full, sections)) or {"sections": {"fru": {"ok": True, "output": "ok"}}})
    record = os_config.collect_record({"record_id": "ipmi-record"})
    assert calls == [(True, list(os_config.IPMI_SECTION_KEYS))]
    assert set(record["ipmi"]["sections"]) == {"fru"}
