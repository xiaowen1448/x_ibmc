"""端到端验证：模拟联想 ThinkSystem UEFI PXE 客户端，
向 4011（PXE Boot Server Discovery 端口）与 67 分别广播 DISCOVER，
检查能否收到带完整引导元数据的 ProxyDHCP OFFER。
"""
import socket
import struct
import sys
import time

MAGIC = b"\x63\x82\x53\x63"
LENOVO_MAC = bytes.fromhex("10e18ec520a8")


def discover(xid: bytes, arch: int = 7,
             vendor: str = "PXEClient:Arch:00007:UNDI:003001") -> bytes:
    p = bytearray()
    p += bytes([1, 1, 6, 0])
    p += xid
    p += b"\x00\x00" + struct.pack(">H", 0x8000)
    p += b"\x00" * 16                      # ciaddr yiaddr siaddr giaddr
    p += LENOVO_MAC + b"\x00" * 10
    p += b"\x00" * 64 + b"\x00" * 128
    p += MAGIC
    p += bytes([53, 1, 1])
    p += bytes([93, 2]) + struct.pack(">H", arch)
    p += bytes([60, len(vendor)]) + vendor.encode()
    p += bytes([55, 4, 1, 3, 6, 43, 66, 67])
    p += bytes([255])
    return bytes(p)


def parse_opts(raw: bytes) -> dict:
    out, i = {}, 0
    while i < len(raw):
        c = raw[i]
        if c == 255:
            break
        if c == 0:
            i += 1
            continue
        if i + 1 >= len(raw):
            break
        ln = raw[i + 1]
        out[c] = raw[i + 2:i + 2 + ln]
        i += 2 + ln
    return out


def probe(port: int) -> list[dict]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", 68))
    sock.settimeout(0.4)

    xid = bytes([0xA0 + port % 32, 0x11, 0x22, 0x33])
    sock.sendto(discover(xid), ("255.255.255.255", port))
    sock.sendto(discover(xid), ("192.168.1.255", port))

    out = []
    deadline = time.time() + 3
    while time.time() < deadline:
        try:
            data, addr = sock.recvfrom(2048)
        except socket.timeout:
            continue
        if len(data) < 240 or data[4:8] != xid:
            continue
        opts = parse_opts(data[240:])
        if opts.get(53, b"")[:1] != b"\x02":
            continue
        out.append({
            "from": addr,
            "server_id": socket.inet_ntoa(opts[54]) if len(opts.get(54, b"")) == 4 else "?",
            "yiaddr": socket.inet_ntoa(data[16:20]),
            "siaddr": socket.inet_ntoa(data[20:24]),
            "file": data[108:236].split(b"\x00")[0].decode("latin-1"),
            "opt66": opts.get(66, b"").decode("latin-1"),
            "opt67": opts.get(67, b"").decode("latin-1"),
            "opt60": opts.get(60, b"").decode("latin-1"),
            "opt43": opts.get(43, b"").hex(),
        })
    sock.close()
    return out


def main() -> int:
    failed = False
    for port in (4011, 67):
        print("=" * 74)
        print(f"向 {port} 端口广播联想 UEFI PXE DISCOVER")
        print("=" * 74)
        offers = probe(port)
        if not offers:
            print(f"  !! 3 秒内没有收到 OFFER —— {port} 端口不可用")
            failed = True
            continue
        seen = set()
        for o in offers:
            key = (o["server_id"], o["siaddr"], o["file"])
            if key in seen:
                continue
            seen.add(key)
            print(f"  OFFER from {o['from']}")
            print(f"    server-id(54) = {o['server_id']}")
            print(f"    yiaddr        = {o['yiaddr']}   (ProxyDHCP 必须为 0.0.0.0)")
            print(f"    siaddr(20)    = {o['siaddr']}   (next-server / TFTP)")
            print(f"    file(108)     = {o['file']!r}")
            print(f"    opt66         = {o['opt66']!r}")
            print(f"    opt67         = {o['opt67']!r}")
            print(f"    opt60         = {o['opt60']!r}")
            print(f"    opt43         = {o['opt43']}")
            if o["server_id"] != "192.168.1.222":
                # 网段里真实 DHCP 服务器（如 192.168.1.1 路由器）的 OFFER：
                # 它只负责发地址、不带引导信息，这正是 proxy 模式想要的分工
                print("    => 其它 DHCP 服务器（只发地址，不发引导信息）—— 符合预期")
                continue
            # 4011 是 ProxyDHCP：不能带地址；67 是完整 DHCP：必须带真实地址
            if o["from"][1] == 4011:
                ok = (o["siaddr"] == "192.168.1.222" and o["file"] == "ipxe.efi"
                      and o["yiaddr"] == "0.0.0.0")
            else:
                ok = (o["siaddr"] == "192.168.1.222" and o["file"] == "ipxe.efi"
                      and o["yiaddr"] != "0.0.0.0")
            print(f"    => {'PASS' if ok else 'FAIL'}")
            if not ok:
                failed = True
    print()
    print("总体结果：" + ("FAIL" if failed else "PASS"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
