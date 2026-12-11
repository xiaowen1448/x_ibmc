"""轻量 TFTP 客户端，支持下载、上传、选项协商与重传。"""

from __future__ import annotations

import socket
import struct
import time
from pathlib import Path
from typing import Any

OP_RRQ = 1
OP_WRQ = 2
OP_DATA = 3
OP_ACK = 4
OP_ERROR = 5
OP_OACK = 6


def _request(opcode: int, filename: str, blksize: int, size: int) -> bytes:
    packet = struct.pack(">H", opcode)
    packet += filename.encode("utf-8") + b"\x00octet\x00"
    packet += f"blksize\x00{blksize}\x00tsize\x00{size}\x00".encode("ascii")
    return packet


def _parse_options(packet: bytes) -> dict[str, str]:
    if len(packet) < 2 or struct.unpack(">H", packet[:2])[0] != OP_OACK:
        return {}
    parts = packet[2:].split(b"\x00")
    return {
        parts[index].decode("ascii", "replace").lower(): parts[index + 1].decode("ascii", "replace")
        for index in range(0, len(parts) - 1, 2)
        if parts[index]
    }


def _error_text(packet: bytes) -> str:
    if len(packet) < 4:
        return "TFTP 协议错误"
    code = struct.unpack(">H", packet[2:4])[0]
    message = packet[4:].split(b"\x00", 1)[0].decode("utf-8", "replace")
    return f"TFTP 错误 {code}: {message or '未知错误'}"


def download(
    host: str,
    port: int,
    remote_file: str,
    local_path: Path,
    *,
    blksize: int = 512,
    timeout: float = 3.0,
    retries: int = 5,
) -> dict[str, Any]:
    started = time.time()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    server = (host, port)
    try:
        sock.sendto(_request(OP_RRQ, remote_file, blksize, 0), server)
        packet, server = sock.recvfrom(65535)
        options = _parse_options(packet)
        if options.get("blksize"):
            blksize = max(8, min(int(options["blksize"]), 65464))
        if len(packet) >= 2 and struct.unpack(">H", packet[:2])[0] == OP_OACK:
            sock.sendto(struct.pack(">HH", OP_ACK, 0), server)
            packet, server = sock.recvfrom(65535)

        local_path.parent.mkdir(parents=True, exist_ok=True)
        received = 0
        expected = 1
        with open(local_path, "wb") as fh:
            while True:
                if len(packet) < 4:
                    raise OSError("TFTP 数据包格式错误")
                opcode, block = struct.unpack(">HH", packet[:4])
                if opcode == OP_ERROR:
                    raise OSError(_error_text(packet))
                if opcode != OP_DATA:
                    raise OSError("TFTP 服务器未返回数据")
                if block != expected:
                    sock.sendto(struct.pack(">HH", OP_ACK, expected - 1), server)
                    packet, server = sock.recvfrom(65535)
                    continue
                payload = packet[4:]
                fh.write(payload)
                received += len(payload)
                sock.sendto(struct.pack(">HH", OP_ACK, expected), server)
                if len(payload) < blksize:
                    break
                expected = (expected + 1) & 0xFFFF
                packet, server = sock.recvfrom(65535)
        return {
            "ok": True,
            "bytes": received,
            "blocks": expected,
            "elapsed_ms": int((time.time() - started) * 1000),
            "local_path": str(local_path),
        }
    except Exception:
        local_path.unlink(missing_ok=True)
        raise
    finally:
        sock.close()


def upload(
    host: str,
    port: int,
    local_path: Path,
    remote_file: str,
    *,
    blksize: int = 512,
    timeout: float = 3.0,
    retries: int = 5,
) -> dict[str, Any]:
    if not local_path.is_file():
        raise FileNotFoundError(f"本地文件不存在: {local_path}")
    started = time.time()
    size = local_path.stat().st_size
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    server = (host, port)
    try:
        sock.sendto(_request(OP_WRQ, remote_file, blksize, size), server)
        packet, server = sock.recvfrom(65535)
        options = _parse_options(packet)
        if options.get("blksize"):
            blksize = max(8, min(int(options["blksize"]), 65464))
        if len(packet) >= 2 and struct.unpack(">H", packet[:2])[0] == OP_OACK:
            sock.sendto(struct.pack(">HH", OP_ACK, 0), server)
        elif len(packet) >= 2 and struct.unpack(">H", packet[:2])[0] == OP_ERROR:
            raise OSError(_error_text(packet))

        sent = 0
        block = 1
        with open(local_path, "rb") as fh:
            while True:
                payload = fh.read(blksize)
                data_packet = struct.pack(">HH", OP_DATA, block) + payload
                for _attempt in range(retries):
                    sock.sendto(data_packet, server)
                    try:
                        response, server = sock.recvfrom(65535)
                        if len(response) >= 2 and struct.unpack(">H", response[:2])[0] == OP_ERROR:
                            raise OSError(_error_text(response))
                        if len(response) >= 4 and struct.unpack(">H", response[:2])[0] == OP_ACK:
                            if struct.unpack(">H", response[2:4])[0] == block:
                                break
                    except socket.timeout:
                        continue
                else:
                    raise TimeoutError(f"等待块 {block} 确认超时")
                sent += len(payload)
                if len(payload) < blksize:
                    break
                block = (block + 1) & 0xFFFF
        return {
            "ok": True,
            "bytes": sent,
            "blocks": block,
            "elapsed_ms": int((time.time() - started) * 1000),
            "remote_file": remote_file,
        }
    finally:
        sock.close()
