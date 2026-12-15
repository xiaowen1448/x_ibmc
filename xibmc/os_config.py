"""服务器操作系统配置采集、ipmitool 硬件信息、模板与导出。"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import re
import socket
import time
import uuid
from pathlib import Path
from typing import Any

from . import ipmi_client, operation_logs, storage

_RECORDS_KEY = "os.config.records"
_TEMPLATES_KEY = "os.config.templates"


def _load(key: str) -> list[dict[str, Any]]:
    try:
        items = json.loads(storage.get_setting(key, "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _save(key: str, items: list[dict[str, Any]]) -> None:
    storage.set_setting(key, json.dumps(items, ensure_ascii=False))


def list_records() -> list[dict[str, Any]]:
    return sorted(_load(_RECORDS_KEY), key=lambda item: item.get("created_at", 0), reverse=True)


def get_record(record_id: str) -> dict[str, Any] | None:
    return next((item for item in _load(_RECORDS_KEY) if item.get("id") == record_id), None)


def delete_record(record_id: str) -> bool:
    items = _load(_RECORDS_KEY)
    remaining = [item for item in items if item.get("id") != record_id]
    if len(remaining) == len(items):
        return False
    _save(_RECORDS_KEY, remaining)
    return True


def list_templates() -> list[dict[str, Any]]:
    return sorted(_load(_TEMPLATES_KEY), key=lambda item: item.get("created_at", 0), reverse=True)


def save_template(record_id: str, name: str = "") -> dict[str, Any]:
    record = get_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    system = record.get("system") or {}
    template = {
        "id": uuid.uuid4().hex[:12],
        "name": name.strip() or f"临时系统模板-{system.get('distro') or 'Linux'}-{system.get('os_version') or '未知版本'}",
        "record_id": record_id,
        "host": record.get("host"),
        "system": system,
        "hardware_summary": record.get("hardware_summary") or {},
        "snapshot": record,
        "created_at": time.time(),
        "temporary": True,
    }
    items = _load(_TEMPLATES_KEY)
    items.insert(0, template)
    _save(_TEMPLATES_KEY, items[:200])
    return template


def update_template(template_id: str, name: str) -> dict[str, Any]:
    items = _load(_TEMPLATES_KEY)
    template = next((item for item in items if item.get("id") == template_id), None)
    if not template:
        raise ValueError("系统模板不存在")
    template["name"] = name.strip() or template.get("name") or "未命名模板"
    template["updated_at"] = time.time()
    _save(_TEMPLATES_KEY, items)
    return template


def delete_template(template_id: str) -> bool:
    items = _load(_TEMPLATES_KEY)
    remaining = [item for item in items if item.get("id") != template_id]
    if len(remaining) == len(items):
        return False
    _save(_TEMPLATES_KEY, remaining)
    return True


def _expand_targets(targets: list[dict[str, Any]]) -> list[str]:
    hosts: set[str] = set()
    for target in targets:
        mode = target.get("mode") or "cidr"
        if mode == "cidr":
            value = str(target.get("cidr") or "").strip()
            if not value:
                continue
            if "/" in value:
                hosts.update(str(ip) for ip in ipaddress.ip_network(value, strict=False).hosts())
            else:
                hosts.add(value)
        else:
            start = str(target.get("start") or "").strip()
            end = str(target.get("end") or "").strip()
            if not start or not end:
                continue
            first, last = ipaddress.ip_address(start), ipaddress.ip_address(end)
            if first.version != last.version or int(first) > int(last):
                raise ValueError("IP 范围不正确")
            for value in range(int(first), int(last) + 1):
                hosts.add(str(ipaddress.ip_address(value)))
    if len(hosts) > 4096:
        raise ValueError("单次扫描最多支持 4096 个 IP")
    return sorted(hosts, key=lambda value: int(ipaddress.ip_address(value)))


def scan_hosts(targets: list[dict[str, Any]], port: int = 22, timeout: float = 1.0) -> list[dict[str, Any]]:
    hosts = _expand_targets(targets)

    def probe(host: str) -> dict[str, Any] | None:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return {"host": host, "port": port, "transport": "ssh", "open": True}
        except OSError:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as executor:
        return [item for item in executor.map(probe, hosts) if item]


def _run(transport: Any, command: str, timeout: int = 30) -> str:
    result = transport.run(command, timeout=timeout)
    return (result.stdout or result.stderr or "").strip()


def collect_system(transport: Any) -> dict[str, Any]:
    os_release = _run(transport, "cat /etc/os-release 2>/dev/null || cat /etc/redhat-release 2>/dev/null || echo unknown")
    values = dict(re.findall(r"^([A-Z_]+)=[\"']?([^\"'\n]+)", os_release, re.MULTILINE))
    return {
        "hostname": _run(transport, "hostname"),
        "kernel": _run(transport, "uname -r"),
        "arch": _run(transport, "uname -m"),
        "os_name": values.get("NAME") or values.get("PRETTY_NAME") or "Linux",
        "os_version": values.get("VERSION_ID") or values.get("VERSION") or "",
        "pretty_name": values.get("PRETTY_NAME") or "",
        "distro": (values.get("ID") or "linux").lower(),
        "os_release": os_release,
        "cpu": _run(transport, "lscpu 2>/dev/null | head -40"),
        "memory": _run(transport, "free -h 2>/dev/null"),
        "disk": _run(transport, "lsblk -b 2>/dev/null | head -80"),
        "network": _run(transport, "ip -br addr 2>/dev/null || ifconfig -a 2>/dev/null"),
        "virtualization": _run(transport, "systemd-detect-virt 2>/dev/null || echo none"),
        "uptime": _run(transport, "uptime -p 2>/dev/null || uptime"),
        "collected_at": time.time(),
    }


def ensure_ipmitool(transport: Any, log: Any = None) -> str:
    existing = _run(transport, "command -v ipmitool")
    if existing:
        return existing.splitlines()[0]
    log = log or (lambda text: None)
    log("目标机未安装 ipmitool，正在通过包管理器安装")
    install = (
        "if command -v apt-get >/dev/null; then apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y ipmitool; "
        "elif command -v dnf >/dev/null; then dnf install -y ipmitool; "
        "elif command -v yum >/dev/null; then yum install -y ipmitool; "
        "else exit 3; fi"
    )
    result = transport.run_privileged(install, timeout=600)
    if result.exit_code != 0:
        settings = ipmi_client.get_settings()
        source = Path(settings.get("binary_path") or "")
        log("包管理器安装失败，尝试注入已配置的 ipmitool 客户端")
        if source.is_file():
            transport.put_file("/tmp/xibmc-ipmitool", str(source))
            result = transport.run_privileged("chmod +x /tmp/xibmc-ipmitool && /tmp/xibmc-ipmitool -V", timeout=30)
            if result.exit_code == 0:
                return "/tmp/xibmc-ipmitool"
        raise RuntimeError("ipmitool 客户端注入失败，请在配置菜单中配置可用的 Linux 客户端")
    installed = _run(transport, "command -v ipmitool")
    if not installed:
        raise RuntimeError("ipmitool 安装后仍无法找到命令")
    return installed.splitlines()[0]


def collect_ipmi(transport: Any, log: Any = None) -> dict[str, Any]:
    binary = ensure_ipmitool(transport, log)
    commands = {
        "fru": "fru print",
        "lan": "lan print",
        "chassis": "chassis status",
        "sensors": "sensor list",
        "sel": "sel list",
    }
    result: dict[str, Any] = {"binary": binary, "sections": {}}
    for key, arguments in commands.items():
        log = log or (lambda text: None)
        log(f"采集 IPMI {key} 信息")
        command = transport.run_privileged(f"{binary} {arguments}", timeout=120)
        result["sections"][key] = {
            "ok": command.exit_code == 0,
            "output": ((command.stdout or "") + (command.stderr or "")).strip()[-30000:],
        }
    return result


def install_ipmitool(payload: dict[str, Any]) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    host = str(payload.get("host") or "").strip()
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    port = int(payload.get("port") or 22)
    if not host or not username:
        raise ValueError("IP 地址和用户名不能为空")
    transport = SshTransport(host, port, username, password, timeout=30)
    try:
        transport.connect()
        if transport.os_family == "windows":
            raise ValueError("IPMI 客户端仅支持 Linux 主机")
        binary = ensure_ipmitool(transport)
        version = _run(transport, f"{binary} -V", timeout=20)
        operation_logs.record("IPMI_INSTALL", f"os-config:{host}", 200, 0, f"ipmitool 已就绪：{binary}")
        return {"ok": True, "binary": binary, "version": version}
    finally:
        transport.close()


def collect_record(payload: dict[str, Any]) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    host = str(payload.get("host") or "").strip()
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    port = int(payload.get("port") or 22)
    if not host or not username:
        raise ValueError("IP 地址和用户名不能为空")
    logs: list[str] = []
    transport = SshTransport(host, port, username, password, timeout=30)
    started = time.time()
    try:
        logs.append(f"连接 {host}:{port}")
        transport.connect()
        if transport.os_family == "windows":
            raise ValueError("当前仅支持 Linux SSH 主机")
        logs.append("连接成功，采集操作系统配置")
        system = collect_system(transport)
        logs.append(f"系统识别：{system['pretty_name'] or system['os_name']}")
        ipmi: dict[str, Any] = {}
        if payload.get("use_ipmi", True):
            try:
                ipmi = collect_ipmi(transport, logs.append)
            except Exception as exc:
                logs.append(f"IPMI 采集失败：{exc}")
                ipmi = {"error": str(exc), "sections": {}}
        record = {
            "id": uuid.uuid4().hex[:12],
            "name": str(payload.get("name") or host).strip(),
            "host": host,
            "port": port,
            "username": username,
            "system": system,
            "ipmi": ipmi,
            "hardware_summary": {
                "cpu": (system.get("cpu") or "").splitlines()[0] if system.get("cpu") else "",
                "memory": (system.get("memory") or "").splitlines()[1] if len((system.get("memory") or "").splitlines()) > 1 else "",
                "ipmi_available": bool(ipmi.get("sections")),
                "fru_available": bool((ipmi.get("sections") or {}).get("fru", {}).get("ok")),
            },
            "logs": logs,
            "created_at": started,
            "duration_sec": round(time.time() - started, 2),
        }
        items = _load(_RECORDS_KEY)
        items.insert(0, record)
        _save(_RECORDS_KEY, items[:500])
        template = save_template(record["id"])
        record["template"] = template
        operation_logs.record("COLLECT", f"os-config:{host}", 200, int((time.time() - started) * 1000), "系统配置与硬件信息采集完成")
        return record
    except Exception as exc:
        operation_logs.record("COLLECT", f"os-config:{host}", 500, int((time.time() - started) * 1000), str(exc))
        raise
    finally:
        transport.close()


def export_record(record_id: str, export_format: str = "json") -> tuple[str, str, str]:
    record = get_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    if export_format == "md":
        system = record.get("system") or {}
        lines = [
            f"# {record.get('name')} 系统配置报告",
            "",
            f"- 地址：{record.get('host')}",
            f"- 系统：{system.get('pretty_name') or system.get('os_name')}",
            f"- 内核：{system.get('kernel')}",
            f"- 架构：{system.get('arch')}",
            f"- 采集时间：{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(record.get('created_at', 0)))}",
            "",
            "## 操作系统配置",
            "```text",
            record.get("system", {}).get("os_release", ""),
            "```",
            "",
            "## CPU",
            "```text",
            system.get("cpu", ""),
            "```",
            "",
            "## 内存",
            "```text",
            system.get("memory", ""),
            "```",
            "",
            "## 磁盘",
            "```text",
            system.get("disk", ""),
            "```",
            "",
            "## 网络",
            "```text",
            system.get("network", ""),
            "```",
            "",
            "## IPMI 硬件信息",
        ]
        for key, section in (record.get("ipmi", {}).get("sections") or {}).items():
            lines += [f"### {key}", "```text", section.get("output", ""), "```", ""]
        if record.get("ipmi", {}).get("error"):
            lines += [f"IPMI 错误：{record['ipmi']['error']}", ""]
        return "text/markdown; charset=utf-8", f"os-config-{record_id}.md", "\n".join(lines)
    return "application/json; charset=utf-8", f"os-config-{record_id}.json", json.dumps(record, ensure_ascii=False, indent=2)


def export_template(template_id: str, export_format: str = "json") -> tuple[str, str, str]:
    template = next((item for item in _load(_TEMPLATES_KEY) if item.get("id") == template_id), None)
    if not template:
        raise ValueError("系统模板不存在")
    record = template.get("snapshot") or {
        "id": template.get("record_id") or template_id,
        "name": template.get("name"),
        "host": template.get("host"),
        "system": template.get("system") or {},
        "ipmi": {"sections": {}},
        "hardware_summary": template.get("hardware_summary") or {},
        "created_at": template.get("created_at", 0),
    }
    if export_format == "md":
        media_type, _, content = export_record(str(record.get("id") or template_id), "md") if get_record(str(record.get("id") or "")) else _template_markdown(record)
        return media_type, f"system-template-{template_id}.md", content
    return "application/json; charset=utf-8", f"system-template-{template_id}.json", json.dumps({"template": template, "system_config": record}, ensure_ascii=False, indent=2)


def _template_markdown(record: dict[str, Any]) -> tuple[str, str, str]:
    system = record.get("system") or {}
    lines = [f"# {record.get('name')} 系统配置模板", "", f"- 地址：{record.get('host')}", f"- 系统：{system.get('pretty_name') or system.get('os_name')}", f"- 内核：{system.get('kernel')}", ""]
    for title, key in (("操作系统配置", "os_release"), ("CPU", "cpu"), ("内存", "memory"), ("磁盘", "disk"), ("网络", "network")):
        lines += [f"## {title}", "```text", system.get(key, ""), "```", ""]
    return "text/markdown; charset=utf-8", "", "\n".join(lines)
