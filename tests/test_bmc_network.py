"""带外（BMC）网络自动配置的回归测试。

对应 ``D:\\Installer`` 的 ``%pre`` + ``ipmitool lan set`` 做法，覆盖：
档案字段解析 / 完整性判定 / 校验 / ``%pre`` 片段生成 / 与 RAID 段合并 /
两个预览 API。

全部用例用临时 SQLite 库与 TestClient，不连真实 BMC、不起真实 DHCP/TFTP。
"""

import re
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.pxe_local import bmcnet, profiles                 # noqa: E402

IP, MASK, GW = "10.101.0.101", "255.255.255.0", "10.101.0.254"
SOFT = "http://10.1.0.2:8787/pxe/soft"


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


def _row(**kw):
    base = {"serial_number": "SN1", "hostname": "h1", "os_id": "rocky-9"}
    base.update(kw)
    return base


# ------------------------- 档案解析 -------------------------

def test_from_machine_reads_ipmi_fields():
    plan = bmcnet.BmcNetworkPlan.from_machine(_row(
        ipmi_ip=IP, ipmi_mask=MASK, ipmi_gw=GW))
    assert (plan.ip, plan.mask, plan.gateway) == (IP, MASK, GW)
    assert plan.enabled and plan.is_complete()
    assert plan.validate() == []


def test_from_machine_accepts_bmc_aliases():
    """API 侧也接受 bmc_ip / bmc_mask / bmc_gw 这套写法。"""
    plan = bmcnet.BmcNetworkPlan.from_machine(_row(
        bmc_ip=IP, bmc_mask=MASK, bmc_gw=GW))
    assert (plan.ip, plan.mask, plan.gateway) == (IP, MASK, GW)


def test_from_machine_disabled_when_nothing_filled():
    """现场没规划带外网段时不该动 BMC 网络。"""
    plan = bmcnet.BmcNetworkPlan.from_machine(_row())
    assert plan.enabled is False
    assert bmcnet.render_pre_script(plan) == ""


def test_from_machine_overrides_win():
    plan = bmcnet.BmcNetworkPlan.from_machine(
        _row(ipmi_ip=IP, ipmi_mask=MASK),
        overrides={"bmc_network_enabled": False})
    assert plan.enabled is False


# ------------------------- 完整性与校验 -------------------------

def test_gateway_is_optional():
    """同网段时网关并非必需——上游要求三项齐全，这里只要求 ip+mask。"""
    plan = bmcnet.BmcNetworkPlan.from_machine(_row(ipmi_ip=IP, ipmi_mask=MASK))
    assert plan.is_complete()
    assert plan.validate() == []
    assert "defgw" not in bmcnet.render_pre_script(plan)


def test_incomplete_plan_renders_nothing():
    plan = bmcnet.BmcNetworkPlan.from_machine(_row(ipmi_ip=IP))   # 缺掩码
    assert plan.is_complete() is False
    assert bmcnet.render_pre_script(plan) == ""


@pytest.mark.parametrize("kw,needle", [
    ({"ipmi_ip": "not-an-ip", "ipmi_mask": MASK}, "带外 IP 不合法"),
    ({"ipmi_ip": IP, "ipmi_mask": "999.0.0.0"}, "带外掩码不合法"),
    ({"ipmi_ip": IP, "ipmi_mask": MASK, "ipmi_gw": "gw"}, "带外网关不合法"),
    ({"ipmi_ip": IP, "ipmi_mask": MASK, "ipmi_channel": 99}, "LAN channel"),
])
def test_validate_reports_bad_values(kw, needle):
    plan = bmcnet.BmcNetworkPlan.from_machine(_row(**kw))
    assert any(needle in e for e in plan.validate())


def test_invalid_plan_renders_failing_script():
    """方案不合法时必须显式 exit 1，不能静默跳过——否则现场要多爬一次机柜。"""
    plan = bmcnet.BmcNetworkPlan(ip="not-an-ip", mask=MASK)
    script = bmcnet.render_pre_script(plan)
    assert "带外网络方案无效" in script
    assert script.rstrip().endswith("exit 1")


# ------------------------- %pre 片段 -------------------------

def test_pre_script_sets_ip_mask_gateway():
    script = bmcnet.render_pre_script(
        bmcnet.BmcNetworkPlan.from_machine(_row(ipmi_ip=IP, ipmi_mask=MASK, ipmi_gw=GW)),
        soft_base_url=SOFT, os_family="rocky")

    assert f"ipmitool lan set \"$CH\" ipaddr '{IP}'" in script
    assert f"ipmitool lan set \"$CH\" netmask '{MASK}'" in script
    assert f"ipmitool lan set \"$CH\" defgw ipaddr '{GW}'" in script


def test_pre_script_auto_detects_lan_channel():
    """上游把 channel 写死 8；这里必须自动探测 1~11。"""
    script = bmcnet.render_pre_script(
        bmcnet.BmcNetworkPlan(ip=IP, mask=MASK))
    assert "for ch in 1 2 3 4 5 6 7 8 9 10 11; do" in script
    assert "ipmitool lan print \"$ch\"" in script
    # 配置了 channel 时作为提示出现，但仍以探测结果为准
    assert "CH=$(detect_channel)" in script


def test_pre_script_is_idempotent():
    """重装 / 重复执行不该反复改带外。"""
    script = bmcnet.render_pre_script(bmcnet.BmcNetworkPlan(ip=IP, mask=MASK))
    assert "已是" in script and "跳过设置" in script
    assert 'if [ "$CUR_IP" = ' in script


def test_pre_script_switches_dhcp_to_static_only_when_needed():
    """上游用管道后取 ``$?``（拿到的是 grep 的退出码）；这里读字段判断。"""
    script = bmcnet.render_pre_script(bmcnet.BmcNetworkPlan(ip=IP, mask=MASK))
    assert "IP Address Source" in script
    assert "*[Dd][Hh][Cc][Pp]*" in script
    assert "ipmitool raw 0x0c" not in script


def test_pre_script_uses_own_logger():
    """与 RAID 段合并进同一个 %pre 时，不能覆盖 RAID 的 log()/LOG_FILE。"""
    script = bmcnet.render_pre_script(bmcnet.BmcNetworkPlan(ip=IP, mask=MASK))
    assert "bmclog() {" in script
    assert "BMC_LOG=" in script
    assert "LOG_FILE=" not in script


def test_pre_script_bootdev_off_by_default():
    script = bmcnet.render_pre_script(bmcnet.BmcNetworkPlan(ip=IP, mask=MASK))
    assert "chassis bootdev" not in script
    on = bmcnet.render_pre_script(
        bmcnet.BmcNetworkPlan(ip=IP, mask=MASK, set_bootdev=True))
    assert "ipmitool chassis bootdev disk" in on


def test_pre_script_acquires_ipmitool():
    script = bmcnet.render_pre_script(
        bmcnet.BmcNetworkPlan(ip=IP, mask=MASK), soft_base_url=SOFT,
        os_family="rocky")
    assert "command -v ipmitool" in script
    assert "yum install -y ipmitool" in script
    assert f'wget -q -O /usr/local/bin/ipmitool "{SOFT}/ipmitool"' in script
    deb = bmcnet.render_pre_script(
        bmcnet.BmcNetworkPlan(ip=IP, mask=MASK), soft_base_url=SOFT,
        os_family="debian")
    assert "apt-get install -y ipmitool" in deb


def test_pre_script_without_soft_still_errors_loudly():
    """拿不到 ipmitool 时必须显式 exit 1，不能静默跳过。"""
    script = bmcnet.render_pre_script(bmcnet.BmcNetworkPlan(ip=IP, mask=MASK))
    assert "wget" not in script
    assert "没有 ipmitool" in script
    # exit 1 紧跟在这句错误之后（后面还有 channel 段，所以不是脚本末尾）
    idx = script.index("没有 ipmitool")
    assert "exit 1" in script[idx:idx + 200]


# ------------------------- 与 RAID 合并进同一个 %pre -------------------------

def _render_kickstart(**kw):
    storage.upsert_pxe_machine("SN1", _row(**kw))
    profile = profiles.profile_for("SN1")
    return profile.render(base_url="http://10.1.0.2:8787")["config_content"]


def test_merged_pre_has_single_section_with_both_blocks(temp_db):
    cfg = _render_kickstart(
        ipmi_ip=IP, ipmi_mask=MASK, ipmi_gw=GW,
        raid_spec_json='{"level":"raid1","drives":["0:0","0:1"]}')

    assert cfg.count("%pre") == 1
    pre = cfg[cfg.index("%pre"):cfg.index("%packages")]
    assert "x_ibmc 自动 RAID" in pre
    assert "x_ibmc 自动带外网络" in pre
    # %pre 必须在 %packages 之前（kickstart 的硬性要求）
    assert cfg.index("%pre") < cfg.index("%packages")


def test_merged_pre_keeps_both_loggers(temp_db):
    cfg = _render_kickstart(
        ipmi_ip=IP, ipmi_mask=MASK,
        raid_spec_json='{"level":"raid1","drives":["0:0","0:1"]}')
    pre = cfg[cfg.index("%pre"):cfg.index("%packages")]
    assert re.findall(r"^(\w+)\(\) \{ echo", pre, re.M) == ["log", "bmclog"]
    assert "LOG_FILE=" in pre and "BMC_LOG=" in pre


def test_kickstart_without_ipmi_fields_has_no_bmc_block(temp_db):
    cfg = _render_kickstart()
    assert "x_ibmc 自动带外网络" not in cfg


def test_summary_exposes_bmc_network(temp_db):
    storage.upsert_pxe_machine("SN1", _row(ipmi_ip=IP, ipmi_mask=MASK, ipmi_gw=GW))
    summary = profiles.profile_for("SN1").summary()["bmc_network"]
    assert summary["ip"] == IP and summary["mask"] == MASK
    assert summary["complete"] is True and summary["errors"] == []


# ------------------------- 预览 API -------------------------

def test_bmc_network_validate_api(client):
    r = client.post("/api/pxe-local/bmc-network/validate",
                    json={"ip": IP, "mask": MASK, "gateway": GW})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["errors"] == []
    assert body["summary"]["ip"] == IP

    bad = client.post("/api/pxe-local/bmc-network/validate",
                      json={"ip": "oops", "mask": MASK})
    assert bad.status_code == 200
    assert bad.json()["ok"] is False


def test_bmc_network_preview_api_with_serial(client):
    storage.upsert_pxe_machine("SN1", _row(ipmi_ip=IP, ipmi_mask=MASK, ipmi_gw=GW))
    r = client.post("/api/pxe-local/bmc-network/preview",
                    json={"serial": "SN1", "soft_base_url": SOFT,
                          "os_family": "rocky"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert f"ipaddr '{IP}'" in body["pre_script"]
    assert f"defgw ipaddr '{GW}'" in body["pre_script"]


def test_bmc_network_preview_api_unknown_serial(client):
    r = client.post("/api/pxe-local/bmc-network/preview", json={"serial": "nope"})
    assert r.status_code == 404
