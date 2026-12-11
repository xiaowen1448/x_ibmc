"""后端切换与 Go 透传接口测试（/api/pxe-local/backends、/backend、/go/*）。"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from xibmc import config, storage
from xibmc.api.app import create_app
from xibmc.pxe_local import backend as backend_mod
from xibmc.pxe_local.go_client import GoPxeError


@pytest.fixture()
def client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(config, "GO_PXE_BIN", tmp_path / "netboot.exe")
    monkeypatch.setattr(config, "GO_PXE_DATA_DIR", tmp_path / "pxe")
    storage.set_setting("pxe_local.backend", "local")
    storage.set_setting("pxe_local.go_pid", "")
    return TestClient(create_app())


def test_backends_listed(client: TestClient) -> None:
    res = client.get("/api/pxe-local/backends")
    assert res.status_code == 200
    kinds = {b["kind"] for b in res.json()["backends"]}
    assert {"local", "go"} <= kinds
    assert res.json()["active"] == "local"


def test_switch_rejects_unknown(client: TestClient) -> None:
    res = client.post("/api/pxe-local/backend", json={"kind": "rust"})
    assert res.status_code == 400


def test_switch_to_go_requires_binary(client: TestClient) -> None:
    """二进制缺失时必须给出构建提示，而不是静默失败。"""
    res = client.post("/api/pxe-local/backend", json={"kind": "go"})
    assert res.status_code == 400
    assert "build_netboot" in res.json()["detail"]


def test_switch_to_go_with_binary(client: TestClient, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "netboot.exe").write_bytes(b"stub")
    monkeypatch.setattr(config, "GO_PXE_BIN", tmp_path / "netboot.exe")

    class _Stub:
        def stop(self) -> dict[str, Any]:
            return {"ok": True}

        def start(self) -> dict[str, Any]:
            return {"ok": True, "message": "stub"}

        def status(self) -> dict[str, Any]:
            return {"kind": "go", "running": True}

    monkeypatch.setattr(backend_mod, "_local", _Stub())
    monkeypatch.setattr(backend_mod, "_go", _Stub())

    res = client.post("/api/pxe-local/backend", json={"kind": "go"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["active"] == "go"
    assert body["status"]["running"] is True

    # 切回 local，避免污染其它用例
    client.post("/api/pxe-local/backend", json={"kind": "local"})
    assert storage.get_setting("pxe_local.backend", "") == "local"


@pytest.mark.parametrize(
    "path",
    [
        "/api/pxe-local/go/status",
        "/api/pxe-local/go/config",
        "/api/pxe-local/go/logs",
        "/api/pxe-local/go/clients",
        "/api/pxe-local/go/files",
        "/api/pxe-local/go/firmware",
    ],
)
def test_go_endpoints_require_go_backend(client: TestClient, path: str) -> None:
    """非 go 后端时透传端点返回 409，而不是 500 或误导性数据。"""
    res = client.get(path)
    assert res.status_code == 409
    assert res.json()["detail"] == "当前 PXE 后端不是 go"


def test_go_endpoints_when_not_running(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    storage.set_setting("pxe_local.backend", "go")

    class _Stopped:
        kind = "go"
        running = False

        def status(self) -> dict[str, Any]:
            return {"kind": "go", "running": False}

    monkeypatch.setattr(backend_mod, "_go", _Stopped())

    res = client.get("/api/pxe-local/go/status")
    assert res.status_code == 200
    assert res.json()["running"] is False

    for path in ("/api/pxe-local/go/config", "/api/pxe-local/go/files", "/api/pxe-local/go/firmware"):
        res = client.get(path)
        assert res.status_code == 409, path
        assert res.json()["detail"] == "Go PXE 引擎未运行"

    storage.set_setting("pxe_local.backend", "local")


def test_go_logs_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    storage.set_setting("pxe_local.backend", "go")

    class _Running:
        kind = "go"
        running = True

        def logs(self, limit: int = 100) -> list[dict[str, Any]]:
            return [{"time": 0.0, "level": "info", "message": "hello"}]

    monkeypatch.setattr(backend_mod, "_go", _Running())
    res = client.get("/api/pxe-local/go/logs", params={"limit": 10})
    assert res.status_code == 200
    assert res.json()["logs"][0]["message"] == "hello"
    storage.set_setting("pxe_local.backend", "local")


def test_client_unwraps_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    """netboot 的 {ok,data,error} 信封必须被解开，error 要抛异常。"""
    from xibmc.pxe_local.go_client import GoPxeClient

    class _Resp:
        status_code = 200
        content = b'{"ok":true,"data":{"a":1},"error":null}'
        headers = {"content-type": "application/json"}

        def json(self) -> Any:
            return {"ok": True, "data": {"a": 1}, "error": None}

    class _Session:
        def request(self, *a: Any, **kw: Any) -> _Resp:
            return _Resp()

    c = GoPxeClient(session=_Session())  # type: ignore[arg-type]
    assert c.get("/status") == {"a": 1}


def test_client_raises_on_engine_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from xibmc.pxe_local.go_client import GoPxeClient, GoPxeError

    class _Resp:
        status_code = 200
        content = b'{"ok":false,"data":null,"error":"boom"}'
        headers = {"content-type": "application/json"}

        def json(self) -> Any:
            return {"ok": False, "data": None, "error": "boom"}

    class _Session:
        def request(self, *a: Any, **kw: Any) -> _Resp:
            return _Resp()

    c = GoPxeClient(session=_Session())  # type: ignore[arg-type]
    with pytest.raises(GoPxeError, match="boom"):
        c.get("/status")
