"""多厂商服务器 PXE 引导兼容性回归测试（联想 / 浪潮 / 超聚变等）。

现场事实：同一个网段里 VMware 虚拟机（Legacy BIOS）能引导，物理服务器
（联想 ThinkSystem、浪潮 NF 系列、超聚变 xFusion）卡在 DHCP 阶段。
逐条对齐后留下的防护都在这个文件里：

1. **固件类型识别**：Option 93 与 Option 60 vendor class 的 ``Arch`` 字段
   互为补充——一部分固件只带后者；认不出的 arch 码不能当 BIOS
   （新机型几乎都是 UEFI-only），按可配置的兜底 arch 处理。
2. **PXE 客户端识别**：除 vendor class 外还认 Option 93 / Option 94，
   否则只带这两个选项的固件在 proxy 模式下被当成"普通 DHCP 客户端"忽略。
3. **TFTP 文件名**：固件常按硬编码名字取文件（UEFI 默认媒体路径
   ``\\EFI\\BOOT\\BOOTX64.EFI``、传统的 ``pxelinux.0``），必须映射到实际
   部署的引导固件；``tsize`` 选项要应答。
4. **兜底 arch 配置**：``pxe_local.dhcp_arch_default`` 可改、非法值回落。

全部用例不起真实 socket：DHCP 侧只构造 / 解析报文，TFTP 侧用临时目录 +
本机回环端口。
"""

import socket
import struct
import sys
import threading
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local import bootfiles, service as pxe_service       # noqa: E402
from xibmc.pxe_local.dhcp import (                                  # noqa: E402
    DHCPService,
    LeaseStore,
    arch_from_option,
    is_pxe_client,
    parse_options,
    parse_vendor_class,
)
from xibmc.pxe_local.tftp import (                                  # noqa: E402
    OP_ACK,
    OP_DATA,
    OP_ERROR,
    OP_OACK,
    OP_RRQ,
    TFTPService,
    looks_like_traversal,
    safe_resolve,
)

MAGIC = b"\x63\x82\x53\x63"
MENU_URL = "http://192.168.1.222:8787/pxe/menu.ipxe"

# 现场抓到的三类真实报文形态
LENOVO_UEFI = "PXEClient:Arch:00007:UNDI:003001"      # 联想 ThinkSystem UEFI
INSPUR_BIOS = "PXEClient:Arch:00000:UNDI:002001"      # 浪潮 NF Legacy BIOS
XFUSION_UEFI = "PXEClient:Arch:00007:UNDI:002001"     # 超聚变 xFusion UEFI


def make_request(mac: bytes, msg_type: int = 1, arch=None,
                 vendor: str = "", extra: dict[int, bytes] | None = None,
                 flags: int = 0x8000, ciaddr: str = "0.0.0.0") -> bytes:
    """构造一份 DHCP 请求报文；arch=None 表示不带 Option 93。"""
    p = bytearray()
    p += bytes([1, 1, 6, 0])
    p += b"\x11\x22\x33\x44"
    p += b"\x00\x00" + struct.pack(">H", flags)
    p += socket.inet_aton(ciaddr)
    p += b"\x00" * 12
    p += mac + b"\x00" * 10
    p += b"\x00" * 64 + b"\x00" * 128
    p += MAGIC
    p += bytes([53, 1, msg_type])
    if arch is not None:
        p += bytes([93, 2]) + struct.pack(">H", arch)
    if vendor:
        raw = vendor.encode()
        p += bytes([60, len(raw)]) + raw
    for code, value in (extra or {}).items():
        p += bytes([code, len(value)]) + value
    p += bytes([255])
    return bytes(p)


def boot_file_of(resp: bytes) -> str:
    """取响应 file 字段（BOOTP 固定偏移 108..236）。"""
    return resp[108:236].split(b"\x00")[0].decode("latin-1")


@pytest.fixture()
def dhcp_service():
    return DHCPService(
        bind_ip="192.168.1.222", port=67, mode="dhcp",
        boot_files={"efi64": "ipxe.efi", "bios": "undionly.kpxe"},
        ipxe_menu_url=MENU_URL, server_ip="192.168.1.222",
        router="192.168.1.1", dns_servers=["192.168.1.1"],
        subnet_mask="255.255.255.0",
        lease=LeaseStore("192.168.1.210", "192.168.1.240", "255.255.255.0"),
    )


@pytest.fixture()
def proxy_service():
    return DHCPService(
        bind_ip="192.168.1.222", port=4011, mode="proxy",
        boot_files={"efi64": "ipxe.efi", "bios": "undionly.kpxe"},
        ipxe_menu_url=MENU_URL, server_ip="192.168.1.222",
        subnet_mask="255.255.255.0",
    )


# ------------------------- 1. 固件类型识别 -------------------------

def test_lenovo_uefi_arch_resolves():
    assert arch_from_option(b"\x00\x07", LENOVO_UEFI) == "efi64"


def test_inspur_legacy_bios_arch_resolves():
    assert arch_from_option(b"\x00\x00", INSPUR_BIOS) == "bios"


def test_arch_comes_from_vendor_class_when_option93_missing():
    """一部分固件只在 Option 60 里带 Arch，省略 Option 93。"""
    assert arch_from_option(b"", LENOVO_UEFI) == "efi64"
    assert arch_from_option(b"", INSPUR_BIOS) == "bios"
    assert arch_from_option(b"", "PXEClient:Arch:7:UNDI:002001") == "efi64"


def test_option93_takes_precedence_over_vendor_class():
    """两个来源冲突时以 Option 93 为准（它是专门给这个用途的选项）。"""
    assert arch_from_option(b"\x00\x00", LENOVO_UEFI) == "bios"


def test_unknown_arch_code_falls_back_instead_of_bios():
    """认不出的 arch 码（RISC-V / 龙芯等）不能当 BIOS：新机型 UEFI-only。"""
    for code in (1, 2, 8, 12, 13, 99):
        assert arch_from_option(struct.pack(">H", code), "PXEClient") == "efi64"


def test_arm64_servers_still_get_arm64():
    """鲲鹏 / 飞腾平台报 arch 11，必须拿到 ARM64 固件。"""
    assert arch_from_option(b"\x00\x0b", "PXEClient:Arch:0000B:UNDI:003001") == "efiarm64"


def test_arch_default_is_configurable():
    assert arch_from_option(b"\x00\x63", "PXEClient", default="bios") == "bios"
    assert arch_from_option(b"", "", default="efiarm64") == "efiarm64"


def test_parse_vendor_class_fields():
    info = parse_vendor_class(LENOVO_UEFI)
    assert info == {"arch_code": 7, "undi": "003001", "is_pxe": True}
    assert parse_vendor_class("") == {"arch_code": None, "undi": "", "is_pxe": False}
    assert parse_vendor_class("PXEClient")["is_pxe"] is True
    assert parse_vendor_class("MSFT 5.0")["is_pxe"] is False


# ------------------------- 2. PXE 客户端识别 -------------------------

def test_vendor_class_case_insensitive():
    assert is_pxe_client({60: b"pxeclient:arch:00007"}, "pxeclient:arch:00007")


def test_option93_alone_marks_pxe_client():
    """只带 Option 93 的固件也是 PXE 客户端，proxy 模式必须应答。"""
    assert is_pxe_client({93: b"\x00\x07"})


def test_option94_alone_marks_pxe_client():
    """Option 94（RFC 4578 客户端标识）同样只有 PXE 栈会发。"""
    assert is_pxe_client({94: b"\x01\x00\x00"})


def test_plain_client_is_not_pxe():
    assert not is_pxe_client({55: b"\x01\x03\x06"}, "MSFT 5.0")
    assert not is_pxe_client({}, "")


def test_proxy_answers_client_without_vendor_class(proxy_service):
    """浪潮/超聚变旧款：DISCOVER 只带 Option 93，proxy 模式不能沉默。"""
    req = make_request(bytes.fromhex("4cb7e0dbab01"), arch=7, vendor="")
    resp = proxy_service.build_response(req, ("0.0.0.0", 68))
    assert resp is not None, "只带 Option 93 的 PXE 客户端收不到 OFFER"
    assert boot_file_of(resp) == "ipxe.efi"


def test_dhcp_answers_client_without_vendor_class(dhcp_service):
    req = make_request(bytes.fromhex("4cb7e0dbab01"), arch=7, vendor="")
    resp = dhcp_service.build_response(req, ("0.0.0.0", 68))
    assert resp is not None
    assert boot_file_of(resp) == "ipxe.efi"


# ------------------------- 3. 三类服务器的完整 OFFER -------------------------

def test_three_vendors_get_the_right_boot_file(dhcp_service):
    cases = [
        (bytes.fromhex("10e18ec520a8"), 7, LENOVO_UEFI, "ipxe.efi"),
        (bytes.fromhex("4cb7e0dbab01"), 0, INSPUR_BIOS, "undionly.kpxe"),
        (bytes.fromhex("b04cae1f9d32"), 7, XFUSION_UEFI, "ipxe.efi"),
    ]
    for mac, arch, vendor, want in cases:
        resp = dhcp_service.build_response(
            make_request(mac, arch=arch, vendor=vendor), ("0.0.0.0", 68))
        assert resp is not None, f"{vendor} 未收到 OFFER"
        assert boot_file_of(resp) == want, f"{vendor} 引导文件不对"
        assert socket.inet_ntoa(resp[20:24]) == "192.168.1.222"


def test_bios_only_server_gets_bios_firmware(dhcp_service):
    """纯 BIOS 机型（浪潮 Legacy）不能因为兜底 arch 拿到 UEFI 固件。"""
    resp = dhcp_service.build_response(
        make_request(bytes.fromhex("4cb7e0dbab01"), arch=0, vendor=INSPUR_BIOS),
        ("0.0.0.0", 68))
    assert boot_file_of(resp) == "undionly.kpxe"


def test_missing_arch_firmware_falls_back_with_warning(dhcp_service):
    """该架构固件缺失时退回 BIOS 固件，并留下可排查的告警。"""
    dhcp_service.boot_files = {"bios": "undionly.kpxe"}     # 没有 efi64
    logs: list[tuple[str, str]] = []
    dhcp_service._log = lambda level, msg: logs.append((level, msg))
    resp = dhcp_service.build_response(
        make_request(bytes.fromhex("10e18ec520a8"), arch=7, vendor=LENOVO_UEFI),
        ("0.0.0.0", 68))
    assert boot_file_of(resp) == "undionly.kpxe"
    assert any(level == "warn" and "efi64" in msg for level, msg in logs)


def test_uefi_offer_still_carries_no_option60_66_67(dhcp_service):
    """兼容改造不能把联想上验证过的结论改回去。"""
    resp = dhcp_service.build_response(
        make_request(bytes.fromhex("10e18ec520a8"), arch=7, vendor=LENOVO_UEFI),
        ("0.0.0.0", 68))
    opts = parse_options(resp[240:])
    assert 60 not in opts and 66 not in opts and 67 not in opts
    assert 43 not in opts          # Option 43 默认 off


# ------------------------- 4. TFTP 文件名兼容 -------------------------

def _rrq(name: str, options: list[tuple[str, str]] | None = None) -> bytes:
    pkt = struct.pack(">H", OP_RRQ) + name.encode() + b"\x00octet\x00"
    for key, value in options or []:
        pkt += key.encode() + b"\x00" + value.encode() + b"\x00"
    return pkt


def _read_once(sock: socket.socket, timeout: float = 3.0):
    sock.settimeout(timeout)
    try:
        return sock.recvfrom(4096)
    except socket.timeout:
        return b"", ("0.0.0.0", 0)


def _tftp_get(port: int, name: str,
              options: list[tuple[str, str]] | None = None):
    """跑完一次完整传输，返回 (数据, OACK 选项 dict, 错误信息)。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    try:
        sock.sendto(_rrq(name, options), ("127.0.0.1", port))
        data = b""
        oack: dict[str, str] = {}
        while True:
            pkt, peer = _read_once(sock)
            if not pkt:
                return data, oack, "超时"
            op = struct.unpack(">H", pkt[:2])[0]
            if op == OP_ERROR:
                return data, oack, pkt[4:].split(b"\x00")[0].decode("utf-8", "replace")
            if op == OP_OACK:
                fields = pkt[2:].split(b"\x00")
                for i in range(0, len(fields) - 1, 2):
                    if fields[i]:
                        oack[fields[i].decode()] = fields[i + 1].decode()
                sock.sendto(struct.pack(">HH", OP_ACK, 0), peer)
                continue
            if op == OP_DATA:
                block = struct.unpack(">H", pkt[2:4])[0]
                data += pkt[4:]
                sock.sendto(struct.pack(">HH", OP_ACK, block), peer)
                if len(pkt[4:]) < 512:
                    return data, oack, ""
    finally:
        sock.close()


@pytest.fixture()
def tftp_service(tmp_path):
    (tmp_path / "ipxe.efi").write_bytes(b"E" * 1024)
    (tmp_path / "undionly.kpxe").write_bytes(b"U" * 600)
    (tmp_path / "menu.ipxe").write_text("#!ipxe\ngoto menu\n", encoding="utf-8")
    logs: list[tuple[str, str]] = []
    svc = TFTPService(bind_ip="127.0.0.1", port=0, root=tmp_path,
                      log=lambda level, msg: logs.append((level, msg)))
    ok, err = svc.start()
    assert ok, err
    try:
        yield svc, svc.port, logs
    finally:
        svc.stop()


def test_alias_table_covers_vendor_boot_names():
    assert "ipxe.efi" in bootfiles.alias_candidates("BOOTX64.EFI")
    assert "ipxe.efi" in bootfiles.alias_candidates(r"\EFI\BOOT\BOOTX64.EFI")
    assert "undionly.kpxe" in bootfiles.alias_candidates("pxelinux.0")
    assert bootfiles.alias_candidates("menu.ipxe") == []
    assert bootfiles.alias_candidates("") == []


def test_tftp_serves_uefi_default_media_path(tftp_service):
    """固件按 \\EFI\\BOOT\\BOOTX64.EFI 取文件，必须拿到 iPXE 固件。"""
    svc, port, logs = tftp_service
    data, _, err = _tftp_get(port, r"\EFI\BOOT\BOOTX64.EFI")
    assert err == "", err
    assert data == b"E" * 1024
    assert any("别名" in msg for _, msg in logs)


def test_tftp_serves_uppercase_spelling(tftp_service):
    """IPXE.EFI 与 ipxe.efi 在 Linux 上不是同一个文件，但要能服务。"""
    _svc, port, _logs = tftp_service
    data, _, err = _tftp_get(port, "IPXE.EFI")
    assert err == "", err
    assert data == b"E" * 1024


def test_tftp_serves_pxelinux_name_for_bios(tftp_service):
    """传统 BIOS ROM 固定找 pxelinux.0。"""
    _svc, port, _logs = tftp_service
    data, _, err = _tftp_get(port, "pxelinux.0")
    assert err == "", err
    assert data == b"U" * 600


def test_tftp_unknown_file_still_reports_not_found(tftp_service):
    _svc, port, _logs = tftp_service
    _data, _, err = _tftp_get(port, "no-such-file.bin")
    assert "不存在" in err


def test_tftp_traversal_still_rejected(tftp_service):
    _svc, port, logs = tftp_service
    _data, _, err = _tftp_get(port, "../../etc/passwd")
    assert "非法" in err
    assert any(level == "warn" and "越界" in msg for level, msg in logs)


def test_tftp_oack_answers_blksize_and_tsize(tftp_service):
    """部分 UEFI 栈拿不到 tsize 就放弃协商，两个选项都必须应答。"""
    _svc, port, _logs = tftp_service
    data, oack, err = _tftp_get(port, "ipxe.efi",
                                [("tsize", "0"), ("blksize", "512")])
    assert err == "", err
    assert data == b"E" * 1024
    assert oack.get("tsize") == "1024"
    assert oack.get("blksize") == "512"


def test_tftp_oack_omits_unrequested_options(tftp_service):
    """RFC 2347：OACK 里只能放客户端请求过的选项。"""
    svc = tftp_service[0]
    oack = svc._build_oack({"timeout"}, 512, 1024)
    assert oack == b""
    oack = svc._build_oack(set(), 512, 1024)
    assert oack == b""
    oack = svc._build_oack({"tsize"}, 512, 1024)
    assert b"tsize\x001024\x00" in oack


def test_looks_like_traversal_allows_uefi_default_path():
    assert not looks_like_traversal(r"\EFI\BOOT\BOOTX64.EFI")
    assert not looks_like_traversal("/bootx64.efi")
    assert looks_like_traversal("../ipxe.efi")
    assert looks_like_traversal("C:/ipxe.efi")
    assert looks_like_traversal("//server/share/ipxe.efi")
    assert looks_like_traversal("")


def test_safe_resolve_still_blocks_escape(tmp_path):
    (tmp_path / "ipxe.efi").write_bytes(b"x")
    assert safe_resolve(tmp_path, "../../etc/passwd") is None
    assert safe_resolve(tmp_path, r"C:\windows\win.ini") is None
    assert safe_resolve(tmp_path, "ipxe.efi") == (tmp_path / "ipxe.efi").resolve()


# ------------------------- 5. 兜底 arch 配置 -------------------------

def test_arch_default_config_roundtrip(tmp_path, monkeypatch):
    """pxe_local.dhcp_arch_default：保存时校验、读取时兜底。"""
    import sqlite3

    db = tmp_path / "x.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, "
                 "updated_at TEXT)")
    conn.commit()
    conn.close()

    from xibmc import storage

    monkeypatch.setattr(storage, "DB_PATH", db, raising=False)
    monkeypatch.setattr(storage, "_local", threading.local(), raising=False)

    saved = pxe_service.save_config({"dhcp_arch_default": "efiarm64"})
    assert saved["dhcp_arch_default"] == "efiarm64"

    # 非法值回落 efi64，不把错误配置留给下一次引导
    saved = pxe_service.save_config({"dhcp_arch_default": "riscv128"})
    assert saved["dhcp_arch_default"] == "efi64"

    # 数据库里被手工写坏时，读取侧同样兜底
    storage.set_setting(pxe_service.SET_ARCH_DEFAULT, "not-an-arch")
    assert pxe_service.get_config()["dhcp_arch_default"] == "efi64"


def test_arch_default_reaches_dhcp_service(tmp_path, monkeypatch):
    """配置要真的传到 DHCPService，否则只是个摆设。"""
    from xibmc import storage

    monkeypatch.setattr(storage, "get_setting",
                        lambda key, default="": "bios" if key == pxe_service.SET_ARCH_DEFAULT else default)
    monkeypatch.setattr(pxe_service, "_get",
                        lambda key: "bios" if key == pxe_service.SET_ARCH_DEFAULT else "")
    cfg = pxe_service.get_config()
    assert cfg["dhcp_arch_default"] == "bios"
