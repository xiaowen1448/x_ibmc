"""本机 TFTP 服务（纯标准库实现）。

不依赖 tftpd-hpa：在本进程内监听 UDP 69，仅实现 PXE 引导所需的只读传输
（RRQ），支持 blksize 选项协商（RFC 2347 / RFC 2348）。

安全约束：所有请求的文件名都会解析后校验必须位于 tftp_root 之内，
拒绝任何越界路径（含 ../、绝对路径、Windows 盘符与 UNC 路径）。
TFTP 协议本身无认证，故本服务只应运行在可信的部署网段。
"""

from __future__ import annotations

import os
import socket
import struct
import threading
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional

from .sockutil import apply_bind_opts, bind_hint

# TFTP 操作码（RFC 1350）
OP_RRQ = 1        # 读请求
OP_WRQ = 2        # 写请求（本服务不支持）
OP_DATA = 3
OP_ACK = 4
OP_ERROR = 5
OP_OACK = 6       # 选项确认（RFC 2347）

# 错误码
ERR_NOT_DEFINED = 0
ERR_FILE_NOT_FOUND = 1
ERR_ACCESS_VIOLATION = 2
ERR_ILLEGAL_OP = 4

_DEFAULT_BLKSIZE = 512
# RFC 2348 上限 65464，但超过 1428 会触发 IP 分片、丢包率上升，
# 故这里再设一个更保守的接受上限。
_MAX_BLKSIZE = 1428
_MIN_BLKSIZE = 8
# 单块重传上限与等待时间
_MAX_RETRIES = 6
_RETRY_TIMEOUT = 3.0
# 单次传输最长时长，避免僵尸连接长期占用线程
_TRANSFER_TIMEOUT = 120.0


def safe_resolve(root: Path, filename: str) -> Optional[Path]:
    """把 TFTP 请求的文件名安全解析为 root 内的绝对路径；越界返回 None。

    TFTP 文件名按约定使用正斜杠，这里统一转换后再校验，
    同时拦截 Windows 反斜杠、盘符与 UNC 路径等穿越形式。
    """
    raw = (filename or "").strip()
    if not raw:
        return None
    # 拒绝盘符（C:\）、UNC（\\server\share）与绝对 POSIX 路径
    if len(raw) >= 2 and raw[1] == ":":
        return None
    if raw.startswith(("/", "\\")):
        return None

    # 统一分隔符后用 PurePosixPath 去掉 ../ 等相对上跳
    normalized = raw.replace("\\", "/")
    posix = PurePosixPath(normalized)
    if posix.is_absolute():
        return None
    parts = [p for p in posix.parts if p not in ("", ".", "..")]
    if len(parts) != len(list(posix.parts)):
        return None      # 出现 .. 即视为穿越尝试，直接拒绝
    if not parts:
        return None

    try:
        root_resolved = root.resolve()
        target = (root_resolved.joinpath(*parts)).resolve()
        target.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    return target


def looks_like_traversal(filename: str) -> bool:
    """判断文件名是否像一次目录穿越尝试（用于决定要不要做别名兜底）。

    穿越请求一律拒绝、绝不用别名兜底去"抢救"——那会把攻击请求掩盖成
    正常的引导文件请求，日志就看不出来了。

    注意 **单独的前导斜杠不算穿越**：UEFI 规范的"可移动媒体默认路径"
    就是 ``\\EFI\\BOOT\\BOOTX64.EFI``，联想/浪潮/超聚变的固件都这么发。
    这类名字要靠别名兜底映射到实际部署的固件，而不是当成攻击拒绝。
    真正要拦的是：``..`` 上跳、Windows 盘符、UNC 前缀。
    """
    raw = (filename or "").strip().replace("\\", "/")
    if not raw:
        return True
    if len(raw) >= 2 and raw[1] == ":":
        return True          # 盘符：C:/bootx64.efi
    if raw.startswith("//"):
        return True          # UNC：//server/share/...
    return ".." in raw.split("/")


def readable_file(path: Optional[Path]) -> bool:
    """存在、是普通文件且非空——空文件对固件没有意义。"""
    if path is None:
        return False
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


class TFTPService:
    """TFTP 服务：主 socket 收 RRQ/WRQ，每个传输另开线程与临时端口。"""

    def __init__(self, *, bind_ip: str, port: int = 69, root: Path,
                 log: Optional[Callable[[str, str], None]] = None,
                 on_transfer: Optional[Callable[[dict[str, Any]], None]] = None,
                 allow_write: bool = False,
                 allow_overwrite: bool = True,
                 timeout: float = _RETRY_TIMEOUT,
                 max_retries: int = _MAX_RETRIES,
                 port_range: Optional[tuple[int, int]] = None,
                 option_negotiation: bool = True):
        self.bind_ip = bind_ip
        self.port = int(port or 69)
        self.root = Path(root)
        self._log = log or (lambda level, msg: None)
        # 传输完成回调，用于页面展示下载记录与进度
        self._on_transfer = on_transfer
        self.allow_write = bool(allow_write)
        self.allow_overwrite = bool(allow_overwrite)
        self.timeout = max(0.2, float(timeout or _RETRY_TIMEOUT))
        self.max_retries = max(1, int(max_retries or _MAX_RETRIES))
        self.port_range = port_range
        self.option_negotiation = bool(option_negotiation)

        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.running = False
        self.last_error = ""
        self.stats = {
            "requests": 0, "ok": 0, "errors": 0, "denied": 0, "bytes": 0,
            "writes": 0, "upload_bytes": 0,
        }
        self.transfers: list[dict[str, Any]] = []     # 最近传输记录（环形）
        self._lock = threading.Lock()

    # ---------- 生命周期 ----------
    def start(self) -> tuple[bool, str]:
        if self.running:
            return True, "服务已在运行"
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.last_error = f"TFTP 根目录不可用：{exc}"
            return False, self.last_error

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        apply_bind_opts(sock)
        try:
            sock.bind((self.bind_ip, self.port))
        except OSError as exc:
            sock.close()
            self.last_error = (
                f"绑定 {self.bind_ip}:{self.port} 失败：{exc}"
                + bind_hint(self.bind_ip, self.port)
            )
            return False, self.last_error
        sock.settimeout(1.0)

        # 端口 0（让系统挑选空闲端口）时把实际端口记下来，便于自检与测试
        try:
            self.port = int(sock.getsockname()[1])
        except (OSError, ValueError):
            pass

        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name="local-pxe-tftp", daemon=True)
        self.running = True
        self._thread.start()
        self._log("info", f"TFTP 已启动：{self.bind_ip}:{self.port}（根目录 {self.root}）")
        return True, ""

    def stop(self) -> None:
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        th, self._thread = self._thread, None
        if th is not None:
            th.join(timeout=3)
        if self.running:
            self._log("info", "TFTP 服务已停止")
        self.running = False

    def _serve(self) -> None:
        buf = bytearray(2048)
        while not self._stop.is_set():
            try:
                # recvfrom_into 才能把数据写进已有缓冲区；recvfrom 只接受长度整数
                n, addr = self._sock.recvfrom_into(buf)   # type: ignore[union-attr]
            except socket.timeout:
                continue
            except OSError as exc:
                if self._stop.is_set():
                    break
                self.stats["errors"] += 1
                self._log("error", f"TFTP 接收失败：{exc}")
                continue

            pkt = bytes(buf[:n])
            if len(pkt) < 2:
                continue
            opcode = struct.unpack(">H", pkt[:2])[0]
            if opcode == OP_WRQ:
                if not self.allow_write:
                    self._send_error(addr, ERR_ILLEGAL_OP, "本服务不支持写入")
                    self.stats["denied"] += 1
                    continue
                self.stats["requests"] += 1
                threading.Thread(target=self._handle_wrq, args=(pkt, addr),
                                 name="local-tftp-upload", daemon=True).start()
                continue
            if opcode != OP_RRQ:
                # ACK / ERROR / DATA 发到主监听端口：属于某个传输 TID 的报文
                # （OACK 之后把 ACK 0 发回原端口是常见客户端实现），必须忽略。
                # 回一个 ERROR 4 会让客户端判定协商失败、直接放弃引导。
                continue
            self.stats["requests"] += 1
            threading.Thread(target=self._handle_rrq, args=(pkt, addr),
                             name="local-pxe-tftp-xfer", daemon=True).start()

    # ---------- 传输处理 ----------
    def _handle_rrq(self, pkt: bytes, addr: tuple[str, int]) -> None:
        """处理一个读请求：解析选项、开新 TID socket、分块发送。"""
        # RRQ: opcode(2) + filename\0 + mode\0 + [opt\0val\0]*
        parts = pkt[2:].split(b"\x00")
        if len(parts) < 2:
            return
        filename = parts[0].decode("utf-8", "replace")
        mode = parts[1].decode("ascii", "replace").lower()

        if mode not in ("octet", "netascii", "mail"):
            self._send_error(addr, ERR_ILLEGAL_OP, f"不支持的传输模式：{mode}")
            self.stats["denied"] += 1
            return
        # PXE 引导一律按二进制处理，netascii 的换行转换会破坏固件
        if mode != "octet":
            self._log("warn", f"{addr[0]} 请求 {filename} 使用 {mode} 模式，已按 octet 处理")

        target = safe_resolve(self.root, filename)
        served = filename
        if target is None or not readable_file(target):
            # 精确命中失败。两种可能：
            #   1) 固件按硬编码名字请求（\EFI\BOOT\BOOTX64.EFI、pxelinux.0），
            #      与我们部署的文件名不同 → 按别名兜底；
            #   2) 真的是目录穿越 → 仍然拒绝，不用别名把攻击请求掩盖掉。
            if target is None and looks_like_traversal(filename):
                self._send_error(addr, ERR_ACCESS_VIOLATION, "非法文件名")
                self.stats["denied"] += 1
                self._log("warn", f"拒绝越界文件名：{filename!r} 来自 {addr[0]}")
                return
            alias = self._resolve_alias(filename)
            if alias is not None:
                target, served = alias
                self._log("info", f"按固件别名提供 {filename!r} → {served}"
                                  f"（来自 {addr[0]}）")
        if target is None:
            self._send_error(addr, ERR_ACCESS_VIOLATION, "非法文件名")
            self.stats["denied"] += 1
            self._log("warn", f"拒绝越界文件名：{filename!r} 来自 {addr[0]}")
            return
        if not readable_file(target):
            self._send_error(addr, ERR_FILE_NOT_FOUND, "文件不存在")
            self.stats["errors"] += 1
            self._log("warn", f"文件不存在：{filename} 来自 {addr[0]}")
            return

        # 解析客户端请求的选项
        blksize = _DEFAULT_BLKSIZE
        requested_opts: list[str] = []      # 带值，仅用于日志
        want_opts: set[str] = set()         # 只要名字，用于 OACK 判定
        opts = parts[2:]
        for i in range(0, len(opts) - 1, 2):
            name = opts[i].decode("ascii", "replace").lower()
            value = opts[i + 1].decode("ascii", "replace")
            if not name:
                continue
            requested_opts.append(f"{name}={value}")
            want_opts.add(name)
            if name == "blksize":
                try:
                    requested = int(value)
                except ValueError:
                    continue
                blksize = max(_MIN_BLKSIZE, min(requested, _MAX_BLKSIZE))
            elif name == "tsize":
                # RFC 2348：客户端发 tsize=0 询问文件大小，服务端在 OACK 里
                # 回实际值。部分 UEFI PXE 栈（浪潮/超聚变旧款）拿不到 tsize
                # 就认为协商失败直接放弃，所以这个选项必须应答。
                pass
        if requested_opts:
            self._log("info", f"TFTP 请求 {served} ← {addr[0]}（"
                              f"{' '.join(requested_opts)}）→ blksize={blksize}")
        if not self.option_negotiation:
            blksize = _DEFAULT_BLKSIZE
            want_opts.clear()

        try:
            size = target.stat().st_size
        except OSError as exc:
            self._send_error(addr, ERR_NOT_DEFINED, f"读取文件属性失败：{exc}")
            self.stats["errors"] += 1
            self._log("error", f"读取 {filename} 属性失败：{exc}")
            return

        # 每个传输使用独立 TID（临时端口），这是 TFTP 协议要求
        try:
            conn = self._new_transfer_socket()
            conn.settimeout(self.timeout)
        except OSError as exc:
            self._send_error(addr, ERR_NOT_DEFINED, f"无法创建传输通道：{exc}")
            self.stats["errors"] += 1
            self._log("error", f"为 {addr[0]} 创建 TFTP 传输通道失败：{exc}")
            return

        try:
            oack = self._build_oack(want_opts, blksize, size)
            if oack:
                # RFC 2347：OACK 之后**直接开始传数据**，不等 ACK 0。
                # 实测 PXE ROM 拿 tsize=0 探体积时，收到 OACK 就坐着等
                # DATA 1、永远不发 ACK 0——等它就把传输卡死（超时重传也
                # 于事无补），客户端只能重发 RRQ 再来一遍；实时动态里的
                # 「OACK 协商失败」就是这一步。发完 OACK 直接进 _send_file，
                # 客户端若补发 ACK 0，由 _send_and_wait_ack 忽略。
                try:
                    conn.sendto(oack, addr)
                except OSError as exc:
                    self.stats["errors"] += 1
                    self._log("error", f"OACK 发送失败：{served} → {addr[0]}：{exc}")
                    return
            sent = self._send_file(conn, addr, target, size, blksize, served)
            if sent is None:
                self.stats["errors"] += 1
                return

            self.stats["ok"] += 1
            self.stats["bytes"] += sent
            self._log("info", f"传输完成：{served} → {addr[0]}（{sent} 字节，blksize={blksize}）")
            self._record({"file": served, "client": addr[0], "bytes": sent,
                          "ok": True, "direction": "download", "blksize": blksize})
            if self._on_transfer:
                try:
                    self._on_transfer({"file": served, "client": addr[0],
                                       "bytes": sent, "ok": True, "direction": "download"})
                except Exception:  # noqa: BLE001 - 回调异常不能影响传输结果
                    pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _send_file(self, conn: socket.socket, addr: tuple[str, int], target: Path,
                   size: int, blksize: int, filename: str) -> Optional[int]:
        """分块发送文件，逐块等待 ACK；成功返回已发字节数。

        终止条件：读到不足一块（含空文件、以及体积恰为 blksize 整数倍时
        读出的 0 字节块）即结束。RFC 1350 要求整数倍场景必须补发这个空块，
        否则客户端无法判断传输结束，会一直等待直至超时。
        """
        sent = 0
        block = 0
        try:
            with open(target, "rb") as fh:
                while True:
                    chunk = fh.read(blksize)
                    block += 1
                    data = struct.pack(">HH", OP_DATA, block & 0xFFFF) + chunk
                    if not self._send_and_wait_ack(conn, data, addr, block):
                        self._log("error", f"传输超时：{filename} → {addr[0]} 第 {block} 块")
                        self._record({"file": filename, "client": addr[0],
                                      "bytes": sent, "ok": False, "direction": "download", "blksize": blksize})
                        return None
                    sent += len(chunk)
                    if len(chunk) < blksize:
                        break
        except OSError as exc:
            self._send_error(addr, ERR_NOT_DEFINED, f"读取文件失败：{exc}")
            self._log("error", f"读取 {filename} 失败：{exc}")
            return None
        return sent

    def _send_and_wait_ack(self, conn: socket.socket, pkt: bytes,
                           addr: tuple[str, int], block: int) -> bool:
        """发送一个报文并等待对应 ACK，带重传；成功返回 True。

        等待期间收到**更早块号**的 ACK（典型场景：OACK 之后客户端补发的
        ACK 0）时直接忽略并继续等——不当成丢包重传，否则每传一块都会
        被这些历史 ACK 拖着重发一次。超时才重传。
        """
        want = block & 0xFFFF
        ack_prefix = struct.pack(">H", OP_ACK)
        for _ in range(self.max_retries):
            if self._stop.is_set():
                return False
            try:
                conn.sendto(pkt, addr)
            except OSError:
                return False
            while True:                        # 单次发送后的接收窗口
                try:
                    data, peer = conn.recvfrom(1024)
                except socket.timeout:
                    break                      # 超时：重传
                except OSError:
                    return False
                if len(data) >= 2 and struct.unpack(">H", data[:2])[0] == OP_ERROR:
                    return False
                if len(data) >= 4 and data[:2] == ack_prefix:
                    got = struct.unpack(">H", data[2:4])[0]
                    if got == want:
                        return True
                    continue                    # 别的块号：忽略，继续等
        return False

    def _resolve_alias(self, filename: str) -> Optional[tuple[Path, str]]:
        """按固件硬编码的文件名找替代文件，返回 ``(路径, 实际文件名)``。

        两类兜底：

        1. **别名表**：``\\EFI\\BOOT\\BOOTX64.EFI`` / ``pxelinux.0`` 这类
           固件写死的名字 → 本服务实际部署的 iPXE 固件（见
           ``bootfiles.TFTP_NAME_ALIASES``）。只认基名，固件找的是
           "这个架构的引导程序"，与目录无关。
        2. **大小写**：Linux 上 ``IPXE.EFI`` 与 ``ipxe.efi`` 不是同一个
           文件，但固件确实会改成大写请求同一份文件。只扫根目录一层，
           带子目录的请求交给别名表处理，避免整树扫描。

        找不到返回 None，由调用方按"文件不存在"处理。
        """
        from .bootfiles import alias_candidates, normalize_tftp_name

        for cand in alias_candidates(filename):
            path = safe_resolve(self.root, cand)
            if readable_file(path):
                return path, cand

        key = normalize_tftp_name(filename)
        if not key or "/" in key:
            return None
        try:
            entries = list(os.scandir(self.root))
        except OSError:
            return None
        for entry in entries:
            try:
                if entry.is_file() and entry.name.lower() == key:
                    return self.root / entry.name, entry.name
            except OSError:
                continue
        return None

    def _build_oack(self, want: set[str], blksize: int, size: int) -> bytes:
        """按客户端请求的选项构造 OACK；没有可应答选项时返回空串。

        RFC 2347：OACK 里只能放客户端请求过的选项。我们只认
        ``blksize``（RFC 2348）与 ``tsize``（RFC 2349），其余选项
        （timeout / multicast / windowsize 等）直接不回应答——
        客户端会按默认值继续，这正是规范要求的行为。
        """
        payload = b""
        if "blksize" in want:
            payload += b"blksize\x00" + str(blksize).encode("ascii") + b"\x00"
        if "tsize" in want:
            payload += b"tsize\x00" + str(size).encode("ascii") + b"\x00"
        if "timeout" in want:
            payload += b"timeout\x00" + str(int(self.timeout)).encode("ascii") + b"\x00"
        if not payload or not self.option_negotiation:
            return b""
        return struct.pack(">H", OP_OACK) + payload

    def _handle_wrq(self, pkt: bytes, addr: tuple[str, int]) -> None:
        parts = pkt[2:].split(b"\x00")
        if len(parts) < 2:
            self._send_error(addr, ERR_ILLEGAL_OP, "无效写请求")
            return
        filename = parts[0].decode("utf-8", "replace")
        mode = parts[1].decode("ascii", "replace").lower()
        if mode != "octet":
            self._send_error(addr, ERR_ILLEGAL_OP, "仅支持 octet 写入")
            return
        target = safe_resolve(self.root, filename)
        if target is None:
            self._send_error(addr, ERR_ACCESS_VIOLATION, "非法文件名")
            self.stats["denied"] += 1
            return
        if target.exists() and not self.allow_overwrite:
            self._send_error(addr, ERR_ACCESS_VIOLATION, "目标文件已存在")
            self.stats["denied"] += 1
            return

        blksize = _DEFAULT_BLKSIZE
        want_opts: set[str] = set()
        opts = parts[2:]
        for index in range(0, len(opts) - 1, 2):
            name = opts[index].decode("ascii", "replace").lower()
            value = opts[index + 1].decode("ascii", "replace")
            if name == "blksize":
                try:
                    blksize = max(_MIN_BLKSIZE, min(int(value), _MAX_BLKSIZE))
                    want_opts.add(name)
                except ValueError:
                    pass
            elif name in {"tsize", "timeout"}:
                want_opts.add(name)
        if not self.option_negotiation:
            blksize = _DEFAULT_BLKSIZE
            want_opts.clear()

        try:
            conn = self._new_transfer_socket()
            conn.settimeout(self.timeout)
        except OSError as exc:
            self._send_error(addr, ERR_NOT_DEFINED, f"无法创建传输通道: {exc}")
            return

        received = 0
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "wb") as fh:
                oack = self._build_oack(want_opts, blksize, 0)
                if oack:
                    conn.sendto(oack, addr)
                    if not self._wait_ack(conn, addr, 0):
                        raise TimeoutError("等待 OACK 确认超时")
                expected = 1
                while True:
                    data, peer = conn.recvfrom(65535)
                    if len(data) < 4:
                        continue
                    opcode, block = struct.unpack(">HH", data[:4])
                    if opcode == OP_ERROR:
                        message = data[4:].split(b"\x00", 1)[0].decode("utf-8", "replace")
                        raise OSError(message or "客户端终止传输")
                    if opcode != OP_DATA or block != expected:
                        conn.sendto(struct.pack(">HH", OP_ACK, expected - 1), peer)
                        continue
                    payload = data[4:]
                    fh.write(payload)
                    received += len(payload)
                    conn.sendto(struct.pack(">HH", OP_ACK, expected), peer)
                    if len(payload) < blksize:
                        break
                    expected = (expected + 1) & 0xFFFF
            self.stats["writes"] += 1
            self.stats["upload_bytes"] += received
            self.stats["ok"] += 1
            self._log("info", f"上传完成：{filename} ← {addr[0]}（{received} 字节）")
            self._record({"file": filename, "client": addr[0], "bytes": received,
                          "ok": True, "direction": "upload", "blksize": blksize})
        except Exception as exc:
            self.stats["errors"] += 1
            self._log("error", f"上传失败：{filename} ← {addr[0]}：{exc}")
            self._record({"file": filename, "client": addr[0], "bytes": received,
                          "ok": False, "direction": "upload", "blksize": blksize})
        finally:
            conn.close()

    def _new_transfer_socket(self) -> socket.socket:
        if self.port_range:
            start, end = self.port_range
            for port in range(start, end + 1):
                conn = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    conn.bind((self.bind_ip, port))
                    return conn
                except OSError:
                    conn.close()
            raise OSError("本地传输端口池已耗尽")
        conn = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        conn.bind((self.bind_ip, 0))
        return conn

    def _wait_ack(self, conn: socket.socket, addr: tuple[str, int], block: int) -> bool:
        for _ in range(self.max_retries):
            try:
                data, _peer = conn.recvfrom(1024)
                if len(data) >= 4 and struct.unpack(">H", data[:2])[0] == OP_ACK:
                    if struct.unpack(">H", data[2:4])[0] == block:
                        return True
            except socket.timeout:
                continue
        return False

    def _send_error(self, addr: tuple[str, int], code: int, message: str) -> None:
        if self._sock is None:
            return
        payload = struct.pack(">HH", OP_ERROR, code) + message.encode("utf-8") + b"\x00"
        try:
            self._sock.sendto(payload, addr)
        except OSError:
            pass

    def _record(self, item: dict[str, Any]) -> None:
        with self._lock:
            self.transfers.insert(0, item)
            del self.transfers[200:]        # 只保留最近 200 条

    def recent_transfers(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(t) for t in self.transfers[:limit]]
    def list_files(self) -> list[dict[str, Any]]:
        """列出 TFTP 根目录下的引导文件（含体积），供页面展示。"""
        out: list[dict[str, Any]] = []
        if not self.root.is_dir():
            return out
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in sorted(filenames):
                if name.startswith("."):
                    continue
                full = Path(dirpath) / name
                try:
                    stat = full.stat()
                except OSError:
                    continue
                try:
                    rel = full.resolve().relative_to(self.root.resolve()).as_posix()
                except ValueError:
                    rel = name
                out.append({"name": rel, "size": stat.st_size,
                            "modified": int(stat.st_mtime)})
        return out
