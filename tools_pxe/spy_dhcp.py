"""被动抓取网段上的 DHCP 报文（不干扰服务）。

绑定 0.0.0.0:68 —— DHCP 客户端端口，所有发往 68 的报文（含子网广播的
OFFER/ACK）都会送到这个通配 socket 上。因此能看到：

- 本服务发出的 OFFER：**源端口是 67 还是 4011**、目标地址、内容
- 路由器等真实 DHCP 的 OFFER：是否带引导信息
- 客户端的 REQUEST（若客户端已拿到地址，会带 ciaddr）

看不到客户端发往 67/4011 的 DISCOVER（那些端口被服务占着），
DISCOVER 的详情看 PXE 服务日志里新增的「来自 x.x.x.x:p 监听 :n 广播位」一行。

用法：python tools_pxe/spy_dhcp.py [秒数]
"""
import socket
import struct
import sys
import time

MAGIC = b"\x63\x82\x53\x63"
MSG = {1: "DISCOVER", 2: "OFFER", 3: "REQUEST", 4: "DECLINE",
       5: "ACK", 6: "NAK", 7: "RELEASE", 8: "INFORM"}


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
        if i + 2 + ln > len(raw):
            break
        out[c] = raw[i + 2:i + 2 + ln]
        i += 2 + ln
    return out


def describe(data: bytes, src: tuple[str, int]) -> str:
    if len(data) < 240 or data[0] not in (1, 2):
        return ""
    if data[236:240] != MAGIC:
        return ""
    opts = parse_opts(data[240:])
    mt = opts.get(53, b"")
    kind = MSG.get(mt[0], f"?{mt[0]}") if mt else "-"
    mac = ":".join(f"{b:02x}" for b in data[28:34])
    flags = struct.unpack(">H", data[10:12])[0]
    parts = [
        f"{src[0]}:{src[1]} -> {'BOOTREPLY' if data[0] == 2 else 'BOOTREQUEST'}",
        f"{kind}",
        f"mac={mac}",
        f"xid={data[4:8].hex()}",
        f"flags={'B' if flags & 0x8000 else '-'}",
        f"ciaddr={socket.inet_ntoa(data[12:16])}",
        f"yiaddr={socket.inet_ntoa(data[16:20])}",
        f"siaddr={socket.inet_ntoa(data[20:24])}",
    ]
    if 54 in opts and len(opts[54]) == 4:
        parts.append(f"sid={socket.inet_ntoa(opts[54])}")
    boot = data[108:236].split(b"\x00")[0].decode("latin-1")
    if boot:
        parts.append(f"file={boot!r}")
    if 67 in opts:
        parts.append(f"opt67={opts[67].decode('latin-1')!r}")
    if 60 in opts:
        parts.append(f"opt60={opts[60].decode('latin-1', 'replace')!r}")
    if 43 in opts:
        parts.append(f"opt43={opts[43].hex()}")
    return "  ".join(parts)


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", 68))
    except OSError as exc:
        print(f"无法绑定 0.0.0.0:68 —— {exc}")
        print("可能有别的 DHCP 客户端在跑；换一台机器或先停掉它。")
        return 2
    sock.settimeout(0.5)
    print(f"开始监听 DHCP 报文 {seconds:.0f} 秒（Ctrl+C 提前结束）...")
    print("现在去重启联想服务器。\n")
    deadline = time.time() + seconds
    seen = 0
    try:
        while time.time() < deadline:
            try:
                data, src = sock.recvfrom(2048)
            except socket.timeout:
                continue
            line = describe(data, src)
            if not line:
                continue
            seen += 1
            print(time.strftime("%H:%M:%S"), line, flush=True)
    except KeyboardInterrupt:
        pass
    print(f"\n共抓到 {seen} 条 DHCP 报文。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
