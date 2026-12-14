"""socket 绑定相关的跨平台辅助。

DHCP 与 TFTP 共用，单独成模块避免二者互相依赖。
"""

from __future__ import annotations

import socket

__all__ = ["apply_bind_opts", "bind_hint"]


def apply_bind_opts(sock: socket.socket) -> None:
    """按平台设置绑定选项。

    Windows 的 SO_REUSEADDR 语义与 POSIX 不同：它允许两个进程绑定同一端口，
    导致报文被投给错误的一方——表现为"服务显示已启动却收不到任何请求"的
    静默失败，比直接报错更难排查。因此：

    - Windows：改用 SO_EXCLUSIVEADDRUSE，端口被占用时明确报错
    - POSIX：用 SO_REUSEADDR，避免服务重启时 TIME_WAIT 导致绑定失败

    关于 Windows UDP 的 ``WinError 10054``（远程主机强迫关闭了一个现有的
    连接）：发往无人监听端口的 UDP 包会招来 ICMP port unreachable，Windows
    把它缓存到 socket 上并在下一次 ``recvfrom`` 抛 ``ConnectionResetError``。

    这里**故意不做** ``SIO_UDP_CONNRESET`` 屏蔽，两条实测依据：

    1. **它不丢包**。回环实测：触发 ICMP 后 ``recvfrom`` 抛 10054，紧接着
       再收一次仍能拿到期间到达的报文——错误是优先投递，数据并未被丢弃。
       本服务 ``_serve()`` 捕获 ``OSError`` 后 ``continue``，循环会继续取到
       那个报文，只是 ``stats.errors`` 多计一次、日志多一条 error。
    2. **Python 3.13 的 ``sock.ioctl`` 做不到**。它只接受白名单命令码
       （``SIO_RCVALL`` / ``SIO_KEEPALIVE_VALS`` / ``SIO_LOOPBACK_FAST_PATH``），
       且 socket 模块并未导出 ``SIO_UDP_CONNRESET``；手写 ``0x9800000C`` 会抛
       ``ValueError: invalid ioctl command``。若再 catch 掉该异常，就是一段
       看起来在防御、实际静默失效的死代码——比没有更糟。真要做只能用
       ctypes 调 ``WSAIoctl``，收益却只是"日志里少一条 error"，不值当。

    正确的处理方式是消除 10054 的**来源**，而不是屏蔽它的症状：见
    ``DHCPService._targets()``——响应必须回到客户端的实际源端口，否则客户端
    未在 68 上监听时会回 ICMP unreachable。修好回送端口后 10054 自然消失；
    若它仍然出现，说明还有别的端口不对，正应该报 error 而不是被静音。
    """
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):        # Windows
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            return
        except OSError:
            pass
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except OSError:
        pass


def bind_hint(ip: str, port: int) -> str:
    """绑定失败时给出可操作的排查提示。"""
    if port < 1024:
        return ("　提示：1024 以下为特权端口，Linux 需 root 或 CAP_NET_BIND_SERVICE；"
                "Windows 请以管理员身份运行，或改用 ProxyDHCP 模式（默认 4011 端口）")
    return "　提示：端口可能已被其它进程占用，或所选网卡 IP 不存在"
