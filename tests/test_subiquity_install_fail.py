"""Ubuntu autoinstall（subiquity）装机崩溃的回归测试。

现场现象：PXE 引导到 Ubuntu Server，装到一半屏幕打出::

    subiquity/ErrorReporter/<pid>.install_fail/add_info:
        An error occurred. Press enter to start a shell
    ... written to /var/crash/<pid>.install_fail.crash

逐条对齐后确认有三个独立原因，都能单独造成这个崩溃，对应本文件三组用例：

1. **netplan 地址写成点分掩码**：``192.168.1.5/255.255.255.0`` 不是合法 CIDR，
   subiquity 校验网络配置时直接失败。掩码必须转成前缀长度。
2. **静态地址配到所有网卡**：``match: {name: "e*"}`` 会匹配每一块网卡，
   服务器 4 网卡起步，第二块开始就地址冲突。要按引导网卡的 MAC 匹配。
3. **应答文件取不到时返回错误体**：``ds=nocloud-net`` 由 cloud-init 去取
   ``<url>/user-data``，拿到 404 + JSON 错误体时解析失败，subiquity 同样崩。
   未登记机器必须拿到一份**合法的空 cloud-config**（没有 autoinstall 段），
   这样 subiquity 正常进入交互式安装，运维能接着手工装。

另外补一条：档案是 kickstart 系（CentOS）却按 autoinstall 渲染时，原来会
静默把一份 **kickstart** 当 cloud-config 发下去——必须明确报错。
"""

import ipaddress
import sys
from pathlib import Path

import pytest
import yaml

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import unattended                                    # noqa: E402
from xibmc.api.routes import local_pxe                           # noqa: E402

STATIC_NET = {
    "dhcp": False, "ip": "192.168.1.55", "mask": "255.255.255.0",
    "gateway": "192.168.1.1", "dns1": "114.114.114.114",
}
MAC = "9c:e8:95:d8:3c:cc"


def _render(net: dict, mac: str = "") -> dict:
    result = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="h1", admin_password="Pw!",
        network=net, partition={"method": "automatic"},
        timezone="Asia/Shanghai", persist=False, mac=mac)
    # 渲染产物必须是合法 YAML，否则 cloud-init 直接解析失败
    return yaml.safe_load(result["config_content"])


# ------------------------- 1. netplan 地址格式 -------------------------

def test_static_address_uses_cidr_prefix():
    """点分掩码必须转成前缀长度，否则 subiquity 网络校验失败。"""
    doc = _render(STATIC_NET, MAC)
    addr = doc["autoinstall"]["network"]["network"]["ethernets"]["id0"]["addresses"][0]
    assert addr == "192.168.1.55/24", addr
    ip, _, prefix = addr.partition("/")
    assert prefix.isdigit() and 0 <= int(prefix) <= 32
    assert ipaddress.ip_address(ip)


@pytest.mark.parametrize("mask,want", [
    ("255.255.255.0", 24),
    ("255.255.255.128", 25),
    ("255.255.252.0", 22),
    ("255.255.0.0", 16),
    ("255.0.0.0", 8),
    ("24", 24),                 # 已经是前缀长度
    ("", 24),                   # 缺失 → 回落 24
    ("not-a-mask", 24),         # 写错 → 回落 24 并在文件里留痕
])
def test_mask_to_prefix_conversion(mask, want):
    assert unattended._netplan_prefix(mask) == want


def test_bad_mask_is_annotated_in_the_file():
    result = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="h1", admin_password="Pw!",
        network={**STATIC_NET, "mask": "not-a-mask"},
        partition={"method": "automatic"}, timezone="Asia/Shanghai",
        persist=False, mac=MAC)
    content = result["config_content"]
    assert "无法解析" in content
    # 仍然是合法 YAML，地址仍是合法 CIDR
    doc = yaml.safe_load(content)
    addr = doc["autoinstall"]["network"]["network"]["ethernets"]["id0"]["addresses"][0]
    assert addr.endswith("/24")


# ------------------------- 2. 网卡匹配 -------------------------

def test_static_address_matches_boot_nic_by_mac():
    """有 MAC 时按 MAC 匹配：多网卡服务器不能再把静态地址配到每一块。"""
    doc = _render(STATIC_NET, MAC)
    iface = doc["autoinstall"]["network"]["network"]["ethernets"]["id0"]
    assert iface["match"] == {"macaddress": MAC}
    assert "name" not in iface["match"]


def test_dhcp_also_matches_boot_nic_by_mac():
    doc = _render({"dhcp": True}, MAC)
    iface = doc["autoinstall"]["network"]["network"]["ethernets"]["id0"]
    assert iface["match"] == {"macaddress": MAC}
    assert iface["dhcp4"] is True


def test_without_mac_falls_back_to_name_glob():
    """没有 MAC 时退回名字通配（DHCP 场景够用），但不能把 match 弄丢。"""
    doc = _render({"dhcp": True}, "")
    iface = doc["autoinstall"]["network"]["network"]["ethernets"]["id0"]
    assert iface["match"] == {"name": "e*"}
    assert iface["dhcp4"] is True


def test_match_block_is_not_lost_to_bad_indentation():
    """match 必须解析成字典。

    曾经把 match 的子键少缩进 2 格，YAML 把 macaddress 解析成 match 的
    兄弟键，match 变成 null——netplan 拿不到匹配条件，行为等于没配。
    """
    for net, mac in ((STATIC_NET, MAC), ({"dhcp": True}, MAC),
                     (STATIC_NET, ""), ({"dhcp": True}, "")):
        doc = _render(net, mac)
        iface = doc["autoinstall"]["network"]["network"]["ethernets"]["id0"]
        assert isinstance(iface.get("match"), dict), f"{net} match={iface.get('match')}"
        assert iface["match"], "match 不能为空"


def test_autoinstall_has_all_sections_subiquity_needs():
    doc = _render(STATIC_NET, MAC)
    autoinstall = doc["autoinstall"]
    for key in ("version", "network", "storage", "identity", "updates", "apt"):
        assert key in autoinstall, f"缺少 {key} 段"
    assert autoinstall["version"] == 1
    assert autoinstall["updates"] in ("security", "all")


# ------------------------- 3. 未登记机器不能拿到错误体 -------------------------

def test_unregistered_machine_gets_valid_empty_cloud_config():
    """未登记机器索取 user-data 必须返回合法 cloud-config，而不是 404 JSON。

    404 + JSON 会让 cloud-init 解析失败、subiquity 崩成 install_fail.crash；
    空 cloud-config（无 autoinstall 段）则 subiquity 正常进入交互式安装。
    """
    content, info = local_pxe._UNREGISTERED_USER_DATA, {"unregistered": True}
    doc = yaml.safe_load(content)
    assert content.startswith("#cloud-config"), "cloud-init 只认这个首行"
    assert "autoinstall" not in (doc or {}), "不能替未登记机器擅自装机"
    assert info["unregistered"] is True


def test_unregistered_placeholder_is_documented_for_the_operator():
    content = local_pxe._UNREGISTERED_USER_DATA
    assert "机器档案" in content
    assert "序列号" in content
    assert "交互式" in content


def test_kickstart_machine_cannot_be_rendered_as_autoinstall():
    """档案是 kickstart 系却按 autoinstall 渲染时必须明确报错。

    原来的实现静默不改 os_id，于是把一份 kickstart 当 cloud-config 发下去，
    cloud-init 解析不了，subiquity 同样崩。
    """
    from fastapi import HTTPException

    from xibmc.pxe_local import profiles

    class _Req:
        headers: dict = {}
        query_params: dict = {}

    row = {"serial_number": "SN-X", "os_id": "centos-7.9", "hostname": "h"}
    fake_profile = profiles.MachineProfile(
        serial_number="SN-X", hostname="h", os_id="centos-7.9")
    assert fake_profile.install_method == "kickstart"      # 前提：确是 kickstart 系

    orig_machine = local_pxe._machine_by_request
    orig_profile = profiles.profile_for
    local_pxe._machine_by_request = lambda request, serial="": row
    profiles.profile_for = lambda serial, overrides=None: fake_profile
    try:
        with pytest.raises(HTTPException) as exc:
            local_pxe._render_answer(_Req(), force_method="autoinstall")
    finally:
        local_pxe._machine_by_request = orig_machine
        profiles.profile_for = orig_profile
    assert exc.value.status_code == 400
    assert "autoinstall" in str(exc.value.detail)
    # 报错信息要能直接告诉运维改哪里
    assert "os_id" in str(exc.value.detail)


def test_mac_reverse_lookup_from_dhcp_observation(monkeypatch, tmp_path):
    """按来源 IP 反查引导网卡 MAC（cloud-init 不带 anaconda 的 MAC 头）。"""
    from xibmc import storage

    monkeypatch.setattr(storage, "list_pxe_leases",
                        lambda: [{"mac": "AA:BB:CC:DD:EE:FF", "ip": "192.168.1.55"}])
    assert local_pxe._mac_by_client_ip("192.168.1.55") == "aa:bb:cc:dd:ee:ff"
    # 这些地址不该去反查：本机回环与未分配地址没有意义
    assert local_pxe._mac_by_client_ip("127.0.0.1") == ""
    assert local_pxe._mac_by_client_ip("0.0.0.0") == ""
    assert local_pxe._mac_by_client_ip("") == ""
