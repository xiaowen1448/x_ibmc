"""探测 192.168.1.0/24 网段上是否存在其它 DHCP 服务器。

绑定 0.0.0.0:68，向 255.255.255.255:67 与 192.168.1.255:67 广播 DHCPDISCOVER，
收集所有 DHCPOFFER 的 server-identifier(option 54)。
"""
import socket
import struct
import sys
import time

MAGIC = b"\x63\x82\x53\x63"


def build_discover(xid: bytes) -> bytes:
    p = bytearray()
    p += bytes([1, 1, 6, 0])
    p += xid
    p += b"\x00\x00" + struct.pack(">H", 0x8000)   # broadcast 标志
    p += b"\x00" * 16                              # ciaddr/yiaddr/siaddr/giaddr
    p += bytes.fromhex("020000000001") + b"\x00" * 10
    p += b"\x00" * 64 + b"\x00" * 128
    p += MAGIC
    p += bytes([53, 1, 1])                         # DISCOVER
    p += bytes([55, 4, 1, 3, 6, 54])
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


def main() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    except OSError:
        pass
    sock.bind(("0.0.0.0", 68))
    sock.settimeout(0.5)

    xid = b"\xde\xad\xbe\xef"
    pkt = build_discover(xid)
    for dst in ("255.255.255.255", "192.168.1.255"):
        try:
            sock.sendto(pkt, (dst, 67))
            print(f"已向 {dst}:67 广播 DHCPDISCOVER")
        except OSError as exc:
            print(f"发送到 {dst}:67 失败: {exc}")

    deadline = time.time() + 6
    servers: dict[str, dict] = {}
    while time.time() < deadline:
        try:
            data, addr = sock.recvfrom(2048)
        except socket.timeout:
            continue
        if len(data) < 240 or data[4:8] != xid:
            continue
        opts = parse_opts(data[240:])
        mt = opts.get(53, b"")[:1]
        if mt != b"\x02":          # 只要 OFFER
            continue
        sid = socket.inet_ntoa(opts[54]) if len(opts.get(54, b"")) == 4 else "?"
        yi = socket.inet_ntoa(data[16:20])
        boot = data[108:236].split(b"\x00")[0].decode("latin-1")
        has43 = 43 in opts
        servers[sid] = {"yiaddr": yi, "bootfile": boot, "opt43": has43,
                        "from": addr[0],
                        "vendor": opts.get(60, b"").decode("latin-1", "replace")}

    print()
    if not servers:
        print("结果：未收到任何 DHCPOFFER（网段内可能没有其它 DHCP 服务器，"
              "或 DHCP 响应被过滤）")
    else:
        print(f"结果：网段内共有 {len(servers)} 个 DHCP 服务器响应：")
        for sid, info in sorted(servers.items()):
            print(f"  server-id={sid:<16} yiaddr={info['yiaddr']:<16} "
                  f"bootfile={info['bootfile']!r:<16} opt43={info['opt43']} "
                  f"vendor={info['vendor']!r}")
        mine = "192.168.1.8"
        others = [s for s in servers if s != mine]
        if others:
            print(f"\n*** 警告：除 x_ibmc({mine}) 外还有 {others} —— "
                  f"完整 DHCP 模式会与它们抢客户端的 OFFER ***")
        if mine in servers:
            print(f"  x_ibmc({mine}) 也在响应列表中")


if __name__ == "__main__":
    sys.exit(main())
