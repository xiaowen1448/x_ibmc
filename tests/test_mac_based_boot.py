"""按 MAC 差异化引导的回归测试。

覆盖 netboot.xyz README 里那个设想（"根据 MAC 返回不同的 boot-filename /
菜单"）在我们这里的落地：

1. ``DHCPService._resolve_boot``：按 MAC 覆盖 > 按 arch 默认；
2. iPXE 客户端绑定了 ISO / 模板 → 下发带 ``?mac=`` 的菜单脚本；
3. ``serve_pxe_menu`` 认 ``?mac=``（DHCP 阶段只有 MAC，按 IP 反查在第一轮
   引导时必然落空）；

全部用例用临时 SQLite 库 / 临时 TFTP 目录，不起真实 DHCP/TFTP。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc import pxe_local                                  # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.pxe_local.client_registry import normalize_mac     # noqa: E402
from xibmc.pxe_local.dhcp import DHCPService                  # noqa: E402
from xibmc.pxe_local import service as svc_mod                # noqa: E402

MAC_A = "9C:E8:95:D8:3C:CC"
MAC_B = "9C:E8:95:D8:3C:DD"
MAC_UNKNOWN = "9C:E8:95:D8:3C:EE"
MENU_URL = "http://10.1.0.2:8787/pxe/menu.ipxe"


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


@pytest.fixture()
def dhcp():
    return DHCPService(
        bind_ip="10.1.0.2", mode="proxy",
        boot_files={"efi64": "ipxe.efi", "bios": "undionly.kpxe"},
        ipxe_menu_url=MENU_URL,
    )


# ------------------------- DHCP：按 MAC 覆盖 -------------------------

def test_resolve_boot_defaults_to_arch(dhcp):
    """没配 resolver 时行为不变：iPXE 发菜单 URL，原生 PXE 发固件。"""
    assert dhcp._resolve_boot(MAC_A, "efi64", True) == (MENU_URL, "iPXE 菜单脚本")
    assert dhcp._resolve_boot(MAC_A, "efi64", False) == ("ipxe.efi", "PXE 固件")
    assert dhcp._resolve_boot(MAC_A, "i386", False) == ("undionly.kpxe", "PXE 固件")


def test_resolve_boot_mac_override_wins(dhcp):
    dhcp.mac_boot_resolver = lambda mac, arch, is_ipxe: "custom.ipxe"
    assert dhcp._resolve_boot(MAC_A, "efi64", True) == ("custom.ipxe", "按 MAC 覆盖")
    assert dhcp._resolve_boot(MAC_A, "efi64", False) == ("custom.ipxe", "按 MAC 覆盖")


def test_resolve_boot_empty_override_falls_through(dhcp):
    dhcp.mac_boot_resolver = lambda mac, arch, is_ipxe: ""
    assert dhcp._resolve_boot(MAC_A, "efi64", True) == (MENU_URL, "iPXE 菜单脚本")


def test_resolve_boot_resolver_exception_does_not_break_boot(dhcp):
    def boom(mac, arch, is_ipxe):
        raise RuntimeError("db down")

    dhcp.mac_boot_resolver = boom
    # 解析失败必须退回默认链路，不能让机器卡在 DHCP 上
    assert dhcp._resolve_boot(MAC_A, "efi64", True) == (MENU_URL, "iPXE 菜单脚本")


# ------------------------- service 侧的 resolver -------------------------

def _resolver(menu_url: str = MENU_URL):
    mgr = svc_mod.LocalPXEManager()
    return mgr._mac_boot_resolver(menu_url)


def test_resolver_gives_mac_menu_url_when_iso_bound(temp_db):
    storage.upsert_pxe_client(normalize_mac(MAC_A),
                              {"assigned_iso_id": 3, "ip_address": ""})
    assert _resolver()(MAC_A, "efi64", True) == f"{MENU_URL}?mac={normalize_mac(MAC_A)}"


def test_resolver_gives_mac_menu_url_when_template_bound(temp_db):
    storage.upsert_pxe_client(normalize_mac(MAC_A),
                              {"assigned_template_id": 7, "ip_address": ""})
    assert _resolver()(MAC_A, "efi64", True) == f"{MENU_URL}?mac={normalize_mac(MAC_A)}"


def test_resolver_gives_mac_menu_url_for_registered_machine(temp_db):
    """注册表没记录、但机器档案按 mg_nic_mac 登记过且指定了系统。"""
    storage.upsert_pxe_machine("SN1", {
        "serial_number": "SN1", "mg_nic_mac": MAC_A, "os_id": "rocky-9"})
    assert _resolver()(MAC_A, "efi64", True) == f"{MENU_URL}?mac={normalize_mac(MAC_A)}"


def test_resolver_unknown_mac_gets_nothing(temp_db):
    assert _resolver()(MAC_UNKNOWN, "efi64", True) == ""


def test_resolver_registered_without_os_gets_nothing(temp_db):
    """档案登记过但没指定 os_id → 不给覆盖，避免把机器拖进装机流程。"""
    storage.upsert_pxe_machine("SN1", {
        "serial_number": "SN1", "mg_nic_mac": MAC_A, "os_id": ""})
    assert _resolver()(MAC_A, "efi64", True) == ""
# ------------------------- serve_pxe_menu 认 ?mac= -------------------------

def _make_template(title: str) -> int:
    return storage.insert_pxe_menu_template({
        "name": f"tpl-{title}", "description": "", "is_default": 0,
        "entries_json": '[{"ident":"local","label":"local","group":"",'
                        '"builtin":"local","enabled":true,"order":0}]',
        "global_settings_json": '{"title":"%s"}' % title,
    })


def test_serve_menu_uses_mac_query_param(client):
    """DHCP 阶段只有 MAC；按 IP 反查注册表在第一轮引导时必然落空。"""
    tpl_id = _make_template("PER-CLIENT-BY-MAC")
    storage.upsert_pxe_client(normalize_mac(MAC_A),
                              {"assigned_template_id": tpl_id, "ip_address": ""})
    r = client.get(f"/pxe/menu.ipxe?mac={normalize_mac(MAC_A)}",
                   headers={"X-Forwarded-For": "10.1.0.77"})
    assert r.status_code == 200
    assert "PER-CLIENT-BY-MAC" in r.text


def test_serve_menu_without_mac_param_still_uses_ip(client):
    """没带 ?mac= 时保持原有按 IP 反查的行为。"""
    import anyio
    from xibmc.api.routes import local_pxe

    tpl_id = _make_template("PER-CLIENT-BY-IP")
    storage.upsert_pxe_client(normalize_mac(MAC_A),
                              {"assigned_template_id": tpl_id,
                               "ip_address": "10.1.0.55"})

    class _Req:
        def __init__(self, host):
            self.client = type("C", (), {"host": host})()
            self.headers = {}
            self.query_params = {}

    body = anyio.run(local_pxe.serve_pxe_menu, _Req("10.1.0.55")).body.decode()
    assert "PER-CLIENT-BY-IP" in body
