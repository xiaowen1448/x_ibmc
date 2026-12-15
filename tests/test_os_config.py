from types import SimpleNamespace

from xibmc import os_config, storage


def test_scan_expands_and_probes(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "os.db")
    storage.init_db()

    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(os_config.socket, "create_connection", lambda *args, **kwargs: FakeSocket())
    result = os_config.scan_hosts([{"mode": "range", "start": "192.0.2.1", "end": "192.0.2.2"}], 22, 0.1)
    assert [item["host"] for item in result] == ["192.0.2.1", "192.0.2.2"]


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
    monkeypatch.setattr(os_config, "collect_ipmi", lambda transport, log=None: {"binary": "/usr/sbin/ipmitool", "sections": {"fru": {"ok": True, "output": "FRU data"}}})
    record = os_config.collect_record({"host": "192.0.2.10", "username": "root", "password": "secret", "use_ipmi": True})
    assert record["system"]["os_name"] == "Ubuntu"
    assert record["template"]["temporary"] is True
    assert "secret" not in str(record)
    assert os_config.get_record(record["id"])["host"] == "192.0.2.10"
    assert os_config.list_templates()[0]["record_id"] == record["id"]
    template = os_config.update_template(record["template"]["id"], " renamed template ")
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
