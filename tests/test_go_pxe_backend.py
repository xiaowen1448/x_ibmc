"""Go PXE 引擎后端测试。

不启动真实 netboot 进程：用假 ``GoPxeClient``（内存 HTTP 桩）验证
GoPXEBackend 的 setup→login→config 同步→启停→菜单/租约全流程，
以及二进制缺失、进程已退出等降级路径。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from xibmc import config, storage
from xibmc.pxe_local import backend as backend_mod
from xibmc.pxe_local.go_backend import GoPXEBackend
from xibmc.pxe_local.go_client import GoPxeClient, GoPxeError


class FakeGoClient:
    """内存版 netboot /api/v1 客户端。"""

    def __init__(self) -> None:
        self.base_url = "http://127.0.0.1:1"
        self.logged_in = False
        self.calls: list[tuple[str, str]] = []
        self.needs_setup = True
        self.password = ""
        self.username = ""
        self.saved_config: dict[str, Any] | None = None
        self.services_started = False
        self.services_stopped = False
        self.config: dict[str, Any] = {
            "netboot_xyz": {"base_url": "https://netboot.xyz"},
            "admin": {"max_upload_bytes": 1024},
        }
        self.clients = [
            {"mac": "AA:BB:CC:DD:EE:01", "name": "node-1", "ip": "192.168.10.11", "firmware": "efi64"},
            {"mac": "AA:BB:CC:DD:EE:02", "name": "node-2", "ip": "", "firmware": "bios"},
        ]
        self.log_items = [
            {"level": "info", "message": "web 已启动"},
            {"level": "warn", "message": "dhcp 端口冲突"},
        ]

    # ---- 协议方法 ----
    def _record(self, verb: str, path: str) -> None:
        self.calls.append((verb, path))

    def setup_status(self) -> dict[str, Any]:
        self._record("GET", "/setup/status")
        return {"has_user": not self.needs_setup}

    def setup(self, username: str, password: str) -> dict[str, Any]:
        self._record("POST", "/setup")
        self.username, self.password = username, password
        self.needs_setup = False
        return {"ok": True}

    def login(self, username: str = "admin", password: str = "") -> dict[str, Any]:
        self._record("POST", "/auth/login")
        if password != self.password:
            raise GoPxeError("口令错误")
        self.logged_in = True
        return {"ok": True}

    def logout(self) -> None:
        self._record("POST", "/auth/logout")
        self.logged_in = False

    def get_config(self) -> dict[str, Any]:
        self._record("GET", "/config")
        return dict(self.config)

    def save_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        self._record("PUT", "/config")
        self.saved_config = cfg
        self.config = cfg
        return {"ok": True}

    def start_services(self) -> dict[str, Any]:
        self._record("POST", "/services/start")
        self.services_started = True
        return {"ok": True}

    def stop_services(self) -> dict[str, Any]:
        self._record("POST", "/services/stop")
        self.services_stopped = True
        return {"ok": True}

    def status(self) -> dict[str, Any]:
        self._record("GET", "/status")
        return {"services": {"dhcp": "running", "tftp": "running"}}

    def list_clients(self) -> dict[str, Any]:
        self._record("GET", "/clients")
        return {"clients": self.clients}

    def logs(self, limit: int = 100) -> dict[str, Any]:
        self._record("GET", "/logs")
        return {"logs": self.log_items}

    def list_files(self, path: str = "") -> dict[str, Any]:
        self._record("GET", "/files")
        return {"items": []}

    def firmware_catalog(self) -> dict[str, Any]:
        self._record("GET", "/firmware")
        return {"items": []}


@pytest.fixture()
def fake() -> FakeGoClient:
    return FakeGoClient()


@pytest.fixture()
def engine(fake: FakeGoClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GoPXEBackend:
    monkeypatch.setattr(config, "GO_PXE_DATA_DIR", tmp_path / "pxe")
    monkeypatch.setattr(config, "GO_PXE_BIN", tmp_path / "netboot.exe")
    storage.set_setting("pxe_local.go_admin_password", "")
    storage.set_setting("pxe_local.go_pid", "")
    return GoPXEBackend(client=fake)  # type: ignore[arg-type]


def _make_proc(returncode: int | None = None) -> subprocess.Popen:
    """返回一个 poll() 可控制的假进程对象。"""

    class _Proc:
        def __init__(self, rc: int | None) -> None:
            self.returncode = rc
            self.pid = 4242
            self.terminated = False
            self.killed = False

        def poll(self) -> int | None:
            return self.returncode

        def terminate(self) -> None:
            self.terminated = True
            self.returncode = 0

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

        def wait(self, timeout: float | None = None) -> int:
            return self.returncode or 0

    return _Proc(returncode)  # type: ignore[return-value]


# ---------------- 二进制缺失 ----------------

def test_start_without_binary(engine: GoPXEBackend) -> None:
    with pytest.raises(GoPxeError, match="二进制不存在"):
        engine.start()


# ---------------- 完整启动流程 ----------------

def test_start_full_flow(engine: GoPXEBackend, fake: FakeGoClient, monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _make_proc()
    monkeypatch.setattr(engine, "_spawn", lambda: proc)
    monkeypatch.setattr(engine, "_wait_ready", lambda timeout=None: None)
    monkeypatch.setattr(engine, "_kill_stale", lambda: None)

    result = engine.start()

    assert result["ok"] is True
    assert fake.logged_in is True
    assert fake.services_started is True
    # setup → login → get/put config → start services
    verbs = [verb for verb, _ in fake.calls]
    assert "POST" in verbs and "PUT" in verbs
    assert ("POST", "/setup") in fake.calls
    assert ("POST", "/services/start") in fake.calls

    # 口令由 XIBMC_SECRET 推导，不落库也不会因 settings 丢失而锁死
    from xibmc.pxe_local.go_backend import _derived_password

    assert fake.password == _derived_password()
    assert storage.get_setting("pxe_local.go_admin_password", "") == ""

    # 配置同步：tftp/httpboot 根指向 x_ibmc 自己的目录
    assert fake.saved_config is not None
    tftp_root = fake.saved_config["tftp"]["root"]
    assert Path(tftp_root) == Path("data/pxe/tftpboot").resolve() or tftp_root.endswith(
        "tftpboot"
    )
    # 未触及的分节保持原样
    assert fake.saved_config["netboot_xyz"]["base_url"] == "https://netboot.xyz"


def test_restart_after_console_restart(engine: GoPXEBackend, fake: FakeGoClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """控制台进程重启后：settings 里已有口令，直接 login 不再 setup。"""
    proc = _make_proc()
    monkeypatch.setattr(engine, "_spawn", lambda: proc)
    monkeypatch.setattr(engine, "_wait_ready", lambda timeout=None: None)
    monkeypatch.setattr(engine, "_kill_stale", lambda: None)

    engine.start()
    fake.needs_setup = False
    fake.logged_in = False
    engine._proc = None
    storage.set_setting("pxe_local.go_pid", "")

    engine.start()
    assert ("POST", "/setup") not in fake.calls[-3:]
    assert fake.logged_in is True


# ---------------- 停止 ----------------

def test_stop_terminates_process(engine: GoPXEBackend, fake: FakeGoClient) -> None:
    proc = _make_proc()
    engine._proc = proc  # type: ignore[assignment]

    result = engine.stop()

    assert result["ok"] is True
    assert proc.terminated is True
    assert fake.services_stopped is True
    assert fake.logged_in is False
    assert storage.get_setting("pxe_local.go_pid", "") == ""


# ---------------- 状态 / 日志 / 租约 ----------------

def test_status_when_running(engine: GoPXEBackend, fake: FakeGoClient, monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _make_proc()
    engine._proc = proc  # type: ignore[assignment]
    monkeypatch.setattr(engine, "_ensure_session", lambda: None)

    status = engine.status()

    assert status["kind"] == "go"
    assert status["running"] is True
    assert status["services"]["dhcp"] == "running"
    assert status["engine"] == "go"


def test_status_when_stopped(engine: GoPXEBackend) -> None:
    status = engine.status()
    assert status["running"] is False
    assert status["binary_ready"] is False


def test_logs_and_leases(engine: GoPXEBackend, fake: FakeGoClient, monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _make_proc()
    engine._proc = proc  # type: ignore[assignment]
    monkeypatch.setattr(engine, "_ensure_session", lambda: None)

    logs = engine.logs(10)
    assert len(logs) == 2
    assert "web 已启动" in logs[0]["message"]
    assert logs[1]["level"] == "warn"

    leases = engine.leases()
    assert len(leases) == 2
    assert leases[0]["mac"] == "AA:BB:CC:DD:EE:01"
    assert leases[0]["ip"] == "192.168.10.11"
    assert leases[0]["hostname"] == "node-1"


def test_transfers_is_empty(engine: GoPXEBackend) -> None:
    """Go 引擎没有进程内 TFTP 传输明细，必须返回空而不是 500。"""
    assert engine.transfers() == []


# ---------------- 菜单 ----------------

def test_menu_roundtrip(engine: GoPXEBackend) -> None:
    script = "#!ipxe\nmenu Start\n"
    result = engine.menu_set(script)
    assert result["ok"] is True

    data = engine.menu_get()
    assert data["menu"] == script
    assert data["source"] == "go-custom"

    # 空内容 = 恢复程序生成：自定义内容不再返回，共享目录仍有可分发内容
    engine.menu_set("")
    data = engine.menu_get()
    assert data["menu"] != script
    assert data["source"] in {"go-file", "go-missing"}


# ---------------- 后端注册表 ----------------

def test_dns_accepts_list_and_string(engine: GoPXEBackend, monkeypatch: pytest.MonkeyPatch) -> None:
    """settings 的 dns_servers 可能是列表也可能是逗号串，两种都要能下发。"""
    from xibmc.pxe_local.go_backend import _as_str_list

    assert _as_str_list(["1.1.1.1", "8.8.8.8"]) == ["1.1.1.1", "8.8.8.8"]
    assert _as_str_list("1.1.1.1, 8.8.8.8") == ["1.1.1.1", "8.8.8.8"]
    assert _as_str_list("") == []
    assert _as_str_list(None) == []

    monkeypatch.setattr(
        "xibmc.pxe_local.service.get_config",
        lambda: {"mode": "proxy", "dns_servers": ["192.168.1.1"], "nic_ip": "192.168.1.5"},
    )
    cfg = engine._go_config()
    assert cfg["dhcp"]["dns"] == ["192.168.1.1"]
    # proxy 模式固定 4011，避免和局域网里的 DHCP 服务器抢 67
    assert cfg["dhcp"]["mode"] == "proxy"


def test_derived_password_is_stable() -> None:
    """口令必须可从 XIBMC_SECRET 确定性推导，否则 settings 丢失就锁死。"""
    from xibmc.pxe_local.go_backend import _derived_password

    first = _derived_password()
    assert first == _derived_password()
    assert len(first) >= 24


def test_backend_registry_includes_go() -> None:
    assert backend_mod.BACKEND_GO in backend_mod.BACKEND_KINDS
    labels = {b["kind"] for b in backend_mod.available_backends()}
    assert {"local", "go"} <= labels


def test_select_backend_go(engine: GoPXEBackend, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backend_mod, "_go", engine)
    assert backend_mod.select_backend("go") is engine
    assert backend_mod.select_backend("GO") is engine


def test_set_backend_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="未知后端"):
        backend_mod.set_backend("rust", restart=False)
