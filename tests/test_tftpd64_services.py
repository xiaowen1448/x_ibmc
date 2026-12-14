from __future__ import annotations

import socket
import struct
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage
from xibmc.api.app import create_app
from xibmc.dns_server import DnsService, encode_name
from xibmc.network_services.tftp import TFTPService
from xibmc.sntp_server import SntpService
from xibmc.syslog_server import SyslogService
from xibmc import tftp_client


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def client(temp_db):
    from fastapi.testclient import TestClient

    return TestClient(create_app())


def test_dns_local_a_record_answer():
    service = DnsService(
        bind_ip="127.0.0.1",
        port=53,
        records=[{"name": "host.lan.local", "type": "A", "value": "192.168.50.10", "ttl": 300}],
        forwarders=[],
        log=lambda _level, _message: None,
    )
    qname = encode_name("host.lan.local")
    query = struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 1, 1)
    response = service.answer(query)
    message_id, flags, _qd, answers, _ns, _ar = struct.unpack(">HHHHHH", response[:12])
    assert message_id == 0x1234
    assert flags & 0x8000
    assert answers == 1
    assert socket.inet_aton("192.168.50.10") in response


def test_sntp_response_timestamp_and_mode():
    service = SntpService(
        bind_ip="127.0.0.1",
        port=123,
        stratum=2,
        refid="LOCL",
        offset_seconds=0,
        log=lambda _level, _message: None,
    )
    request = bytearray(48)
    request[0] = 0x23
    request[40:48] = struct.pack(">II", 100, 200)
    response = service.build_response(bytes(request))
    assert response[0] & 0x07 == 4
    assert response[1] == 2
    assert response[16:24] == struct.pack(">II", 100, 200)
    assert struct.unpack(">I", response[40:44])[0] > 2_200_000_000


def test_syslog_accepts_pri_message(tmp_path):
    service = SyslogService(
        bind_ip="127.0.0.1",
        port=514,
        file_path=str(tmp_path / "syslog.log"),
        save_to_file=True,
        max_messages=10,
        log=lambda _level, _message: None,
    )
    item = service.accept(b"<34>Oct 11 22:14:15 host app: test message", "192.168.50.20")
    assert item["facility"] == 4
    assert item["severity"] == 2
    assert item["source"] == "192.168.50.20"
    assert "test message" in (tmp_path / "syslog.log").read_text(encoding="utf-8")


def test_tftp_client_upload_and_download(tmp_path):
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    root = tmp_path / "tftp"
    service = TFTPService(
        bind_ip="127.0.0.1",
        port=port,
        root=root,
        allow_write=True,
        log=lambda _level, _message: None,
    )
    assert service.start() == (True, "")
    try:
        source = tmp_path / "source.bin"
        source.write_bytes(b"hello tftp" * 100)
        uploaded = tftp_client.upload("127.0.0.1", port, source, "remote.bin", timeout=1, retries=3)
        assert uploaded["ok"] and uploaded["bytes"] == source.stat().st_size
        target = tmp_path / "download.bin"
        downloaded = tftp_client.download("127.0.0.1", port, "remote.bin", target, timeout=1, retries=3)
        assert downloaded["ok"]
        assert target.read_bytes() == source.read_bytes()
    finally:
        service.stop()


def test_tftpd64_aggregate_status(client):
    response = client.get("/api/tftpd64/status")
    assert response.status_code == 200
    data = response.json()
    assert {"tftp", "dns", "sntp", "syslog"} <= set(data)
