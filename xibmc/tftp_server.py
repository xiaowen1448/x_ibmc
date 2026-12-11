"""独立只读 TFTP 服务，默认目录和端口与 PXE 服务分离。"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from . import config, storage
from .pxe_local.tftp import TFTPService, safe_resolve

SET_ENABLED = "tftp_server.enabled"
SET_BIND_IP = "tftp_server.bind_ip"
SET_PORT = "tftp_server.port"
SET_ROOT = "tftp_server.root"
SET_ALLOW_WRITE = "tftp_server.allow_write"
SET_ALLOW_OVERWRITE = "tftp_server.allow_overwrite"
SET_TIMEOUT = "tftp_server.timeout"
SET_MAX_RETRIES = "tftp_server.max_retries"
SET_PORT_RANGE_START = "tftp_server.port_range_start"
SET_PORT_RANGE_END = "tftp_server.port_range_end"
SET_OPTION_NEGOTIATION = "tftp_server.option_negotiation"

_LOCK = threading.RLock()
_MANAGER: "TftpServerManager | None" = None


class TftpServerManager:
    def __init__(self) -> None:
        self.service: TFTPService | None = None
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
        range_start = int(storage.get_setting(SET_PORT_RANGE_START, "") or 0)
        range_end = int(storage.get_setting(SET_PORT_RANGE_END, "") or 0)
        return {
            "enabled": storage.get_setting(SET_ENABLED, "") == "1",
            "bind_ip": storage.get_setting(SET_BIND_IP, "") or config._detect_lan_ip() or "127.0.0.1",
            "port": int(storage.get_setting(SET_PORT, "") or 69),
            "root": storage.get_setting(SET_ROOT, "") or str(config.DATA_DIR / "tftp"),
            "allow_write": storage.get_setting(SET_ALLOW_WRITE, "") == "1",
            "allow_overwrite": storage.get_setting(SET_ALLOW_OVERWRITE, "1") != "0",
            "timeout": float(storage.get_setting(SET_TIMEOUT, "") or 3),
            "max_retries": int(storage.get_setting(SET_MAX_RETRIES, "") or 6),
            "port_range_start": range_start,
            "port_range_end": range_end,
            "option_negotiation": storage.get_setting(SET_OPTION_NEGOTIATION, "1") != "0",
        }

    def save_config(self, data: dict[str, Any]) -> dict[str, Any]:
        current = self.config()
        bind_ip = str(data.get("bind_ip") or current["bind_ip"]).strip()
        port = int(data.get("port") or current["port"])
        root = Path(str(data.get("root") or current["root"])).expanduser().resolve()
        if not bind_ip or bind_ip == "0.0.0.0":
            raise ValueError("必须选择具体监听网卡 IP")
        if not 1 <= port <= 65535:
            raise ValueError("TFTP 端口必须在 1-65535 之间")
        allow_write = bool(data.get("allow_write", current["allow_write"]))
        allow_overwrite = bool(data.get("allow_overwrite", current["allow_overwrite"]))
        timeout = float(data.get("timeout", current["timeout"]))
        max_retries = int(data.get("max_retries", current["max_retries"]))
        range_start = int(data.get("port_range_start", current["port_range_start"]) or 0)
        range_end = int(data.get("port_range_end", current["port_range_end"]) or 0)
        if not 0.2 <= timeout <= 60:
            raise ValueError("TFTP 超时必须在 0.2-60 秒之间")
        if not 1 <= max_retries <= 20:
            raise ValueError("TFTP 最大重传次数必须在 1-20 之间")
        if range_start or range_end:
            if not (1 <= range_start <= range_end <= 65535):
                raise ValueError("TFTP 本地端口池范围不正确")
        storage.set_setting(SET_BIND_IP, bind_ip)
        storage.set_setting(SET_PORT, str(port))
        storage.set_setting(SET_ROOT, str(root))
        storage.set_setting(SET_ALLOW_WRITE, "1" if allow_write else "0")
        storage.set_setting(SET_ALLOW_OVERWRITE, "1" if allow_overwrite else "0")
        storage.set_setting(SET_TIMEOUT, str(timeout))
        storage.set_setting(SET_MAX_RETRIES, str(max_retries))
        storage.set_setting(SET_PORT_RANGE_START, str(range_start))
        storage.set_setting(SET_PORT_RANGE_END, str(range_end))
        storage.set_setting(SET_OPTION_NEGOTIATION, "1" if data.get("option_negotiation", current["option_negotiation"]) else "0")
        return {**self.config(), "needs_restart": self.running}

    def pxe_conflict(self, bind_ip: str, port: int) -> str:
        from .pxe_local import backend

        try:
            manager = backend.select_backend()
            if manager.running:
                cfg = manager.config()
                if str(cfg.get("nic_ip") or "") == bind_ip and int(cfg.get("tftp_port") or 69) == port:
                    return f"PXE TFTP 已在 {bind_ip}:{port} 运行，请更换独立 TFTP 端口或网卡"
        except Exception:
            pass
        return ""

    def start(self) -> dict[str, Any]:
        if self.running:
            return {"ok": True, "message": "TFTP 服务已在运行"}
        cfg = self.config()
        conflict = self.pxe_conflict(cfg["bind_ip"], cfg["port"])
        if conflict:
            return {"ok": False, "message": conflict}
        service = TFTPService(
            bind_ip=cfg["bind_ip"], port=cfg["port"], root=Path(cfg["root"]),
            log=self._log, allow_write=cfg["allow_write"],
            allow_overwrite=cfg["allow_overwrite"], timeout=cfg["timeout"],
            max_retries=cfg["max_retries"],
            port_range=(cfg["port_range_start"], cfg["port_range_end"]) if cfg["port_range_start"] else None,
            option_negotiation=cfg["option_negotiation"],
        )
        ok, error = service.start()
        if not ok:
            return {"ok": False, "message": error}
        self.service = service
        self.started_at = time.time()
        storage.set_setting(SET_ENABLED, "1")
        return {"ok": True, "message": f"TFTP 已启动：{cfg['bind_ip']}:{cfg['port']}（根目录 {cfg['root']}）"}

    def stop(self) -> dict[str, Any]:
        if self.service:
            self.service.stop()
        self.service = None
        storage.set_setting(SET_ENABLED, "0")
        return {"ok": True, "message": "TFTP 服务已停止"}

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

    def transfers(self, limit: int = 100) -> list[dict[str, Any]]:
        if not self.service:
            return []
        return self.service.recent_transfers(limit)

    def list_files(self, limit: int = 500) -> list[dict[str, Any]]:
        root = Path(self.config()["root"]).resolve()
        if not root.is_dir():
            return []
        items = []
        for path in sorted(root.rglob("*")):
            if path.is_file():
                items.append({
                    "name": path.relative_to(root).as_posix(),
                    "size": path.stat().st_size,
                    "modified": path.stat().st_mtime,
                })
                if len(items) >= limit:
                    break
        return items

    def upload_file(self, filename: str, data: bytes) -> dict[str, Any]:
        name = Path(filename or "").name
        if not name or name in {".", ".."}:
            raise ValueError("文件名不正确")
        root = Path(self.config()["root"]).resolve()
        root.mkdir(parents=True, exist_ok=True)
        target = (root / name).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise ValueError("非法文件路径") from exc
        if len(data) > 512 * 1024 * 1024:
            raise ValueError("单个文件不能超过 512 MB")
        target.write_bytes(data)
        return {"name": name, "size": len(data)}

    def delete_file(self, relative: str) -> None:
        root = Path(self.config()["root"]).resolve()
        target = safe_resolve(root, relative)
        if target is None or not target.is_file():
            raise ValueError("文件不存在")
        target.unlink()


def manager() -> TftpServerManager:
    global _MANAGER
    with _LOCK:
        if _MANAGER is None:
            _MANAGER = TftpServerManager()
        return _MANAGER
