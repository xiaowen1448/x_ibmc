"""远端日志拉取的传输层。

两种通道，对上暴露同一组原语，采集逻辑（runner）不关心底层是 SSH 还是 WinRM：

- ``SshTransport``：paramiko。Linux 直接用；Windows 只要装了
  OpenSSH Server 可选功能（Win10 1809+ / Server2019+，2022 起默认安装）
  也走这一条，与 Linux 共用全部采集代码。
- ``WinrmTransport``：内置极简 WS-Man 客户端（``requests`` + SOAP，Basic 认证）。
  服务器版默认开 ``Enable-PSRemoting`` 即可用，不引入第三方依赖。

两种通道都复用系统自带能力，不引入常驻客户端。
"""

from __future__ import annotations

import base64
import fnmatch
import logging
import os
import posixpath
import re
import shlex
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterable

log = logging.getLogger("xibmc.logpull.transports")

# 命令输出常见编码：Windows 中文版 systeminfo/wevtutil 走 OEM 代码页（936），
# 直接按 utf-8 解会乱码，这里按 utf-8 → gbk → 替换字符逐级回退。
_TEXT_ENCODINGS = ("utf-8", "gbk", "big5", "latin-1")


def decode_text(raw: bytes) -> str:
    for enc in _TEXT_ENCODINGS:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


@dataclass
class RemoteFile:
    """远端一个待下载的文件。"""

    path: str
    size: int = 0
    mtime: float = 0.0

    @property
    def name(self) -> str:
        return posixpath.basename(self.path.replace("\\", "/"))


@dataclass
class CommandResult:
    command: str
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


class TransportError(RuntimeError):
    """通道不可用 / 认证失败 / 执行失败。"""


class Transport:
    """传输抽象：runner 只依赖这五个方法。"""

    kind = "base"
    os_family = ""          # 连接后探测回填：linux | windows

    def connect(self) -> None:  # pragma: no cover - 接口声明
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - 接口声明
        raise NotImplementedError

    def run(self, command: str, timeout: float = 0) -> CommandResult:  # pragma: no cover
        raise NotImplementedError

    def list_matching(self, root: str, patterns: Iterable[str], recursive: bool,
                      max_files: int) -> list[RemoteFile]:  # pragma: no cover
        raise NotImplementedError

    def fetch(self, remote: RemoteFile, local_path: str) -> int:  # pragma: no cover
        raise NotImplementedError

    # ---- 共用工具 ----

    @staticmethod
    def match_name(name: str, patterns: Iterable[str]) -> bool:
        pats = [p for p in patterns if p]
        if not pats:
            return True
        low = name.lower()
        return any(fnmatch.fnmatch(low, p.lower()) for p in pats)

    @staticmethod
    def detect_os(text: str) -> str:
        low = (text or "").lower()
        if "windows" in low or "microsoft" in low or "win32" in low or "winnt" in low:
            return "windows"
        if "linux" in low or "darwin" in low or "gnu/" in low:
            return "linux"
        return ""


# ============================ SSH / SFTP ============================

class SshTransport(Transport):
    """paramiko SSH：SFTP 遍历/下载，exec_command 跑命令源。"""

    kind = "ssh"

    def __init__(self, host: str, port: int = 22, username: str = "",
                 password: str = "", key_path: str = "", timeout: float = 30.0,
                 sudo_password: str = "") -> None:
        self.host = host
        self.port = int(port or 22)
        self.username = username
        self.password = password
        self.key_path = key_path
        self.timeout = float(timeout or 30)
        self.sudo_password = sudo_password or password
        self._client: Any = None
        self._sftp: Any = None

    # ---- 生命周期 ----

    def connect(self) -> None:
        try:
            import paramiko
        except ImportError as exc:  # pragma: no cover - 依赖缺失
            raise TransportError("缺少 paramiko 依赖，请执行 pip install paramiko") from exc

        client = paramiko.SSHClient()
        # 现场机器证书指纹不固定（重装系统后 host key 会变），自动接受并记录，
        # 与远端主机的 SSH 编排保持一致
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=self.host, port=self.port,
                username=self.username or None, password=self.password or None,
                key_filename=self.key_path or None,
                timeout=self.timeout, banner_timeout=self.timeout,
                auth_timeout=self.timeout, allow_agent=not bool(self.password), look_for_keys=not bool(self.password),
            )
        except Exception as exc:  # noqa: BLE001 - 统一转成可展示的错误
            raise TransportError(f"SSH 连接失败 {self.host}:{self.port}："
                                 f"{exc.__class__.__name__}: {exc}") from exc
        client.get_transport().set_keepalive(30)
        self._client = client
        self._sftp = client.open_sftp()
        self.os_family = self._detect_os()

    def _detect_os(self) -> str:
        """分三步识别系统，避免用一条会把 Windows cmd 搞出副作用的探测命令。

        Windows OpenSSH 的默认 shell 是 cmd.exe：``uname`` 不存在（退出码 9009），
        但 ``ver`` 可用；Git Bash/WSL 下 ``uname`` 又能用，所以必须先试 uname。
        """
        try:
            res = self.run("uname -s", timeout=20)
            if res.exit_code == 0 and res.stdout.strip():
                text = res.stdout.lower()
                if "linux" in text:
                    return "linux"
                if "darwin" in text or "mingw" in text or "msys" in text or "cygwin" in text:
                    return "windows"
            res = self.run("cmd /c ver", timeout=20)
            if "windows" in res.stdout.lower():
                return "windows"
            res = self.run("powershell -NoProfile -Command \"$env:OS\"", timeout=30)
            if "windows" in res.stdout.lower():
                return "windows"
        except TransportError as exc:
            log.debug("系统探测失败 %s：%s", self.host, exc)
        return ""

    def close(self) -> None:
        for closer in (self._sftp, self._client):
            try:
                if closer is not None:
                    closer.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响主流程
                pass
        self._sftp = None
        self._client = None

    def __enter__(self) -> "SshTransport":
        self.connect()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    # ---- 命令 ----

    def run(self, command: str, timeout: float = 0) -> CommandResult:
        if self._client is None:
            raise TransportError("SSH 尚未连接")
        wait = float(timeout or self.timeout)
        try:
            _stdin, stdout, stderr = self._client.exec_command(
                command, timeout=wait, get_pty=False)
            out = stdout.read()
            err = stderr.read()
            code = stdout.channel.recv_exit_status()
        except Exception as exc:  # noqa: BLE001
            raise TransportError(f"SSH 执行失败：{exc.__class__.__name__}: {exc}") from exc
        return CommandResult(command=command, exit_code=int(code or 0),
                             stdout=decode_text(out), stderr=decode_text(err))

    def run_stream(self, command: str, timeout: float = 0, on_output: Any = None) -> CommandResult:
        if self._client is None:
            raise TransportError("SSH 尚未连接")
        wait = float(timeout or self.timeout)
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        stream_errors: list[Exception] = []

        def read_stream(stream: Any, lines: list[str]) -> None:
            try:
                while True:
                    raw = stream.readline()
                    if not raw:
                        break
                    text = (raw if isinstance(raw, str) else decode_text(raw)).rstrip("\r\n")
                    lines.append(text)
                    if on_output:
                        on_output(text)
            except Exception as exc:
                stream_errors.append(exc)

        try:
            _stdin, stdout, stderr = self._client.exec_command(command, timeout=wait, get_pty=False)
            stdout_thread = threading.Thread(target=read_stream, args=(stdout, stdout_lines), daemon=True)
            stderr_thread = threading.Thread(target=read_stream, args=(stderr, stderr_lines), daemon=True)
            stdout_thread.start()
            stderr_thread.start()
            code = stdout.channel.recv_exit_status()
            stdout_thread.join()
            stderr_thread.join()
            if stream_errors:
                raise TransportError(f"SSH 流式输出读取失败：{stream_errors[0]}")
        except Exception as exc:
            raise TransportError(f"SSH 流式执行失败：{exc.__class__.__name__}: {exc}") from exc
        return CommandResult(
            command=command,
            exit_code=int(code or 0),
            stdout="\n".join(stdout_lines),
            stderr="\n".join(stderr_lines),
        )

    def run_privileged(self, command: str, timeout: float = 0) -> CommandResult:
        """需要 root 的命令：非 root 时套 sudo -S（密码走 stdin，不进命令行）。"""
        if self.os_family == "windows":
            return self.run(command, timeout)
        if self._client is None:
            raise TransportError("SSH 尚未连接")
        if self.run("id -u", timeout=30).stdout.strip() == "0":
            return self.run(command, timeout)
        script = command.replace("'", "'\"'\"'")
        wait = float(timeout or self.timeout)
        try:
            stdin, stdout, stderr = self._client.exec_command(
                f"sudo -S -p '' sh -c '{script}'", timeout=wait)
            if self.sudo_password:
                stdin.write(self.sudo_password + "\n")
                stdin.flush()
            out, err = stdout.read(), stderr.read()
            code = stdout.channel.recv_exit_status()
        except Exception as exc:  # noqa: BLE001
            raise TransportError(f"SSH 执行失败：{exc.__class__.__name__}: {exc}") from exc
        return CommandResult(command=command, exit_code=int(code or 0),
                             stdout=decode_text(out), stderr=decode_text(err))

    def run_privileged_stream(self, command: str, timeout: float = 0,
                              on_output: Any = None) -> CommandResult:
        """执行 root 命令并实时输出；非 root 时通过 sudo -S 提权。"""
        if self.os_family == "windows":
            return self.run_stream(command, timeout, on_output)
        if self._client is None:
            raise TransportError("SSH 尚未连接")
        if self.run("id -u", timeout=30).stdout.strip() == "0":
            return self.run_stream(command, timeout, on_output)

        script = command.replace("'", "'\"'\"'")
        wait = float(timeout or self.timeout)
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        stream_errors: list[Exception] = []

        def read_stream(stream: Any, lines: list[str]) -> None:
            try:
                while True:
                    raw = stream.readline()
                    if not raw:
                        break
                    text = (raw if isinstance(raw, str) else decode_text(raw)).rstrip("\r\n")
                    lines.append(text)
                    if on_output:
                        on_output(text)
            except Exception as exc:
                stream_errors.append(exc)

        try:
            stdin, stdout, stderr = self._client.exec_command(
                f"sudo -S -p '' sh -c '{script}'", timeout=wait)
            if self.sudo_password:
                stdin.write(self.sudo_password + "\n")
                stdin.flush()
            stdout_thread = threading.Thread(target=read_stream, args=(stdout, stdout_lines), daemon=True)
            stderr_thread = threading.Thread(target=read_stream, args=(stderr, stderr_lines), daemon=True)
            stdout_thread.start()
            stderr_thread.start()
            code = stdout.channel.recv_exit_status()
            stdout_thread.join()
            stderr_thread.join()
            if stream_errors:
                raise TransportError(f"SSH 特权命令流式输出读取失败：{stream_errors[0]}")
        except Exception as exc:
            raise TransportError(f"SSH 特权命令执行失败：{exc.__class__.__name__}: {exc}") from exc
        return CommandResult(
            command=command,
            exit_code=int(code or 0),
            stdout="\n".join(stdout_lines),
            stderr="\n".join(stderr_lines),
        )

    # ---- 文件 ----

    def list_matching(self, root: str, patterns: Iterable[str], recursive: bool,
                      max_files: int) -> list[RemoteFile]:
        if self._sftp is None:
            raise TransportError("SSH 尚未连接")
        found: list[RemoteFile] = []
        stack = [root]
        visited = 0
        while stack and len(found) < max_files and visited < 20000:
            current = stack.pop()
            visited += 1
            try:
                entries = list(self._sftp.listdir_iter(current, read_aheads=64))
            except Exception as exc:  # noqa: BLE001 - 目录不存在/无权限：跳过
                log.debug("SFTP 列举失败 %s：%s", current, exc)
                continue
            for entry in entries:
                name = getattr(entry, "filename", "") or ""
                attr = getattr(entry, "st_mode", None)
                is_dir = bool(attr) and (int(attr) & 0o170000) == 0o040000
                if is_dir:
                    if recursive and name not in (".", ".."):
                        stack.append(posixpath.join(current, name))
                    continue
                if not self.match_name(name, patterns):
                    continue
                try:
                    st = self._sftp.stat(posixpath.join(current, name))
                except Exception:  # noqa: BLE001
                    continue
                found.append(RemoteFile(path=posixpath.join(current, name),
                                        size=int(st.st_size or 0),
                                        mtime=float(st.st_mtime or 0)))
                if len(found) >= max_files:
                    break
        found.sort(key=lambda f: f.mtime, reverse=True)
        return found

    def fetch(self, remote: RemoteFile, local_path: str) -> int:
        if self._sftp is None:
            raise TransportError("SSH 尚未连接")
        self._sftp.get(remote.path, local_path)
        return remote.size

    def put_text(self, remote_path: str, content: str) -> None:
        if self._sftp is None:
            raise TransportError("SSH 尚未连接")
        with self._sftp.open(remote_path, "w") as handle:
            handle.write(content)

    def read_text(self, remote_path: str) -> str:
        if self._sftp is None:
            raise TransportError("SSH 尚未连接")
        with self._sftp.open(remote_path, "r") as handle:
            return decode_text(handle.read())

    def put_file(self, remote_path: str, local_path: str, callback: Any = None) -> None:
        if self._sftp is None:
            raise TransportError("SSH 尚未连接")
        self._sftp.put(local_path, remote_path, callback=callback)

    def put_dir(self, remote_dir: str, local_dir: str, log: Any = None) -> None:
        if self._sftp is None:
            raise TransportError("SSH 尚未连接")

        def emit(text: str) -> None:
            if log:
                log(text)

        archive = f"{remote_dir}.tar.gz"
        staging = f"{remote_dir}.upload"
        emit(f"打包源代码目录：{local_dir}")
        with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as handle:
            temporary = handle.name
        try:
            with tarfile.open(temporary, "w:gz") as bundle:
                bundle.add(local_dir, arcname=".")
            emit(f"上传源代码压缩包：{os.path.getsize(temporary) / 1024 / 1024:.1f} MiB")
            channel = self._sftp.get_channel()
            try:
                channel.settimeout(120)
                self._sftp.put(temporary, archive)
            except Exception as exc:
                raise TransportError(f"上传源代码压缩包失败：{exc.__class__.__name__}: {exc}") from exc
            finally:
                channel.settimeout(None)
            quoted_dir = shlex.quote(remote_dir)
            quoted_staging = shlex.quote(staging)
            quoted_archive = shlex.quote(archive)
            extract = "import tarfile,sys; tarfile.open(sys.argv[1]).extractall(sys.argv[2])"
            cleanup = self.run(f"rm -rf {quoted_dir} {quoted_staging} && mkdir -p {quoted_staging}", timeout=30)
            if cleanup.exit_code != 0:
                raise TransportError(cleanup.stderr or "远端源码上传目录创建失败")
            emit("正在远端解压源代码")
            result = self.run(
                f"python3 -c {shlex.quote(extract)} {quoted_archive} {quoted_staging} && "
                f"mv {quoted_staging} {quoted_dir} && rm -f {quoted_archive}",
                timeout=300,
            )
            if result.exit_code != 0:
                raise TransportError(result.stderr or result.stdout or "远端源代码解压失败")
            emit("源代码上传完成")
        finally:
            try:
                os.unlink(temporary)
            except OSError:
                pass


# ============================ WinRM ============================

_WSMAN = "http://schemas.microsoft.com/wbem/wsman/1/windows/shell"
_WSMAN_URI_CMD = f"{_WSMAN}/cmd"
_NS = {
    "env": "http://www.w3.org/2003/05/soap-envelope",
    "a": "http://schemas.xmlsoap.org/ws/2004/08/addressing",
    "s": "http://www.w3.org/2003/05/soap-envelope",
    "wsm": "http://schemas.dmtf.org/wbem/wsman/1/wsman.xsd",
    "wsmb": "http://schemas.dmtf.org/wbem/wsman/1/wsman.xsd",
    "wsman": "http://schemas.dmtf.org/wbem/wsman/1/wsman.xsd",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "wsen": "http://schemas.xmlsoap.org/ws/2004/09/enumeration",
    "wst": "http://schemas.xmlsoap.org/ws/2004/09/transfer",
    "xml": "http://www.w3.org/XML/1998/namespace",
}


def _envelope(action: str, resource_uri: str, body: str, shell_id: str = "",
              endpoint: str = "", message_id: str = "") -> str:
    """拼一个最小可用的 WS-Man SOAP 信封。"""
    shell = (f'<wsmb:Shell ShellId="{shell_id}"/>' if shell_id else "")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="{_NS['s']}" xmlns:a="{_NS['a']}" xmlns:wsm="{_NS['wsm']}" xmlns:wsmb="{_NS['wsmb']}" xmlns:xsi="{_NS['xsi']}">
  <s:Header>
    <a:To>{endpoint or 'http://windows-host:5985/wsman'}</a:To>
    <wsm:ResourceURI s:mustUnderstand="true">{resource_uri}</wsm:ResourceURI>
    <a:Action s:mustUnderstand="true">{_WSMAN}/{action}</a:Action>
    <a:MessageID>uuid:{message_id or '00000000-0000-0000-0000-000000000000'}</a:MessageID>
    <a:ReplyTo><a:Address s:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2004/08/addressing/role/anonymous</a:Address></a:ReplyTo>
  </s:Header>
  <s:Body>{shell}{body}</s:Body>
</s:Envelope>"""


# 目录列举：一条 PowerShell 把匹配结果以 JSON 打出来，避免 N 次往返。
# 递归深度上限 6，现场 /opt、ProgramData 这类树太深，宁可少抓也不要跑不完。
_PS_LIST = r"""
$ErrorActionPreference = 'SilentlyContinue'
__PATLINE__
$root = __ROOT__
$out = New-Object System.Collections.ArrayList
function Walk($dir, $depth) {
  if ($depth -gt 6) { return }
  foreach ($f in Get-ChildItem -LiteralPath $dir -File -Force) {
    if ($pats | Where-Object { $f.Name -like $_ }) {
      [void]$out.Add([pscustomobject]@{
        path = $f.FullName
        size = [int64]$f.Length
        mtime = ([datetimeoffset]$f.LastWriteTimeUtc).ToUnixTimeSeconds()
      })
    }
  }
  if ($depth -lt 6 -and __RECURSE__) {
    foreach ($d in Get-ChildItem -LiteralPath $dir -Directory -Force) { Walk $d.FullName ($depth + 1) }
  }
}
if (Test-Path -LiteralPath $root) { Walk $root 0 }
$out | ConvertTo-Json -Compress -Depth 3
"""

# 单文件读取：分块 base64，避免一次回传爆掉 SOAP 消息上限
_PS_READ = r"""
$p = __PATH__
$chunk = 512KB
$fs = [System.IO.File]::OpenRead($p)
$buf = New-Object byte[] $chunk
while (($n = $fs.Read($buf, 0, $chunk)) -gt 0) {
  $b = New-Object byte[] $n
  [Array]::Copy($buf, 0, $b, 0, $n)
  [Convert]::ToBase64String($b)
}
$fs.Close()
"""


def _ps_quote(value: str) -> str:
    """PowerShell 单引号字符串字面量。"""
    return "'" + str(value).replace("'", "''") + "'"


def _encode_ps(script: str) -> str:
    """powershell -EncodedCommand 要求 UTF-16LE + base64。"""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _find(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.S)
    return m.group(1) if m else ""


def _xml_unescape(text: str) -> str:
    import html
    return html.unescape(text)


def _decode_stream(text: str) -> str:
    """解码 WinRM 的 stdout/stderr 分片。

    WS-Man 规定 Stream 内容是 base64（二进制安全），所以先按 base64 解；
    个别老实现直接发明文，解不动就原样返回。
    """
    if not text:
        return ""
    compact = "".join(text.split())
    try:
        return decode_text(base64.b64decode(compact, validate=True))
    except (ValueError, TypeError):
        return text


class WinrmTransport(Transport):
    r"""极简 WinRM 客户端：Basic 认证 + WS-Man SOAP。

    目标端要求（管理员 PowerShell，二选一）::

        方案 A：HTTP(5985) —— 需放开 Basic 与明文
          winrm set winrm/config/service/auth @{Basic="true"}
          winrm set winrm/config/service @{AllowUnencrypted="true"}

        方案 B：HTTPS(5986)
          New-Item -Path WSMan:\localhost\Listener -Transport HTTPS -Address * `
            -CertificateThumbPrint <证书指纹> -Force
    """

    kind = "winrm"

    def __init__(self, host: str, port: int = 5985, username: str = "",
                 password: str = "", use_tls: bool = False, timeout: float = 60.0) -> None:
        self.host = host
        self.port = int(port or 5985)
        self.username = username
        self.password = password
        self.use_tls = bool(use_tls)
        self.timeout = float(timeout or 60)
        self._session: Any = None
        self._shell_id = ""
        self.os_family = "windows"
        self._seq = 0

    @property
    def endpoint(self) -> str:
        scheme = "https" if self.use_tls else "http"
        return f"{scheme}://{self.host}:{self.port}/wsman"

    # ---- 生命周期 ----

    def connect(self) -> None:
        try:
            import requests
        except ImportError as exc:  # pragma: no cover - 依赖缺失
            raise TransportError("缺少 requests 依赖") from exc
        self._session = requests.Session()
        self._session.verify = False
        self._session.headers.update({
            "Content-Type": "application/soap+xml;charset=UTF-8",
            "Authorization": "Basic " + base64.b64encode(
                f"{self.username}:{self.password}".encode("utf-8")).decode("ascii"),
        })
        # create shell
        body = ("<Shell xmlns=\"http://schemas.microsoft.com/wbem/wsman/1/windows/shell\">"
                "<InputStreams>stdin</InputStreams>"
                "<OutputStreams>stdout stderr</OutputStreams></Shell>")
        resp = self._post("create", "http://schemas.microsoft.com/wbem/wsman/1/windows/shell/cmd",
                          body)
        shell_id = _find(r'ShellId="([^"]+)"', resp)
        if not shell_id:
            raise TransportError("WinRM 建 shell 失败：响应里没有 ShellId。"
                                 "请确认目标已 Enable-PSRemoting 且 Basic 认证可用")
        self._shell_id = shell_id
        probe = self.run("$PSVersionTable.OS; (Get-CimInstance Win32_OperatingSystem).Caption")
        self.os_family = self.detect_os(probe.stdout) or "windows"

    def close(self) -> None:
        if self._session is not None and self._shell_id:
            try:
                self._post("delete", _WSMAN_URI_CMD, "", shell_id=self._shell_id)
            except Exception:  # noqa: BLE001 - 关闭失败不影响主流程
                pass
        self._shell_id = ""
        if self._session is not None:
            try:
                self._session.close()
            except Exception:  # noqa: BLE001
                pass
        self._session = None

    def __enter__(self) -> "WinrmTransport":
        self.connect()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    # ---- SOAP 收发 ----

    def _post(self, action: str, resource_uri: str, body: str,
              shell_id: str = "") -> str:
        if self._session is None:
            raise TransportError("WinRM 尚未连接")
        self._seq += 1
        xml = _envelope(action, resource_uri, body, shell_id=shell_id,
                        endpoint=self.endpoint,
                        message_id="%032x" % self._seq)
        try:
            resp = self._session.post(self.endpoint, data=xml.encode("utf-8"),
                                      timeout=(10, self.timeout))
        except Exception as exc:  # noqa: BLE001
            raise TransportError(f"WinRM 请求失败 {self.endpoint}："
                                 f"{exc.__class__.__name__}: {exc}") from exc
        text = resp.text or ""
        if resp.status_code == 401:
            raise TransportError(
                "WinRM 认证失败（HTTP 401）：账号密码不对，或服务端未允许 Basic 认证。"
                "目标机执行：winrm set winrm/config/service/auth @{Basic=\"true\"}；"
                "winrm set winrm/config/service @{AllowUnencrypted=\"true\"}")
        if resp.status_code >= 400:
            # 把 SOAP Fault 的文本原因提出来，运维看得懂
            reason = (_find(r"<[A-Za-z0-9]*:?Text>(.*?)</[A-Za-z0-9]*:?Text>", text)
                      or _find(r"<[A-Za-z0-9]*:?faultstring>(.*?)</[A-Za-z0-9]*:?faultstring>", text)
                      or text[:300])
            raise TransportError(f"WinRM HTTP {resp.status_code}：{reason}")
        fault = _find(r"<[A-Za-z0-9]*:?Reason>.*?<[A-Za-z0-9]*:?Text>(.*?)</[A-Za-z0-9]*:?Text>", text)
        if fault:
            raise TransportError(f"WinRM 错误：{fault}")
        return text

    def _run_powershell(self, script: str, timeout: float = 0) -> CommandResult:
        """powershell -EncodedCommand 执行，轮询 receive 直到 CommandState 结束。"""
        encoded = _encode_ps(script)
        body = ('<CommandLine CommandId="x1" xmlns="'
                'http://schemas.microsoft.com/wbem/wsman/1/windows/shell">'
                '<Command>powershell</Command>'
                '<Arguments>-NoProfile</Arguments><Arguments>-NonInteractive</Arguments>'
                '<Arguments>-ExecutionPolicy</Arguments><Arguments>Bypass</Arguments>'
                f'<Arguments>-EncodedCommand</Arguments><Arguments>{encoded}</Arguments>'
                '</CommandLine>')
        resp = self._post("command", _WSMAN_URI_CMD, body, shell_id=self._shell_id)
        command_id = _find(r'CommandId="([^"]+)"', resp)
        if not command_id:
            return CommandResult(command=script, exit_code=1,
                                 stderr="WinRM 未返回 CommandId：" + resp[:200])

        self._seq += 1
        receive_body = (
            f'<Receive SequenceId="{self._seq}" CommandId="{command_id}">'
            f'<Stream Name="stdout" CommandId="{command_id}"/>'
            f'<Stream Name="stderr" CommandId="{command_id}"/>'
            f'</Receive>')
        deadline = time.monotonic() + float(timeout or self.timeout)
        out_chunks: list[str] = []
        err_chunks: list[str] = []
        while True:
            data = self._post("receive", _WSMAN_URI_CMD, receive_body,
                              shell_id=self._shell_id)
            for name, payload in re.findall(
                    r'<Stream\b[^>]*\bName="(stdout|stderr)"[^>]*>(.*?)</Stream>',
                    data, re.S):
                (out_chunks if name == "stdout" else err_chunks).append(
                    _decode_stream(_xml_unescape(payload)))
            # 真实 WinRM 的 State 是完整 URI（…/CommandState/Done），也兼容裸 "Done"
            state_attr = _find(r'<CommandState\b[^>]*\bState="([^"]*)"', data)
            if state_attr.endswith("Done") or "CommandState/Done" in data:
                code_txt = (_find(r'ExitCode="(-?\d+)"', data)
                            or _find(r"<[A-Za-z0-9]*:?ExitCode>(-?\d+)</[A-Za-z0-9]*:?ExitCode>", data))
                return CommandResult(command=script,
                                     exit_code=int(code_txt) if code_txt else 0,
                                     stdout="".join(out_chunks),
                                     stderr="".join(err_chunks))
            if state_attr.endswith("Failed") or "CommandState/Failed" in data:
                return CommandResult(command=script, exit_code=1,
                                     stdout="".join(out_chunks),
                                     stderr="".join(err_chunks) or "WinRM 命令失败")
            if time.monotonic() > deadline:
                raise TransportError(f"WinRM 执行超时（{timeout or self.timeout}s）")
            time.sleep(0.3)

    # ---- 传输接口 ----

    def run(self, command: str, timeout: float = 0) -> CommandResult:
        return self._run_powershell(command, timeout)

    def list_matching(self, root: str, patterns: Iterable[str], recursive: bool,
                      max_files: int) -> list[RemoteFile]:
        pats = [p for p in patterns if p] or ["*"]
        pat_line = "$pats = @(" + ", ".join(_ps_quote(p) for p in pats) + ")"
        script = (_PS_LIST
                  .replace("__PATLINE__", pat_line)
                  .replace("__ROOT__", _ps_quote(root))
                  .replace("__RECURSE__", "$true" if recursive else "$false"))
        res = self.run(script)
        text = (res.stdout or "").strip()
        if not text or text in ("null", "[]"):
            return []
        import json
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            # 单条结果时 ConvertTo-Json 给的是对象不是数组
            try:
                data = [json.loads(text)]
            except json.JSONDecodeError:
                return []
        if isinstance(data, dict):
            data = [data]
        files = [RemoteFile(path=str(d.get("path") or ""),
                            size=int(d.get("size") or 0),
                            mtime=float(d.get("mtime") or 0))
                 for d in data if d.get("path")]
        files.sort(key=lambda f: f.mtime, reverse=True)
        return files[:max_files]

    def fetch(self, remote: RemoteFile, local_path: str) -> int:
        script = _PS_READ.replace("__PATH__", _ps_quote(remote.path))
        res = self.run(script)
        total = 0
        with open(local_path, "wb") as fh:
            for line in (res.stdout or "").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = base64.b64decode(line, validate=False)
                except (ValueError, TypeError):
                    continue
                fh.write(payload)
                total += len(payload)
        return total



def open_transport(host: str, port: int, transport: str, username: str,
                   password: str, timeout: float = 30.0) -> Transport:
    """按通道类型建立连接并完成系统探测。"""
    if transport == "ssh":
        return SshTransport(host, port, username, password, timeout=timeout)
    if transport == "winrm":
        return WinrmTransport(host, port or 5985, username, password,
                              use_tls=int(port) == 5986, timeout=timeout)
    raise TransportError(f"未知传输通道：{transport}")
