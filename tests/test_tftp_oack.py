"""TFTP OACK 协商的回归测试。

现场事实：PXE ROM 用 ``RRQ(tsize=0)`` 探体积时，拿到 OACK 就坐着等
DATA 1、**永远不发 ACK 0**（RFC 2347 也是这个语义：OACK 之后服务端直接
开始传数据）。旧实现等 ACK 0 等满重传次数，报「OACK 协商失败」后断开，
客户端只能重发 RRQ 再来一遍——实时动态里那条 error 就是它，且每次引导
都白跑一个来回。
"""

import socket
import struct
import sys
import time
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local.tftp import TFTPService          # noqa: E402

OP_RRQ, OP_DATA, OP_ACK, OP_OACK, OP_ERROR = 1, 3, 4, 6, 5
FILE_BYTES = bytes(range(256)) * 4                    # 1024 字节


@pytest.fixture()
def tftp(tmp_path):
    (tmp_path / "undionly.kpxe").write_bytes(FILE_BYTES)
    svc = TFTPService(bind_ip="127.0.0.1", port=0, root=tmp_path)
    ok, err = svc.start()
    assert ok, err
    yield svc
    svc.stop()


def _rrq(sock: socket.socket, addr, options: dict[str, str]) -> None:
    payload = struct.pack(">H", OP_RRQ) + b"undionly.kpxe\x00octet\x00"
    for k, v in options.items():
        payload += f"{k}\x00{v}\x00".encode()
    sock.sendto(payload, addr)


def _recv(sock: socket.socket) -> tuple[int, bytes, tuple]:
    data, peer = sock.recvfrom(2048)
    return struct.unpack(">H", data[:2])[0], data[2:], peer


def _parse_oack(body: bytes) -> dict[str, str]:
    fields = body.split(b"\x00")
    return {fields[i].decode(): fields[i + 1].decode()
            for i in range(0, len(fields) - 1, 2)}


def _drain(sock: socket.socket) -> bytes:
    """标准分块接收：逐块 ACK **数据包的源地址（传输 TID）**，收到不足一块即结束。"""
    received = b""
    while True:
        op, body, peer = _recv(sock)
        assert op == OP_DATA, f"期望 DATA，收到 op={op}"
        block = struct.unpack(">H", body[:2])[0]
        chunk = body[2:]
        received += chunk
        sock.sendto(struct.pack(">HH", OP_ACK, block), peer)
        if len(chunk) < 512:
            break
    return received


def _wait_ok(tftp, timeout: float = 3.0) -> None:
    """等服务端线程把传输记账完成（ACK 与 stats 更新之间有竞争）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if tftp.stats["ok"] >= 1:
            return
        time.sleep(0.05)
    raise AssertionError(f"服务端未记账完成：{tftp.stats}")


def test_oack_then_data_without_ack0(tftp):
    """PXE ROM 形态：只请求 tsize=0，OACK 后直接收数据（不发 ACK 0）。"""
    addr = ("127.0.0.1", tftp.port)
    c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    c.settimeout(5)
    c.bind(("127.0.0.1", 0))
    _rrq(c, addr, {"tsize": "0"})

    op, body, _peer = _recv(c)
    assert op == OP_OACK
    assert _parse_oack(body) == {"tsize": "1024"}     # 只回客户端要过的选项

    # 不发 ACK 0，直接收数据——旧实现卡死的地方
    assert _drain(c) == FILE_BYTES
    c.close()
    _wait_ok(tftp)

    stats = tftp.stats
    assert stats["ok"] == 1
    assert stats["errors"] == 0                        # 不再有 OACK 协商失败


def test_ack0_after_oack_is_tolerated(tftp):
    """iPXE 形态：OACK 后补发 ACK 0，不能被当成丢包触发重传。"""
    addr = ("127.0.0.1", tftp.port)
    c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    c.settimeout(5)
    c.bind(("127.0.0.1", 0))
    _rrq(c, addr, {"tsize": "0", "blksize": "512"})

    op, body, _peer = _recv(c)
    assert op == OP_OACK
    opts = _parse_oack(body)
    assert opts["tsize"] == "1024" and opts["blksize"] == "512"

    # 补发 ACK 0 到**主监听端口**（常见客户端实现）：必须被忽略而不是
    # 回 ERROR 4——那会让客户端判定协商失败、放弃引导
    c.sendto(struct.pack(">HH", OP_ACK, 0), addr)
    assert _drain(c) == FILE_BYTES
    c.close()
    _wait_ok(tftp)

    stats = tftp.stats
    assert stats["ok"] == 1
    assert stats["errors"] == 0
