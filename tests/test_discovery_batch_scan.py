"""iBMC 批量扫描 + 深度探测（自动登录 / 状态 / 配置抓取）的回归测试。

现场需求：按接口文档把各厂商 iBMC 自动扫描识别出来，用默认密码自动登录匹配，
抓状态与机型配置，并把「接口测试」页的基础功能按钮搬到服务器页的扫描结果上。

本文件覆盖后端三件事：
1. ``expand_batch``：多个网段/范围一次展开、去重、总量上限；
2. ``deep_probe``：默认凭据自动登录（成功/失败两条路）+ 状态与配置摘要归一；
3. ``scan_batch`` / ``probe_hosts``：deep=True 时给每台命中设备补上
   ``login`` / ``status`` / ``config`` 三个键，失败不影响设备本身出现在结果里。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.discovery import deep, scanner                        # noqa: E402
from xibmc.discovery.deep import _summarize_inventory           # noqa: E402


# ------------------------------- expand_batch -------------------------------

def test_expand_batch_merges_and_dedups():
    hosts = scanner.expand_batch([
        {"mode": "range", "start": "192.168.1.1", "end": "192.168.1.3"},
        {"mode": "cidr", "cidr": "192.168.1.2/31"},     # 与上面重叠
        {"mode": "range", "start": "10.0.0.1", "end": "10.0.0.2"},
    ])
    assert hosts == ["192.168.1.1", "192.168.1.2", "192.168.1.3", "10.0.0.1", "10.0.0.2"]


def test_expand_batch_infers_mode_when_missing():
    """只给了 cidr 或只给了 start/end 时，mode 缺省也要能推断。"""
    assert scanner.expand_batch([{"cidr": "192.168.1.0/30"}]) == \
        ["192.168.1.1", "192.168.1.2"]
    assert scanner.expand_batch([{"start": "192.168.1.1", "end": "192.168.1.1"}]) == \
        ["192.168.1.1"]


def test_expand_batch_rejects_empty():
    with pytest.raises(ValueError, match="没有可扫描的目标"):
        scanner.expand_batch([])
    with pytest.raises(ValueError, match="没有可扫描的目标"):
        scanner.expand_batch([{"mode": "cidr"}])


def test_expand_batch_rejects_oversized_network():
    """/8 这种必须挡掉：批量扫描最容易把整个带外网打满。"""
    with pytest.raises(ValueError, match="网段过大"):
        scanner.expand_batch([{"mode": "cidr", "cidr": "10.0.0.0/8"}])


def test_expand_batch_total_limit():
    """多个目标合计超上限时也要挡（单个都不超、合起来超的情况）。"""
    specs = [{"mode": "range", "start": f"10.1.{i}.1", "end": f"10.1.{i}.200"}
             for i in range(3)]
    with pytest.raises(ValueError, match="批量目标合计"):
        scanner.expand_batch(specs, limit=400)


# ------------------------- 目标输入归一化（粘贴网址） -------------------------

@pytest.mark.parametrize("text,expected", [
    ("https://192.168.10.44/", "192.168.10.44"),
    ("http://192.168.10.44", "192.168.10.44"),
    ("HTTPS://192.168.10.44/redfish/v1/", "192.168.10.44"),
    ("192.168.10.44:443/", "192.168.10.44"),
    ("  192.168.10.44  ", "192.168.10.44"),
    ("192.168.10.0/24", "192.168.10.0/24"),
    ("https://192.168.10.0/24", "192.168.10.0/24"),
    ("https://", ""),
    (None, ""),
])
def test_normalize_target_text(text, expected):
    """从浏览器地址栏粘来的 BMC 网址要能当成扫描目标（CIDR 前缀不能被当成路径剥掉）。"""
    assert scanner.normalize_target_text(text) == expected


def test_expand_batch_accepts_bmc_url():
    """粘 https://192.168.10.44/ 进去必须展开成单台主机，而不是整批报错。"""
    assert scanner.expand_batch([{"mode": "cidr", "cidr": "https://192.168.10.44/"}]) \
        == ["192.168.10.44"]
    assert scanner.expand_batch(
        [{"mode": "range", "start": "https://192.168.10.44/", "end": "http://192.168.10.44"}]
    ) == ["192.168.10.44"]


def test_expand_targets_bad_target_message_is_actionable():
    """解析不了的目标要提示怎么填，而不是丢一句 ipaddress 的英文报错。"""
    with pytest.raises(ValueError, match="无法解析扫描目标"):
        scanner.expand_batch([{"mode": "cidr", "cidr": "不是地址"}])


# ------------------------------- 库存摘要归一 -------------------------------

def test_summarize_inventory_compacts_full_payload():
    inv = {
        "cpu": {"count": 2, "model": "Intel Xeon Gold 6248R",
                "total_cores": 48, "total_threads": 96},
        "memory": {"total_gb": 256, "dimm_count": 8},
        "disks": [{"name": "Disk0", "capacity_gb": 480},
                  {"name": "Disk1", "capacity_gb": 960}],
        "nics": [{"name": "eth0"}, {"name": "eth1"}],
        "power_supplies": [{"model": "PSU1"}, {"model": "PSU2"}],
        "storage": [{"name": "RAID0"}],
        "sensors": [
            {"name": "CPU0 Temp", "status": "ok"},
            {"name": "Fan1", "status": "critical"},
            {"name": "PSU1 Status", "status": "ok"},
        ],
    }
    out = _summarize_inventory(inv)
    assert out["cpu_count"] == 2
    assert out["cpu_model"] == "Intel Xeon Gold 6248R"
    assert out["memory_gb"] == 256
    assert out["dimm_count"] == 8
    assert out["disk_count"] == 2
    assert out["disk_total_gb"] == 1440.0
    assert out["nic_count"] == 2
    assert out["psu_count"] == 2
    assert out["raid_controllers"] == 1


def test_sensor_summary_lists_only_abnormal():
    out = deep._sensor_summary({"sensors": [
        {"name": "CPU0 Temp", "status": "ok"},
        {"name": "Fan1", "status": "critical"},
        {"name": "Inlet Temp", "status": "warning"},
    ]})
    assert out["total"] == 3
    assert out["abnormal"] == 2
    assert {i["name"] for i in out["abnormal_items"]} == {"Fan1", "Inlet Temp"}


def test_summarize_inventory_tolerates_empty():
    assert _summarize_inventory({}) == {}
    assert _summarize_inventory(None) == {}
    assert deep._sensor_summary({}) == {}


# ------------------------------- deep_probe -------------------------------

class _FakeAdapter:
    """按脚本返回结果的假适配器，用来验证自动登录与摘要抓取。"""

    def __init__(self, record, password="", *, info=None, power=None,
                 inventory=None, auth_error=False, connect_error=False):
        self.record = record
        self.password = password
        self.username = record.get("username", "")
        self._info = info or {}
        self._power = power if power is not None else "On"
        self._inventory = inventory or {}
        self._auth_error = auth_error
        self._connect_error = connect_error
        self.connected = False

    async def __aenter__(self):
        if self._connect_error:
            raise ConnectionError("boom")
        self.connected = True
        return self

    async def __aexit__(self, *exc):
        self.connected = False
        return False

    async def connect(self):
        return None

    async def close(self):
        return None

    async def get_info(self):
        if self._auth_error:
            from xibmc.adapters.redfish import AuthError
            raise AuthError("bad credentials")
        return self._info

    async def get_power(self):
        return self._power

    async def get_inventory(self):
        if not self.connected:
            raise RuntimeError("adapter 未 connect")
        return self._inventory


def _patch_build(monkeypatch, adapters):
    """按调用顺序返回 adapters 列表里的假适配器。"""
    calls = {"n": 0}

    def fake_build(record, password=""):
        idx = min(calls["n"], len(adapters) - 1)
        calls["n"] += 1
        return adapters[idx](record, password)

    # deep_probe 里是函数级 `from ..registry import build`，所以打桩要打在
    # registry 模块本身（函数执行时才解析名字）
    monkeypatch.setattr("xibmc.registry.build", fake_build)


def test_deep_probe_logs_in_with_default_creds(monkeypatch):
    """第一组候选凭据即成功：记录用户名、抓状态与配置摘要。"""
    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("Administrator", "Admin@9000")])
    monkeypatch.setattr(deep.credentials, "remember", lambda *a, **k: None)
    _patch_build(monkeypatch, [lambda rec, pw: _FakeAdapter(
        rec, pw,
        info={"model": "2288H V5", "serial": "SN123", "manufacturer": "华为",
              "bios_version": "0.30"},
        power="On",
        inventory={"cpu": {"count": 2, "model": "Intel 6248R"},
                   "memory": {"total_gb": 128},
                   "disks": [{"capacity_gb": 480}],
                   "nics": [{"name": "eth0"}]},
    )])
    out = asyncio.run(deep.deep_probe("192.168.1.10", "huawei", 443))
    assert out["login"]["ok"] is True
    assert out["login"]["username"] == "Administrator"
    assert out["status"]["power_state"] == "On"
    assert out["config"]["model"] == "2288H V5"
    assert out["config"]["serial"] == "SN123"
    assert out["config"]["bios_version"] == "0.30"
    assert out["config"]["memory_gb"] == 128
    assert out["config"]["disk_count"] == 1


def test_deep_probe_falls_back_to_next_credential(monkeypatch):
    """第一组凭据认证失败时自动换下一组（浪潮老版本返回 500/401 形态各异）。"""
    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("admin", "admin"), ("Administrator", "Admin@9000")])
    monkeypatch.setattr(deep.credentials, "remember", lambda *a, **k: None)
    _patch_build(monkeypatch, [
        lambda rec, pw: _FakeAdapter(rec, pw, auth_error=True),
        lambda rec, pw: _FakeAdapter(rec, pw, info={"model": "NF5280M5",
                                                    "serial": "SN999"},
                                     power="Off"),
    ])
    out = asyncio.run(deep.deep_probe("192.168.1.20", "inspur", 443))
    assert out["login"]["ok"] is True
    assert out["login"]["username"] == "Administrator"
    assert out["config"]["serial"] == "SN999"


def test_deep_probe_reports_failure_without_raising(monkeypatch):
    """全部凭据失败：不抛异常，设备仍要出现在扫描结果里（login.ok=False + 原因）。"""
    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("admin", "admin")])
    _patch_build(monkeypatch, [lambda rec, pw: _FakeAdapter(rec, pw, auth_error=True)])
    out = asyncio.run(deep.deep_probe("192.168.1.30", "inspur", 443))
    assert out["login"]["ok"] is False
    assert out["login"]["username"] == ""
    assert "默认凭据均未通过" in out["login"]["error"]
    assert out["status"] == {} and out["config"] == {}


def test_deep_probe_no_credentials_configured(monkeypatch):
    """厂商没配默认凭据时给可读原因，不抛异常。"""
    monkeypatch.setattr(deep.credentials, "candidates_for_host", lambda host, vendor: [])
    out = asyncio.run(deep.deep_probe("192.168.1.40", "generic", 443))
    assert out["login"]["ok"] is False
    assert "未配置默认凭据" in out["login"]["error"]


def test_deep_probe_connect_error_stops_retrying(monkeypatch):
    """连接层失败（超时/SSL）与凭据无关，直接记原因，不做无谓重试。"""
    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("a", "1"), ("b", "2")])
    _patch_build(monkeypatch, [lambda rec, pw: _FakeAdapter(rec, pw, connect_error=True)])
    out = asyncio.run(deep.deep_probe("192.168.1.50", "inspur", 443))
    assert out["login"]["ok"] is False
    assert "ConnectError" in out["login"]["error"] or "ConnectionError" in out["login"]["error"]


def test_deep_probe_inventory_failure_is_not_fatal(monkeypatch):
    """库存读取失败只丢摘要，不影响登录成功与状态。"""
    class _NoInv(_FakeAdapter):
        async def get_inventory(self):
            raise RuntimeError("not supported")

    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("admin", "admin")])
    monkeypatch.setattr(deep.credentials, "remember", lambda *a, **k: None)
    _patch_build(monkeypatch, [lambda rec, pw: _NoInv(rec, pw,
                                                      info={"model": "X", "serial": "Y"},
                                                      power="On")])
    out = asyncio.run(deep.deep_probe("192.168.1.60", "inspur", 443))
    assert out["login"]["ok"] is True
    assert out["config"]["serial"] == "Y"
    assert "cpu_count" not in out["config"]


def test_deep_probe_timeout_returns_partial_result(monkeypatch):
    """单台设备无响应时必须按总预算退出，不能无限占用采集并发。"""
    class _SlowAdapter(_FakeAdapter):
        async def get_info(self):
            await asyncio.sleep(1)
            return {}

    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("admin", "admin")])
    _patch_build(monkeypatch, [lambda rec, pw: _SlowAdapter(rec, pw)])
    out = asyncio.run(deep.deep_probe("192.168.1.61", "inspur", 443, timeout=0.01))
    assert out["login"]["ok"] is False
    assert "采集超时" in out["login"]["error"]
    assert out["status"] == {}


def test_deep_probe_can_skip_inventory(monkeypatch):
    """快速扫描只采状态和型号，不触发完整硬件库存读取。"""
    class _NoInventory(_FakeAdapter):
        async def get_inventory(self):
            raise AssertionError("快速扫描不应读取完整库存")

    monkeypatch.setattr(deep.credentials, "candidates_for_host",
                        lambda host, vendor: [("admin", "admin")])
    monkeypatch.setattr(deep.credentials, "remember", lambda *a, **k: None)
    _patch_build(monkeypatch, [lambda rec, pw: _NoInventory(
        rec, pw, info={"model": "X", "serial": "Y"}, power="On",
    )])
    out = asyncio.run(deep.deep_probe(
        "192.168.1.62", "inspur", 443, collect_inventory=False,
    ))
    assert out["login"]["ok"] is True
    assert out["config"]["serial"] == "Y"


# ------------------------------- probe_hosts / scan_batch -------------------------------

class _FakeFingerprint:
    """替代 probe_redfish / identify_vendor_with_creds 的桩。"""


@pytest.fixture
def stub_probe(monkeypatch):
    """把 TCP/指纹/深度探测全部打桩，只验证结果组装逻辑。"""
    state = {"tcp": {}, "fp": {}, "deep": {}, "ident": {}}

    async def fake_tcp(host, port, timeout):
        return host in state["tcp"] and port in state["tcp"][host]

    async def fake_fp(host, timeout, client=None):
        return state["fp"].get(host)

    async def fake_ident(host, timeout, creds, port=443):
        return state["ident"].get(host)

    async def fake_deep(host, vendor, port, timeout=8.0, collect_inventory=False):
        return state["deep"].get(host, {})

    monkeypatch.setattr(scanner, "_tcp_open", fake_tcp)
    monkeypatch.setattr(scanner, "probe_redfish", fake_fp)
    monkeypatch.setattr(scanner, "identify_vendor_with_creds", fake_ident)
    monkeypatch.setattr(scanner, "deep_probe", fake_deep)
    monkeypatch.setattr(scanner.credentials, "candidate_creds",
                        lambda vendor: [("admin", "admin")])
    return state


def test_probe_hosts_deep_attaches_login_status_config(stub_probe):
    stub_probe["tcp"] = {"10.0.0.5": [443]}
    stub_probe["fp"] = {"10.0.0.5": {"vendor": "inspur", "port": 443,
                                     "product": "NF5280M5"}}
    stub_probe["deep"] = {"10.0.0.5": {
        "login": {"ok": True, "username": "admin", "vendor": "inspur"},
        "status": {"power_state": "On", "health": "OK"},
        "config": {"model": "NF5280M5", "serial": "SN1"},
    }}
    out = asyncio.run(scanner.probe_hosts(["10.0.0.5"], deep=True))
    assert len(out) == 1
    host = out[0]
    assert host["login_ok"] is True
    assert host["login"]["username"] == "admin"
    assert host["status"]["power_state"] == "On"
    assert host["config"]["serial"] == "SN1"


def test_probe_hosts_deep_failure_keeps_device(stub_probe):
    """深度探测失败（设备离线/凭据不对）不能把设备从结果里抹掉。"""
    stub_probe["tcp"] = {"10.0.0.6": [443]}
    stub_probe["fp"] = {"10.0.0.6": {"vendor": "generic", "port": 443}}
    stub_probe["deep"] = {"10.0.0.6": {"login": {"ok": False, "error": "ConnectError"}}}
    out = asyncio.run(scanner.probe_hosts(["10.0.0.6"], deep=True))
    assert len(out) == 1
    assert out[0]["login_ok"] is False
    assert out[0]["vendor"] == "generic"


def test_probe_hosts_without_deep_has_no_login_key(stub_probe):
    stub_probe["tcp"] = {"10.0.0.7": [443]}
    stub_probe["fp"] = {"10.0.0.7": {"vendor": "huawei", "port": 443}}
    out = asyncio.run(scanner.probe_hosts(["10.0.0.7"], deep=False))
    assert len(out) == 1
    assert "login" not in out[0]


def test_probe_hosts_drops_non_bmc(stub_probe):
    """端口开放但指纹不是 Redfish：照旧丢弃（避免路由器/摄像头混进来）。"""
    stub_probe["tcp"] = {"10.0.0.8": [443], "10.0.0.9": [443]}
    stub_probe["fp"] = {"10.0.0.8": {"vendor": "huawei", "port": 443}}
    out = asyncio.run(scanner.probe_hosts(["10.0.0.8", "10.0.0.9"], deep=True))
    assert [h["host"] for h in out] == ["10.0.0.8"]


def test_probe_hosts_resolves_generic_vendor_via_creds(stub_probe):
    """指纹认不出厂商时，用默认凭据登录补充识别（老版本浪潮靠这个）。"""
    stub_probe["tcp"] = {"10.0.0.10": [443]}
    stub_probe["fp"] = {"10.0.0.10": {"vendor": "generic", "port": 443}}
    stub_probe["ident"] = {"10.0.0.10": {"vendor": "inspur", "username": "admin",
                                         "model": "NF5280M5", "serial": "SN2"}}
    stub_probe["deep"] = {"10.0.0.10": {"login": {"ok": True, "username": "admin"},
                                        "status": {}, "config": {}}}
    out = asyncio.run(scanner.probe_hosts(["10.0.0.10"], deep=True))
    assert out[0]["vendor"] == "inspur"
    assert out[0]["cred_hint"]["serial"] == "SN2"


def test_deep_probe_does_not_block_host_discovery(monkeypatch, stub_probe):
    """即使采集并发只有 1，慢 BMC 也不能阻止后续主机完成端口探测。"""
    second_probed = asyncio.Event()

    async def fake_tcp(host, port, timeout):
        if host == "10.0.0.20":
            second_probed.set()
            return False
        return True

    async def slow_deep(host, vendor, port, timeout=8.0, collect_inventory=False):
        await asyncio.wait_for(second_probed.wait(), timeout=0.5)
        return {"login": {"ok": True}}

    monkeypatch.setattr(scanner.config, "SCAN_CONCURRENCY", 1)
    monkeypatch.setattr(scanner.config, "SCAN_DEEP_CONCURRENCY", 1)
    monkeypatch.setattr(scanner, "_tcp_open", fake_tcp)
    monkeypatch.setattr(scanner, "deep_probe", slow_deep)
    stub_probe["tcp"] = {"10.0.0.19": [443], "10.0.0.20": []}
    stub_probe["fp"] = {"10.0.0.19": {"vendor": "huawei", "port": 443}}
    out = asyncio.run(scanner.probe_hosts(["10.0.0.19", "10.0.0.20"], deep=True))
    assert [host["host"] for host in out] == ["10.0.0.19"]


# ------------------------------- API -------------------------------

def test_scan_batch_api_shape(monkeypatch, stub_probe):
    """接口层：返回 count / hosts / login_ok，且每台带 suggested 入库建议。"""
    from fastapi.testclient import TestClient

    from xibmc import storage
    from xibmc.api.app import create_app

    db = Path(__file__).resolve().parent / ".tmp-batch-scan.db"
    old = storage.DB_PATH
    storage.DB_PATH = db
    storage.init_db()
    try:
        stub_probe["tcp"] = {"10.0.0.5": [443]}
        stub_probe["fp"] = {"10.0.0.5": {"vendor": "inspur", "port": 443,
                                         "product": "NF5280M5"}}
        stub_probe["deep"] = {"10.0.0.5": {
            "login": {"ok": True, "username": "admin", "vendor": "inspur"},
            "status": {"power_state": "On"},
            "config": {"model": "NF5280M5", "serial": "SN1"},
        }}
        client = TestClient(create_app())
        res = client.post("/api/discovery/scan-batch", json={
            "targets": [{"mode": "range", "start": "10.0.0.5", "end": "10.0.0.5"}],
            "timeout": 0.5,
        })
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["count"] == 1
        assert body["login_ok"] == 1
        assert body["collect_inventory"] is False
        assert body["elapsed_seconds"] >= 0
        host = body["hosts"][0]
        assert host["suggested"]["vendor"] == "inspur"
        assert host["suggested"]["username"] == "admin"
        assert host["suggested"]["model"] == "NF5280M5"
        assert host["suggested"]["serial"] == "SN1"
        assert host["login_ok"] is True
    finally:
        storage.DB_PATH = old
        if db.exists():
            db.unlink()


def test_scan_batch_api_rejects_bad_target(monkeypatch, stub_probe):
    from fastapi.testclient import TestClient

    from xibmc import storage
    from xibmc.api.app import create_app

    db = Path(__file__).resolve().parent / ".tmp-batch-scan.db"
    old = storage.DB_PATH
    storage.DB_PATH = db
    storage.init_db()
    try:
        client = TestClient(create_app())
        res = client.post("/api/discovery/scan-batch", json={"targets": []})
        assert res.status_code == 400
        assert "没有可扫描的目标" in res.json()["detail"]
    finally:
        storage.DB_PATH = old
        if db.exists():
            db.unlink()
