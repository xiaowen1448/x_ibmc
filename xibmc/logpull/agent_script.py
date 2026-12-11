r"""推送模式的收集脚本生成。

"是否需要专用客户端？"——不需要常驻进程。给目标机装一个**计划任务**，
由系统调度、跑完即退，把日志打包 POST 到平台：

- Windows：``schtasks`` 注册每日/一次性任务，脚本用 PowerShell 写成；
- Linux：``crontab`` 加一行，脚本用 bash 写成。

这条路解决"带外网隔离、只允许出站"的场景：目标机不需要开任何入站端口，
平台也拿不到目标机的账号（运维自己掌握凭据）。
"""

from __future__ import annotations

import base64
from typing import Any

# 平台侧接收上传的路径（脚本里写全路径，避免依赖默认页）
UPLOAD_PATH = "/api/log-pull/upload"

_WINDOWS_PS1 = r"""# x_ibmc 日志收集脚本（Windows / 推送模式）
# 用法：
#   powershell -ExecutionPolicy Bypass -File x-ibmc-logpush.ps1
# 计划任务（管理员）：
#   schtasks /Create /TN "x_ibmc log push" /SC DAILY /ST 02:00 ^
#     /RL HIGHEST /TR "powershell -ExecutionPolicy Bypass -File C:\x_ibmc\x-ibmc-logpush.ps1"
#
# 不需要常驻客户端：跑完即退。参数 -Server / -Token 可用环境变量覆盖。

param(
    [string]$Server = "__SERVER__",
    [string]$Token = "__TOKEN__",
    [string]$OutDir = "$env:TEMP\x-ibmc-logs",
    [int]$KeepDays = 7
)

$ErrorActionPreference = 'Continue'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$host_ = $env:COMPUTERNAME
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

# ---- 1. 事件日志（文本，体积小，最常用）----
$events = Join-Path $OutDir "events"
New-Item -ItemType Directory -Force -Path $events | Out-Null
foreach ($log in @('System', 'Application')) {
    wevtutil query-events $log /count:500 /rd:true /f:text |
        Out-File -FilePath (Join-Path $events "$log.txt") -Encoding utf8
}

# ---- 2. 常见日志目录 ----
$dirs = @(
    "$env:SystemRoot\Logs",
    "$env:SystemRoot\Panther",
    "$env:SystemRoot\Temp",
    "$env:SystemRoot\INF",
    "$env:SystemRoot\System32\winevt\Logs",
    "$env:SystemRoot\Minidump",
    "$env:ProgramData"
)
$copied = Join-Path $OutDir "files"
New-Item -ItemType Directory -Force -Path $copied | Out-Null
foreach ($d in $dirs) {
    if (-not (Test-Path -LiteralPath $d)) { continue }
    $name = ($d -replace '[:\\]', '_').Trim('_')
    $target = Join-Path $copied $name
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Get-ChildItem -LiteralPath $d -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in '.log', '.etl', '.evtx', '.xml', '.dmp', '.txt' -and
                       $_.Length -lt 64MB } |
        ForEach-Object {
            try {
                Copy-Item -LiteralPath $_.FullName -Destination $target -Force -ErrorAction SilentlyContinue
            } catch { }
        }
}

# ---- 3. 系统信息 ----
systeminfo | Out-File -FilePath (Join-Path $OutDir "systeminfo.txt") -Encoding utf8
Get-HotFix | Sort-Object InstalledOn -Descending |
    Select-Object -First 40 | Format-Table -AutoSize |
    Out-File -FilePath (Join-Path $OutDir "hotfix.txt") -Encoding utf8

# ---- 4. 打包并上传 ----
$zip = Join-Path $env:TEMP "x-ibmc-logs-$host_-$stamp.zip"
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path (Join-Path $OutDir '*') -DestinationPath $zip -Force

# 走 -InFile 而不是 -Form：PowerShell 5.1（Server 2016/2019 默认）没有 -Form 参数
$q = "host=" + [uri]::EscapeDataString($host_) + "&kind=windows&token=" + [uri]::EscapeDataString($Token)
$uri = "$Server/api/log-pull/upload?$q"
try {
    $resp = Invoke-WebRequest -Uri $uri -Method Post -UseBasicParsing `
        -Headers @{ 'X-Xibmc-Token' = $Token } `
        -InFile $zip -ContentType 'application/octet-stream' -TimeoutSec 600
    Write-Host "upload ok: $($resp.StatusCode)"
} catch {
    Write-Host "upload failed: $($_.Exception.Message)"
    exit 1
}

# ---- 5. 清理本地临时文件 ----
Get-ChildItem -Path $env:TEMP -Filter 'x-ibmc-logs-*' -File |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
    Remove-Item -Force -ErrorAction SilentlyContinue
exit 0
"""

_LINUX_SH = r"""#!/usr/bin/env bash
# x_ibmc 日志收集脚本（Linux / 推送模式）
# 用法：
#   chmod +x x-ibmc-logpush.sh && ./x-ibmc-logpush.sh
# 计划任务（每日 02:00）：
#   (crontab -l 2>/dev/null; echo "0 2 * * * /opt/x-ibmc-logpush.sh") | crontab -
set -u

SERVER="__SERVER__"
TOKEN="__TOKEN__"
OUT="$(mktemp -d /tmp/x-ibmc-logs.XXXXXX)"
STAMP="$(date +%Y%m%d-%H%M%S)"
HOST_NAME="$(hostname)"

mkdir -p "$OUT/files"

# 1. 日志目录
for d in /var/log /var/crash; do
  [ -d "$d" ] || continue
  name="$(echo "$d" | tr '/' '_')"
  mkdir -p "$OUT/files$name"
  find "$d" -maxdepth 3 -type f \( -name '*.log' -o -name '*.log.*' -o -name 'messages*' \
       -o -name 'syslog*' -o -name 'dmesg*' -o -name 'secure*' -o -name 'audit.log*' \) \
       -size -64M 2>/dev/null | while read -r f; do
    cp -a "$f" "$OUT/files$name/" 2>/dev/null || true
  done
done

# 2. 命令输出
journalctl --no-pager -b -o short-precise > "$OUT/files/journal-boot.log" 2>/dev/null || true
journalctl --no-pager -b -1 -o short-precise > "$OUT/files/journal-prev.log" 2>/dev/null || true
dmesg -T > "$OUT/files/dmesg.log" 2>/dev/null || true
systemctl --failed --no-pager > "$OUT/files/systemctl-failed.log" 2>/dev/null || true
{ uname -a; echo; cat /etc/os-release; echo; lscpu; echo; lsblk; echo; ip -br addr; } \
  > "$OUT/files/hw-info.log" 2>/dev/null || true

# 3. 打包上传
ZIP="/tmp/x-ibmc-logs-${HOST_NAME}-${STAMP}.tar.gz"
tar -czf "$ZIP" -C "$OUT" . 2>/dev/null
if command -v curl >/dev/null 2>&1; then
  curl -sS -m 600 -X POST -H "X-Xibmc-Token: $TOKEN" \
    -F "file=@${ZIP}" -F "host=${HOST_NAME}" -F "kind=linux" -F "token=${TOKEN}" \
    "${SERVER}${UPLOAD_PATH}" && echo "upload ok"
else
  echo "缺少 curl，无法上传（包已保留：$ZIP）" >&2
  exit 1
fi

rm -rf "$OUT" "$ZIP"
find /tmp -maxdepth 1 -name 'x-ibmc-logs-*' -mtime +7 -exec rm -f {} \; 2>/dev/null || true
exit 0
"""


def _server(server: str = "") -> str:
    """上传地址：优先用调用方给的，其次本机 PXE 解析出来的可达地址。"""
    if server:
        return str(server).rstrip("/")
    try:
        from ..pxe_local import get_config, resolve_media_base_url
        base, _warn = resolve_media_base_url(get_config().get("nic_ip", ""))
        if base:
            return base.rstrip("/")
    except Exception:  # noqa: BLE001 - 解析失败时退回静态配置
        pass
    from .. import config
    if config.HOST and config.HOST != "0.0.0.0":
        return f"http://{config.HOST}:{config.PORT}"
    return "http://127.0.0.1:8787"


def render_push_script(os_family: str, server: str = "", token: str = "") -> str:
    """生成推送收集脚本文本。"""
    base = _server(server)
    token = token or ""
    if os_family == "windows":
        return (_WINDOWS_PS1
                .replace("__SERVER__", base)
                .replace("__TOKEN__", token))
    return (_LINUX_SH
            .replace("__SERVER__", base)
            .replace("__TOKEN__", token))


def push_install_hint(os_family: str) -> str:
    """把脚本落到目标机上并注册计划任务的命令。"""
    if os_family == "windows":
        return (
            "1) 把脚本保存到目标机 C:\\x_ibmc\\x-ibmc-logpush.ps1\n"
            "2) 注册每日任务（管理员 PowerShell）：\n"
            "   schtasks /Create /TN \"x_ibmc log push\" /SC DAILY /ST 02:00 /RL HIGHEST "
            "/TR \"powershell -ExecutionPolicy Bypass -File C:\\x_ibmc\\x-ibmc-logpush.ps1\"\n"
            "3) 立即试跑一次：powershell -ExecutionPolicy Bypass -File C:\\x_ibmc\\x-ibmc-logpush.ps1\n"
            "4) 在「日志拉取」页刷新，即可看到推送上来的包"
        )
    return (
        "1) 把脚本保存到目标机 /opt/x-ibmc-logpush.sh 并 chmod +x\n"
        "2) 注册每日任务：\n"
        "   (crontab -l 2>/dev/null; echo \"0 2 * * * /opt/x-ibmc-logpush.sh\") | crontab -\n"
        "3) 立即试跑一次：/opt/x-ibmc-logpush.sh\n"
        "4) 在「日志拉取」页刷新，即可看到推送上来的包"
    )


def script_name(os_family: str) -> str:
    return ("x-ibmc-logpush.ps1" if os_family == "windows"
            else "x-ibmc-logpush.sh")


def script_media_type(os_family: str) -> str:
    return ("text/plain; charset=utf-8" if os_family == "windows"
            else "text/x-shellscript; charset=utf-8")


def describe() -> dict[str, Any]:
    return {
        "upload_path": UPLOAD_PATH,
        "server": _server(),
        "windows": {"name": script_name("windows"), "hint": push_install_hint("windows")},
        "linux": {"name": script_name("linux"), "hint": push_install_hint("linux")},
    }


def b64(text: str) -> str:
    """给"一键部署"按钮用：把脚本编码后塞进远程执行命令。"""
    return base64.b64encode(text.encode("utf-8")).decode("ascii")
