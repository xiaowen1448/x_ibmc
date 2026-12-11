"""本机网卡枚举的 PXE 联动推导回归测试。

PXE 服务配置页选了监听网卡后，要按这个网卡所在的网段带出子网掩码、
地址池与网关——否则换网段就得手填四个字段，填错的表现是"DHCP 阶段成功
但客户端拿不到地址/网关"。

这里只测纯函数与解析逻辑，不起 socket、不跑 netsh（外部命令的解析用
样例输出覆盖）。
"""

import ipaddress
import io
import socket
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.discovery import nics  # noqa: E402

NETSH_ROUTE_SAMPLE = """
发布    类型     跃点数  前缀                     Idx  网关/接口名称
------- -------- ------  ----------------------- ---  ------------------------
否       手动       100  0.0.0.0/0                  27  192.168.10.1
否       手动       100  0.0.0.0/0                  14  198.18.0.2
否       系统       256  127.0.0.0/8                 1  Loopback Pseudo-Interface 1
否       系统       256  169.254.0.0/16             10  以太网 5
"""

NETSH_IFACES_SAMPLE = """
Idx     Met         MTU          状态                名称
---  ----------  ----------  ------------  ---------------------------
  1          75  4294967295  connected     Loopback Pseudo-Interface 1
 27         100        1500  connected     WLAN
 14           0        1500  connected     Mihomo
"""

PROC_ROUTE_SAMPLE = """Iface	Destination	Gateway 	Flags	RefCnt	Use	Metric	Mask		MTU	Window	IRTT
eth0	00000000	0101A8C0	0003	0	0	0	00000000	0	0	0
eth0	0001A8C0	00000000	0001	0	0	0	00FFFFFF	0	0	0
wlan0	00000000	0100A8C0	0003	0	0	0	00000000	0	0	0
"""


# ------------------------- 地址池推导 -------------------------

def test_slash24_gets_classic_pool():
    net = ipaddress.ip_network("192.168.1.55/24", strict=False)
    assert nics.suggest_pool(net, "192.168.1.55") == ("192.168.1.200", "192.168.1.250")


def test_slash16_pool_stays_in_the_same_octet():
    net = ipaddress.ip_network("10.0.0.7/16", strict=False)
    assert nics.suggest_pool(net, "10.0.0.7") == ("10.0.0.200", "10.0.0.250")


def test_slash23_pool_stays_in_the_same_octet():
    net = ipaddress.ip_network("10.1.2.3/23", strict=False)
    start, end = nics.suggest_pool(net, "10.1.2.3")
    assert start == "10.1.2.200" and end == "10.1.2.250"


def test_small_subnet_uses_upper_half():
    """/29 放不下 200~250，改用上半段并避开网络/广播地址。"""
    net = ipaddress.ip_network("192.168.5.3/29", strict=False)
    start, end = nics.suggest_pool(net, "192.168.5.3")
    assert start == "192.168.5.4" and end == "192.168.5.6"


def test_pool_never_contains_the_nic_itself():
    """把自己圈进池子里会立刻撞车，必须整段避开。"""
    net = ipaddress.ip_network("192.168.1.0/24", strict=False)
    start, end = nics.suggest_pool(net, "192.168.1.210")
    lo = int(ipaddress.ip_address(start))
    hi = int(ipaddress.ip_address(end))
    own = int(ipaddress.ip_address("192.168.1.210"))
    assert not (lo <= own <= hi)
    assert lo > int(net.network_address) and hi < int(net.broadcast_address)


def test_pool_never_crosses_subnet_boundary():
    """推导结果必须落在监听网卡自己的网段内。"""
    for cidr, own in [("192.168.1.55/24", "192.168.1.55"),
                      ("192.168.5.3/29", "192.168.5.3"),
                      ("10.0.0.7/16", "10.0.0.7"),
                      ("172.16.9.8/30", "172.16.9.9")]:
        net = ipaddress.ip_network(cidr, strict=False)
        start, end = nics.suggest_pool(net, own)
        assert ipaddress.ip_address(start) in net, f"{cidr} 起点越界"
        assert ipaddress.ip_address(end) in net, f"{cidr} 终点越界"
        assert int(ipaddress.ip_address(start)) <= int(ipaddress.ip_address(end))


def test_local_nics_items_carry_pxe_fields(monkeypatch):
    """local_nics() 必须带出掩码/网关/地址池，前端才能联动。"""
    import psutil

    monkeypatch.setattr(nics, "default_gateways", lambda: {"WLAN": "192.168.10.1"})

    class _Addr:
        family = socket.AF_INET
        address = "192.168.10.178"
        netmask = "255.255.255.0"

    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"WLAN": [_Addr()]})
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {"WLAN": None})

    items = nics.local_nics()
    assert len(items) == 1
    item = items[0]
    assert item["ip"] == "192.168.10.178"
    assert item["netmask"] == "255.255.255.0"
    assert item["gateway"] == "192.168.10.1"
    assert item["pool_start"] == "192.168.10.200"
    assert item["pool_end"] == "192.168.10.250"


# ------------------------- 网关探测解析 -------------------------

def test_netsh_route_parsing(monkeypatch):
    """netsh 输出按列位置解析（中文系统表头是本地化的，列顺序不变）。"""
    monkeypatch.setattr(nics, "_run_capture", lambda cmd: (
        NETSH_IFACES_SAMPLE if "interfaces" in cmd else NETSH_ROUTE_SAMPLE))
    got = nics._gateways_windows()
    assert got == {"WLAN": "192.168.10.1", "Mihomo": "198.18.0.2"}


def test_netsh_failure_yields_empty(monkeypatch):
    monkeypatch.setattr(nics, "_run_capture", lambda cmd: "")
    assert nics._gateways_windows() == {}


def test_proc_net_route_parsing(monkeypatch):
    """/proc/net/route 的网关字段是小端十六进制。"""
    monkeypatch.setattr(nics, "open", lambda *a, **k: io.StringIO(PROC_ROUTE_SAMPLE),
                        raising=False)
    got = nics._gateways_linux()
    assert got == {"eth0": "192.168.1.1", "wlan0": "192.168.0.1"}


def test_gateway_cache_avoids_repeated_commands(monkeypatch):
    """5 秒内重复调用不重复跑外部命令。"""
    calls = []

    def fake_run(cmd):
        calls.append(cmd)
        return NETSH_IFACES_SAMPLE if "interfaces" in cmd else NETSH_ROUTE_SAMPLE

    monkeypatch.setattr(nics, "_run_capture", fake_run)
    monkeypatch.setattr(nics.os, "name", "nt", raising=False)
    nics._GATEWAY_CACHE.update({"at": 0.0, "data": {}})

    first = nics.default_gateways()
    second = nics.default_gateways()
    assert first == second == {"WLAN": "192.168.10.1", "Mihomo": "198.18.0.2"}
    assert len(calls) == 2, f"第二次命中缓存时不应再跑命令，实际跑了 {len(calls)} 次"
