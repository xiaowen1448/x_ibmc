"""轻量 DNS 服务与中继，支持 A/AAAA/CNAME/PTR 本地记录。"""

from __future__ import annotations

import ipaddress
import json
import socket
import struct
import threading
import time
from typing import Any

from . import config, storage

SET_ENABLED = "dns_server.enabled"
SET_BIND_IP = "dns_server.bind_ip"
SET_PORT = "dns_server.port"
SET_RECORDS = "dns_server.records"
SET_FORWARDERS = "dns_server.forwarders"

_LOCK = threading.RLock()
_MANAGER: "DnsServerManager | None" = None


def normalize_name(name: str) -> str:
    return str(name or "").strip().rstrip(".").lower()


def encode_name(name: str) -> bytes:
    labels = [label for label in normalize_name(name).split(".") if label]
    if not labels or sum(len(label.encode("utf-8")) + 1 for label in labels) > 255:
        raise ValueError("DNS 名称不合法")
    return b"".join(bytes([len(label.encode("utf-8"))]) + label.encode("utf-8") for label in labels) + b"\x00"


def decode_name(packet: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    end_offset = offset
    jumped = False
    seen: set[int] = set()
    while offset < len(packet):
        if offset in seen:
            raise ValueError("DNS 名称压缩指针循环")
        seen.add(offset)
        length = packet[offset]
        if length == 0:
            offset += 1
            if not jumped:
                end_offset = offset
            break
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise ValueError("DNS 压缩指针不完整")
            pointer = ((length & 0x3F) << 8) | packet[offset + 1]
            if not jumped:
                end_offset = offset + 2
            jumped = True
            offset = pointer
            continue
        if length & 0xC0:
            raise ValueError("DNS 名称标签不合法")
        offset += 1
        if offset + length > len(packet):
            raise ValueError("DNS 名称标签不完整")
        labels.append(packet[offset:offset + length].decode("utf-8", "replace"))
        offset += length
    return ".".join(labels), end_offset


def parse_query(packet: bytes) -> tuple[int, str, int, int, int]:
    if len(packet) < 12:
        raise ValueError("DNS 报文过短")
    message_id, flags, qdcount, _ancount, _nscount, _arcount = struct.unpack(">HHHHHH", packet[:12])
    if qdcount != 1:
        raise ValueError("仅支持单个 DNS 查询")
    name, offset = decode_name(packet, 12)
    if offset + 4 > len(packet):
        raise ValueError("DNS 查询问题不完整")
    qtype, qclass = struct.unpack(">HH", packet[offset:offset + 4])
    return message_id, name, qtype, qclass, offset + 4


class DnsService:
    def __init__(self, *, bind_ip: str, port: int, records: list[dict[str, Any]],
                 forwarders: list[str], log):
        self.bind_ip = bind_ip
        self.port = int(port)
        self.records = records
        self.forwarders = forwarders
        self._log = log
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.running = False
        self.last_error = ""
        self.stats = {"queries": 0, "answered": 0, "forwarded": 0, "failed": 0}

    def start(self) -> tuple[bool, str]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.bind_ip, self.port))
        except OSError as exc:
            sock.close()
            self.last_error = f"DNS 绑定 {self.bind_ip}:{self.port} 失败: {exc}"
            return False, self.last_error
        sock.settimeout(1)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name="xibmc-dns", daemon=True)
        self.running = True
        self._thread.start()
        self._log("info", f"DNS 服务已启动：{self.bind_ip}:{self.port}")
        return True, ""

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            self._sock.close()
            self._sock = None
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None
        self.running = False

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                packet, addr = self._sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            self.stats["queries"] += 1
            try:
                response = self.answer(packet)
                if response:
                    self._sock.sendto(response, addr)
            except Exception as exc:
                self.stats["failed"] += 1
                self._log("error", f"DNS 查询失败：{exc}")

    def answer(self, packet: bytes) -> bytes:
        message_id, name, qtype, qclass, question_end = parse_query(packet)
        question = packet[12:question_end]
        answers: list[tuple[int, bytes]] = []
        normalized = normalize_name(name)
        for record in self.records:
            if normalize_name(record.get("name")) != normalized:
                continue
            record_type = str(record.get("type") or "A").upper()
            value = str(record.get("value") or "").strip()
            ttl = max(0, int(record.get("ttl") or 300))
            if record_type == "A" and qtype == 1:
                answers.append((ttl, struct.pack(">H", 1) + struct.pack(">H", 1) + struct.pack(">I", ttl) + struct.pack(">H", 4) + socket.inet_aton(value)))
            elif record_type == "AAAA" and qtype == 28:
                answers.append((ttl, struct.pack(">H", 28) + struct.pack(">H", 1) + struct.pack(">I", ttl) + struct.pack(">H", 16) + ipaddress.ip_address(value).packed))
            elif record_type in {"CNAME", "PTR"} and qtype == {"CNAME": 5, "PTR": 12}[record_type]:
                rdata = encode_name(value)
                answers.append((ttl, struct.pack(">H", qtype) + struct.pack(">H", 1) + struct.pack(">I", ttl) + struct.pack(">H", len(rdata)) + rdata))
        if answers:
            self.stats["answered"] += 1
            flags = 0x8180
            header = struct.pack(">HHHHHH", message_id, flags, 1, len(answers), 0, 0)
            return header + question + b"".join(b"\xc0\x0c" + answer[1] for answer in answers)

        if self.forwarders:
            self.stats["forwarded"] += 1
            return self.forward(packet)

        self.stats["answered"] += 1
        flags = 0x8183
        return struct.pack(">HHHHHH", message_id, flags, 1, 0, 0, 0) + question

    def forward(self, packet: bytes) -> bytes:
        last_error: Exception | None = None
        for forwarder in self.forwarders:
            host, separator, port_text = forwarder.partition(":")
            port = int(port_text) if separator and port_text.isdigit() else 53
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(3)
            try:
                sock.sendto(packet, (host, port))
                response, _addr = sock.recvfrom(4096)
                return response
            except OSError as exc:
                last_error = exc
            finally:
                sock.close()
        raise OSError(f"DNS 上游转发失败: {last_error}")


class DnsServerManager:
    def __init__(self) -> None:
        self.service: DnsService | None = None
        self.started_at = 0.0
        self._logs: list[dict[str, Any]] = []

    @property
    def running(self) -> bool:
        return bool(self.service and self.service.running)

    def _log(self, level: str, message: str) -> None:
        self._logs.append({"time": time.time(), "level": level, "message": message})
        if len(self._logs) > 1000:
            del self._logs[:200]

    def logs(self, limit: int = 200) -> list[dict[str, Any]]:
        return self._logs[-max(1, min(limit, 1000)):]

    def config(self) -> dict[str, Any]:
        return {
            "enabled": storage.get_setting(SET_ENABLED, "") == "1",
            "bind_ip": storage.get_setting(SET_BIND_IP, "") or config._detect_lan_ip() or "127.0.0.1",
            "port": int(storage.get_setting(SET_PORT, "") or 53),
            "records": json.loads(storage.get_setting(SET_RECORDS, "") or "[]"),
            "forwarders": json.loads(storage.get_setting(SET_FORWARDERS, "") or "[]"),
        }

    def save_config(self, data: dict[str, Any]) -> dict[str, Any]:
        current = self.config()
        bind_ip = str(data.get("bind_ip") or current["bind_ip"]).strip()
        port = int(data.get("port") or current["port"])
        if not bind_ip or bind_ip == "0.0.0.0":
            raise ValueError("必须选择具体监听网卡 IP")
        if not 1 <= port <= 65535:
            raise ValueError("DNS 端口必须在 1-65535 之间")
        records = data.get("records", current["records"])
        forwarders = data.get("forwarders", current["forwarders"])
        if not isinstance(records, list) or not isinstance(forwarders, list):
            raise ValueError("DNS 记录和上游必须是列表")
        cleaned_records = []
        for record in records:
            name = normalize_name(record.get("name"))
            record_type = str(record.get("type") or "A").upper()
            value = str(record.get("value") or "").strip()
            if not name or not value:
                raise ValueError("DNS 记录名称和值不能为空")
            if record_type == "A":
                socket.inet_aton(value)
            elif record_type == "AAAA":
                ipaddress.ip_address(value)
            elif record_type not in {"CNAME", "PTR"}:
                raise ValueError(f"不支持的 DNS 记录类型: {record_type}")
            cleaned_records.append({"name": name, "type": record_type, "value": value, "ttl": max(0, int(record.get("ttl") or 300))})
        storage.set_setting(SET_BIND_IP, bind_ip)
        storage.set_setting(SET_PORT, str(port))
        storage.set_setting(SET_RECORDS, json.dumps(cleaned_records, ensure_ascii=False))
        storage.set_setting(SET_FORWARDERS, json.dumps(forwarders, ensure_ascii=False))
        return {**self.config(), "needs_restart": self.running}

    def start(self) -> dict[str, Any]:
        if self.running:
            return {"ok": True, "message": "DNS 服务已在运行"}
        cfg = self.config()
        self.service = DnsService(
            bind_ip=cfg["bind_ip"], port=cfg["port"], records=cfg["records"],
            forwarders=cfg["forwarders"], log=self._log,
        )
        ok, error = self.service.start()
        if not ok:
            return {"ok": False, "message": error}
        self.started_at = time.time()
        storage.set_setting(SET_ENABLED, "1")
        return {"ok": True, "message": f"DNS 服务已启动：{cfg['bind_ip']}:{cfg['port']}"}

    def stop(self) -> dict[str, Any]:
        if self.service:
            self.service.stop()
        self.service = None
        storage.set_setting(SET_ENABLED, "0")
        return {"ok": True, "message": "DNS 服务已停止"}

    def restart(self) -> dict[str, Any]:
        self.stop()
        return self.start()

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "started_at": self.started_at or None,
            "stats": self.service.stats if self.service else {},
            "error": self.service.last_error if self.service else "",
            "config": self.config(),
        }


def manager() -> DnsServerManager:
    global _MANAGER
    with _LOCK:
        if _MANAGER is None:
            _MANAGER = DnsServerManager()
        return _MANAGER
