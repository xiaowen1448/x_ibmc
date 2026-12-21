"""远端日志拉取的回归测试。

覆盖：日志源解析 / 假传输跑通采集与归档 / 越界预览拒绝 / 推送上传 /
WinRM SOAP 交互 / 推送脚本渲染。全部用临时库与假传输，不连真实机器。
"""

import base64
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.logpull import probe as probe_mod                  # noqa: E402
from xibmc.logpull import runner, sources as src              # noqa: E402
from xibmc.logpull import transports                          # noqa: E402


# ------------------------------ fixtures ------------------------------

@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def client(temp_db, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr("xibmc.config.LOG_PULL_DIR", tmp_path / "logpull")
    (tmp_path / "logpull").mkdir(parents=True, exist_ok=True)
    # 采集目录由模块运行时读取，runner 里也走 config.LOG_PULL_DIR
    monkeypatch.setattr(runner.config, "LOG_PULL_DIR", tmp_path / "logpull")
    return TestClient(create_app())


class FakeTransport(transports.Transport):
    """内存文件系统传输：验证采集逻辑不需要真实 SSH/WinRM。"""

    kind = "fake"

    def __init__(self, tree: dict[str, bytes], os_family: str = "linux",
                 cmd_out: dict[str, str] | None = None) -> None:
        self.tree = dict(tree)
        self.os_family = os_family
        self.cmd_out = cmd_out or {}
        self.commands: list[str] = []
        self.connected = False

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False

    def run(self, command: str, timeout: float = 0) -> transports.CommandResult:
        self.commands.append(command)
        return transports.CommandResult(command=command, exit_code=0,
                                        stdout=self.cmd_out.get(command, "ok"))

    def list_matching(self, root, patterns, recursive, max_files):
        prefix = root.rstrip("/") + "/"
        out = []
        for path, data in self.tree.items():
            if not path.startswith(prefix):
                continue
            if not self.match_name(path.rsplit("/", 1)[-1], patterns):
                continue
            out.append(transports.RemoteFile(path=path, size=len(data), mtime=1700000000.0))
        out.sort(key=lambda f: f.path)
        return out[:max_files]

    def fetch(self, remote, local_path) -> int:
        Path(local_path).write_bytes(self.tree[remote.path])
        return remote.size


def test_ssh_put_dir_extracts_to_staging_before_publish(tmp_path):
    uploads = []
    upload_timeouts = []
    commands = []

    class FakeChannel:
        def __init__(self):
            self.timeout = None

        def settimeout(self, timeout):
            self.timeout = timeout

    class FakeSftp:
        def __init__(self):
            self.channel = FakeChannel()

        def put(self, local_path, remote_path):
            uploads.append(remote_path)
            upload_timeouts.append(self.channel.timeout)

        def get_channel(self):
            return self.channel

    transport = transports.SshTransport.__new__(transports.SshTransport)
    sftp = FakeSftp()
    transport._sftp = sftp
    transport.run = lambda command, timeout=0: (
        commands.append(command) or transports.CommandResult(command=command, exit_code=0)
    )
    source = tmp_path / "source"
    source.mkdir()
    (source / "Makefile").write_text("all:\n\ttrue\n", encoding="utf-8")
    transport.put_dir("/tmp/tool-source", str(source))
    assert uploads == ["/tmp/tool-source.tar.gz"]
    assert upload_timeouts == [120]
    assert ".upload" in commands[0]
    assert "mv /tmp/tool-source.upload /tmp/tool-source" in commands[1]
    assert commands[1].endswith("rm -f /tmp/tool-source.tar.gz")
    assert sftp.channel.timeout is None


def test_ssh_run_stream_emits_output_before_completion():
    class Channel:
        def recv_exit_status(self):
            return 0

    class Stream(io.StringIO):
        def __init__(self, value):
            super().__init__(value)
            self.channel = Channel()

    class Client:
        def exec_command(self, command, timeout=0, get_pty=False):
            return None, Stream("CC stress.c\nLD stress-ng\n"), Stream("warning\n")

    transport = transports.SshTransport.__new__(transports.SshTransport)
    transport._client = Client()
    transport.timeout = 30
    output = []
    result = transport.run_stream("make", timeout=30, on_output=output.append)
    assert result.exit_code == 0
    assert "CC stress.c" in output
    assert "LD stress-ng" in output
    assert "warning" in output
    assert "CC stress.c" in result.stdout
    assert "warning" in result.stderr


@pytest.fixture()
def linux_tree():
    return {
        "/var/log/messages": b"Nov  1 10:00:00 node1 kernel: hello\n" * 20,
        "/var/log/secure": b" Nov  1 10:00:01 node1 sshd: accepted\n",
        "/var/log/audit/audit.log": b"type=SYSCALL msg=audit(1)\n",
        "/etc/passwd": b"root:x:0:0:root:/root:/bin/bash\n",   # 不该被 /var/log 源抓到
    }


# ------------------------------ 源定义 ------------------------------

def test_source_catalog_and_defaults():
    items = src.source_catalog("linux")
    assert items and all(i["os"] == "linux" for i in items)
    win = src.source_catalog("windows")
    assert any(i["key"] == "win-panther" for i in win)
    assert any(i["key"] == "win-evt-system" for i in win)
    # 默认集合必须都是已定义的 key
    for family, keys in src.DEFAULT_SOURCES.items():
        for key in keys:
            assert key in src.ALL_SOURCES, (family, key)


def test_resolve_sources_filters_by_os():
    # resolve 只负责把 key 变成源对象；系统归属由 filter_by_os 在探测后过滤
    both = src.resolve_sources(["linux-var-log", "win-panther"], "linux")
    assert len(both) == 2
    assert [s.key for s in src.filter_by_os(both, "linux")] == ["linux-var-log"]
    # auto 时两套都保留，探测到真实系统后再过滤
    assert [s.key for s in src.filter_by_os(both, "windows")] == ["win-panther"]


def test_resolve_sources_all_and_dedup():
    every = src.resolve_sources(["all"], "linux")
    assert len(every) == len([s for s in src.ALL_SOURCES.values() if s.os == "linux"])
    dup = src.resolve_sources(["linux-var-log", "linux-var-log"], "linux")
    assert len(dup) == 1
    assert src.resolve_sources(["not-exist"], "linux") == []


def test_safe_rel_flattens_windows_paths():
    assert runner.safe_rel("/var/log/messages") == "var/log/messages"
    assert runner.safe_rel(r"C:\Windows\Panther\setupact.log") == "C/Windows/Panther/setupact.log"
    assert runner.safe_rel("../../etc/passwd") == "etc/passwd"
    assert runner.safe_rel("") == "file"


# ------------------------------ 采集执行 ------------------------------

def test_collector_pulls_files_and_builds_archive(tmp_path, linux_tree):
    from xibmc import config
    orig = config.LOG_PULL_DIR
    config.LOG_PULL_DIR = tmp_path / "lp"
    try:
        job = {"id": "job1", "host": "10.0.0.1", "limits": {"max_bytes": 10 ** 7,
                                                          "max_files": 100}}
        transport = FakeTransport(linux_tree, "linux",
                                  cmd_out={"journalctl --no-pager -b -o short-precise":
                                           "Nov 01 boot log\n"})
        collector = runner.Collector(job, transport)
        report = collector.run(src.resolve_sources(
            ["linux-var-log", "linux-audit", "linux-journal-boot"], "linux"))

        paths = sorted(f["path"] for f in report.files)
        assert "linux-var-log/var/log/messages" in paths
        # /var/log 递归会碰到 audit 子目录：同一个远端文件只抓一次（先到的源记名）
        audit_hits = [p for p in paths if p.endswith("audit.log")]
        assert audit_hits == ["linux-var-log/var/log/audit/audit.log"]
        assert "linux-journal-boot/journal-boot.log" in paths
        assert "etc/passwd" not in " ".join(paths)                    # 不会越出 /var/log
        assert report.total_bytes > 0
        assert report.warnings == []

        archive = collector.root / "logs.zip"
        runner.make_archive(collector.workdir, archive)
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            assert "linux-var-log/var/log/messages" in names
            assert "linux-journal-boot/journal-boot.log" in names
            assert zf.read("linux-journal-boot/journal-boot.log") == b"Nov 01 boot log\n"
    finally:
        config.LOG_PULL_DIR = orig


def test_collector_missing_optional_source_is_only_a_warning(tmp_path, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"
    job = {"id": "job2", "host": "h", "limits": {}}
    transport = FakeTransport(linux_tree, "linux")
    collector = runner.Collector(job, transport)
    # /var/crash 不存在：list_matching 返回空，optional=True → 静默跳过
    report = collector.run(src.resolve_sources(["linux-crash", "linux-var-log"], "linux"))
    assert not any("linux-crash" in w for w in report.warnings)
    assert any(f["path"].endswith("var/log/messages") for f in report.files)


def test_collector_required_missing_source_warns(tmp_path, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"
    required = src.PathSource(key="must-exist", label="必须有", os="linux",
                              path="/nonexistent", optional=False)
    collector = runner.Collector({"id": "job2b", "host": "h", "limits": {}},
                                 FakeTransport(linux_tree, "linux"))
    report = collector.run([required])
    assert report.files == []
    assert any("must-exist" in w and "/nonexistent" in w for w in report.warnings)


def test_collector_command_failure_is_reported(tmp_path, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"

    class Failing(FakeTransport):
        def run(self, command, timeout=0):
            return transports.CommandResult(command=command, exit_code=1,
                                            stdout="", stderr="No journal files were found")

    required = src.CommandSource(key="journal-must", label="必须有", os="linux",
                                 command="journalctl -b", filename="journal.log",
                                 optional=False)
    collector = runner.Collector({"id": "job3", "host": "h", "limits": {}},
                                 Failing(linux_tree, "linux"))
    report = collector.run([required])
    assert report.files == []
    assert any("journal-must" in w and "退出码 1" in w for w in report.warnings)

    # 可选命令（如上次启动的日志）失败时静默跳过
    optional = src.resolve_sources(["linux-journal-prev"], "linux")
    report2 = runner.Collector({"id": "job3b", "host": "h", "limits": {}},
                               Failing(linux_tree, "linux")).run(optional)
    assert report2.files == [] and report2.warnings == []


def test_collector_respects_limits_and_cancel(tmp_path, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"

    job = {"id": "job4", "host": "h", "limits": {"max_bytes": 50, "max_files": 100}}
    collector = runner.Collector(job, FakeTransport(linux_tree, "linux"))
    report = collector.run(src.resolve_sources(["linux-var-log"], "linux"))
    # 配额是"开始抓下一个文件前"判断的：单个文件可以略超，但绝不会把整个目录抓完
    assert report.truncated
    assert len(report.files) == 2
    assert report.total_bytes == 746
    assert any("已达总上限" in w for w in report.warnings)

    # 取消：第一次 fetch 时就置位
    import threading
    cancel = threading.Event()

    class Cancelling(FakeTransport):
        def fetch(self, remote, local_path):
            cancel.set()
            return super().fetch(remote, local_path)

    collector = runner.Collector({"id": "job5", "host": "h", "limits": {}},
                                 Cancelling(linux_tree, "linux"), cancel=cancel)
    with pytest.raises(transports.TransportError):
        collector.run(src.resolve_sources(["linux-var-log"], "linux"))


def test_collector_skips_sources_of_other_os(tmp_path, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"
    job = {"id": "job6", "host": "h", "limits": {}}
    collector = runner.Collector(job, FakeTransport(linux_tree, "linux"))
    report = collector.run(src.resolve_sources(["win-panther", "linux-var-log"], "linux"))
    assert any("win-panther" in w for w in report.warnings)
    assert all(not f["path"].startswith("win-") for f in report.files)


# ------------------------------ 任务执行 ------------------------------

def _patch_transport(monkeypatch, transport):
    monkeypatch.setattr(probe_mod, "probe_transports",
                        lambda *a, **k: {"host": "h", "os_family": "linux",
                                         "candidates": [{"port": 22, "transport": "ssh",
                                                         "reachable": True, "detail": ""}]})
    monkeypatch.setattr(probe_mod, "pick_transport", lambda p, pref: ("ssh", 22))
    monkeypatch.setattr(transports, "open_transport",
                        lambda *a, **k: transport)


def test_run_job_end_to_end(tmp_path, monkeypatch, temp_db, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"
    job = storage.add_log_pull_job({
        "name": "node1", "host": "10.0.0.1", "username": "root", "password": "s3cret",
        "os_family": "linux", "transport": "auto",
        "sources": ["linux-var-log", "linux-journal-boot"],
        "limits": {"max_bytes": 10 ** 7, "max_files": 100},
    })
    _patch_transport(monkeypatch, FakeTransport(
        linux_tree, "linux", cmd_out={"journalctl --no-pager -b -o short-precise": "boot\n"}))

    result = runner.run_job(job["id"])
    assert result["status"] == "ok"
    assert result["transport_used"] == "ssh"
    assert result["file_count"] >= 2
    assert Path(result["archive"]).is_file()
    # 出参不带明文密码
    assert "password" not in result and result["has_password"] is True

    # 重跑同一条：覆盖既有归档
    result2 = runner.run_job(job["id"])
    assert result2["status"] == "ok"


def test_run_job_saves_logs_into_collection_record_folder(tmp_path, monkeypatch, temp_db, linux_tree):
    from xibmc import config, crypto, os_config

    monkeypatch.setattr(config, "LOG_PULL_DIR", tmp_path / "lp")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    os_config._save(os_config._RECORDS_KEY, [{
        "id": "record-logs", "name": "node-logs", "host": "10.0.0.2",
        "port": 22, "username": "root", "password_enc": crypto.encrypt("secret"),
        "system": {}, "ipmi": {"sections": {}}, "status": "collected",
    }])
    job = storage.add_log_pull_job({
        "name": "node-logs", "host": "10.0.0.2", "username": "root", "password": "secret",
        "record_id": "record-logs", "os_family": "linux", "transport": "auto",
        "sources": ["linux-var-log"], "limits": {"max_bytes": 10 ** 7, "max_files": 100},
    })
    _patch_transport(monkeypatch, FakeTransport(linux_tree, "linux"))
    result = runner.run_job(job["id"])
    record_folder = os_config.collection_json_path(os_config.get_record("record-logs")).parent
    assert Path(result["archive"]).is_relative_to(record_folder / "logs")
    assert os_config.get_record("record-logs")["log_files"]


def test_run_job_marks_failure_when_no_channel(tmp_path, monkeypatch, temp_db, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"
    job = storage.add_log_pull_job({"name": "n", "host": "10.0.0.9",
                                    "sources": ["linux-var-log"]})
    monkeypatch.setattr(probe_mod, "probe_transports",
                        lambda *a, **k: {"host": "h", "candidates": [
                            {"port": 22, "transport": "ssh", "reachable": False,
                             "detail": "连接超时"}]})
    with pytest.raises(transports.TransportError):
        runner.run_job(job["id"])
    failed = storage.get_log_pull_job(job["id"])
    assert failed["status"] == "failed"
    assert "没有可达通道" in failed["message"]


def test_run_job_transport_error_marks_failure(tmp_path, monkeypatch, temp_db, linux_tree):
    from xibmc import config
    config.LOG_PULL_DIR = tmp_path / "lp"

    class Broken(FakeTransport):
        def connect(self):
            raise transports.TransportError("SSH 连接失败 10.0.0.1:22：Auth failed")

    job = storage.add_log_pull_job({"name": "n", "host": "10.0.0.1",
                                    "sources": ["linux-var-log"]})
    _patch_transport(monkeypatch, Broken(linux_tree))
    with pytest.raises(transports.TransportError):
        runner.run_job(job["id"])
    assert "Auth failed" in storage.get_log_pull_job(job["id"])["message"]


# ------------------------------ REST ------------------------------

def test_sources_endpoint(client):
    res = client.get("/api/log-pull/sources?os_family=windows")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] and all(i["os"] == "windows" for i in body["items"])
    assert "win-panther" in body["defaults"]["windows"]


def test_push_script_endpoints(client):
    win = client.get("/api/log-pull/push-script/windows")
    assert win.status_code == 200
    assert "Invoke-WebRequest" in win.text and "/api/log-pull/upload" in win.text
    linux = client.get("/api/log-pull/push-script/linux")
    assert "curl" in linux.text and "journalctl" in linux.text
    assert client.get("/api/log-pull/push-script/aix").status_code == 400
    info = client.get("/api/log-pull/push-info").json()
    assert info["upload_path"] == "/api/log-pull/upload"
    assert "schtasks" in info["windows"]["hint"]


def test_probe_endpoint(client, monkeypatch):
    res = client.post("/api/log-pull/probe", json={"host": "127.0.0.1", "port": 0})
    assert res.status_code == 200
    body = res.json()
    assert body["candidates"] and body["chosen"]["transport"] in ("", "ssh", "winrm")


def test_upload_zip_and_preview(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("events/System.txt", "System event log line\n" * 50)
        zf.writestr("files/C_Windows_Panther/setupact.log", "panther\n")
    res = client.post("/api/log-pull/upload?host=10.1.1.5&kind=windows",
                      files={"file": ("logs.zip", buf.getvalue(),
                                      "application/octet-stream")})
    assert res.status_code == 200
    job = res.json()["job"]
    assert job["status"] == "ok" and job["transport"] == "push"
    assert [f["path"] for f in job["files"]] == ["events/System.txt",
                                                 "files/C_Windows_Panther/setupact.log"]

    pv = client.get(f"/api/log-pull/jobs/{job['id']}/file",
                    params={"path": "events/System.txt"})
    assert pv.status_code == 200 and "System event log line" in pv.text

    # 推送任务也能预览归档里的条目
    detail = client.get(f"/api/log-pull/jobs/{job['id']}").json()["job"]
    assert detail["previewable"] == 2

    dl = client.get(f"/api/log-pull/jobs/{job['id']}/download")
    assert dl.status_code == 200 and dl.content.startswith(b"PK")

    assert client.delete(f"/api/log-pull/jobs/{job['id']}").json()["ok"] is True
    assert client.get(f"/api/log-pull/jobs/{job['id']}/download").status_code == 404


def test_upload_targz_and_raw_body(client):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tf:
        data = b"journal line\n" * 10
        info = tarfile.TarInfo("files/var/log/messages")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    res = client.post("/api/log-pull/upload?host=10.1.1.6&kind=linux",
                      content=raw.getvalue(),
                      headers={"Content-Type": "application/gzip"})
    assert res.status_code == 200
    job = res.json()["job"]
    assert job["file_count"] == 1
    pv = client.get(f"/api/log-pull/jobs/{job['id']}/file",
                    params={"path": "files/var/log/messages"})
    assert pv.status_code == 200 and "journal line" in pv.text
    client.delete(f"/api/log-pull/jobs/{job['id']}")


def test_preview_rejects_traversal(client):
    res = client.post("/api/log-pull/upload?host=h&kind=linux",
                      files={"file": ("a.zip", _zip_bytes({"a.log": "x" * 10}),
                                      "application/octet-stream")})
    job = res.json()["job"]
    for bad in ("../../xibmc/config.py", "/etc/passwd", "..\\..\\xibmc\\config.py"):
        r = client.get(f"/api/log-pull/jobs/{job['id']}/file", params={"path": bad})
        assert r.status_code == 400, bad
    assert client.get(f"/api/log-pull/jobs/{job['id']}/file",
                      params={"path": "missing.log"}).status_code == 404
    client.delete(f"/api/log-pull/jobs/{job['id']}")


def test_job_lifecycle_validation(client):
    assert client.post("/api/log-pull/jobs", json={}).status_code == 400
    assert client.post("/api/log-pull/jobs", json={"host": "h", "os_family": "zos"}) \
        .status_code == 400
    assert client.post("/api/log-pull/jobs", json={"host": "h", "transport": "ftp"}) \
        .status_code == 400
    assert client.get("/api/log-pull/jobs/nope").status_code == 404
    assert client.post("/api/log-pull/jobs/nope/retry").status_code == 404
    assert client.delete("/api/log-pull/jobs/nope").status_code == 404


def test_create_job_from_serial_prefills_host(client, monkeypatch, linux_tree):
    storage.upsert_pxe_machine("SN-TEST-1", {"hostname": "node-a", "mg_ip": "10.9.9.9",
                                             "os_id": "ubuntu-24.04"})
    created = {}

    def _fake_enqueue(job_id):
        created["id"] = job_id

    monkeypatch.setattr("xibmc.logpull.enqueue", _fake_enqueue)
    res = client.post("/api/log-pull/jobs", json={"serial": "SN-TEST-1",
                                                  "username": "root",
                                                  "password": "p"})
    assert res.status_code == 200
    job = res.json()["job"]
    assert job["host"] == "10.9.9.9" and job["name"] == "node-a"
    assert created["id"] == job["id"]
    # 未勾选源时用默认集合（auto → 两套默认合并）
    assert "linux-var-log" in job["sources"] and "win-panther" in job["sources"]
    client.delete(f"/api/log-pull/jobs/{job['id']}")


def test_cancel_and_retry_flow(client, monkeypatch):
    monkeypatch.setattr("xibmc.logpull.enqueue", lambda job_id: None)
    res = client.post("/api/log-pull/jobs", json={"host": "10.0.0.2",
                                                  "sources": ["linux-var-log"]})
    job_id = res.json()["job"]["id"]
    # 排队中的任务可以直接取消
    assert client.post(f"/api/log-pull/jobs/{job_id}/cancel").json()["ok"] is True
    assert storage.get_log_pull_job(job_id)["status"] == "failed"
    # 失败后重试：重新入队
    assert client.post(f"/api/log-pull/jobs/{job_id}/retry").json()["job"]["status"] == "pending"
    # 进行中的任务不能再重试
    storage.update_log_pull_job(job_id, status="running")
    assert client.post(f"/api/log-pull/jobs/{job_id}/retry").status_code == 400
    client.delete(f"/api/log-pull/jobs/{job_id}")


# ------------------------------ WinRM ------------------------------

class _Resp:
    """requests.Response 的最小替身。"""

    def __init__(self, text: str, status_code: int = 200) -> None:
        self.text = text
        self.status_code = status_code


_CREATE_XML = (
    '<s:Envelope><s:Body><CommandResponse xmlns="http://schemas.microsoft.com/wbem/'
    'wsman/1/windows/shell"><Shell ShellId="CMD-1"/></CommandResponse></s:Body></s:Envelope>'
)
_COMMAND_XML = ('<s:Envelope><s:Body><CommandResponse>'
                '<CommandId CommandId="CMD-1">42</CommandId>'
                '</CommandResponse></s:Body></s:Envelope>')
_DELETE_XML = '<s:Envelope><s:Body/></s:Envelope>'


def _receive_xml(stdout_b64: str, exit_code: int = 0) -> str:
    return (
        '<s:Envelope><s:Body><ReceiveResponse>'
        f'<Stream Name="stdout" CommandId="42">{stdout_b64}</Stream>'
        '<Stream Name="stderr" CommandId="42"></Stream>'
        '<CommandState State="http://schemas.microsoft.com/wbem/wsman/1/windows/'
        f'shell/CommandState/Done" CommandId="42"/>'
        f'<ExitCode CommandId="42">{exit_code}</ExitCode>'
        '</ReceiveResponse></s:Body></s:Envelope>'
    )


def _stream_b64(text: str) -> str:
    """WinRM 的 Stream 内容是 base64。"""
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _install_winrm_stub(monkeypatch, stdout_text: str = "hello"):
    """按请求里的 Action 分发响应，避免用迭代器数不清交互次数。

    返回记录请求体的列表，测试据此断言 SOAP 内容。
    """
    import requests

    sent: list[str] = []
    payload = _stream_b64(stdout_text)

    def fake_post(self, url, data=None, timeout=None, **kwargs):
        xml = data.decode("utf-8") if isinstance(data, bytes) else str(data)
        sent.append(xml)
        if "shell/create" in xml:
            return _Resp(_CREATE_XML)
        if "shell/command" in xml:
            return _Resp(_COMMAND_XML)
        if "shell/receive" in xml:
            return _Resp(_receive_xml(payload))
        return _Resp(_DELETE_XML)

    monkeypatch.setattr(requests.Session, "post", fake_post)
    return sent


def test_winrm_command_roundtrip(monkeypatch):
    sent = _install_winrm_stub(monkeypatch, "hello")
    transport = transports.WinrmTransport("10.1.1.9", 5985, "admin", "Passw0rd!",
                                          timeout=5)
    transport.connect()
    assert transport.os_family == "windows"
    assert transport._shell_id == "CMD-1"

    # 第一条请求必须是 create shell，且带 Basic 认证
    assert "windows/shell/create" in sent[0]
    assert "windows/shell/cmd" in sent[0]                     # ResourceURI
    assert "Basic " in transport._session.headers["Authorization"]
    assert transport.endpoint in sent[0]                      # a:To 指向真实端点

    result = transport.run("Get-Date")
    assert result.exit_code == 0 and result.stdout == "hello"

    # 脚本经 -EncodedCommand（UTF-16LE + base64）传过去，避开命令行引号地狱；
    # connect() 也会跑一次探测命令，所以取最后一条 command 请求
    command_xml = next(x for x in reversed(sent) if "shell/command" in x)
    encoded = command_xml.split("-EncodedCommand</Arguments><Arguments>")[1].split("<")[0]
    assert "Get-Date" in base64.b64decode(encoded).decode("utf-16-le")
    assert any("shell/receive" in x for x in sent)

    transport.close()
    assert any("shell/delete" in x for x in sent)


def test_winrm_fetch_reassembles_base64(monkeypatch, tmp_path):
    """fetch 要处理两层 base64：SOAP Stream 一层，PowerShell 读文件时一层。"""
    _install_winrm_stub(monkeypatch, "")
    transport = transports.WinrmTransport("10.1.1.9", 5985, "admin", "p", timeout=5)
    transport.connect()

    import requests
    payload = b"binary-log-payload" * 100
    # 远端脚本按 512KB 分块输出 base64 行，这里用 64 字节一块模拟
    chunk = 64
    lines = [base64.b64encode(payload[i:i + chunk]).decode("ascii")
             for i in range(0, len(payload), chunk)]
    monkeypatch.setattr(requests.Session, "post",
                        lambda self, url, data=None, timeout=None, **kw:
                        _Resp(_receive_xml(_stream_b64("\n".join(lines) + "\n"))))
    local = tmp_path / "out.bin"
    assert transport.fetch(transports.RemoteFile(path=r"C:\a\b.log", size=len(payload)),
                           str(local)) == len(payload)
    assert local.read_bytes() == payload
    transport.close()


def test_winrm_list_matching_parses_json(monkeypatch):
    import requests
    listing = json.dumps([{"path": r"C:\Windows\Panther\setupact.log", "size": 12,
                           "mtime": 1700000000},
                          {"path": r"C:\Windows\Panther\setuperr.log", "size": 3,
                           "mtime": 1700000001}])
    sent: list[str] = []

    def fake_post(self, url, data=None, timeout=None, **kwargs):
        xml = data.decode("utf-8") if isinstance(data, bytes) else str(data)
        sent.append(xml)
        if "shell/create" in xml:
            return _Resp(_CREATE_XML)
        if "shell/receive" in xml:
            return _Resp(_receive_xml(_stream_b64(listing)))
        return _Resp(_COMMAND_XML)

    monkeypatch.setattr(requests.Session, "post", fake_post)
    transport = transports.WinrmTransport("10.1.1.9", 5985, "admin", "p")
    transport.connect()
    found = transport.list_matching(r"C:\Windows\Panther", ("*.log",), True, 50)
    # 按 mtime 倒序，最新改动的排前面
    assert [f.path for f in found] == [r"C:\Windows\Panther\setuperr.log",
                                       r"C:\Windows\Panther\setupact.log"]
    transport.close()


def test_winrm_auth_failure_message(monkeypatch):
    import requests
    monkeypatch.setattr(requests.Session, "post",
                        lambda self, url, **kw: _Resp("<s:Envelope/>", 401))
    transport = transports.WinrmTransport("10.1.1.9", 5985, "admin", "bad")
    with pytest.raises(transports.TransportError) as exc:
        transport.connect()
    assert "401" in str(exc.value) and "Basic" in str(exc.value)


def test_winrm_failed_command_state(monkeypatch):
    import requests

    def fake_post(self, url, data=None, timeout=None, **kwargs):
        xml = data.decode("utf-8") if isinstance(data, bytes) else str(data)
        if "shell/create" in xml:
            return _Resp(_CREATE_XML)
        if "shell/receive" in xml:
            return _Resp(
                '<s:Envelope><s:Body><ReceiveResponse>'
                f'<Stream Name="stderr" CommandId="42">{_stream_b64("boom")}</Stream>'
                '<CommandState State="http://schemas.microsoft.com/wbem/wsman/1/'
                'windows/shell/CommandState/Failed" CommandId="42"/>'
                '<ExitCode CommandId="42">1</ExitCode>'
                '</ReceiveResponse></s:Body></s:Envelope>')
        return _Resp(_COMMAND_XML)

    monkeypatch.setattr(requests.Session, "post", fake_post)
    transport = transports.WinrmTransport("10.1.1.9", 5985, "admin", "p")
    transport.connect()
    result = transport.run("bad-command")
    assert result.exit_code == 1 and result.stderr == "boom"
    transport.close()


# ------------------------------ 探测与脚本 ------------------------------

def test_pick_transport_prefers_ssh():
    probe = {"candidates": [{"port": 5985, "transport": "winrm", "reachable": True},
                            {"port": 22, "transport": "ssh", "reachable": True}]}
    assert probe_mod.pick_transport(probe, "auto") == ("ssh", 22)
    assert probe_mod.pick_transport(probe, "winrm") == ("winrm", 5985)
    unreachable = {"candidates": [{"port": 22, "transport": "ssh", "reachable": False}]}
    assert probe_mod.pick_transport(unreachable, "auto") == ("", 0)
    assert probe_mod.pick_transport(unreachable, "ssh") == ("", 0)


def test_probe_uses_explicit_port_kind():
    probe = probe_mod.probe_transports("127.0.0.1", port=5986, timeout=0.2,
                                       os_family="windows")
    assert probe["candidates"][0]["transport"] == "winrm"
    probe = probe_mod.probe_transports("127.0.0.1", port=2200, timeout=0.2)
    assert probe["candidates"][0]["transport"] == "ssh"


def test_agent_script_render_contains_server_and_token():
    from xibmc.logpull import agent_script
    text = agent_script.render_push_script("windows", server="http://10.0.0.1:8787",
                                           token="tok-123")
    assert "http://10.0.0.1:8787" in text and "tok-123" in text
    assert "schtasks" in text
    linux = agent_script.render_push_script("linux", server="http://10.0.0.1:8787")
    assert "crontab" in linux and "curl" in linux


# ------------------------------ 归档辅助 ------------------------------

def test_archive_helpers_zip_and_tar(tmp_path):
    from xibmc.logpull import archives
    zpath = tmp_path / "a.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("events/System.txt", "hello archive")
        zf.writestr("./files/var/log/messages", "journal")
    assert archives.entries(zpath)[0]["path"] == "events/System.txt"
    assert archives.entry_size(zpath, "events/System.txt") == len("hello archive")
    assert archives.read_entry(zpath, "./files/var/log/messages") == b"journal"
    assert archives.read_entry(zpath, "missing.log") is None
    assert archives.entry_size(zpath, "missing.log") is None

    tpath = tmp_path / "a.tar.gz"
    with tarfile.open(tpath, "w:gz") as tf:
        data = b"tar content"
        info = tarfile.TarInfo("files/var/log/messages")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    assert archives.is_archive(tpath)
    assert archives.read_entry(tpath, "files/var/log/messages") == data
    assert archives.entry_size(tpath, "files/var/log/messages") == len(data)

    # 非归档文件按单文件处理，前端至少能看到一条记录
    plain = tmp_path / "dump.bin"
    plain.write_bytes(b"x" * 32)
    assert archives.read_entry(plain, "dump.bin") is None
    assert archives.entries(plain) == [{"path": "dump.bin", "size": 32,
                                       "source": "push", "remote": "", "mtime": 0.0}]


# ------------------------------ 后台执行器 ------------------------------

def test_service_enqueue_and_cancel(tmp_path, monkeypatch, temp_db):
    from xibmc.logpull import service
    calls: list[str] = []
    monkeypatch.setattr(service.runner, "run_job",
                        lambda job_id, progress=None, cancel=None: calls.append(job_id))
    service.start(workers=1)
    service.enqueue("abc123")
    service._QUEUE.join()                      # 等 worker 跑完这一个
    assert calls == ["abc123"]

    # 排队中的任务可以直接取消（标记失败，不再执行）
    storage.add_log_pull_job({"id": "pending1", "host": "h"})
    assert service.cancel("pending1") is True
    assert storage.get_log_pull_job("pending1")["status"] == "failed"
    assert service.cancel("nope") is False
    assert service.status()["workers"] >= 1


def _zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()
