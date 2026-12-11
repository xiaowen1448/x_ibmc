"""netboot（Go PXE 引擎）``/api/v1`` 管理端 HTTP 客户端。

Go 侧是一整套自包含的 PXE 服务：DHCP/ProxyDHCP、TFTP、HTTP Boot、SMB、
固件下载、文件工作台。Python 控制台不重复实现这些网络能力，只做三件事：

1. 托管 ``netboot`` 子进程（启停 / 探活 / 日志归集）；
2. 首次启动时完成它的 setup + login，拿到会话 cookie；
3. 把配置（TFTP 根、HTTP Boot 根与端口、DHCP 模式与地址池）下发成
   x_ibmc 自己的 ``data/pxe/*`` 目录，让 Go 直接发 Python 渲染好的内容。

依赖仅 ``requests``（项目已有），不引入额外运行时。
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
from typing import Any

import requests

from .. import config

log = logging.getLogger("xibmc.pxe_local.go_client")

# settings key：Go 侧管理员口令（加密存储，避免每次随机导致重启后无法登录）
SET_GO_ADMIN_PASSWORD = "pxe_local.go_admin_password"
# settings key：本机 PXE 配置中需要同步给 Go 的字段快照
SET_GO_SYNCED = "pxe_local.go_synced"


class GoPxeError(RuntimeError):
    """Go 引擎不可用（未构建 / 未启动 / 会话失效且无法恢复）。"""


class GoPxeClient:
    """netboot ``/api/v1`` 的薄客户端。

    线程安全：所有请求共用一个 ``requests.Session``（自动带 cookie），
    401 时自动重新 login 一次。
    """

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 10.0,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = (
            base_url or f"http://{config.GO_PXE_HOST}:{config.GO_PXE_PORT}"
        ).rstrip("/")
        self.timeout = timeout
        self._session = session or requests.Session()
        self._lock = threading.RLock()
        self._logged_in = False

    # ---------------- 基础请求 ----------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        retry_on_401: bool = True,
    ) -> Any:
        url = f"{self.base_url}/api/v1{path}"
        try:
            response = self._session.request(
                method,
                url,
                json=json_body,
                params=params,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise GoPxeError(f"无法连接 Go PXE 引擎（{url}）：{exc}") from exc

        if response.status_code == 401 and retry_on_401:
            # 会话过期：重新登录后重试一次
            with self._lock:
                self._logged_in = False
            self.login()
            return self._request(
                method,
                path,
                json_body=json_body,
                params=params,
                retry_on_401=False,
            )

        if response.status_code >= 400:
            detail = _error_detail(response)
            raise GoPxeError(f"Go PXE 引擎返回 {response.status_code}：{detail}")

        if not response.content:
            return {}
        content_type = response.headers.get("content-type", "")
        if "application/json" not in content_type:
            return {"raw": response.text}
        try:
            payload = response.json()
        except json.JSONDecodeError:
            return {"raw": response.text}

        # netboot 的统一信封：{"ok": bool, "data": ..., "error": ...}
        if isinstance(payload, dict) and "data" in payload and "ok" in payload:
            if payload.get("error"):
                raise GoPxeError(f"Go PXE 引擎报错：{payload['error']}")
            data = payload.get("data")
            return data if data is not None else {}
        return payload

    def get(self, path: str, **kw: Any) -> Any:
        return self._request("GET", path, **kw)

    def put(self, path: str, json_body: Any = None, **kw: Any) -> Any:
        return self._request("PUT", path, json_body=json_body, **kw)

    def post(self, path: str, json_body: Any = None, **kw: Any) -> Any:
        return self._request("POST", path, json_body=json_body, **kw)

    def delete(self, path: str, **kw: Any) -> Any:
        return self._request("DELETE", path, **kw)

    # ---------------- setup / 登录 ----------------

    def setup_status(self) -> dict[str, Any]:
        """是否已完成初始 setup（决定要不要自动建管理员）。

        netboot 返回 ``{"has_user": bool}``：没有用户时才需要 setup。
        """
        try:
            data = self.get("/setup/status")
        except GoPxeError:
            # 老版本 netboot 没有该端点：按"未 setup"处理，让 login 去试
            return {"needs_setup": True}
        return {"has_user": bool(data.get("has_user")), "raw": data}

    def setup(self, username: str, password: str) -> dict[str, Any]:
        return self.post("/setup", {"username": username, "password": password}) or {}

    def login(self, username: str = "admin", password: str = "") -> dict[str, Any]:
        """登录并保持会话 cookie。"""
        if not password:
            raise GoPxeError("未提供 Go 引擎管理员口令")
        result = self.post("/auth/login", {"username": username, "password": password})
        with self._lock:
            self._logged_in = True
        return result or {}

    @property
    def logged_in(self) -> bool:
        return self._logged_in

    def logout(self) -> None:
        try:
            self.post("/auth/logout")
        except GoPxeError:
            pass
        with self._lock:
            self._logged_in = False

    # ---------------- 业务接口 ----------------

    def status(self) -> dict[str, Any]:
        return self.get("/status") or {}

    def diagnostics(self) -> dict[str, Any]:
        return self.get("/diagnostics") or {}

    def get_config(self) -> dict[str, Any]:
        return self.get("/config") or {}

    def save_config(self, config: dict[str, Any]) -> dict[str, Any]:
        return self.put("/config", config) or {}

    def start_services(self) -> dict[str, Any]:
        return self.post("/services/start") or {}

    def stop_services(self) -> dict[str, Any]:
        return self.post("/services/stop") or {}

    def list_clients(self) -> dict[str, Any]:
        return self.get("/clients") or {}

    def save_client(self, client: dict[str, Any]) -> dict[str, Any]:
        return self.post("/clients", client) or {}

    def delete_client(self, client_id: str) -> dict[str, Any]:
        return self.delete(f"/clients/{client_id}") or {}

    def list_files(self, path: str = "") -> dict[str, Any]:
        return self.get("/files", params={"path": path} or None) or {}

    def logs(self, limit: int = 100) -> dict[str, Any]:
        return self.get("/logs", params={"limit": limit}) or {}

    def firmware_catalog(self) -> dict[str, Any]:
        return self.get("/firmware") or {}

    def download_firmware(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/firmware/download", payload) or {}


def _error_detail(response: requests.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        text = (response.text or "").strip()
        return text[:200] or response.reason
    if isinstance(data, dict):
        for key in ("error", "message", "detail"):
            if key in data:
                return str(data[key])
    return str(data)[:200]


def generate_password() -> str:
    """生成 Go 引擎管理员口令（仅本机回环可达，仍用足够熵）。"""
    return secrets.token_urlsafe(24)


_default_client: GoPxeClient | None = None
_default_lock = threading.Lock()


def client() -> GoPxeClient:
    """进程内共享的客户端实例。"""
    global _default_client
    with _default_lock:
        if _default_client is None:
            _default_client = GoPxeClient()
        return _default_client
