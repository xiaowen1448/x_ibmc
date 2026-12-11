"""轻量 SNTP 时间服务器。"""

from __future__ import annotations

import socket
import struct
import threading
import time
from typing import Any

from . import config, storage

SET_ENABLED = "sntp_server.enabled"
SET_BIND_IP = "sntp_server.bind_ip"
SET_PORT = "sntp_server.port"
SET_STRATUM = "sntp_server.stratum"
SET_REFID = "sntp_server.refid"
SET_OFFSET = "sntp_server.offset_seconds"

_LOCK = threading.RLock()
_MANAGER: "SntpServerManager | None" = None
_NTP_EPOCH_OFFSET = 2_208_988_800


def _ntp_timestamp(unix_time: float) -> tuple[int, int]:
    ntp_time = unix_time + _NTP_EPOCH_OFFSET
    seconds = int(ntp_time)
    fraction = int((ntp_time - seconds) * (2**32))
    return seconds & 0xFFFFFFFF, fraction & 0xFFFFFFFF


class SntpService:
    def __init__(self, *, bind_ip: str, port: int, stratum: int, refid: str,
                 offset_seconds: int, log):
        self.bind_ip = bind_ip
        self.port = int(port)
        self.stratum = int(stratum)
        self.refid = refid.encode("ascii", "replace")[:4].ljust(4, b"\x00")
        self.offset_seconds = int(offset_seconds)
        self._log = log
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.running = False
        self.last_error = ""
        self.stats = {"requests": 0, "replied": 0, "errors": 0}

    def start(self) -> tuple[bool, str]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.bind_ip, self.port))
        except OSError as exc:
            sock.close()
            self.last_error = f"SNTP 绑定 {self.bind_ip}:{self.port} 失败: {exc}"
            return False, self.last_error
        sock.settimeout(1)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name="xibmc-sntp", daemon=True)
        self.running = True
        self._thread.start()
        self._log("info", f"SNTP 服务已启动：{self.bind_ip}:{self.port}")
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
                packet, addr = self._sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            self.stats["requests"] += 1
            try:
                if len(packet) < 48:
                    raise ValueError("SNTP 报文过短")
                response = self.build_response(packet)
                self._sock.sendto(response, addr)
                self.stats["replied"] += 1
            except Exception as exc:
                self.stats["errors"] += 1
                self._log("warn", f"SNTP 请求无效：{exc}")

    def build_response(self, packet: bytes) -> bytes:
        mode = packet[0] & 0x07
        if mode != 3:
            raise ValueError("不是 SNTP 客户端请求")
        version = (packet[0] >> 3) & 0x07
        now = time.time() + self.offset_seconds
        seconds, fraction = _ntp_timestamp(now)
        origin_seconds, origin_fraction = struct.unpack(">II", packet[40:48])
        response = bytearray(48)
        response[0] = ((version if version <= 3 else 3) << 3) | 4
        response[1] = self.stratum & 0xFF
        response[2] = 0xEC
        response[3] = 0xEC
        response[4:8] = self.refid
        response[8:12] = struct.pack(">I", 0)
        response[12:16] = struct.pack(">I", 0)
        response[16:24] = struct.pack(">II", origin_seconds, origin_fraction)
        response[24:32] = struct.pack(">II", seconds, fraction)
        response[32:40] = struct.pack(">II", seconds, fraction)
        response[40:48] = struct.pack(">II", seconds, fraction)
        return bytes(response)


class SntpServerManager:
    def __init__(self) -> None:
        self.service: SntpService | None = None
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
            "port": int(storage.get_setting(SET_PORT, "") or 123),
            "stratum": int(storage.get_setting(SET_STRATUM, "") or 2),
            "refid": storage.get_setting(SET_REFID, "") or "LOCAL",
            "offset_seconds": int(storage.get_setting(SET_OFFSET, "") or 0),
        }

    def save_config(self, data: dict[str, Any]) -> dict[str, Any]:
        current = self.config()
        bind_ip = str(data.get("bind_ip") or current["bind_ip"]).strip()
        port = int(data.get("port") or current["port"])
        stratum = int(data.get("stratum", current["stratum"]))
        offset = int(data.get("offset_seconds", current["offset_seconds"]))
        if not bind_ip or bind_ip == "0.0.0.0":
            raise ValueError("必须选择具体监听网卡 IP")
        if not 1 <= port <= 65535:
            raise ValueError("SNTP 端口必须在 1-65535 之间")
        if not 0 <= stratum <= 15:
            raise ValueError("SNTP stratum 必须在 0-15 之间")
        if abs(offset) > 86400:
            raise ValueError("时间偏移不能超过 24 小时")
        storage.set_setting(SET_BIND_IP, bind_ip)
        storage.set_setting(SET_PORT, str(port))
        storage.set_setting(SET_STRATUM, str(stratum))
        storage.set_setting(SET_REFID, str(data.get("refid") or current["refid"])[:4])
        storage.set_setting(SET_OFFSET, str(offset))
        return {**self.config(), "needs_restart": self.running}

    def start(self) -> dict[str, Any]:
        if self.running:
            return {"ok": True, "message": "SNTP 服务已在运行"}
        cfg = self.config()
        self.service = SntpService(
            bind_ip=cfg["bind_ip"], port=cfg["port"], stratum=cfg["stratum"],
            refid=cfg["refid"], offset_seconds=cfg["offset_seconds"], log=self._log,
        )
        ok, error = self.service.start()
        if not ok:
            return {"ok": False, "message": error}
        self.started_at = time.time()
        storage.set_setting(SET_ENABLED, "1")
        return {"ok": True, "message": f"SNTP 服务已启动：{cfg['bind_ip']}:{cfg['port']}"}

    def stop(self) -> dict[str, Any]:
        if self.service:
            self.service.stop()
        self.service = None
        storage.set_setting(SET_ENABLED, "0")
        return {"ok": True, "message": "SNTP 服务已停止"}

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


def manager() -> SntpServerManager:
    global _MANAGER
    with _LOCK:
        if _MANAGER is None:
            _MANAGER = SntpServerManager()
        return _MANAGER
