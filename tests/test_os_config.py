import json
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


def test_gpu_profile_matches_detected_model(monkeypatch):
    monkeypatch.setattr(gpu_profiles, "list_profiles", lambda: [
        {"id": "gpu-a100", "name": "A100", "gpu_models": ["NVIDIA A100", "NVIDIA A800"]},
        {"id": "gpu-h20", "name": "H20", "gpu_models": ["NVIDIA H20-3e"]},
    ])
    assert os_config._match_gpu_profile(["NVIDIA H20-3e"])["id"] == "gpu-h20"
    assert os_config._match_gpu_profile(["NVIDIA A100-SXM4-40GB"])["id"] == "gpu-a100"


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
    connected = os_config.connect_record({"name": "node", "host": "192.0.2.30", "username": "root", "password": "pw"})
    assert connected["status"] == "connected"
    assert connected["ipmi_enabled"] is False
    assert connected["system"] == {}
    assert commands == []
    default = os_config.get_default_template()
    assert connected["template_id"] == "default"
    assert connected["template_name"] == default["name"]
    assert connected["collection_config"] == default["collection_config"]
    assert "pw" not in str(connected)
    assert connected["has_password"] is True
    assert os_config.get_record_credential(connected["id"])["password"] == "pw"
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
            return SimpleNamespace(exit_code=0, stdout="detailed output", stderr="")

    result = os_config.collect_system(FakeTransport(), config, "root")
    assert "SMART" in result["disk"] and "NVMe" in result["disk"]
    assert any("dmidecode -t processor" in command for command in commands)
    assert any("dmidecode -t memory" in command for command in commands)
    assert any("ethtool -i" in command for command in commands)
    assert any("nvidia-smi -q" in command for command in commands)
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
    assert preview["sections"]["ibmc"]["model"] == "2288H V5"
    config["ibmc_supported"] = False
    assert "ibmc" not in os_config.os_template.build_preview(config)["sections"]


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
        "ipmi_enabled": False, "template_id": "default", "system": {}, "ipmi": {"sections": {}},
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
    os_config.save_default_template({"name": "默认模板", "collection_config": {"ipmi_version": True, "ipmi_fru": True, "ipmi_lan": False, "ipmi_chassis": False, "ipmi_sensors": False, "ipmi_sel": False, "ipmi_cpu": False, "ipmi_pci": False, "ipmi_mc": False, "ipmi_channels": False, "ipmi_memory": False, "ipmi_disk": False, "ipmi_raid": False, "ipmi_network": False, "ipmi_gpu": False, "ipmi_sdr": False, "ipmi_power": False, "ipmi_firmware": False}})
    record = os_config.collect_record({"record_id": "ipmi-record"})
    assert calls == [(False, ["fru"])]
    assert set(record["ipmi"]["sections"]) == {"fru"}
