"""扫描范围与在线判定的回归测试。

覆盖三件事：

1. 扫描默认范围 = 监听网卡所在 /24（ProxyDHCP 模式下客户端 IP 由网络中
   原有 DHCP 发放，不在我方地址池内——只扫池子永远扫不到已引导的机器）；
2. ICMP 优先的探测顺序：initramfs 阶段的 PXE 客户端不监听 TCP 端口，
   纯 TCP 探测扫不到它；ICMP 不可用（非管理员）时自动退回 TCP；
3. DHCP 观测带 TTL：ProxyDHCP 不发放租约，"在线"以最近一次观测为准，
   否则观测到的客户端在监控面永远显示离线。
"""

import sys
import time
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.api.routes import local_pxe                        # noqa: E402
from xibmc.pxe_local import dhcp                              # noqa: E402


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


class _ManagerStub:
    """最小 manager 桩：只提供 scan 回写要用的 lease。"""

    def __init__(self, lease) -> None:
        self.lease = lease


# ------------------------- 扫描范围 -------------------------

class TestSubnetRange:
    def test_nic_subnet(self):
        assert local_pxe._subnet_range("192.168.142.1") == ("192.168.142.1",
                                                           "192.168.142.254")

    def test_other_subnet(self):
        assert local_pxe._subnet_range("10.1.0.2") == ("10.1.0.1", "10.1.0.254")

    def test_invalid_ip(self):
        assert local_pxe._subnet_range("") == ("", "")
        assert local_pxe._subnet_range("not-an-ip") == ("", "")


class TestScanDefaults:
    def test_default_range_covers_nic_subnet(self, client, monkeypatch):
        """不传 start/end 时扫描监听网卡所在 /24，覆盖 VMnet 客户端地址。"""
        monkeypatch.setattr(pxe_cfg := local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1",
                                     "pool_start": "192.168.142.200",
                                     "pool_end": "192.168.142.250"})
        # 探测全部打桩：只关心范围计算，不真发包
        monkeypatch.setattr(local_pxe, "_icmp_ping", lambda ip: False)
        monkeypatch.setattr(local_pxe, "_port_serves_app", lambda ip, port: False)
        resp = client.post("/api/pxe-local/clients/scan", json={})
        assert resp.status_code == 200
        body = resp.json()
        assert body["range"] == "192.168.142.1 - 192.168.142.254"
        assert body["scanned"] == 254
        assert body["alive"] == []

    def test_explicit_range_still_honored(self, client, monkeypatch):
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_icmp_ping", lambda ip: ip.endswith(".186"))
        monkeypatch.setattr(local_pxe, "_port_serves_app", lambda ip, port: False)
        resp = client.post("/api/pxe-local/clients/scan",
                           json={"start": "192.168.142.180",
                                 "end": "192.168.142.190"})
        body = resp.json()
        assert body["range"] == "192.168.142.180 - 192.168.142.190"
        assert [a["ip"] for a in body["alive"]] == ["192.168.142.186"]
        assert body["alive"][0]["via"] == "icmp"

    def test_icmp_hit_skips_tcp_probe(self, client, monkeypatch):
        """ICMP 命中后不再做 TCP 探测（initramfs 客户端没有任何端口）。"""
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_icmp_supported", lambda: True)
        monkeypatch.setattr(local_pxe, "_icmp_ping", lambda ip: True)
        called = []
        monkeypatch.setattr(local_pxe, "_port_serves_app",
                            lambda ip, port: called.append(port) or False)
        resp = client.post("/api/pxe-local/clients/scan",
                           json={"start": "192.168.142.186",
                                 "end": "192.168.142.186"})
        assert resp.json()["alive"][0]["via"] == "icmp"
        assert called == []                       # TCP 探测一次都没调用

    def test_tcp_fallback_when_icmp_unavailable(self, client, monkeypatch):
        """ICMP 套接字不可用（非管理员）时退回 TCP 端口探测。"""
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_icmp_supported", lambda: False)
        monkeypatch.setattr(local_pxe, "_port_serves_app",
                            lambda ip, port: port == 623)
        resp = client.post("/api/pxe-local/clients/scan",
                           json={"start": "192.168.142.186",
                                 "end": "192.168.142.186"})
        body = resp.json()
        assert body["alive"][0]["ports"] == [623]
        assert body["alive"][0]["via"] == "tcp"

    def test_icmp_available_but_silent_skips_tcp(self, client, monkeypatch):
        """ICMP 可用但主机不应答 → 判离线，不再逐个试 TCP 端口。

        一个 /24 多数是空地址，每个再试 6 个端口会把扫描拖到几十秒。
        """
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_icmp_supported", lambda: True)
        monkeypatch.setattr(local_pxe, "_icmp_ping", lambda ip: False)
        called = []
        monkeypatch.setattr(local_pxe, "_port_serves_app",
                            lambda ip, port: called.append(port) or False)
        resp = client.post("/api/pxe-local/clients/scan",
                           json={"start": "192.168.142.190",
                                 "end": "192.168.142.195"})
        assert resp.json()["alive"] == []
        assert called == []

    def test_scan_marks_unknown_ip(self, client, monkeypatch):
        """扫到但租约里没有的 IP 记入 unknown（在线但没来引导过）。"""
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_icmp_ping", lambda ip: True)
        monkeypatch.setattr(local_pxe, "_port_serves_app", lambda ip, port: False)
        resp = client.post("/api/pxe-local/clients/scan",
                           json={"start": "192.168.142.186",
                                 "end": "192.168.142.186"})
        assert resp.json()["unknown"] == ["192.168.142.186"]

    def test_scan_writes_back_lease_ip(self, client, monkeypatch):
        """扫描按 ARP 拿到的 IP 要回写租约表。

        ProxyDHCP 模式下客户端首包 ciaddr=0.0.0.0，租约行的 IP 一直是
        空的——监控面显示 0.0.0.0。回写后数据源里就是真实 IP。
        """
        from xibmc.pxe_local import dhcp as dhcp_mod
        lease = dhcp_mod.LeaseStore(pool_start="192.168.142.200",
                                    pool_end="192.168.142.250",
                                    subnet_mask="255.255.255.0",
                                    lease_seconds=60,
                                    persist=lambda payload: None)
        # 模拟 DHCP 观测到的首包：有 MAC、IP 是 0.0.0.0、arch 已认出
        lease.note_client("00:0c:29:48:f4:56", "0.0.0.0", "", "bios")
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(lease))
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_icmp_supported", lambda: True)
        monkeypatch.setattr(local_pxe, "_icmp_ping", lambda ip: True)
        monkeypatch.setattr(local_pxe, "_arp_lookup",
                            lambda ip: "00:0c:29:48:f4:56")

        resp = client.post("/api/pxe-local/clients/scan",
                           json={"start": "192.168.142.186",
                                 "end": "192.168.142.186"})
        assert resp.status_code == 200

        row = [r for r in lease.snapshot()
               if r["mac"] == "00:0c:29:48:f4:56"][0]
        assert row["ip"] == "192.168.142.186"      # 回写了真实 IP
        assert row["arch"] == "bios"               # 空值没有覆盖已认出的 arch

    def test_scan_writeback_skips_unknown_mac(self, client, monkeypatch):
        """ARP 反查不到 MAC 的地址不回写（没有主键可写）。"""
        from xibmc.pxe_local import dhcp as dhcp_mod
        lease = dhcp_mod.LeaseStore(pool_start="192.168.142.200",
                                    pool_end="192.168.142.250",
                                    subnet_mask="255.255.255.0",
                                    lease_seconds=60,
                                    persist=lambda payload: None)
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(lease))
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_icmp_supported", lambda: True)
        monkeypatch.setattr(local_pxe, "_icmp_ping", lambda ip: True)
        monkeypatch.setattr(local_pxe, "_arp_lookup", lambda ip: "")

        resp = client.post("/api/pxe-local/clients/scan",
                           json={"start": "192.168.142.186",
                                 "end": "192.168.142.186"})
        assert resp.status_code == 200
        assert lease.snapshot() == []              # 没造出无主租约


# ------------------------- 客户端 IP 学习（取菜单时回写） -------------------------

class TestLearnClientIp:
    """客户端拿到地址后第一次取菜单，就要把真实 IP 写进租约/注册表。

    ProxyDHCP 模式下 DHCP 首包 ciaddr=0.0.0.0，不靠这一步学习的话，
    监控面永远显示 0.0.0.0（且要等用户手动扫描才补得上）。
    """

    def _lease(self):
        from xibmc.pxe_local import dhcp as dhcp_mod
        return dhcp_mod.LeaseStore(pool_start="192.168.142.200",
                                   pool_end="192.168.142.250",
                                   subnet_mask="255.255.255.0",
                                   lease_seconds=60,
                                   persist=lambda payload: None)

    def test_learns_ip_from_arp(self, client, monkeypatch):
        from xibmc.pxe_local import dhcp as dhcp_mod
        lease = self._lease()
        # DHCP 观测首包：有 MAC、IP 是 0.0.0.0
        lease.note_client("00:0c:29:48:f4:56", "0.0.0.0", "", "bios")
        storage.upsert_pxe_client("00:0c:29:48:f4:56",
                                  {"ip_address": "0.0.0.0"})
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(lease))
        monkeypatch.setattr(local_pxe, "_arp_lookup",
                            lambda ip: "00:0c:29:48:f4:56")

        local_pxe._learn_client_ip("192.168.142.186")

        row = [r for r in lease.snapshot()
               if r["mac"] == "00:0c:29:48:f4:56"][0]
        assert row["ip"] == "192.168.142.186"        # 租约表回写
        assert row["arch"] == "bios"                 # 空值没覆盖 arch
        reg = storage.get_pxe_client_by_mac("00:0c:29:48:f4:56")
        assert reg["ip_address"] == "192.168.142.186"  # 注册表同步

    def test_no_arp_entry_is_noop(self, client, monkeypatch):
        """ARP 查不到 MAC（没打过交道的 IP）时什么都不写。"""
        from xibmc.pxe_local import dhcp as dhcp_mod
        lease = self._lease()
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(lease))
        monkeypatch.setattr(local_pxe, "_arp_lookup", lambda ip: "")
        local_pxe._learn_client_ip("192.168.142.199")
        assert lease.snapshot() == []

    def test_localhost_ignored(self, client, monkeypatch):
        """本机/占位地址不触发学习。"""
        from xibmc.pxe_local import dhcp as dhcp_mod
        lease = self._lease()
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(lease))
        monkeypatch.setattr(local_pxe, "_arp_lookup",
                            lambda ip: "00:0c:29:48:f4:56")
        for ip in ("127.0.0.1", "0.0.0.0", ""):
            local_pxe._learn_client_ip(ip)
        assert lease.snapshot() == []

    def test_unknown_mac_not_registered(self, client, monkeypatch):
        """ARP 能查到 MAC 但注册表里没有这台机器：只写租约，不建注册条目。"""
        from xibmc.pxe_local import dhcp as dhcp_mod
        lease = self._lease()
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(lease))
        monkeypatch.setattr(local_pxe, "_arp_lookup",
                            lambda ip: "aa:bb:cc:dd:ee:99")
        local_pxe._learn_client_ip("192.168.142.186")
        rows = lease.snapshot()
        assert len(rows) == 1 and rows[0]["ip"] == "192.168.142.186"
        assert storage.get_pxe_client_by_mac("aa:bb:cc:dd:ee:99") is None

    def test_host_own_ip_ignored(self, client, monkeypatch):
        """本机地址（nic_ip）不学习：别把主机写成客户端租约。"""
        from xibmc.pxe_local import dhcp as dhcp_mod
        lease = self._lease()
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(lease))
        monkeypatch.setattr(local_pxe.pxe_local, "get_config",
                            lambda: {"nic_ip": "192.168.142.1"})
        monkeypatch.setattr(local_pxe, "_arp_lookup",
                            lambda ip: "00:0c:29:48:f4:56")
        local_pxe._learn_client_ip("192.168.142.1")
        assert lease.snapshot() == []

class TestObserveTTL:
    def _lease(self):
        return dhcp.LeaseStore(pool_start="10.0.0.1", pool_end="10.0.0.10",
                               subnet_mask="255.255.255.0", lease_seconds=60,
                               persist=lambda payload: None)

    def test_observed_client_is_online(self):
        """观测即在线：租约带未来过期时间，监控面据此显示"在网"。"""
        lease = self._lease()
        lease.note_client("aa:bb:cc:dd:ee:01", "10.0.0.5", "vm", "bios")
        row = [r for r in lease.snapshot() if r["mac"] == "aa:bb:cc:dd:ee:01"][0]
        assert row["expires"] > time.time()
        assert row["expired"] is False

    def test_ttl_refreshes_on_repeat(self):
        """重复观测刷新过期时间（安装过程中的租约续订不会掉线）。"""
        lease = self._lease()
        lease.note_client("aa:bb:cc:dd:ee:01", "10.0.0.5", "vm", "bios")
        first = [r for r in lease.snapshot()
                 if r["mac"] == "aa:bb:cc:dd:ee:01"][0]["expires"]
        time.sleep(1.1)          # 快照的 expires 是 int 秒，至少跨 1 秒
        lease.note_client("aa:bb:cc:dd:ee:01", "10.0.0.5", "vm", "bios")
        second = [r for r in lease.snapshot()
                  if r["mac"] == "aa:bb:cc:dd:ee:01"][0]["expires"]
        assert second > first

    def test_ttl_expires(self):
        """超过 TTL 没再出现 → 离线。"""
        lease = self._lease()
        lease.note_client("aa:bb:cc:dd:ee:01", "10.0.0.5", "vm", "bios")
        # 直接把租约时间拨到过去，模拟“很久没出现过”
        with lease._lock:
            lease._leases["aa:bb:cc:dd:ee:01"]["expires"] = time.time() - 1
        row = [r for r in lease.snapshot() if r["mac"] == "aa:bb:cc:dd:ee:01"][0]
        assert row["expired"] is True
