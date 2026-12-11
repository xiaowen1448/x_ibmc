"""传输探测：目标机器开哪条通道，决定用 SSH 还是 WinRM。

只做 TCP 端口探测，不建立会话、不带凭据，因此可以随便调（前端"测试连通性"
按钮直接用）。探测结果交给 :func:`pick_transport` 决策。
"""

from __future__ import annotations

import socket
from typing import Any

# 端口 → 通道。Windows 上 OpenSSH 与 WinRM 可能同时开着，顺序即优先级：
# SSH 与 Linux 共用一条采集链路，能省掉一半代码，所以排前面。
PROBE_PORTS: tuple[tuple[int, str], ...] = (
    (22, "ssh"),
    (5985, "winrm"),
    (5986, "winrm"),
)


def tcp_probe(host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, "端口可连"
    except socket.timeout:
        return False, "连接超时"
    except OSError as exc:
        return False, f"{exc.__class__.__name__}: {exc}"


def probe_transports(host: str, port: int = 0, timeout: float = 3.0,
                     os_family: str = "") -> dict[str, Any]:
    """TCP 端口探测，给出候选通道列表。

    指定了 ``port`` 时只探测该端口，通道类型按端口猜（5985/5986 → WinRM，其余 → SSH）；
    未指定时按 ``PROBE_PORTS`` 全探。
    """
    if port:
        kind = "winrm" if int(port) in (5985, 5986) else "ssh"
        candidates = [(int(port), kind)]
    else:
        candidates = list(PROBE_PORTS)
    available: list[dict[str, Any]] = []
    for prt, kind in candidates:
        ok, detail = tcp_probe(host, prt, timeout)
        available.append({"port": prt, "transport": kind, "reachable": ok,
                          "detail": detail})
    return {"host": host, "os_family": os_family, "candidates": available}


def pick_transport(probe: dict[str, Any], preferred: str = "auto") -> tuple[str, int]:
    """按探测结果与用户偏好选出 ``(transport, port)``；都不通时返回 ``("", 0)``。"""
    reachable = [c for c in probe.get("candidates", []) if c.get("reachable")]
    if preferred and preferred != "auto":
        for cand in reachable:
            if cand["transport"] == preferred:
                return preferred, int(cand["port"])
        return "", 0
    for cand in reachable:                      # 优先级：SSH → WinRM
        if cand["transport"] == "ssh":
            return "ssh", int(cand["port"])
    for cand in reachable:
        if cand["transport"] == "winrm":
            return "winrm", int(cand["port"])
    return "", 0
