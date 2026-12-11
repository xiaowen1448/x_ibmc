"""验证：从绑定到具体网卡 IP 的 socket 发往 255.255.255.255，实际从哪块网卡出去。

背景：DHCP 客户端（flags=B）把 DISCOVER 发到 255.255.255.255（受限广播），
历史上本服务的响应发往 192.168.1.255（子网定向广播）。部分 PXE 客户端固件的
UNDI 接收过滤只认「目的地址 = 255.255.255.255 或 自己的 IP」，不认子网定向
广播，于是 OFFER 到不了客户端——现象就是"服务显示已启动、replied 在涨，
但机器一直停在 DHCP 阶段"。

本项目早期改用子网定向广播，是因为当年 socket 绑在 0.0.0.0 上，发往
255.255.255.255 会走默认路由（落在 TUN 网卡 198.18.0.1）。但现在 socket 明确
绑在部署网卡的 IP 上，出接口应由绑定地址决定。本脚本把这件事实测清楚。

用法：python tools_pxe/test_bcast_iface.py [本机IP]
"""
import socket
import struct
import sys
import time

MAGIC = b"\x63\x82\x53\x63"


def udp_probe(src_port: int, dst: str) -> bytes:
    """构造一个最小的 UDP/DHCP 探针报文。"""
    p = bytearray()
    p += bytes([1, 1, 6, 0])
    p += b"\x5a\x5a\x5a\x5a"
    p += b"\x00\x00" + struct.pack(">H", 0x8000)
    p += b"\x00" * 16
    p += bytes.fromhex("0200000000ff") + b"\x00" * 10
    p += b"\x00" * 64 + b"\x00" * 128
    p += MAGIC
    p += bytes([53, 1, 1])
    p += bytes([255])
    return bytes(p)


def main() -> int:
    local_ip = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.222"
    results = []

    for dst in ("255.255.255.255", "192.168.1.255"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        # 关键：绑定到具体网卡 IP，模拟 DHCP 服务的绑定方式
        sock.bind((local_ip, 0))
        sock.sendto(udp_probe(0, dst), (dst, 68))
        results.append((local_ip, dst))
        sock.close()

    print(f"已从 {local_ip} 各发一个探针到：255.255.255.255 与 192.168.1.255")
    print("请用另一个终端跑：python tools_pxe/capture_all.py 10 " + local_ip)
    print("看抓包里这两条的**源地址**：")
    print("  - 若 255.255.255.255 那条的源地址也是 "
          f"{local_ip} → 说明受限广播会走对网卡，可以让 DHCP 响应改发它")
    print("  - 若源地址是别的网卡（如 198.18.0.1）→ 不能改用受限广播")
    return 0


if __name__ == "__main__":
    sys.exit(main())
