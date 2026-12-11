"""联想服务器（Lenovo ThinkSystem）UEFI PXE 引导兼容性回归测试。

现场现象：VMware 虚拟机（Legacy BIOS，UNDI:002001）能 PXE 引导，
联想服务器（UEFI x64，UNDI:003001）不能——服务显示已启动、能收到
DISCOVER、replied 也在涨，但服务器永远停在 DHCP 阶段，
只以指数退避重发 DISCOVER，从不发 REQUEST。

根因与本文件的对应防护：

1. Option 43 原来带「子选项 6 = PXE_DISCOVERY_CONTROL，值 0x08」却没有
   附带子选项 8（PXE_BOOT_SERVERS）引导服务器列表。严格的 UEFI PXE 栈
   据此判定本服务器没有引导服务器，直接丢弃 OFFER。改为 ISC dhcpd 官方
   PXE 示例的最小载荷（子选项 1 = mtftp-ip = 0.0.0.0）。
2. 完整 DHCP 模式下会对发往其它 DHCP 服务器的 REQUEST 也回 ACK，
   客户端同时收到两份 yiaddr 不同的 ACK，按 RFC 2131 §4.3.2 作废重来。
3. ProxyDHCP 对没有地址的客户端把响应发去 0.0.0.0（来源地址），
   proxy 模式实际不可用。
4. 客户端没置广播位时按 RFC 2131 §4.1 应单播，原实现只广播。

全部用例不起真实 socket，只构造 / 解析报文。
"""

import socket
import struct
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local.dhcp import (          # noqa: E402
    MSG_ACK,
    MSG_NAK,
    MSG_OFFER,
    MSG_REQUEST,
    DHCPService,
    LeaseStore,
    opt43_payload,
    parse_options,
)

MAGIC = b"\x63\x82\x53\x63"
LENOVO_MAC = bytes.fromhex("10e18ec520a8")     # 现场真实 MAC
VMWARE_MAC = bytes.fromhex("000c2948f456")     # 现场真实 MAC
MENU_URL = "http://192.168.1.8:8787/pxe/menu.ipxe"


def make_request(mac: bytes, msg_type: int, arch: int = 7,
                 vendor: str = "PXEClient:Arch:00007:UNDI:003001",
                 flags: int = 0x8000, server_id: str = "",
                 ciaddr: str = "0.0.0.0") -> bytes:
    """构造一份 DHCP 请求报文。"""
    p = bytearray()
    p += bytes([1, 1, 6, 0])                       # op htype hlen hops
    p += b"\x11\x22\x33\x44"                       # xid
    p += b"\x00\x00" + struct.pack(">H", flags)    # secs flags
    p += socket.inet_aton(ciaddr)                  # ciaddr
    p += b"\x00" * 12                              # yiaddr siaddr giaddr
    p += mac + b"\x00" * 10                        # chaddr
    p += b"\x00" * 64 + b"\x00" * 128              # sname file
    p += MAGIC
    p += bytes([53, 1, msg_type])
    if arch is not None:
        p += bytes([93, 2]) + struct.pack(">H", arch)
    if vendor:
        p += bytes([60, len(vendor)]) + vendor.encode()
    if server_id:
        ip = socket.inet_aton(server_id)
        p += bytes([54, len(ip)]) + ip
    p += bytes([255])
    return bytes(p)


@pytest.fixture()
def dhcp_service():
    return DHCPService(
        bind_ip="192.168.1.8", port=67, mode="dhcp",
        boot_files={"efi64": "ipxe.efi", "bios": "undionly.kpxe"},
        ipxe_menu_url=MENU_URL, server_ip="192.168.1.8",
        router="192.168.1.1", dns_servers=["192.168.1.1"],
        subnet_mask="255.255.255.0",
        lease=LeaseStore("192.168.1.100", "192.168.1.200", "255.255.255.0"),
    )


@pytest.fixture()
def proxy_service():
    return DHCPService(
        bind_ip="192.168.1.8", port=4011, mode="proxy",
        boot_files={"efi64": "ipxe.efi", "bios": "undionly.kpxe"},
        ipxe_menu_url=MENU_URL, server_ip="192.168.1.8",
        subnet_mask="255.255.255.0",
    )


# ------------------------- 1. Option 43 载荷 -------------------------

def test_option43_defaults_to_off_like_dnsmasq():
    """默认不发 Option 43。

    dnsmasq 的 proxy-DHCP 默认不发 Option 43，只靠 siaddr + file +
    Option 66/67 表达引导服务器位置——这是联想 ThinkSystem 上验证可用的
    组合。实测发 Option 43 的两种已知写法（discovery-control 0x08、
    mtftp-ip 0.0.0.0）都会让联想的 UEFI PXE 栈丢弃 OFFER。
    """
    assert opt43_payload("off") == b""
    assert opt43_payload("") == b""          # 空值等同 off
    assert opt43_payload("bogus") == b""     # 未知值按 off 处理


def test_option43_modes_are_well_formed():
    """另外两种模式必须仍是合法的 PXE 子选项串（以 255 结尾）。"""
    for mode in ("mtftp", "discovery"):
        raw = opt43_payload(mode)
        assert raw, f"{mode} 不应为空"
        assert raw[-1] == 255, f"{mode} 必须以子选项结束符结尾"
        i = 0
        while i < len(raw) and raw[i] != 255:
            code, ln = raw[i], raw[i + 1]
            assert i + 2 + ln <= len(raw), f"{mode} 子选项长度越界"
            i += 2 + ln


def test_option43_never_claims_missing_boot_server_list(dhcp_service):
    """OFFER 里的 Option 43 不得要求客户端去用一个并不存在的子选项 8。"""
    resp = dhcp_service.build_response(
        make_request(LENOVO_MAC, 1), ("0.0.0.0", 68))
    opts = parse_options(resp[240:])
    raw = opts.get(43, b"")
    i = 0
    while i < len(raw) and raw[i] != 255:
        code, ln = raw[i], raw[i + 1]
        assert not (code == 6 and ln >= 1), \
            "discovery-control 会要求客户端使用 Option 43 子选项 8 的引导服务器列表"
        i += 2 + ln


def test_option43_can_be_enabled_for_picky_firmware():
    """确实需要 Option 43 的老固件可以显式打开。"""
    svc = DHCPService(
        bind_ip="192.168.1.8", port=67, mode="proxy",
        boot_files={"efi64": "ipxe.efi"},
        ipxe_menu_url=MENU_URL, server_ip="192.168.1.8",
        opt43="mtftp",
    )
    resp = svc.build_response(make_request(LENOVO_MAC, 1), ("0.0.0.0", 68))
    assert parse_options(resp[240:])[43] == opt43_payload("mtftp")


# ------------------------- 2. 完整的 PXE OFFER 内容 -------------------------

def test_lenovo_uefi_offer_carries_full_boot_metadata(dhcp_service):
    """联想 UEFI 客户端的 OFFER 必须带齐 PXE 引导元数据。"""
    resp = dhcp_service.build_response(
        make_request(LENOVO_MAC, 1), ("0.0.0.0", 68))
    assert resp is not None
    opts = parse_options(resp[240:])
    # 客户端固件类型 -> 引导文件（file 字段是 RFC 2131 的标准表达）
    assert resp[108:236].split(b"\x00")[0] == b"ipxe.efi"
    # next-server（siaddr）
    assert socket.inet_ntoa(resp[20:24]) == "192.168.1.8"
    # 微软 KB 259670 / 4491871：Option 60/66/67 会让客户端转去找 4011 上的
    # ProxyDHCP，部分固件（联想 ThinkSystem）根本不查询 4011，于是卡在
    # 「定位引导文件」阶段报 PXE-E18。默认不发这三个选项。
    assert 60 not in opts and 66 not in opts and 67 not in opts
    assert opts[54] == socket.inet_aton("192.168.1.8")
    # 分配到的地址必须在配置的地址池内
    assert socket.inet_ntoa(resp[16:20]) == "192.168.1.100"


def test_offer_is_reply_to_discover(dhcp_service):
    resp = dhcp_service.build_response(
        make_request(LENOVO_MAC, 1), ("0.0.0.0", 68))
    opts = parse_options(resp[240:])
    assert opts[53][0] == MSG_OFFER
    # xid 必须原样返回，客户端才认得出这是自己的响应
    assert resp[4:8] == b"\x11\x22\x33\x44"


# ------------------------- 3. RFC 2131 §4.3.1 -------------------------

def test_request_for_other_server_is_ignored(dhcp_service):
    """客户端选了别的 DHCP 服务器时，我们不能回 ACK。

    否则客户端同时收到两份 yiaddr 不同的 ACK，按 RFC 2131 §4.3.2
    只能判定协议出错、整条 DORA 作废重来。
    """
    req = make_request(LENOVO_MAC, MSG_REQUEST, server_id="192.168.1.1")
    assert dhcp_service.build_response(req, ("0.0.0.0", 68)) is None


def test_request_for_ourselves_is_acked(dhcp_service):
    """选中我们时才该 ACK，并且带上引导文件。"""
    req = make_request(LENOVO_MAC, MSG_REQUEST, server_id="192.168.1.8")
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68))
    assert resp is not None
    opts = parse_options(resp[240:])
    assert opts[53][0] == MSG_ACK
    assert resp[108:236].split(b"\x00")[0] == b"ipxe.efi"


def test_request_without_server_id_still_answered(dhcp_service):
    """RENEWING 状态的 REQUEST 不带 Option 54，必须继续应答。"""
    req = make_request(LENOVO_MAC, MSG_REQUEST, server_id="",
                       ciaddr="192.168.1.100")
    resp = dhcp_service.build_response(req, ("192.168.1.100", 68))
    assert resp is not None
    assert parse_options(resp[240:])[53][0] == MSG_ACK


def test_proxy_mode_does_not_filter_on_server_id(proxy_service):
    """proxy 模式不拥有租约，客户端的 REQUEST 由真实 DHCP 应答，
    但 ProxyDHCP 仍要补上引导信息，不能因 Option 54 不是自己就沉默。"""
    req = make_request(LENOVO_MAC, MSG_REQUEST, server_id="192.168.1.1")
    resp = proxy_service.build_response(req, ("192.168.1.100", 68))
    assert resp is not None
    opts = parse_options(resp[240:])
    assert resp[108:236].split(b"\x00")[0] == b"ipxe.efi"
    # ProxyDHCP 绝不下发地址
    assert socket.inet_ntoa(resp[16:20]) == "0.0.0.0"


# ------------------------- 4. ProxyDHCP 响应目标 -------------------------

def test_broadcast_goes_to_both_limited_and_subnet(dhcp_service):
    """广播响应必须同时发受限广播与子网定向广播。

    客户端把 DISCOVER 发到 255.255.255.255，不少 PXE 固件的 UNDI 接收过滤
    只认这个地址（或自己的 IP），不认子网定向广播——只发 192.168.1.255 时
    这类固件永远收不到 OFFER。实测从绑定到部署网卡的 socket 发往
    255.255.255.255，源地址仍是该网卡，走的是对的接口。
    """
    req = make_request(LENOVO_MAC, 1)
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68), 67)
    targets = dhcp_service._targets(req, resp, ("0.0.0.0", 68), 67)
    assert ("255.255.255.255", 68) in targets
    assert ("192.168.1.255", 68) in targets


def test_proxy_target_never_uses_unspecified_source(proxy_service):
    """没有地址的客户端来源是 0.0.0.0，绝不能把响应发去 0.0.0.0。

    这是 proxy 模式过去完全不可用的直接原因。
    """
    req = make_request(LENOVO_MAC, 1)
    resp = proxy_service.build_response(req, ("0.0.0.0", 68))
    targets = proxy_service._targets(req, resp, ("0.0.0.0", 68), 4011)
    assert targets, "至少要有一个发送目标"
    for ip, port in targets:
        assert ip not in ("0.0.0.0", ""), f"目标地址非法：{ip}"
        assert port == 68
    # 必须落到广播（受限 + 子网定向各一份）
    assert ("255.255.255.255", 68) in targets
    assert ("192.168.1.255", 68) in targets


def test_proxy_target_unicasts_when_client_has_address(proxy_service):
    """iPXE 二次请求时客户端已有地址，直接回给它。"""
    req = make_request(LENOVO_MAC, 1)
    resp = proxy_service.build_response(req, ("192.168.1.100", 68))
    targets = proxy_service._targets(req, resp, ("192.168.1.100", 68), 4011)
    assert ("192.168.1.100", 68) in targets


def test_proxy_listens_on_both_4011_and_67(proxy_service):
    """proxy 模式必须同时监听 4011 与 67。

    不是所有固件都往 4011 发 PXE 发现包，只监听 4011 会让这类客户端
    完全看不到引导信息。
    """
    assert proxy_service.listen_ports() == [4011, 67]


def test_both_modes_listen_on_67_and_4011(dhcp_service, proxy_service):
    """两种模式都必须同时监听 67 与 4011。

    微软 KB 259670：DHCP 应答里同时带 Option 60/66/67 时，PXE 客户端会
    据此去 4011 端口找 ProxyDHCP；4011 无人应答就报
    ``PXE-E16 No valid offer received`` 直接放弃。联想 ThinkSystem 正是如此。
    """
    assert dhcp_service.listen_ports() == [67, 4011]
    assert proxy_service.listen_ports() == [4011, 67]


def test_4011_in_dhcp_mode_is_proxy_only(dhcp_service):
    """完整 DHCP 模式下，4011 端口只做 ProxyDHCP：不发地址、不发网络参数。"""
    req = make_request(LENOVO_MAC, 1)
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68), 4011)
    assert resp is not None
    opts = parse_options(resp[240:])
    # 不下发地址
    assert socket.inet_ntoa(resp[16:20]) == "0.0.0.0"
    # 不下发子网掩码 / 网关 / DNS / 租期
    for code in (1, 3, 6, 51):
        assert code not in opts, f"ProxyDHCP 不应下发 Option {code}"
    # 但必须补全引导信息
    assert resp[108:236].split(b"\x00")[0] == b"ipxe.efi"
    assert socket.inet_ntoa(resp[20:24]) == "192.168.1.8"
    assert 60 not in opts and 66 not in opts and 67 not in opts


def test_67_in_dhcp_mode_still_grants_address(dhcp_service):
    """完整 DHCP 模式下，67 端口照旧分配地址与网络参数。"""
    req = make_request(LENOVO_MAC, 1)
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68), 67)
    assert resp is not None
    opts = parse_options(resp[240:])
    assert socket.inet_ntoa(resp[16:20]) == "192.168.1.100"
    assert opts[1] == socket.inet_aton("255.255.255.0")
    assert opts[3] == socket.inet_aton("192.168.1.1")
    assert resp[108:236].split(b"\x00")[0] == b"ipxe.efi"


def test_4011_does_not_answer_foreign_request_in_dhcp_mode(dhcp_service):
    """4011 是 ProxyDHCP，不参与地址仲裁，因此不做 Option 54 过滤。"""
    req = make_request(LENOVO_MAC, MSG_REQUEST, server_id="192.168.1.1")
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68), 4011)
    assert resp is not None
    assert 67 not in parse_options(resp[240:])


def test_4011_ignores_plain_clients_in_dhcp_mode(dhcp_service):
    """4011 上即使 pxe_only 关闭，也不给普通客户端发任何东西。"""
    dhcp_service.pxe_only = False
    assert dhcp_service.build_response(_plain_client(), ("0.0.0.0", 68), 4011) is None


# ------------------------- 6. 完整 DHCP 模式只服务 PXE 客户端 -------------------------


# ------------------------- 5. 广播位处理 -------------------------

def test_unicast_copy_added_when_broadcast_flag_clear(dhcp_service):
    """RFC 2131 §4.1：请求没置广播位时应单播；这里广播保底 + 单播各一份。"""
    req = make_request(LENOVO_MAC, 1, flags=0x0000)
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68))
    targets = dhcp_service._targets(req, resp, ("0.0.0.0", 68), 67)
    assert ("255.255.255.255", 68) in targets        # 受限广播
    assert ("192.168.1.255", 68) in targets          # 子网定向广播
    assert ("192.168.1.100", 68) in targets          # 单播满足严格固件


def test_broadcast_only_when_broadcast_flag_set(dhcp_service):
    """客户端已声明只能收广播时不要再单播。"""
    req = make_request(LENOVO_MAC, 1, flags=0x8000)
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68))
    targets = dhcp_service._targets(req, resp, ("0.0.0.0", 68), 67)
    assert targets == [("255.255.255.255", 68), ("192.168.1.255", 68)]


def test_renewing_request_is_unicast_to_ciaddr(dhcp_service):
    req = make_request(LENOVO_MAC, MSG_REQUEST, ciaddr="192.168.1.100")
    resp = dhcp_service.build_response(req, ("192.168.1.100", 68))
    targets = dhcp_service._targets(req, resp, ("192.168.1.100", 68), 67)
    assert targets == [("192.168.1.100", 68)]


def test_nak_is_broadcast(dhcp_service):
    req = make_request(LENOVO_MAC, MSG_REQUEST, server_id="192.168.1.8")
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68))
    opts = parse_options(resp[240:])
    if opts[53][0] == MSG_NAK:
        targets = dhcp_service._targets(req, resp, ("0.0.0.0", 68), 67)
        assert targets == [("255.255.255.255", 68), ("192.168.1.255", 68)]


# ------------------------- 6. 完整 DHCP 模式只服务 PXE 客户端 -------------------------

# 一个绝不可能出现在真实注册表里的合成 MAC。
# pxe_only 的放行判据会查 client_registry（SQLite），测试若不隔离，就会被本机
# data/xibmc.db 里积累的历史记录命中——表现为"该忽略的客户端被放行"随机失败，
# 且换一台开发机结果还不一样。
_PLAIN_MAC = bytes.fromhex("021122334455")
_LENOVO_MAC_STR = "10:e1:8e:c5:20:a8"


def _plain_client(mac: bytes = _PLAIN_MAC) -> bytes:
    """普通 DHCP 客户端（手机/电脑/**安装程序**）：无 PXE vendor class、无 Option 93。

    内核起来后安装程序里的 dhclient 发的就是这种报文——这正是它曾被 pxe_only
    误杀的原因，见 test_pxe_only_serves_installer_after_pxe_boot。
    """
    p = bytearray()
    p += bytes([1, 1, 6, 0])
    p += b"\x99\x88\x77\x66"
    p += b"\x00\x00" + struct.pack(">H", 0x8000)
    p += b"\x00" * 16
    p += mac + b"\x00" * 10
    p += b"\x00" * 64 + b"\x00" * 128
    p += MAGIC
    p += bytes([53, 1, 1])
    p += bytes([55, 3, 1, 3, 6])
    p += bytes([255])
    return bytes(p)


class _StubRegistry:
    """``client_registry.registry()`` 的替身，隔离本机 SQLite 里的历史记录。"""

    def __init__(self, macs=()):
        self._macs = {str(m).strip().lower() for m in macs if m}

    def by_mac(self, mac: str):
        mac = str(mac or "").strip().lower()
        return {"mac": mac} if mac in self._macs else None

    def observe(self, *args, **kwargs):
        return None


@pytest.fixture()
def stub_registry(monkeypatch):
    """把注册表查询换成内存桩；调用时传入「已在册」的 MAC 列表。"""
    from xibmc.pxe_local import client_registry

    def _install(macs=()):
        stub = _StubRegistry(macs)
        monkeypatch.setattr(client_registry, "registry", lambda: stub)
        return stub

    return _install


def _pxe_only_service(bind_ip: str = "192.168.1.8") -> DHCPService:
    """完整 DHCP + pxe_only 的服务，用于验证放行判据。"""
    return DHCPService(
        bind_ip=bind_ip, port=67, mode="dhcp",
        boot_files={"efi64": "ipxe.efi"}, ipxe_menu_url=MENU_URL,
        server_ip=bind_ip, router="192.168.1.1",
        dns_servers=["192.168.1.1"], subnet_mask="255.255.255.0",
        lease=LeaseStore("192.168.1.210", "192.168.1.240", "255.255.255.0"),
        pxe_only=True,
    )


def test_dhcp_mode_serves_plain_clients_by_default(dhcp_service):
    """独占网段的用法：完整 DHCP 默认照常给普通设备发地址。"""
    assert dhcp_service.pxe_only is False
    resp = dhcp_service.build_response(_plain_client(), ("0.0.0.0", 68))
    assert resp is not None
    assert parse_options(resp[240:])[53][0] == MSG_OFFER


def test_pxe_only_mode_ignores_plain_clients(stub_registry):
    """网段里已有别的 DHCP 时，只把地址发给要 PXE 装机的机器。

    否则本服务和路由器会互相抢普通设备的地址。
    """
    stub_registry()                       # 注册表为空：该 MAC 从没 PXE 引导过
    svc = _pxe_only_service()
    assert svc.build_response(_plain_client(), ("0.0.0.0", 68)) is None
    # PXE 客户端仍然要正常应答
    resp = svc.build_response(make_request(LENOVO_MAC, 1), ("0.0.0.0", 68))
    assert resp is not None
    assert resp[108:236].split(b"\x00")[0] == b"ipxe.efi"


def test_pxe_only_serves_installer_after_pxe_boot(stub_registry):
    """pxe_only 必须放行**同一台机器**的安装程序 DHCP（2026-11-10 现场故障）。

    装机分两阶段，两阶段的 DHCP 客户端完全不同、但 MAC 相同：

    - 阶段一：固件 PXE 栈（UNDI / iPXE），带 Option 60 ``PXEClient``；
    - 阶段二：内核里安装程序的 dhclient，**什么 PXE 标记都不带**。

    原来只按 ``is_pxe_client()`` 一刀切，阶段二被判成"网段里的普通设备"直接
    ``return None``——pxe_only 的本意（只服务装机机器）与实际行为恰好相反。
    现象极具误导性：PXE 引导全程成功、固件传完、menu.ipxe/vmlinuz/initrd 都
    200、NFS 也挂了 squashfs，机器却停在安装界面报 DHCP 失败，地址落到
    ``169.254.x.x``（APIPA），服务端只有 ``ignored`` 计数在涨。
    """
    stub_registry()                       # 注册表仍为空，靠本进程的 PXE 记忆放行
    svc = _pxe_only_service()
    # 阶段一：固件 PXE DISCOVER，正常拿到引导文件
    first = svc.build_response(make_request(LENOVO_MAC, 1), ("0.0.0.0", 68))
    assert first is not None
    # 阶段二：同一个 MAC 的普通 DISCOVER（不带任何 PXE 标记）
    resp = svc.build_response(_plain_client(LENOVO_MAC), ("0.0.0.0", 68))
    assert resp is not None, "安装程序的 DHCP 请求被 pxe_only 挡掉了"
    opts = parse_options(resp[240:])
    assert opts[53][0] == MSG_OFFER
    assert socket.inet_ntoa(resp[16:20]) != "0.0.0.0", "必须真的分配地址"
    # 它不是 PXE 客户端：不该带引导文件与 PXE 选项
    assert resp[108:236].split(b"\x00")[0] == b""
    assert 66 not in opts and 67 not in opts


def test_pxe_only_serves_installer_via_registry_after_restart(stub_registry):
    """服务重启后仍要放行安装程序——此时内存里的 PXE 记忆已清空。

    装机可能持续几十分钟，期间服务重启一次就会丢掉 ``_pxe_macs``，
    只剩注册表这条判据能认出"这台机器是我们在装的"。
    """
    stub_registry([_LENOVO_MAC_STR])
    svc = _pxe_only_service()             # 全新实例，无任何 PXE 历史
    resp = svc.build_response(_plain_client(LENOVO_MAC), ("0.0.0.0", 68))
    assert resp is not None, "重启后注册表判据未生效，安装程序仍会被挡住"
    assert socket.inet_ntoa(resp[16:20]) != "0.0.0.0"


def test_pxe_only_still_ignores_unmanaged_devices(stub_registry):
    """放行受管机器 ≠ 对全网段开放：陌生设备仍然不给地址。

    这条是 pxe_only 存在的理由，修复不能把它一并放掉。
    """
    stub_registry()
    svc = _pxe_only_service()
    # 先让联想 PXE 引导一次，使它成为"受管机器"
    assert svc.build_response(make_request(LENOVO_MAC, 1), ("0.0.0.0", 68)) is not None
    # 受管机器的安装程序 → 放行
    assert svc.build_response(_plain_client(LENOVO_MAC), ("0.0.0.0", 68)) is not None
    # 另一台从没 PXE 引导过、也不在注册表里的设备 → 仍然忽略
    stranger = bytes.fromhex("029999888877")
    assert svc.build_response(_plain_client(stranger), ("0.0.0.0", 68)) is None


def test_pxe_only_registry_failure_falls_back_to_ignoring(monkeypatch):
    """注册表查库失败时保守忽略，不因数据库故障向全网段发地址。"""
    from xibmc.pxe_local import client_registry

    def _boom():
        raise RuntimeError("db locked")

    monkeypatch.setattr(client_registry, "registry", _boom)
    svc = _pxe_only_service()
    assert svc.build_response(_plain_client(), ("0.0.0.0", 68)) is None


def test_pxe_opts_can_be_enabled_for_picky_firmware():
    """确实只认 Option 66/67 的老固件可以显式打开。"""
    svc = DHCPService(
        bind_ip="192.168.1.222", port=67, mode="dhcp",
        boot_files={"efi64": "ipxe.efi"}, ipxe_menu_url=MENU_URL,
        server_ip="192.168.1.222", router="192.168.1.222",
        dns_servers=["192.168.1.222"], subnet_mask="255.255.255.0",
        lease=LeaseStore("192.168.1.210", "192.168.1.240", "255.255.255.0"),
        pxe_opts="on",
    )
    resp = svc.build_response(make_request(LENOVO_MAC, 1), ("0.0.0.0", 68), 67)
    opts = parse_options(resp[240:])
    assert opts[60] == b"PXEClient"
    assert opts[66] == b"192.168.1.222"
    assert resp[108:236].split(b"\x00")[0] == b"ipxe.efi"


def test_pxe_only_does_not_affect_proxy_mode(proxy_service):
    """proxy 模式本来就忽略普通客户端，pxe_only 不改变这一点。"""
    proxy_service.pxe_only = True
    assert proxy_service.build_response(_plain_client(), ("0.0.0.0", 68)) is None
