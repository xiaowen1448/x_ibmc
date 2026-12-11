"""netboot.xyz 服务端接线回归：reporter 脚本、菜单查询串、产物状态、菜单形态。

对应 2026-11-17「去掉 iVentoy、改用 netboot.xyz」重构的服务端行为：

1. DHCP 把 iPXE 客户端指向 ``/pxe/boot.ipxe``（reporter），reporter 用
   iPXE 运行期变量拼出查询串再 chain 菜单——官方 iPXE 也能上报
   掩码/网关/DNS/MAC，不再依赖改版 ROM 的 URL 后缀；
2. ``/pxe/menu.ipxe`` 收下查询串并按客户端 IP 记住（TTL），供应答文件
   渲染 ``$$NBX_NET_MASK$$`` / ``$$NBX_GATEWAY```` / ``$$NBX_DNS```` 用；
3. 存量 ``$$VT_*$$`` 应答文件经名字迁移后仍能展开成真值；
4. ``/pxe-local/netbootxyz`` 报告产物就绪状态与当前菜单形态；
5. ``menu_style`` 白名单：脏值回落 ``netbootxyz``。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.pxe_local import service as pxe_service            # noqa: E402
from xibmc import pxe_local as pxe_pkg                        # noqa: E402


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


# ------------------------- reporter -------------------------

def test_reporter_chains_menu_with_client_params(client):
    res = client.get("/pxe/boot.ipxe")
    assert res.status_code == 200
    body = res.text
    assert body.startswith("#!ipxe")
    # 用 iPXE 运行期变量，不写死任何地址
    assert "${net0/mac}" in body
    assert "${netmask}" in body and "${gateway}" in body and "${dns}" in body
    assert "chain --autofree http://" in body
    assert "/pxe/menu.ipxe?nbx=1&cmac=" in body
    assert "&cmask=" in body and "&cgw=" in body and "&cdns=" in body


def test_reporter_keeps_mac_binding_query(client):
    """按 MAC 绑定的机器：DHCP 带 ?mac=，reporter 原样转发。"""
    res = client.get("/pxe/boot.ipxe", params={"mac": "aa-bb-cc-dd-ee-ff"})
    assert res.status_code == 200
    assert "menu.ipxe?mac=aa-bb-cc-dd-ee-ff&nbx=1" in res.text


# ------------------------- 菜单查询串 → NBX 变量 -------------------------

def test_menu_records_client_net_params(client):
    res = client.get("/pxe/menu.ipxe", params={
        "nbx": "1", "cmac": "aa-bb-cc-dd-ee-ff",
        "cmask": "255.255.255.0", "cgw": "10.0.0.1", "cdns": "10.0.0.1",
    })
    assert res.status_code == 200
    from xibmc.api.routes import local_pxe
    stored = local_pxe._client_net_for("testclient")
    assert stored.get("mask") == "255.255.255.0"
    assert stored.get("gw") == "10.0.0.1"
    assert stored.get("mac") == "aa-bb-cc-dd-ee-ff"


def test_answer_file_expands_nbx_and_legacy_vt(client, tmp_path, monkeypatch):
    """存量 $$VT_*$$ 与新的 $$NBX_*$$ 都要展开成客户端真值。"""
    root = tmp_path / "unattended"
    root.mkdir()
    (root / "legacy.ks").write_text(
        "network --ip=$$VT_LOCAL_IP$$ --netmask=$$VT_NET_MASK$$ "
        "--gateway=$$VT_GATEWAY$$\n", encoding="utf-8")
    (root / "modern.ks").write_text(
        "network --ip=$$NBX_CLIENT_IP$$ --netmask=$$NBX_NET_MASK$$ "
        "--gateway=$$NBX_GATEWAY$$\n", encoding="utf-8")
    # 分发路由读的是包级属性（pxe_local.UNATTENDED_ROOT），脚本库读的是
    # service 模块属性，两处都要patch才能覆盖整条链路
    monkeypatch.setattr(pxe_service, "UNATTENDED_ROOT", root)
    monkeypatch.setattr(pxe_pkg, "UNATTENDED_ROOT", root)

    client.get("/pxe/menu.ipxe", params={
        "nbx": "1", "cmac": "aa-bb-cc-dd-ee-ff",
        "cmask": "255.255.255.0", "cgw": "10.0.0.1", "cdns": "10.0.0.1"})

    for name in ("legacy.ks", "modern.ks"):
        res = client.get(f"/pxe/unattended/{name}")
        assert res.status_code == 200, name
        body = res.text
        assert "255.255.255.0" in body, (name, body)
        assert "10.0.0.1" in body, (name, body)
        assert "$$VT_" not in body and "$$NBX_" not in body, (name, body)


# ------------------------- netboot.xyz 产物状态 -------------------------

def test_netbootxyz_status_reports_artifacts(client):
    res = client.get("/api/pxe-local/netbootxyz")
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert "files" in data and "menus_ready" in data
    assert data["menu_style"] in ("netbootxyz", "classic")
    assert data["local_menu_url"].endswith("/pxe/netbootxyz/menu.ipxe")


def test_menu_style_defaults_to_netbootxyz(client):
    res = client.get("/api/pxe-local/config")
    assert res.status_code == 200
    cfg = res.json()
    assert cfg.get("config", cfg).get("menu_style") == "netbootxyz"
    assert "rom_source" not in cfg.get("config", cfg)
    assert "iventoy_marker" not in cfg.get("config", cfg)


def test_menu_style_rejects_dirty_value(client):
    res = client.put("/api/pxe-local/config", json={"menu_style": "bogus"})
    assert res.status_code == 200
    cfg = client.get("/api/pxe-local/config").json()
    assert cfg.get("config", cfg).get("menu_style") == "netbootxyz"


def test_upstream_menu_url_roundtrip(client):
    url = "http://192.168.10.10:8787/pxe/netbootxyz/menu.ipxe"
    res = client.put("/api/pxe-local/config", json={"upstream_menu_url": url})
    assert res.status_code == 200
    cfg = client.get("/api/pxe-local/config").json()
    assert cfg.get("config", cfg).get("upstream_menu_url") == url
