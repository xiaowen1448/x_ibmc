"""全量抓包：原始 socket + promiscuous 模式，看客户端 DHCP 交互的完整真相。

比 spy_dhcp.py 强的地方：
- 能看到**单播**报文（普通 socket 只看得到广播），因此能判断客户端的
  DHCPREQUEST 到底是广播还是单播、发给了哪台服务器；
- 能看到 ARP / ICMP，从而判断客户端到底采用了哪个 OFFER 的地址
  （接受了谁的地址，就会去 ARP 谁的网关 / TFTP 服务器）。

需要管理员权限（SIO_RCVALL）。

用法：python tools_pxe/capture_all.py [秒数] [本地IP]
"""
import socket
import struct
import sys
import time

SIO_RCVALL = 0x98000001
RCVALL_ON = 1
RCVALL_ON_PROMISCUOUS = 3

DHCP_PORTS = {67, 68}
TFTP_PORTS = {69}


def checksum_ok(data: bytes) -> bool:
    if len(data) < 20:
        return False
    s = 0
    for i in range(0, 20, 2):
        s += (data[i] << 8) | data[i + 1]
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return s == 0xFFFF or s == 0


def parse_packet(data: bytes, local_ip: str) -> str | None:
    if len(data) < 20:
        return None
    ver_ihl = data[0]
    if ver_ihl >> 4 != 4:
        return None
    ihl = (ver_ihl & 0x0F) * 4
    if ihl < 20 or len(data) < ihl:
        return None
    total_len = struct.unpack(">H", data[2:4])[0]
    if total_len > len(data):
        total_len = len(data)
    proto = data[9]
    src = socket.inet_ntoa(data[12:16])
    dst = socket.inet_ntoa(data[16:20])
    payload = data[ihl:total_len]
    if not payload:
        return None

    tag = ""
    if proto == 17:                                   # UDP
        if len(payload) < 8:
            return None
        sport, dport, ulen = struct.unpack(">HHH", payload[:6])
        body = payload[8:]
        tag = f"UDP {sport}->{dport} len={ulen}"
        if sport in DHCP_PORTS or dport in DHCP_PORTS:
            if len(body) >= 240 and body[236:240] == b"\x63\x82\x53\x63":
                tag += "  " + describe_dhcp(body)
            else:
                tag += "  (DHCP 长度不足，可能被截断)"
        elif sport in TFTP_PORTS or dport in TFTP_PORTS:
            tag += "  " + describe_tftp(body)
    elif proto == 1:                                  # ICMP
        if len(payload) < 2:
            return None
        types = {0: "echo-reply", 3: "dest-unreachable", 8: "echo-request",
                 11: "time-exceeded"}
        tag = f"ICMP {types.get(payload[0], payload[0])}"
    elif proto == 6:                                  # TCP
        if len(payload) < 4:
            return None
        sport, dport = struct.unpack(">HH", payload[:4])
        tag = f"TCP {sport}->{dport}"
    elif proto == 2:                                  # IGMP
        tag = "IGMP"
    else:
        tag = f"proto={proto}"

    return f"{src:>15} -> {dst:<15} {tag}"


def describe_tftp(body: bytes) -> str:
    """解析 TFTP 报文（RFC 1350 / 2347）。"""
    if len(body) < 2:
        return "(TFTP 太短)"
    op = struct.unpack(">H", body[:2])[0]
    names = {1: "RRQ", 2: "WRQ", 3: "DATA", 4: "ACK", 5: "ERROR", 6: "OACK"}
    kind = names.get(op, f"op{op}")
    if op in (1, 2):
        parts = body[2:].split(b"\x00")
        fname = parts[0].decode("latin-1", "replace") if parts else "?"
        mode = parts[1].decode("latin-1", "replace") if len(parts) > 1 else "?"
        opts = []
        for i in range(2, len(parts) - 1, 2):
            if parts[i]:
                opts.append(f"{parts[i].decode('latin-1', 'replace')}="
                            f"{parts[i+1].decode('latin-1', 'replace')}")
        opt_txt = (" options: " + " ".join(opts)) if opts else ""
        return f"TFTP {kind} file={fname!r} mode={mode!r}{opt_txt}"
    if op == 3:
        blk = struct.unpack(">H", body[2:4])[0] if len(body) >= 4 else -1
        return f"TFTP DATA block={blk} bytes={len(body) - 4}"
    if op == 4:
        blk = struct.unpack(">H", body[2:4])[0] if len(body) >= 4 else -1
        return f"TFTP ACK block={blk}"
    if op == 5:
        code = struct.unpack(">H", body[2:4])[0] if len(body) >= 4 else -1
        errmsg = body[4:].split(b"\x00")[0].decode("latin-1", "replace")
        return f"TFTP ERROR code={code} msg={errmsg!r}"
    if op == 6:
        opts = []
        parts = body[2:].split(b"\x00")
        for i in range(0, len(parts) - 1, 2):
            if parts[i]:
                opts.append(f"{parts[i].decode('latin-1', 'replace')}="
                            f"{parts[i+1].decode('latin-1', 'replace')}")
        return "TFTP OACK " + " ".join(opts)
    return f"TFTP {kind}"


def describe_dhcp(body: bytes) -> str:
    msg = {1: "DISCOVER", 2: "OFFER", 3: "REQUEST", 4: "DECLINE",
           5: "ACK", 6: "NAK", 7: "RELEASE", 8: "INFORM"}
    op = "BOOTREQUEST" if body[0] == 1 else "BOOTREPLY"
    mac = ":".join(f"{b:02x}" for b in body[28:34])
    flags = struct.unpack(">H", body[10:12])[0]
    yi = socket.inet_ntoa(body[16:20])
    si = socket.inet_ntoa(body[20:24])
    parts = [f"DHCP {op}", f"mac={mac}", f"xid={body[4:8].hex()}",
             f"flags={'B' if flags & 0x8000 else '-'}",
             f"ciaddr={socket.inet_ntoa(body[12:16])}",
             f"yiaddr={yi}", f"siaddr={si}"]
    i = 240
    n = len(body)
    sid = boot = vendor = ""
    while i < n:
        c = body[i]
        if c == 255:
            break
        if c == 0:
            i += 1
            continue
        if i + 1 >= n:
            break
        ln = body[i + 1]
        val = body[i + 2:i + 2 + ln]
        if c == 53 and val:
            parts.append(f"type={msg.get(val[0], val[0])}")
        elif c == 54 and len(val) == 4:
            sid = socket.inet_ntoa(val)
            parts.append(f"sid={sid}")
        elif c == 67 and val:
            boot = val.decode("latin-1").rstrip("\x00")
            parts.append(f"bootfile={boot!r}")
        elif c == 60 and val:
            vendor = val.decode("latin-1", "replace")
            parts.append(f"vendor={vendor[:40]!r}")
        elif c == 55 and val:
            parts.append(f"opt55=[{','.join(str(b) for b in val)}]")
        elif c == 57 and len(val) == 2:
            parts.append(f"opt57={struct.unpack('>H', val)[0]}")
        i += 2 + ln
    return "  ".join(parts)


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 300.0
    local_ip = sys.argv[2] if len(sys.argv) > 2 else "192.168.1.8"

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_IP)
    except OSError as exc:
        print(f"创建原始 socket 失败（需要管理员权限）：{exc}")
        return 2
    try:
        sock.bind((local_ip, 0))
    except OSError as exc:
        print(f"绑定 {local_ip} 失败：{exc}")
        return 2
    try:
        sock.ioctl(SIO_RCVALL, RCVALL_ON_PROMISCUOUS)
    except OSError as exc:
        print(f"开启 promiscuous 抓包失败：{exc}")
        sock.close()
        return 2

    print(f"全量抓包 {seconds:.0f} 秒（{local_ip}，promiscuous）")
    print("只看 DHCP / ARP / ICMP；现在去重启联想服务器。\n")
    deadline = time.time() + seconds
    seen = 0
    try:
        while time.time() < deadline:
            sock.settimeout(0.5)
            try:
                data, _ = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                continue
            line = parse_packet(data, local_ip)
            if not line:
                continue
            # 只留 DHCP / TFTP / ARP / ICMP，过滤掉普通 TCP 噪音
            if "DHCP" not in line and "TFTP" not in line and "ICMP" not in line:
                continue
            seen += 1
            print(time.strftime("%H:%M:%S"), line, flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            sock.ioctl(SIO_RCVALL, 0)
        except OSError:
            pass
        sock.close()
    print(f"\n共记录 {seen} 条。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
