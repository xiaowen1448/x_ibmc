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

from . import config, crypto, ipmi_client, operation_logs, os_template, storage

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
    return [_public_record(item) for item in sorted(_load(_RECORDS_KEY), key=lambda item: item.get("created_at", 0), reverse=True)]


def get_record(record_id: str) -> dict[str, Any] | None:
    return _public_record(next((item for item in _load(_RECORDS_KEY) if item.get("id") == record_id), None))


def _internal_record(record_id: str) -> dict[str, Any] | None:
    return next((item for item in _load(_RECORDS_KEY) if item.get("id") == record_id), None)


def _public_record(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    result = dict(record)
    result["has_password"] = bool(result.get("password_enc"))
    result.pop("password_enc", None)
    return result


def get_record_credential(record_id: str) -> dict[str, str]:
    record = next((item for item in _load(_RECORDS_KEY) if item.get("id") == record_id), None)
    if not record:
        raise ValueError("系统配置记录不存在")
    return {"username": record.get("username") or "", "password": crypto.decrypt(record.get("password_enc") or "")}


def update_record(record_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    items = _load(_RECORDS_KEY)
    record = next((item for item in items if item.get("id") == record_id), None)
    if not record:
        raise ValueError("系统配置记录不存在")
    name = str((payload or {}).get("name") or record.get("name") or "").strip()
    if not name:
        raise ValueError("主机名称不能为空")
    host = str(payload.get("host") or record.get("host") or "").strip()
    username = str(payload.get("username") or record.get("username") or "").strip()
    port = int(payload.get("port") or record.get("port") or 22)
    if not host or not username:
        raise ValueError("IP 地址和用户名不能为空")
    connection_changed = (host, port, username) != (record.get("host"), record.get("port"), record.get("username"))
    password = str(payload.get("password") or (get_record_credential(record["id"])["password"] if record else ""))
    if password and (connection_changed or payload.get("verify_connection")):
        from .logpull.transports import SshTransport

        transport = SshTransport(host, port, username, password, timeout=30)
        try:
            transport.connect()
        finally:
            transport.close()
    record["name"] = name
    record["host"], record["port"], record["username"] = host, port, username
    if password:
        record["password_enc"] = crypto.encrypt(password)
    template_id = str(payload.get("template_id") or "").strip()
    if template_id:
        template = next((item for item in list_templates() if item.get("id") == template_id), None)
        if not template:
            raise ValueError("系统模板不存在")
        record["template_id"] = template_id
        record["template_name"] = template.get("name") or ""
        record["collection_config"] = os_template.normalize_config(template.get("collection_config"))
    if "collection_config" in payload:
        record["collection_config"] = os_template.normalize_config(payload.get("collection_config"))
    if "ipmi_enabled" in payload:
        record["ipmi_enabled"] = bool(payload.get("ipmi_enabled"))
    if connection_changed:
        record["status"] = "connected"
        record["system"] = {}
        record["ipmi"] = {"sections": {}}
        record["hardware_summary"] = {}
        record.pop("template", None)
        record["logs"] = list(record.get("logs") or []) + ["连接信息已修改，请重新采集数据"]
    record["updated_at"] = time.time()
    _save(_RECORDS_KEY, items)
    return _public_record(record)


def delete_record(record_id: str) -> bool:
    items = _load(_RECORDS_KEY)
    remaining = [item for item in items if item.get("id") != record_id]
    if len(remaining) == len(items):
        return False
    _save(_RECORDS_KEY, remaining)
    return True


def connect_record(payload: dict[str, Any]) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    host = str(payload.get("host") or "").strip()
    username = str(payload.get("username") or "").strip()
    if not host or not username:
        raise ValueError("IP 地址和用户名不能为空")
    port = int(payload.get("port") or 22)
    logs = [f"连接 {host}:{port}"]
    transport = SshTransport(host, port, username, str(payload.get("password") or ""), timeout=30)
    started = time.time()
    try:
        transport.connect()
        if transport.os_family == "windows":
            raise ValueError("当前仅支持 Linux SSH 主机")
        logs.append("连接登录成功，等待手动采集")
        default_template = get_default_template()
        record = {
            "id": uuid.uuid4().hex[:12],
            "name": str(payload.get("name") or host).strip() or host,
            "host": host, "port": port, "username": username,
            "status": "connected", "system": {}, "ipmi": {"sections": {}},
            "ipmi_enabled": bool(payload.get("ipmi_enabled", False)),
            "password_enc": crypto.encrypt(str(payload.get("password") or "")),
            "template_id": default_template["id"], "template_name": default_template["name"],
            "collection_config": dict(default_template["collection_config"]),
            "hardware_summary": {}, "logs": logs,
            "created_at": started, "updated_at": time.time(), "duration_sec": 0,
        }
        items = _load(_RECORDS_KEY)
        items.insert(0, record)
        _save(_RECORDS_KEY, items[:500])
        operation_logs.record("LOGIN", f"os-config:{host}", 200, int((time.time() - started) * 1000), "主机连接登录成功")
        return _public_record(record)
    except Exception as exc:
        logs.append(f"连接登录失败：{exc}")
        operation_logs.record("LOGIN", f"os-config:{host}", 500, int((time.time() - started) * 1000), str(exc))
        raise
    finally:
        transport.close()


def list_templates() -> list[dict[str, Any]]:
    items = _load(_TEMPLATES_KEY)
    if not any(item.get("id") == "default" for item in items):
        items.insert(0, _default_template())
        _save(_TEMPLATES_KEY, items)
    return sorted(items, key=lambda item: (not item.get("is_default"), -float(item.get("created_at", 0))))


def _default_template() -> dict[str, Any]:
    return {
        "id": "default", "name": "默认模板", "record_id": "", "host": "默认",
        "system": {}, "collection_config": os_template.get_config(),
        "hardware_summary": {}, "created_at": 0, "temporary": False, "is_default": True,
    }


def get_default_template() -> dict[str, Any]:
    return next((item for item in list_templates() if item.get("id") == "default"), _default_template())


def save_default_template(payload: dict[str, Any]) -> dict[str, Any]:
    items = list_templates()
    template = next((item for item in items if item.get("id") == "default"), _default_template())
    template["name"] = str(payload.get("name") or "默认模板").strip() or "默认模板"
    template["collection_config"] = os_template.normalize_config(payload.get("collection_config"))
    template["updated_at"] = time.time()
    _save(_TEMPLATES_KEY, [item for item in items if item.get("id") != "default"] + [template])
    return template


def save_template(record_id: str, name: str = "") -> dict[str, Any]:
    record = get_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    system = record.get("system") or {}
    template = {
        "id": uuid.uuid4().hex[:12],
        "name": name.strip() or f"系统模板-{system.get('distro') or 'Linux'}-{system.get('os_version') or '未知版本'}",
        "record_id": record_id,
        "host": record.get("host"),
        "system": system,
        "collection_config": record.get("collection_config") or os_template.get_config(),
        "hardware_summary": record.get("hardware_summary") or {},
        "snapshot": record,
        "created_at": time.time(),
        "temporary": True,
    }
    items = _load(_TEMPLATES_KEY)
    items.insert(0, template)
    _save(_TEMPLATES_KEY, items[:200])
    return template


def collection_json_path(record: dict[str, Any]) -> Path:
    name = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(record.get("name") or record.get("host") or "host")).strip("._") or "host"
    host = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(record.get("host") or "unknown")).strip("._") or "unknown"
    folder = f"{name}_{host}" if name != host else host
    return config.DATA_DIR / "os_config_records" / folder / f"os-config-{record['id']}.json"


def save_collection_json(record: dict[str, Any]) -> str:
    path = collection_json_path(record)
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_public_record(record), ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def save_auto_template(record: dict[str, Any]) -> dict[str, Any]:
    items = _load(_TEMPLATES_KEY)
    matches = [item for item in items if item.get("record_id") == record["id"]]
    template = next((item for item in matches if item.get("auto_saved")), matches[0] if matches else None)
    if template is None:
        template = {"id": uuid.uuid4().hex[:12], "record_id": record["id"], "created_at": time.time(), "auto_saved": True}
    items = [item for item in items if item.get("record_id") != record["id"]]
    items.insert(0, template)
    template.update({
        "name": record.get("template_name") or f"系统模板-{record.get('host')}",
        "host": record.get("host"),
        "system": record.get("system") or {},
        "collection_config": record.get("collection_config") or os_template.get_config(),
        "hardware_summary": record.get("hardware_summary") or {},
        "snapshot": _public_record(record),
        "json_path": record.get("json_path") or "",
        "updated_at": time.time(),
        "temporary": True,
    })
    _save(_TEMPLATES_KEY, items[:200])
    return template


def update_template(template_id: str, name: str = "", collection_config: dict[str, Any] | None = None) -> dict[str, Any]:
    items = _load(_TEMPLATES_KEY)
    template = next((item for item in items if item.get("id") == template_id), None)
    if not template:
        raise ValueError("系统模板不存在")
    template["name"] = name.strip() or template.get("name") or "未命名模板"
    if collection_config is not None:
        template["collection_config"] = os_template.normalize_config(collection_config)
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
            with socket.create_connection((host, port), timeout=timeout) as connection:
                connection.settimeout(timeout)
                if not connection.recv(256).startswith(b"SSH-"):
                    return None
                return {"host": host, "port": port, "transport": "ssh", "open": True}
        except OSError:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as executor:
        return [item for item in executor.map(probe, hosts) if item]


def _run(transport: Any, command: str, timeout: int = 30) -> str:
    result = transport.run(command, timeout=timeout)
    return (result.stdout or result.stderr or "").strip()


def _run_hardware(transport: Any, command: str, timeout: int = 90) -> str:
    runner = getattr(transport, "run_privileged", None)
    result = runner(command, timeout=timeout) if callable(runner) else transport.run(command, timeout=timeout)
    return ((result.stdout or "") + (result.stderr or "")).strip()


def collect_system(transport: Any, config: dict[str, bool] | None = None, username: str = "") -> dict[str, Any]:
    config = os_template.normalize_config(config)
    result: dict[str, Any] = {"collected_at": time.time()}
    if config["system"] or config["analysis"]:
        os_release = _run(transport, "cat /etc/os-release 2>/dev/null || cat /etc/redhat-release 2>/dev/null || echo unknown")
        values = dict(re.findall(r"^([A-Z_]+)=[\"']?([^\"'\n]+)", os_release, re.MULTILINE))
        result.update({
            "hostname": _run(transport, "hostname"),
            "kernel": _run(transport, "uname -r"),
            "arch": _run(transport, "uname -m"),
            "os_name": values.get("NAME") or values.get("PRETTY_NAME") or "Linux",
            "os_version": values.get("VERSION_ID") or values.get("VERSION") or "",
            "pretty_name": values.get("PRETTY_NAME") or "",
            "distro": (values.get("ID") or "linux").lower(),
            "os_release": os_release,
        })
    if config["ip_address"]:
        result["ip_address"] = _run(transport, "hostname -I 2>/dev/null || ip -br addr 2>/dev/null")
    if config["analysis"]:
        result["virtualization"] = _run(transport, "systemd-detect-virt 2>/dev/null || echo none")
        result["uptime"] = _run(transport, "uptime -p 2>/dev/null || uptime")
    if config["disk"]:
        result["disk"] = "\n".join(filter(None, [
            "===== 磁盘设备与型号序列号 =====",
            _run_hardware(transport, "lsblk -b -d -o NAME,TYPE,MODEL,SERIAL,SIZE,ROTA,TRAN,VENDOR,REV,SCHED,WWID 2>/dev/null"),
            "===== 磁盘 sysfs 型号与序列号 =====",
            _run_hardware(
                transport,
                "for dev in /sys/block/*; do "
                "echo \"--- $(basename \"$dev\") ---\"; "
                "for field in model serial rev state; do "
                "printf '%s: ' \"$field\"; cat \"$dev/device/$field\" 2>/dev/null || echo ''; done; done",
                timeout=60,
            ),
            "===== NVMe 详细信息 =====",
            _run_hardware(transport, "nvme list 2>/dev/null || true"),
            "===== RAID / HBA 控制器 =====",
            _run_hardware(transport, "lspci -nn 2>/dev/null | grep -iE 'raid|sata controller|ahci|sas controller' || true"),
            "===== SMART 健康与序列号 =====",
            _run_hardware(
                transport,
                "if command -v smartctl >/dev/null; then "
                "for dev in $(lsblk -d -n -o NAME,TYPE 2>/dev/null | awk '$2==\"disk\"{print $1}' | head -32); do "
                "echo \"--- /dev/$dev ---\"; smartctl -i -A /dev/$dev 2>/dev/null; done; "
                "else echo 'smartctl 未安装'; fi",
                timeout=180,
            ),
        ]))
    if config["partitions"]:
        result["partitions"] = _run(transport, "lsblk -f 2>/dev/null | head -120; df -h 2>/dev/null | head -80")
    if config["cpu"]:
        result["cpu"] = "\n".join(filter(None, [
            "===== CPU 架构与规格 =====",
            _run(transport, "lscpu 2>/dev/null"),
            "===== CPU 型号、序列号与资产信息 =====",
            _run_hardware(transport, "dmidecode -t processor 2>/dev/null || true"),
        ]))
    if config["memory"]:
        result["memory"] = "\n".join(filter(None, [
            "===== 内存容量与使用情况 =====",
            _run(transport, "free -h 2>/dev/null"),
            "===== 内存条型号、序列号、频率与容量 =====",
            _run_hardware(transport, "dmidecode -t memory 2>/dev/null || true"),
        ]))
    if config["network"]:
        result["network"] = "\n".join(filter(None, [
            "===== 网卡 IP 与链路状态 =====",
            _run(transport, "ip -br addr 2>/dev/null || ifconfig -a 2>/dev/null"),
            "===== 网卡控制器型号与 PCI 信息 =====",
            _run_hardware(transport, "lspci -nn -vv 2>/dev/null | grep -i -A 45 -E 'Ethernet controller|Network controller' || true"),
            "===== 网卡驱动、固件、MAC 与速率 =====",
            _run_hardware(
                transport,
                "for iface in /sys/class/net/*; do "
                "name=$(basename \"$iface\"); "
                "echo \"--- $name ---\"; "
                "cat \"$iface/address\" 2>/dev/null; "
                "ethtool -i \"$name\" 2>/dev/null; "
                "ethtool \"$name\" 2>/dev/null | grep -E 'Speed:|Duplex:|Auto-negotiation:|Link detected:'; "
                "done",
                timeout=120,
            ),
        ]))
    if config["gpu"]:
        result["gpu"] = "\n".join(filter(None, [
            "===== NVIDIA GPU 型号、序列号、UUID 与 VBIOS =====",
            _run_hardware(
                transport,
                "nvidia-smi --query-gpu=index,name,serial,uuid,pci.bus_id,driver_version,vbios_version,memory.total,memory.used,temperature.gpu,power.draw,clocks.current.graphics --format=csv 2>/dev/null || true",
            ),
            "===== NVIDIA GPU 完整状态 =====",
            _run_hardware(transport, "nvidia-smi -q 2>/dev/null || true", timeout=120),
            "===== 显示与加速设备 PCI 信息 =====",
            _run_hardware(transport, "lspci -nn -vv 2>/dev/null | grep -i -A 45 -E 'VGA compatible controller|3D controller|Display controller|Processing accelerators' || true"),
        ]))
    if config["users"]:
        output = _run(
            transport,
            "if command -v getent >/dev/null; then getent passwd; else cat /etc/passwd; fi | "
            "while IFS=: read -r user pw uid gid gecos home shell; do "
            "status=$(passwd -S \"$user\" 2>/dev/null | awk '{print $2}'); "
            "printf '%s|%s|%s|%s|%s|%s\\n' \"$user\" \"$uid\" \"$gid\" \"$home\" \"$shell\" \"$status\"; done",
            timeout=60,
        )
        users = []
        for line in output.splitlines():
            parts = line.split("|", 5)
            if len(parts) != 6 or not parts[0]:
                continue
            user, uid, gid, home, shell, status = parts
            shell_name = shell.rsplit("/", 1)[-1].lower()
            if not shell_name or shell_name in {"nologin", "false", "sync", "shutdown", "halt"}:
                continue
            users.append({
                "username": user,
                "uid": int(uid) if uid.isdigit() else uid,
                "gid": int(gid) if gid.isdigit() else gid,
                "home": home,
                "shell": shell,
                "password_status": {"P": "已设置", "L": "已锁定", "NP": "无密码"}.get(status, "未知"),
                "password_configured": status == "P" if status in ("P", "L", "NP") else None,
                "credential_source": "SSH 登录凭据" if user == username else "系统账户",
            })
        result["users"] = users
    return result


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


def collect_ipmi(transport: Any, log: Any = None, full: bool = True) -> dict[str, Any]:
    binary = ensure_ipmitool(transport, log)
    result: dict[str, Any] = {"binary": binary, "version": _run(transport, f"{binary} -V", timeout=20), "sections": {}}
    commands = {
        "fru": "fru print",
        "lan": "lan print",
        "chassis": "chassis status",
        "sensors": "sensor list",
        "sel": "sel list",
    } if full else {}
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
    return manage_ipmitool(payload, "install")


def detect_ibmc(transport: Any, binary: str) -> dict[str, Any]:
    output = ""
    commands = [f"{binary} {arguments}" for arguments in ("mc info", "fru print", "lan print")] if binary else []
    commands.append(
        "dmidecode -t system -t baseboard -t 38 2>/dev/null || true; "
        "ls -l /dev/ipmi* 2>/dev/null || true; "
        "lspci -nn 2>/dev/null | grep -iE 'bmc|aspeed|huawei' || true"
    )
    for command in commands:
        try:
            result = transport.run_privileged(command, timeout=30)
            output += f"\n{(result.stdout or '')}\n{(result.stderr or '')}"
        except Exception:
            continue
    present = bool(re.search(r"huawei|ibmc|imana", output, re.IGNORECASE))
    version = ""
    match = re.search(r"(?:Firmware Revision|Firmware Version|Version)\s*:\s*([^\r\n]+)", output, re.IGNORECASE)
    if match:
        version = match.group(1).strip()
    if version.lower() in {"none", "unknown", "not specified", "not provided"}:
        version = ""
    return {"present": present, "version": version}


def manage_ipmitool(payload: dict[str, Any], action: str = "check") -> dict[str, Any]:
    from .logpull.transports import SshTransport

    record = _internal_record(str(payload.get("record_id") or "")) if payload.get("record_id") else None
    if payload.get("record_id") and not record:
        raise ValueError("系统配置记录不存在")
    if record and record.get("ipmi_enabled") is False:
        raise ValueError("该主机未开启 IPMI 功能")
    host = str(payload.get("host") or (record or {}).get("host") or "").strip()
    username = str(payload.get("username") or (record or {}).get("username") or "").strip()
    password = str(payload.get("password") or (get_record_credential(record["id"])["password"] if record else ""))
    port = int(payload.get("port") or (record or {}).get("port") or 22)
    if not host or not username:
        raise ValueError("IP 地址和用户名不能为空")
    transport = SshTransport(host, port, username, password, timeout=30)
    try:
        transport.connect()
        if transport.os_family == "windows":
            raise ValueError("IPMI 客户端仅支持 Linux 主机")
        if action == "check":
            binary = _run(transport, "command -v ipmitool")
            installed = bool(binary)
            binary = binary.splitlines()[0] if binary else ""
            version = _run(transport, f"{binary} -V", timeout=20) if binary else ""
            ibmc = detect_ibmc(transport, binary)
        elif action == "install":
            binary = ensure_ipmitool(transport)
            version = _run(transport, f"{binary} -V", timeout=20)
            installed = True
            ibmc = detect_ibmc(transport, binary)
            operation_logs.record("IPMI_INSTALL", f"os-config:{host}", 200, 0, f"ipmitool 已就绪：{binary}")
        elif action == "uninstall":
            result = transport.run_privileged(
                "if command -v apt-get >/dev/null; then DEBIAN_FRONTEND=noninteractive apt-get remove -y ipmitool; "
                "elif command -v dnf >/dev/null; then dnf remove -y ipmitool; "
                "elif command -v yum >/dev/null; then yum remove -y ipmitool; fi; "
                "rm -f /tmp/xibmc-ipmitool",
                timeout=600,
            )
            if result.exit_code != 0:
                raise RuntimeError(f"ipmitool 卸载失败：{(result.stderr or result.stdout or '')[-1000:]}")
            binary, version, installed = "", "", False
            ibmc = None
            operation_logs.record("IPMI_UNINSTALL", f"os-config:{host}", 200, 0, "ipmitool 已卸载")
        else:
            raise ValueError("不支持的 IPMI 操作")
        client = {"installed": installed, "binary": binary, "version": version, "checked_at": time.time(), "ibmc": ibmc}
        if record:
            record["ipmi_client"] = client
            record["updated_at"] = time.time()
            items = _load(_RECORDS_KEY)
            _save(_RECORDS_KEY, [record if item.get("id") == record["id"] else item for item in items])
        return {"ok": True, **client}
    finally:
        transport.close()


def collect_record(payload: dict[str, Any]) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    existing = _internal_record(str(payload.get("record_id") or "")) if payload.get("record_id") else None
    host = str(payload.get("host") or (existing or {}).get("host") or "").strip()
    username = str(payload.get("username") or (existing or {}).get("username") or "").strip()
    password = str(payload.get("password") or (get_record_credential(existing["id"])["password"] if existing else ""))
    port = int(payload.get("port") or (existing or {}).get("port") or 22)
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
        selected_template = next((item for item in list_templates() if item.get("id") == (existing or {}).get("template_id")), None)
        collection_config = os_template.normalize_config(
            (selected_template or {}).get("collection_config") or payload.get("collection_config")
            or (existing or {}).get("collection_config") or get_default_template().get("collection_config")
        )
        system = collect_system(transport, collection_config, username)
        logs.append(f"系统识别：{system.get('pretty_name') or system.get('os_name') or '未采集'}")
        ipmi: dict[str, Any] = {}
        collect_ibmc = collection_config["ibmc"] and collection_config["ibmc_supported"]
        ipmi_enabled = (existing or {}).get("ipmi_enabled", False)
        if ipmi_enabled and payload.get("use_ipmi", True) and (collection_config["ipmi_version"] or collect_ibmc):
            try:
                ipmi = collect_ipmi(transport, logs.append, full=collect_ibmc)
            except Exception as exc:
                logs.append(f"IPMI 采集失败：{exc}")
                ipmi = {"error": str(exc), "sections": {}}
        default_template = get_default_template()
        record = existing or {
            "id": uuid.uuid4().hex[:12],
            "name": str(payload.get("name") or host).strip(),
            "host": host,
            "port": port,
            "username": username,
            "password_enc": crypto.encrypt(password),
            "template_id": default_template["id"], "template_name": default_template["name"],
            "system": system,
            "ipmi": ipmi,
            "collection_config": collection_config,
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
        record.update({
            "name": str(payload.get("name") or record.get("name") or host).strip(),
            "host": host,
            "port": port,
            "username": username,
            "password_enc": crypto.encrypt(password),
            "system": system,
            "ipmi": ipmi,
            "collection_config": collection_config,
            "template_name": (selected_template or {}).get("name") or record.get("template_name") or "",
            "ipmi_enabled": bool(record.get("ipmi_enabled", False)),
            "hardware_summary": {
                "cpu": (system.get("cpu") or "").splitlines()[0] if system.get("cpu") else "",
                "memory": (system.get("memory") or "").splitlines()[1] if len((system.get("memory") or "").splitlines()) > 1 else "",
                "ipmi_available": bool(ipmi.get("sections")),
                "fru_available": bool((ipmi.get("sections") or {}).get("fru", {}).get("ok")),
            },
            "logs": logs,
            "duration_sec": round(time.time() - started, 2),
        })
        record["status"] = "collected"
        record["updated_at"] = time.time()
        previous_json_path = (existing or {}).get("json_path") or ""
        record["json_path"] = str(collection_json_path(record))
        record["saved_at"] = time.time()
        items = _load(_RECORDS_KEY)
        if existing:
            items = [record if item.get("id") == record["id"] else item for item in items]
        else:
            items.insert(0, record)
        _save(_RECORDS_KEY, items[:500])
        save_collection_json(record)
        if previous_json_path and previous_json_path != record["json_path"]:
            try:
                Path(previous_json_path).unlink(missing_ok=True)
            except OSError:
                pass
        template = save_auto_template(record)
        record["template"] = template
        operation_logs.record("COLLECT", f"os-config:{host}", 200, int((time.time() - started) * 1000), "系统配置与硬件信息采集完成")
        return _public_record(record)
    except Exception as exc:
        if existing:
            existing["status"] = "failed"
            existing["logs"] = logs + [f"采集失败：{exc}"]
            existing["updated_at"] = time.time()
            items = _load(_RECORDS_KEY)
            _save(_RECORDS_KEY, [existing if item.get("id") == existing["id"] else item for item in items])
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
