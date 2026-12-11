"""远端日志拉取的日志源定义。

全部是纯数据（dataclass + 字典），不碰网络也不碰文件系统，
因此可以单独测试，也便于后续按现场需要增删源。

两类源：
- ``PathSource``：远端目录/文件，按 glob 匹配后整文件下载；
- ``CommandSource``：远端命令（journalctl / wevtutil / systeminfo 这类），
  把 stdout 落地成一个文本文件——事件日志、内核环形缓冲都只能这么取。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable
LINUX = "linux"
WINDOWS = "windows"

_MB = 1024 ** 2


@dataclass(frozen=True)
class PathSource:
    key: str
    label: str
    os: str                                  # linux | windows
    path: str                                # 远端绝对路径
    patterns: tuple[str, ...] = ()           # 文件名 glob，空表示全部
    recursive: bool = True
    max_files: int = 200                     # 单个源的文件数上限
    max_bytes: int = 32 * _MB                # 单文件体积上限
    optional: bool = True                    # 路径不存在不算失败
    note: str = ""


@dataclass(frozen=True)
class CommandSource:
    key: str
    label: str
    os: str
    command: str                             # linux: shell；windows: powershell
    filename: str                            # 落地文件名
    sudo: bool = False
    optional: bool = True
    note: str = ""


@dataclass(frozen=True)
class SourceGroup:
    """给前端用的分组视图：把源按"系统信息 / 事件日志 / 安装日志"归类。"""

    label: str
    keys: tuple[str, ...]
    os: str


# ============================ Linux ============================

LINUX_SOURCES: tuple[Any, ...] = (
    PathSource(
        key="linux-var-log", label="/var/log 全部日志", os=LINUX, path="/var/log",
        patterns=("*.log", "*.log.*", "messages", "messages.*", "syslog", "syslog.*",
                  "dmesg*", "secure", "secure.*", "boot.log", "cron", "cron.*",
                  "auth.log", "kern.log", "yaft", "btmp", "wtmp", "lastlog"),
        recursive=True, max_files=400, max_bytes=64 * _MB,
        note="syslog/messages/dmesg/secure 等，含轮转归档；"
             "audit 子目录由「审计日志」单独采集，避免大文件重复下载",
    ),
    PathSource(
        key="linux-audit", label="审计日志 /var/log/audit", os=LINUX,
        path="/var/log/audit", patterns=("audit.log", "audit.log.*"),
        recursive=False, max_files=50, max_bytes=128 * _MB,
    ),
    PathSource(
        key="linux-crash", label="崩溃转储 /var/crash", os=LINUX,
        path="/var/crash", patterns=(), recursive=True, max_files=20, max_bytes=64 * _MB,
    ),
    PathSource(
        key="linux-sa", label="性能采样 /var/log/sa", os=LINUX,
        path="/var/log/sa", patterns=(), recursive=False, max_files=100, max_bytes=8 * _MB,
        note="sysstat 历史采样，排查性能问题用",
    ),
    PathSource(
        key="linux-app-logs", label="应用日志 /opt、/srv", os=LINUX,
        path="/opt", patterns=("*.log", "*.log.*", "*.out"),
        recursive=True, max_files=200, max_bytes=64 * _MB, optional=True,
        note="自研组件常把日志放 /opt，递归较慢，超时会自动跳过",
    ),
    CommandSource(
        key="linux-journal-boot", label="systemd 日志（本次启动）", os=LINUX,
        command="journalctl --no-pager -b -o short-precise", filename="journal-boot.log",
        sudo=False, note="journalctl 需要 root 或 systemd-journal 组才能看全",
    ),
    CommandSource(
        key="linux-journal-prev", label="systemd 日志（上次启动）", os=LINUX,
        command="journalctl --no-pager -b -1 -o short-precise", filename="journal-prev.log",
        optional=True,
    ),
    CommandSource(
        key="linux-dmesg", label="内核环形缓冲 dmesg", os=LINUX,
        command="dmesg -T 2>/dev/null || dmesg", filename="dmesg.log",
    ),
    CommandSource(
        key="linux-failed-units", label="失败单元 systemctl --failed", os=LINUX,
        command="systemctl --failed --no-pager; echo; systemctl list-units --state=failed --no-pager",
        filename="systemctl-failed.log",
    ),
    CommandSource(
        key="linux-services", label="系统服务日志与状态", os=LINUX,
        command="systemctl list-units --type=service --all --no-pager; echo; "
                "systemctl list-unit-files --type=service --no-pager; echo; "
                "journalctl --no-pager -u cron -u sshd -u systemd-journald "
                "-u NetworkManager --since '-7 days'",
        filename="system-services.log", sudo=False,
    ),
    CommandSource(
        key="linux-hw-info", label="硬件/系统信息", os=LINUX,
        command="uname -a; echo; cat /etc/os-release; echo; lscpu; echo; lsblk; "
                "echo; ip -br addr; echo; dmidecode -s system-serial-number 2>/dev/null",
        filename="hw-info.log", sudo=False,
    ),
)

# ============================ Windows ============================

WINDOWS_SOURCES: tuple[Any, ...] = (
    PathSource(
        key="win-cbs", label="组件存储日志 C:\\Windows\\Logs", os=WINDOWS,
        path=r"C:\Windows\Logs", patterns=("*.log", "*.etl", "*.xml"),
        recursive=True, max_files=200, max_bytes=128 * _MB,
        note="CBS / DISM / WindowsUpdate，排查补丁与组件损坏",
    ),
    PathSource(
        key="win-panther", label="安装日志 C:\\Windows\\Panther", os=WINDOWS,
        path=r"C:\Windows\Panther", patterns=("*.log", "*.xml", "*.ini", "*.el"),
        recursive=True, max_files=200, max_bytes=64 * _MB,
        note="无人值守安装（unattend）全过程日志，装机排障第一现场",
    ),
    PathSource(
        key="win-setupapi", label="设备安装日志 setupapi.dev.log", os=WINDOWS,
        path=r"C:\Windows\INF", patterns=("setupapi.dev.log", "setupapi.app.log",
                                          "setupapi.dev.log.*"),
        recursive=False, max_files=10, max_bytes=32 * _MB,
        note="驱动安装/枚举问题看这里",
    ),
    PathSource(
        key="win-temp", label="C:\\Windows\\Temp 临时日志", os=WINDOWS,
        path=r"C:\Windows\Temp", patterns=("*.log", "*.txt", "*.etl"),
        recursive=False, max_files=200, max_bytes=64 * _MB,
    ),
    PathSource(
        key="win-programdata", label="C:\\ProgramData 应用日志", os=WINDOWS,
        path=r"C:\ProgramData", patterns=("*.log",), recursive=True, max_files=200,
        max_bytes=32 * _MB, note="递归较慢，超时会自动跳过",
    ),
    PathSource(
        key="win-winevt", label="事件日志文件 winevt\\Logs", os=WINDOWS,
        path=r"C:\Windows\System32\winevt\Logs", patterns=("*.evtx",),
        recursive=False, max_files=40, max_bytes=256 * _MB,
        note="二进制，仅整包下载后在本机事件查看器里分析",
    ),
    PathSource(
        key="win-minidump", label="蓝屏转储 C:\\Windows\\Minidump", os=WINDOWS,
        path=r"C:\Windows\Minidump", patterns=("*.dmp",),
        recursive=False, max_files=20, max_bytes=512 * _MB, optional=True,
        note="体积大，默认不勾选",
    ),
    CommandSource(
        key="win-evt-system", label="系统事件（最近 500 条）", os=WINDOWS,
        command="wevtutil query-events System /count:500 /rd:true /f:text",
        filename="event-System.txt",
    ),
    CommandSource(
        key="win-evt-application", label="应用程序事件（最近 500 条）", os=WINDOWS,
        command="wevtutil query-events Application /count:500 /rd:true /f:text",
        filename="event-Application.txt",
    ),
    CommandSource(
        key="win-system-info", label="硬件/系统信息", os=WINDOWS,
        command="systeminfo; Get-HotFix | Sort-Object InstalledOn -Descending | "
                "Select-Object -First 40 | Format-Table -AutoSize",
        filename="systeminfo.txt",
    ),
    CommandSource(
        key="win-services", label="服务与启动项", os=WINDOWS,
        command="Get-Service | Where-Object Status -eq 'Stopped' | Format-Table -AutoSize; "
                "Get-CimInstance Win32_StartupCommand | Format-Table -AutoSize",
        filename="services-startup.txt",
    ),
    CommandSource(
        key="win-updates", label="更新安装记录", os=WINDOWS,
        command="Get-WinEvent -FilterHashtable @{LogName='Setup'; ProviderName='Microsoft-Windows-Servicing'} "
                "-MaxEvents 200 -ErrorAction SilentlyContinue | "
                "Select-Object TimeCreated, Id, Message | Format-List",
        filename="windows-update-setup.txt", optional=True,
    ),
)

ALL_SOURCES: dict[str, Any] = {
    s.key: s for s in (*LINUX_SOURCES, *WINDOWS_SOURCES)
}

# 新建任务时的默认勾选：装机排障最常用、体积可控的一组
DEFAULT_SOURCES: dict[str, tuple[str, ...]] = {
    LINUX: (
        "linux-var-log", "linux-journal-boot", "linux-dmesg",
        "linux-failed-units", "linux-hw-info",
    ),
    WINDOWS: (
        "win-panther", "win-cbs", "win-setupapi", "win-evt-system",
        "win-system-info",
    ),
}

GROUPS: tuple[SourceGroup, ...] = (
    SourceGroup(label="系统日志", keys=(
        "linux-var-log", "linux-journal-boot", "linux-journal-prev", "linux-dmesg",
        "linux-failed-units", "linux-hw-info", "win-cbs", "win-setupapi",
        "linux-services", "win-system-info", "win-services"), os=""),
    SourceGroup(label="事件日志", keys=(
        "linux-audit", "win-evt-system", "win-evt-application", "win-updates",
        "win-winevt"), os=""),
    SourceGroup(label="安装/装机日志", keys=(
        "win-panther", "win-temp", "linux-crash"), os=""),
    SourceGroup(label="应用与性能", keys=(
        "linux-sa", "linux-app-logs", "win-programdata", "win-minidump"), os=""),
)


def source_catalog(os_family: str = "") -> list[dict[str, Any]]:
    """给前端的源清单（含分组）。"""
    items = []
    for src in ALL_SOURCES.values():
        if os_family and src.os != os_family:
            continue
        items.append({
            "key": src.key,
            "label": src.label,
            "os": src.os,
            "kind": "path" if isinstance(src, PathSource) else "command",
            "path": getattr(src, "path", ""),
            "command": getattr(src, "command", ""),
            "note": src.note,
            "default": src.key in DEFAULT_SOURCES.get(src.os, ()),
            "group": next((g.label for g in GROUPS if src.key in g.keys), "其它"),
        })
    return items


def resolve_sources(keys: Iterable[str], os_family: str) -> list[Any]:
    """把 key 列表解析成源对象；``all`` 展开为该系统的全部源。

    ``os_family`` 为 auto/未知时尽量按 key 的前缀判断归属，
    解析后由 runner 在探测到真实系统后再过滤一次。
    """
    resolved: list[Any] = []
    for key in keys:
        key = str(key or "").strip()
        if not key:
            continue
        if key in ("all", "*"):
            resolved.extend(s for s in ALL_SOURCES.values() if s.os == os_family)
            continue
        src = ALL_SOURCES.get(key)
        if src is None:
            continue
        resolved.append(src)
    # 去重（保持顺序）
    seen: set[str] = set()
    out: list[Any] = []
    for src in resolved:
        if src.key not in seen:
            seen.add(src.key)
            out.append(src)
    return out


def filter_by_os(sources: Iterable[Any], os_family: str) -> list[Any]:
    """探测到真实系统后，丢掉不属于该系统的源。"""
    if not os_family:
        return list(sources)
    return [s for s in sources if s.os == os_family]


def default_keys(os_family: str) -> tuple[str, ...]:
    return DEFAULT_SOURCES.get(os_family, ())


def describe(source: Any) -> dict[str, Any]:
    """任务详情里展示每个源抓到了什么。"""
    return {
        "key": source.key,
        "label": source.label,
        "kind": "path" if isinstance(source, PathSource) else "command",
        "os": source.os,
        "note": source.note,
    }
