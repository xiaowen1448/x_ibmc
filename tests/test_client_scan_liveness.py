"""客户端扫描的存活判定。

回归保护：只判断 TCP connect 成功是不够的——当本机自己就是该子网的
NAT/网关时（VMware VMnet8 等虚拟网卡会代收整个子网的连接），不存在的
主机也会 connect 成功。现场表现：扫一遍地址池几乎每个 IP 都「在网」，
且 22/80/443/445/623/3389 六个端口全开。

所以连上之后还必须拿到应用层回应才算存活，见 _port_serves_app。
"""

import socket
import threading
import time

from xibmc.api.routes import local_pxe


def _serve_accepting(sock: socket.socket, reply: bool) -> None:
    """接受连接。

    reply=True：真实服务端，连上就发数据。
    reply=False：幻影，接受连接后一直挂着，既不回包也不关闭——VMware NAT
                 代收整个子网连接时的实际表现。
    """
    while True:
        try:
            conn, _ = sock.accept()
        except OSError:
            return
        try:
            if reply:
                conn.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")
                conn.recv(64)
            else:
                time.sleep(5)
        except OSError:
            pass
        finally:
            conn.close()


def _listener(*, reply: bool) -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    thread = threading.Thread(target=_serve_accepting, args=(sock, reply), daemon=True)
    thread.start()
    return sock.getsockname()[1]


def test_port_serves_app_true_for_real_service():
    """真实服务端连上就发数据 → 判为存活。"""
    port = _listener(reply=True)
    assert local_pxe._port_serves_app("127.0.0.1", port) is True


def test_port_serves_app_false_for_silent_nat(monkeypatch):
    """幻影：connect 一定成功，但拿不到任何应用层回应 → 必须判为不存活。"""
    port = _listener(reply=False)
    # 前提成立：连接确实建立成功，旧逻辑会把它算成「在网」
    assert socket.socket().connect_ex(("127.0.0.1", port)) == 0

    # 无敲门请求时
    monkeypatch.setattr(local_pxe, "_SCAN_NUDGE", {})
    assert local_pxe._port_serves_app("127.0.0.1", port) is False

    # 有敲门请求、对方依然静默时
    monkeypatch.setattr(local_pxe, "_SCAN_NUDGE", {port: b"probe\r\n"})
    assert local_pxe._port_serves_app("127.0.0.1", port) is False


def test_port_serves_app_false_for_closed_port():
    """没人监听 → 判为不存活。"""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert local_pxe._port_serves_app("127.0.0.1", port) is False


def test_nudge_covers_every_port_except_ssh():
    """新增扫描端口必须配敲门请求，否则该端口会重新放过 NAT 幻影。"""
    uncovered = set(local_pxe._SCAN_PORTS) - set(local_pxe._SCAN_NUDGE)
    assert uncovered == {22}, "22 靠 SSH banner 识别；其余端口都要有敲门请求"
