"""方案网络（静态 IP / DNS）渲染的回归测试。

现场教训：netplan 与 kickstart 渲染器历史上读的是 ``dns1`` 键，而装机方案
和机器档案用的键是 ``dns``——运维在方案里配了 DNS，渲染出来永远是 8.8.8.8，
且没有任何报错。这里把「方案字段 → 渲染产物」整条钉住。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage, unattended                      # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


def _net(dhcp=False, ip="10.1.2.99", mask="255.255.255.0",
         gateway="10.1.2.1", dns="114.114.114.114"):
    return {"dhcp": dhcp, "ip": ip, "mask": mask,
            "gateway": gateway, "dns": dns}


def test_autoinstall_static_ip_and_dns_render(temp_db):
    """静态 IP + 方案 DNS 必须进 netplan（dns 键，不是 dns1）。"""
    r = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="node1", admin_password="Pw!",
        network=_net(), partition={"method": "automatic"},
        timezone="Asia/Shanghai", persist=False)
    content = r["config_content"]
    assert "dhcp4: false" in content
    assert "10.1.2.99/24" in content
    assert "via: 10.1.2.1" in content
    # DNS：方案里配什么就渲染什么，不能静默回落 8.8.8.8
    assert "114.114.114.114" in content
    assert "8.8.8.8" not in content


def test_autoinstall_dns1_key_still_honoured(temp_db):
    """历史键 dns1 兼容（老档案/老脚本可能还在用）。"""
    net = _net()
    net["dns1"] = "223.5.5.5"
    del net["dns"]
    r = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="node1", admin_password="Pw!",
        network=net, partition={"method": "automatic"},
        timezone="Asia/Shanghai", persist=False)
    assert "223.5.5.5" in r["config_content"]


def test_autoinstall_dhcp_has_no_static_address(temp_db):
    """DHCP 档不写静态地址（写了会和 DHCP 抢地址）。"""
    r = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="node1", admin_password="Pw!",
        network={"dhcp": True}, partition={"method": "automatic"},
        timezone="Asia/Shanghai", persist=False)
    assert "dhcp4: true" in r["config_content"]
    assert "addresses:" not in r["config_content"]


def test_kickstart_carries_plan_dns(temp_db):
    """RHEL 系 kickstart 的 nameserver 同样吃方案的 dns 键。"""
    r = unattended.generate_unattended_config(
        os_id="centos-7.9", hostname="node1", admin_password="Pw!",
        network=_net(), partition={"method": "automatic"},
        timezone="Asia/Shanghai", persist=False)
    assert "--nameserver=114.114.114.114" in r["config_content"]
