from types import SimpleNamespace

from xibmc import storage, stress_hosts, stress_runtime


def test_connection_probe_updates_status(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "connection.db")
    storage.init_db()
    host = stress_hosts.save_host({"name": "node", "host": "192.0.2.10", "username": "root", "transport": "ssh"})

    class FakeTransport:
        os_family = "linux"

        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            pass

        def run(self, command, timeout):
            return SimpleNamespace(exit_code=0, stdout="xibmc-connection-ok", stderr="")

        def close(self):
            pass

    monkeypatch.setattr("xibmc.logpull.transports.SshTransport", FakeTransport)
    monkeypatch.setattr(stress_runtime, "apply_detected_system", lambda host, transport: {"name": "Ubuntu", "version": "22.04", "system_type": "linux", "distro": "ubuntu"})
    result = stress_runtime.test_host_connection(host["id"])
    assert result["ok"] is True and result["protocol"] == "SSH"
    updated = stress_hosts.get_host(host["id"])
    assert updated["connection_status"] == "connected"
    assert "SSH 连接成功" in updated["message"]
