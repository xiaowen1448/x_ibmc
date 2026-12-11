"""UDP Syslog 收集服务。"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

from . import config, storage

SET_ENABLED = "syslog_server.enabled"
SET_BIND_IP = "syslog_server.bind_ip"
SET_PORT = "syslog_server.port"
SET_FILE = "syslog_server.file"
SET_SAVE = "syslog_server.save_to_file"
SET_MAX_MESSAGES = "syslog_server.max_messages"

_LOCK = threading.RLock()
_MANAGER: "SyslogServerManager | None" = None
_PRI_RE = re.compile(r"^<(\d{1,3})>")


class SyslogService:
    def __init__(self, *, bind_ip: str, port: int, file_path: str,
                 save_to_file: bool, max_messages: int, log):
        self.bind_ip = bind_ip
        self.port = int(port)
        self.file_path = file_path
        self.save_to_file = bool(save_to_file)
        self.max_messages = max(1, int(max_messages))
        self._log = log
        self._sock = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.running = False
        self.last_error = ""
        self.stats = {"messages": 0, "invalid": 0, "errors": 0}
        self.messages: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def start(self) -> tuple[bool, str]:
        import socket

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.bind_ip, self.port))
        except OSError as exc:
            sock.close()
            self.last_error = f"Syslog 绑定 {self.bind_ip}:{self.port} 失败: {exc}"
            return False, self.last_error
        sock.settimeout(1)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name="xibmc-syslog", daemon=True)
        self.running = True
        self._thread.start()
        self._log("info", f"Syslog 服务已启动：{self.bind_ip}:{self.port}")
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
        import socket

        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                self.accept(data, addr[0])
            except Exception as exc:
                self.stats["errors"] += 1
                self._log("error", f"Syslog 接收失败：{exc}")

    def accept(self, data: bytes, source: str) -> dict[str, Any]:
        text = data.decode("utf-8", "replace").strip()
        match = _PRI_RE.match(text)
        if not match:
            self.stats["invalid"] += 1
            raise ValueError("Syslog 消息缺少 PRI 头")
        pri = int(match.group(1))
        item = {
            "time": time.time(),
            "source": source,
            "facility": pri // 8,
            "severity": pri % 8,
            "message": text,
        }
        with self._lock:
            self.messages.insert(0, item)
            del self.messages[self.max_messages:]
        self.stats["messages"] += 1
        if self.save_to_file and self.file_path:
            path = Path(self.file_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')};{source};{text}\n")
        return item


class SyslogServerManager:
    def __init__(self) -> None:
        self.service: SyslogService | None = None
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
            "port": int(storage.get_setting(SET_PORT, "") or 514),
            "file": storage.get_setting(SET_FILE, "") or str(config.DATA_DIR / "syslog" / "messages.log"),
            "save_to_file": storage.get_setting(SET_SAVE, "1") != "0",
            "max_messages": int(storage.get_setting(SET_MAX_MESSAGES, "") or 2000),
        }

    def save_config(self, data: dict[str, Any]) -> dict[str, Any]:
        current = self.config()
        bind_ip = str(data.get("bind_ip") or current["bind_ip"]).strip()
        port = int(data.get("port") or current["port"])
        max_messages = int(data.get("max_messages", current["max_messages"]))
        if not bind_ip or bind_ip == "0.0.0.0":
            raise ValueError("必须选择具体监听网卡 IP")
        if not 1 <= port <= 65535:
            raise ValueError("Syslog 端口必须在 1-65535 之间")
        if not 10 <= max_messages <= 100000:
            raise ValueError("Syslog 保留条数必须在 10-100000 之间")
        storage.set_setting(SET_BIND_IP, bind_ip)
        storage.set_setting(SET_PORT, str(port))
        storage.set_setting(SET_FILE, str(data.get("file") or current["file"]))
        storage.set_setting(SET_SAVE, "1" if data.get("save_to_file", current["save_to_file"]) else "0")
        storage.set_setting(SET_MAX_MESSAGES, str(max_messages))
        return {**self.config(), "needs_restart": self.running}

    def start(self) -> dict[str, Any]:
        if self.running:
            return {"ok": True, "message": "Syslog 服务已在运行"}
        cfg = self.config()
        self.service = SyslogService(
            bind_ip=cfg["bind_ip"], port=cfg["port"], file_path=cfg["file"],
            save_to_file=cfg["save_to_file"], max_messages=cfg["max_messages"], log=self._log,
        )
        ok, error = self.service.start()
        if not ok:
            return {"ok": False, "message": error}
        self.started_at = time.time()
        storage.set_setting(SET_ENABLED, "1")
        return {"ok": True, "message": f"Syslog 服务已启动：{cfg['bind_ip']}:{cfg['port']}"}

    def stop(self) -> dict[str, Any]:
        if self.service:
            self.service.stop()
        self.service = None
        storage.set_setting(SET_ENABLED, "0")
        return {"ok": True, "message": "Syslog 服务已停止"}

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

    def messages(self, limit: int = 500) -> list[dict[str, Any]]:
        if not self.service:
            return []
        with self.service._lock:
            return [dict(item) for item in self.service.messages[:limit]]

    def clear_messages(self) -> None:
        if self.service:
            with self.service._lock:
                self.service.messages.clear()


def manager() -> SyslogServerManager:
    global _MANAGER
    with _LOCK:
        if _MANAGER is None:
            _MANAGER = SyslogServerManager()
        return _MANAGER
