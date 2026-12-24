"""服务器操作系统配置采集、ipmitool 硬件信息、模板与导出。"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import re
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import config, crypto, ipmi_client, operation_logs, os_template, storage

_RECORDS_KEY = "os.config.records"
_TEMPLATES_KEY = "os.config.templates"
_LOG_COLLECTION_KEY = "os.config.log_collection"
_IPMI_JOBS: dict[str, dict[str, Any]] = {}
_IPMI_JOBS_LOCK = threading.RLock()
_IPMI_JOBS_KEY = "os.config.ipmi.jobs"
_IPMI_JOBS_LOADED = False
_COLLECT_JOBS: dict[str, dict[str, Any]] = {}
_COLLECT_JOBS_LOCK = threading.RLock()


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
    result.setdefault("connection_status", "connected" if result.get("status") in {"connected", "collected"} else "disconnected")
    result.setdefault("connection_message", "")
    result.setdefault("connection_checked_at", 0)
    gpu_info = result.get("gpu_info")
    if isinstance(gpu_info, dict) and gpu_info.get("profile_id"):
        try:
            profile = _get_gpu_profile(str(gpu_info["profile_id"]))
            vendor = profile.get("vendor") or ""
            gpu_info.setdefault("vendor", vendor)
            if vendor == "nvidia":
                gpu_info.setdefault("nvidia_driver_version", profile.get("driver_version") or "")
                gpu_info.setdefault("nvidia_cuda_version", profile.get("cuda_version") or "")
            elif vendor == "ascend":
                gpu_info.setdefault("ascend_driver_version", profile.get("driver_version") or "")
                gpu_info.setdefault("ascend_cann_version", profile.get("cann_version") or "")
                firmware_url = profile.get("firmware_url") or ""
                gpu_info.setdefault("ascend_firmware_version", firmware_url.split("npu-firmware_")[-1].split(".run")[0] if "npu-firmware_" in firmware_url else "")
        except ValueError:
            pass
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
            if transport.os_family != "windows":
                record["system"] = identify_system(transport)
                record["status"] = "connected"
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
        if record.get("status") != "collected":
            record["status"] = "connected"
        record["connection_status"] = "disconnected"
        record["connection_message"] = "连接信息已更改，请重新连接"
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
        system = identify_system(transport)
        logs.append(f"连接登录成功，系统识别：{system.get('pretty_name') or system.get('os_name') or '未知'} {system.get('os_version') or ''} {system.get('arch') or ''}".strip())
        default_template = get_default_template()
        record = {
            "id": uuid.uuid4().hex[:12],
            "name": str(payload.get("name") or host).strip() or host,
            "host": host, "port": port, "username": username,
            "status": "connected", "system": system, "ipmi": {"sections": {}},
            "connection_status": "connected", "connection_message": "SSH 连接成功", "connection_checked_at": time.time(),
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


def set_record_connection(record_id: str, action: str) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    if action not in {"connect", "disconnect"}:
        raise ValueError("不支持的 SSH 操作")
    items = _load(_RECORDS_KEY)
    record = next((item for item in items if item.get("id") == record_id), None)
    if not record:
        raise ValueError("系统配置记录不存在")
    if action == "disconnect":
        record["connection_status"] = "disconnected"
        record["connection_message"] = "已断开 SSH 连接"
        record["connection_checked_at"] = time.time()
        _save(_RECORDS_KEY, items)
        return {"ok": True, "record": _public_record(record)}
    credential = get_record_credential(record_id)
    transport = SshTransport(record["host"], int(record.get("port") or 22), credential["username"], credential["password"], timeout=30)
    try:
        transport.connect()
        if transport.os_family == "windows":
            raise ValueError("当前仅支持 Linux SSH 主机")
        record["connection_status"] = "connected"
        record["connection_message"] = "SSH 连接成功"
        record["connection_checked_at"] = time.time()
        record["system"] = identify_system(transport)
        if record.get("status") != "collected":
            record["status"] = "connected"
    except Exception as exc:
        record["connection_status"] = "disconnected"
        record["connection_message"] = str(exc)
        record["connection_checked_at"] = time.time()
        _save(_RECORDS_KEY, items)
        raise
    finally:
        transport.close()
    record["updated_at"] = time.time()
    _save(_RECORDS_KEY, items)
    return {"ok": True, "record": _public_record(record)}


def list_templates() -> list[dict[str, Any]]:
    items = _load(_TEMPLATES_KEY)
    if not items:
        items = [_default_template()]
        _save(_TEMPLATES_KEY, items)
    defaults = [item for item in items if item.get("is_default")]
    if len(defaults) != 1:
        keep = next((item for item in defaults if item.get("id") != "default"), defaults[0] if defaults else None)
        if keep is None:
            keep = items[0]
        for item in items:
            item["is_default"] = item is keep
        _save(_TEMPLATES_KEY, items)
    return sorted(items, key=lambda item: (not item.get("is_default"), -float(item.get("created_at", 0))))


def _default_template() -> dict[str, Any]:
    return {
        "id": "default", "name": "默认模板", "record_id": "", "host": "默认",
        "system": {}, "collection_config": os_template.get_config(),
        "hardware_summary": {}, "created_at": 0, "temporary": False, "is_default": True,
    }


def get_default_template() -> dict[str, Any]:
    templates = list_templates()
    return next((item for item in templates if item.get("is_default")), _default_template())


def save_default_template(payload: dict[str, Any]) -> dict[str, Any]:
    items = list_templates()
    template = next((item for item in items if item.get("is_default")), None)
    if template is None:
        template = next((item for item in items if item.get("id") == "default"), _default_template())
    template["name"] = str(payload.get("name") or "默认模板").strip() or "默认模板"
    template["collection_config"] = os_template.normalize_config(payload.get("collection_config"))
    template["updated_at"] = time.time()
    for item in items:
        item["is_default"] = item.get("id") == template.get("id")
    _save(_TEMPLATES_KEY, items)
    return template


def set_default_template(template_id: str) -> dict[str, Any]:
    items = list_templates()
    template = next((item for item in items if item.get("id") == template_id), None)
    if not template:
        raise ValueError("系统模板不存在")
    for item in items:
        item["is_default"] = item.get("id") == template_id
    template["updated_at"] = time.time()
    _save(_TEMPLATES_KEY, items)
    return template


def get_log_collection_config() -> dict[str, Any]:
    from . import logpull

    try:
        saved = json.loads(storage.get_setting(_LOG_COLLECTION_KEY, "{}"))
    except (TypeError, ValueError):
        saved = {}
    categories = saved.get("categories") if isinstance(saved, dict) else {}
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in logpull.source_catalog("linux"):
        groups.setdefault(str(item.get("group") or "其它"), []).append(item)
    default_enabled = {"系统日志", "事件日志"}
    result = []
    selected_sources = []
    for name, items in groups.items():
        enabled = bool(categories.get(name, name in default_enabled)) if isinstance(categories, dict) else name in default_enabled
        result.append({"key": name, "label": name, "enabled": enabled, "items": items})
        if enabled:
            selected_sources.extend(item["key"] for item in items)
    return {"categories": result, "sources": selected_sources}


def save_log_collection_config(payload: dict[str, Any]) -> dict[str, Any]:
    categories = (payload or {}).get("categories") or {}
    if not isinstance(categories, dict):
        raise ValueError("日志分类配置格式不正确")
    storage.set_setting(_LOG_COLLECTION_KEY, json.dumps({"categories": categories}, ensure_ascii=False))
    return get_log_collection_config()


def log_collection_sources() -> list[str]:
    return list(get_log_collection_config().get("sources") or [])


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
    log_path = directory / "collection.log"
    log_path.write_text("\n".join(str(line) for line in record.get("logs") or []) + "\n", encoding="utf-8")
    record["log_files"] = sorted(set(record.get("log_files") or []) | {"collection.log"})
    path.write_text(json.dumps(_public_record(record), ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def attach_log_job(record_id: str, job_id: str, files: list[dict[str, Any]]) -> None:
    items = _load(_RECORDS_KEY)
    record = next((item for item in items if item.get("id") == record_id), None)
    if not record:
        return
    jobs = [item for item in (record.get("log_jobs") or []) if item.get("id") != job_id]
    jobs.insert(0, {
        "id": job_id,
        "files": [Path(str(item.get("path") or "file")).name for item in files],
        "created_at": time.time(),
    })
    record["log_jobs"] = jobs[:50]
    record["log_files"] = sorted(set(record.get("log_files") or []) | {"collection.log"} | {name for job in jobs for name in job.get("files") or []})
    record["updated_at"] = time.time()
    _save(_RECORDS_KEY, items)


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
    if any(item.get("id") == template_id and item.get("is_default") for item in items):
        raise ValueError("默认模板不能删除，请先设置其他模板为默认")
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


def scan_hosts(targets: list[dict[str, Any]], port: int = 22, timeout: float = 1.0,
               ports: list[int] | None = None) -> list[dict[str, Any]]:
    hosts = _expand_targets(targets)
    port_list = sorted({int(item) for item in (ports or [port])})
    if not port_list or any(item < 1 or item > 65535 for item in port_list):
        raise ValueError("扫描端口必须在 1-65535 之间")

    def probe(host: str) -> dict[str, Any] | None:
        open_ports: list[int] = []
        for candidate in port_list:
            try:
                with socket.create_connection((host, candidate), timeout=timeout) as connection:
                    connection.settimeout(timeout)
                    if connection.recv(256).startswith(b"SSH-"):
                        open_ports.append(candidate)
            except OSError:
                continue
        if not open_ports:
            return None
        return {
            "host": host,
            "port": open_ports[0],
            "transport": "ssh",
            "open": True,
            "open_ports": open_ports,
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as executor:
        return [item for item in executor.map(probe, hosts) if item]


def _run(transport: Any, command: str, timeout: int = 30) -> str:
    result = transport.run(command, timeout=timeout)
    return (result.stdout or result.stderr or "").strip()


def _run_hardware(transport: Any, command: str, timeout: int = 90) -> str:
    runner = getattr(transport, "run_privileged", None)
    result = runner(command, timeout=timeout) if callable(runner) else transport.run(command, timeout=timeout)
    return ((result.stdout or "") + (result.stderr or "")).strip()


def identify_system(transport: Any) -> dict[str, Any]:
    if not hasattr(transport, "run"):
        return {}
    os_release = _run(transport, "cat /etc/os-release 2>/dev/null || cat /etc/redhat-release 2>/dev/null || echo unknown")
    values = dict(re.findall(r"^([A-Z_]+)=[\"']?([^\"'\n]+)", os_release, re.MULTILINE))
    return {
        "collected_at": time.time(),
        "hostname": _run(transport, "hostname"),
        "kernel": _run(transport, "uname -r"),
        "arch": _run(transport, "uname -m"),
        "os_name": values.get("NAME") or values.get("PRETTY_NAME") or "Linux",
        "os_version": values.get("VERSION_ID") or values.get("VERSION") or "",
        "pretty_name": values.get("PRETTY_NAME") or "",
        "distro": (values.get("ID") or "linux").lower(),
        "os_release": os_release,
    }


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
            "hardware": _run_hardware(transport, "dmidecode -t system,baseboard,bios 2>/dev/null || true", timeout=90),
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
        nvlink_topology = _run_hardware(transport, "nvidia-smi topo -m 2>/dev/null || true", timeout=60)
        nvlink_status = _run_hardware(transport, "nvidia-smi nvlink -s 2>/dev/null || true", timeout=60)
        nvlink_counters = _run_hardware(transport, "nvidia-smi nvlink -c 2>/dev/null || true", timeout=60)
        nvlink_modules = _run_hardware(transport, "lsmod 2>/dev/null | grep -iE '^(nvidia|nvidia_uvm|nvidia_nvlink|nvidia_nvswitch)' || true", timeout=30)
        nvswitch_devices = _run_hardware(transport, "ls -l /dev/nvidia-nvswitch* 2>/dev/null || true", timeout=30)
        fabric_manager = _run_hardware(transport, "systemctl status nvidia-fabricmanager --no-pager -l 2>&1 | head -40 || true", timeout=30)
        result["gpu_nvlink"] = {
            "collected_at": time.time(),
            "available": bool(re.search(r"\bNV\d+\b", nvlink_topology) or "Link " in nvlink_status),
            "active_links": len(re.findall(r"\bActive\b", nvlink_status)),
            "topology": nvlink_topology,
            "status": nvlink_status,
            "counters": nvlink_counters,
            "kernel_modules": nvlink_modules,
            "nvswitch_devices": nvswitch_devices,
            "fabric_manager": fabric_manager,
        }
        result["gpu"] = "\n".join(filter(None, [
            "===== NVIDIA GPU 型号、序列号、UUID 与 VBIOS =====",
            _run_hardware(
                transport,
                "nvidia-smi --query-gpu=index,name,serial,uuid,pci.bus_id,driver_version,vbios_version,memory.total,memory.used,temperature.gpu,power.draw,clocks.current.graphics --format=csv 2>/dev/null || true",
            ),
            "===== NVIDIA GPU 完整状态 =====",
            _run_hardware(transport, "nvidia-smi -q 2>/dev/null || true", timeout=120),
            "===== NVLink 拓扑 =====",
            nvlink_topology,
            "===== NVLink 链路状态 =====",
            nvlink_status,
            "===== NVLink 计数器 =====",
            nvlink_counters,
            "===== NVIDIA / NVLink 内核模组 =====",
            nvlink_modules,
            "===== NVSwitch 设备 =====",
            nvswitch_devices,
            "===== NVIDIA Fabric Manager =====",
            fabric_manager,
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


IPMI_SECTION_KEYS = ("fru", "lan", "chassis", "sensors", "sel", "cpu", "pci", "mc", "sdr", "channels", "sessions", "users", "power", "firmware", "memory", "disk", "raid", "network", "gpu")


def collect_ipmi(transport: Any, log: Any = None, full: bool = True, sections: list[str] | None = None) -> dict[str, Any]:
    binary = ensure_ipmitool(transport, log)
    result: dict[str, Any] = {"binary": binary, "version": _run(transport, f"{binary} -V", timeout=20), "sections": {}}
    commands = {
        "fru": f"{binary} fru print",
        "lan": f"{binary} lan print",
        "chassis": f"{binary} chassis status",
        "sensors": f"{binary} sensor list",
        "sel": f"{binary} sel list",
        "cpu": "lscpu",
        "pci": "lspci -nnk",
        "mc": f"{binary} mc info",
        "sdr": f"{binary} sdr",
        "channels": f"{binary} channel info",
        "sessions": f"{binary} session info",
        "users": f"{binary} user list",
        "power": f"{binary} dcmi power reading",
        "firmware": f"{binary} hpm status; {binary} mc info",
        "memory": "dmidecode -t memory",
        "disk": "lsblk -b -d -o NAME,TYPE,MODEL,SERIAL,SIZE,ROTA,TRAN,VENDOR,REV,WWID; nvme list 2>/dev/null || true",
        "raid": "lspci -nn | grep -iE 'raid|sas|sata|ahci' || true; for tool in storcli64 storcli megacli64 MegaCli perccli64; do command -v $tool >/dev/null 2>&1 && $tool /c0 show all; done",
        "network": "ip -br link; lspci -nnk | grep -iA 8 -E 'Ethernet controller|Network controller' || true",
        "gpu": "nvidia-smi --query-gpu=index,name,serial,uuid,memory.total,driver_version,temperature.gpu --format=csv 2>/dev/null || true; lspci -nn | grep -iE 'NVIDIA|3D controller|Display controller' || true",
    }
    if not full:
        selected = set(sections or [])
        commands = {key: value for key, value in commands.items() if key in selected}
    for key, arguments in commands.items():
        log = log or (lambda text: None)
        log(f"采集 IPMI {key} 信息")
        command = transport.run_privileged(arguments, timeout=120)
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


def manage_ipmitool(payload: dict[str, Any], action: str = "check", log: Any = None, progress: Any = None) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    log = log or (lambda text: None)
    progress = progress or (lambda value: None)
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
        progress(15)
        log("SSH 连接成功，开始检测 IPMI 客户端")
        if action == "check":
            binary = _run(transport, "command -v ipmitool")
            installed = bool(binary)
            binary = binary.splitlines()[0] if binary else ""
            version = _run(transport, f"{binary} -V", timeout=20) if binary else ""
            ibmc = detect_ibmc(transport, binary)
            progress(90)
            log("IPMI 客户端检测完成")
        elif action == "install":
            progress(25)
            binary = ensure_ipmitool(transport)
            progress(80)
            log("ipmitool 安装完成，读取版本与 iBMC 信息")
            version = _run(transport, f"{binary} -V", timeout=20)
            installed = True
            ibmc = detect_ibmc(transport, binary)
            operation_logs.record("IPMI_INSTALL", f"os-config:{host}", 200, 0, f"ipmitool 已就绪：{binary}")
        elif action == "uninstall":
            progress(25)
            log("开始卸载 ipmitool")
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
            progress(90)
            log("ipmitool 卸载完成")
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


def start_ipmi_job(payload: dict[str, Any], action: str) -> dict[str, Any]:
    if action not in {"check", "install", "uninstall"}:
        raise ValueError("不支持的 IPMI 操作")
    record = _internal_record(str(payload.get("record_id") or "")) if payload.get("record_id") else None
    if payload.get("record_id") and not record:
        raise ValueError("系统配置记录不存在")
    host = str(payload.get("host") or (record or {}).get("host") or "").strip()
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "record_id": str((record or {}).get("id") or payload.get("record_id") or ""),
        "name": str((record or {}).get("name") or host or "IPMI 工具"),
        "host": host,
        "action": action,
        "status": "running",
        "progress": 0,
        "logs": [],
        "error": "",
        "result": None,
        "created_at": time.time(),
        "updated_at": time.time(),
        "finished_at": 0,
    }
    _ensure_ipmi_jobs_loaded()
    with _IPMI_JOBS_LOCK:
        _IPMI_JOBS[job_id] = job
        _save_ipmi_jobs()

    def update(message: str = "", percent: int | None = None) -> None:
        with _IPMI_JOBS_LOCK:
            current = _IPMI_JOBS[job_id]
            if message:
                current["logs"].append(message)
            if percent is not None:
                current["progress"] = max(int(current.get("progress") or 0), min(100, int(percent)))
            current["updated_at"] = time.time()
            _save_ipmi_jobs()

    def worker() -> None:
        try:
            result = manage_ipmitool(payload, action, log=update, progress=lambda value: update(percent=value))
            with _IPMI_JOBS_LOCK:
                current = _IPMI_JOBS[job_id]
                current.update({"status": "done", "progress": 100, "result": result, "updated_at": time.time(), "finished_at": time.time()})
                _save_ipmi_jobs()
        except Exception as exc:
            with _IPMI_JOBS_LOCK:
                current = _IPMI_JOBS[job_id]
                current.update({"status": "failed", "error": str(exc), "updated_at": time.time(), "finished_at": time.time()})
                _save_ipmi_jobs()

    threading.Thread(target=worker, daemon=True, name=f"ipmi-{job_id}").start()
    return {"ok": True, "job_id": job_id}


def get_ipmi_job(job_id: str) -> dict[str, Any]:
    _ensure_ipmi_jobs_loaded()
    with _IPMI_JOBS_LOCK:
        job = _IPMI_JOBS.get(job_id)
        if not job:
            raise ValueError("IPMI 任务不存在")
        return json.loads(json.dumps(job, ensure_ascii=False))


def list_ipmi_jobs(limit: int = 100) -> list[dict[str, Any]]:
    _ensure_ipmi_jobs_loaded()
    with _IPMI_JOBS_LOCK:
        jobs = sorted(_IPMI_JOBS.values(), key=lambda item: item.get("created_at", 0), reverse=True)
        return json.loads(json.dumps(jobs[:max(1, min(int(limit or 100), 500))], ensure_ascii=False))


def _ensure_ipmi_jobs_loaded() -> None:
    global _IPMI_JOBS_LOADED
    if _IPMI_JOBS_LOADED:
        return
    with _IPMI_JOBS_LOCK:
        if _IPMI_JOBS_LOADED:
            return
        try:
            items = json.loads(storage.get_setting(_IPMI_JOBS_KEY, "[]"))
        except Exception:
            items = []
        if isinstance(items, list):
            _IPMI_JOBS.update({item["id"]: item for item in items if isinstance(item, dict) and item.get("id")})
        _IPMI_JOBS_LOADED = True


def _save_ipmi_jobs() -> None:
    with _IPMI_JOBS_LOCK:
        jobs = sorted(_IPMI_JOBS.values(), key=lambda item: item.get("created_at", 0), reverse=True)[:500]
        storage.set_setting(_IPMI_JOBS_KEY, json.dumps(jobs, ensure_ascii=False))


def start_collect_job(payload: dict[str, Any]) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    job = {
        "id": job_id,
        "record_id": str(payload.get("record_id") or ""),
        "name": str(payload.get("name") or payload.get("host") or "主机采集"),
        "host": str(payload.get("host") or ""),
        "status": "running",
        "progress": 0,
        "logs": [],
        "error": "",
        "result": None,
        "created_at": now,
        "updated_at": now,
        "finished_at": 0,
    }
    with _COLLECT_JOBS_LOCK:
        _COLLECT_JOBS[job_id] = job

    def update(message: str = "", percent: int | None = None) -> None:
        with _COLLECT_JOBS_LOCK:
            current = _COLLECT_JOBS[job_id]
            if message:
                current["logs"].append(message)
            if percent is not None:
                current["progress"] = max(int(current.get("progress") or 0), min(100, int(percent)))
            current["updated_at"] = time.time()

    def worker() -> None:
        try:
            result = collect_record(payload, log=update, progress=lambda value: update(percent=value))
            with _COLLECT_JOBS_LOCK:
                current = _COLLECT_JOBS[job_id]
                current.update({
                    "status": "done",
                    "progress": 100,
                    "result": result,
                    "finished_at": time.time(),
                    "updated_at": time.time(),
                })
        except Exception as exc:  # noqa: BLE001 - 任务状态需要保留原始错误
            update(f"采集失败：{exc}")
            with _COLLECT_JOBS_LOCK:
                current = _COLLECT_JOBS[job_id]
                current.update({
                    "status": "failed",
                    "error": str(exc),
                    "finished_at": time.time(),
                    "updated_at": time.time(),
                })

    update("采集任务已启动", 2)
    threading.Thread(target=worker, daemon=True, name=f"collect-{job_id}").start()
    return {"ok": True, "job_id": job_id}


def list_collect_jobs(limit: int = 100) -> list[dict[str, Any]]:
    with _COLLECT_JOBS_LOCK:
        jobs = sorted(_COLLECT_JOBS.values(), key=lambda item: item.get("created_at", 0), reverse=True)
        return json.loads(json.dumps(jobs[: max(1, min(int(limit or 100), 500))], ensure_ascii=False))


def get_collect_job(job_id: str) -> dict[str, Any]:
    with _COLLECT_JOBS_LOCK:
        job = _COLLECT_JOBS.get(job_id)
        if not job:
            raise ValueError("采集任务不存在")
        return json.loads(json.dumps(job, ensure_ascii=False))


def collect_record(payload: dict[str, Any], log: Any = None, progress: Any = None) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    progress = progress or (lambda value: None)
    log = log or (lambda message="", percent=None: None)
    existing = _internal_record(str(payload.get("record_id") or "")) if payload.get("record_id") else None
    host = str(payload.get("host") or (existing or {}).get("host") or "").strip()
    username = str(payload.get("username") or (existing or {}).get("username") or "").strip()
    password = str(payload.get("password") or (get_record_credential(existing["id"])["password"] if existing else ""))
    port = int(payload.get("port") or (existing or {}).get("port") or 22)
    if not host or not username:
        raise ValueError("IP 地址和用户名不能为空")
    logs: list[str] = []

    def add_log(message: str) -> None:
        logs.append(message)
        log(message)

    transport = SshTransport(host, port, username, password, timeout=30)
    started = time.time()
    connection_established = False
    try:
        add_log(f"连接 {host}:{port}")
        progress(10)
        transport.connect()
        if transport.os_family == "windows":
            raise ValueError("当前仅支持 Linux SSH 主机")
        connection_established = True
        add_log("连接成功，采集操作系统配置")
        progress(25)
        selected_template = next((item for item in list_templates() if item.get("id") == (existing or {}).get("template_id")), None)
        collection_config = os_template.normalize_config(
            (selected_template or {}).get("collection_config") or payload.get("collection_config")
            or (existing or {}).get("collection_config") or get_default_template().get("collection_config")
        )
        system = collect_system(transport, collection_config, username)
        add_log(f"系统识别：{system.get('pretty_name') or system.get('os_name') or '未采集'}")
        progress(50)
        ipmi: dict[str, Any] = {}
        use_ipmi = bool(payload.get("use_ipmi", (existing or {}).get("ipmi_enabled", False)))
        if use_ipmi:
            try:
                add_log("开始采集 IPMI 硬件信息")
                progress(60)
                ipmi = collect_ipmi(transport, add_log, full=True, sections=list(IPMI_SECTION_KEYS))
                progress(75)
            except Exception as exc:
                add_log(f"IPMI 采集失败：{exc}")
                ipmi = {"error": str(exc), "sections": {}}
        from .os_hardware import build_hardware

        hardware = build_hardware(system, ipmi)
        add_log("正在整理硬件配置并保存采集结果")
        progress(85)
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
                "model": hardware.get("product_name") or "",
                "serial": hardware.get("serial") or "",
                "cpu": (system.get("cpu") or "").splitlines()[0] if system.get("cpu") else "",
                "memory": (system.get("memory") or "").splitlines()[1] if len((system.get("memory") or "").splitlines()) > 1 else "",
                "ipmi_available": bool(ipmi.get("sections")),
                "fru_available": bool((ipmi.get("sections") or {}).get("fru", {}).get("ok")),
            },
            "logs": logs,
            "hardware": hardware,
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
                "model": hardware.get("product_name") or "",
                "serial": hardware.get("serial") or "",
                "cpu": (system.get("cpu") or "").splitlines()[0] if system.get("cpu") else "",
                "memory": (system.get("memory") or "").splitlines()[1] if len((system.get("memory") or "").splitlines()) > 1 else "",
                "ipmi_available": bool(ipmi.get("sections")),
                "fru_available": bool((ipmi.get("sections") or {}).get("fru", {}).get("ok")),
            },
            "logs": logs,
            "hardware": hardware,
            "duration_sec": round(time.time() - started, 2),
        })
        record["status"] = "collected"
        record["connection_status"] = "connected"
        record["connection_message"] = "SSH 连接成功"
        record["connection_checked_at"] = time.time()
        record["updated_at"] = time.time()
        previous_json_path = (existing or {}).get("json_path") or ""
        record["json_path"] = str(collection_json_path(record))
        record["saved_at"] = time.time()
        items = _load(_RECORDS_KEY)
        if existing:
            items = [record if item.get("id") == record["id"] else item for item in items]
        else:
            items.insert(0, record)
        save_collection_json(record)
        _save(_RECORDS_KEY, items[:500])
        if collection_config.get("log_collect"):
            try:
                from . import logpull
                job = storage.add_log_pull_job({
                    "name": record.get("name") or host,
                    "host": host,
                    "port": port,
                    "os_family": "linux",
                    "username": username,
                    "password": password,
                    "transport": "ssh",
                    "record_id": record["id"],
                    "sources": log_collection_sources(),
                    "limits": {
                        "max_bytes": config.LOG_PULL_MAX_BYTES,
                        "max_files": config.LOG_PULL_MAX_FILES,
                    },
                    "status": "pending",
                    "message": "系统采集完成，等待日志收集",
                })
                record["last_log_job_id"] = job["id"]
                items = [record if item.get("id") == record["id"] else item for item in items]
                save_collection_json(record)
                _save(_RECORDS_KEY, items[:500])
                logpull.enqueue(job["id"])
                add_log(f"已创建日志收集任务 {job['id']}")
            except Exception as exc:  # noqa: BLE001 - 日志采集失败不影响系统配置结果
                add_log(f"日志收集任务创建失败：{exc}")
        if previous_json_path and previous_json_path != record["json_path"]:
            try:
                Path(previous_json_path).unlink(missing_ok=True)
            except OSError:
                pass
        template = save_auto_template(record)
        record["template"] = template
        add_log("系统配置与硬件信息采集完成")
        progress(98)
        operation_logs.record("COLLECT", f"os-config:{host}", 200, int((time.time() - started) * 1000), "系统配置与硬件信息采集完成")
        return _public_record(record)
    except Exception as exc:
        if existing:
            existing["status"] = "failed"
            if not connection_established:
                existing["connection_status"] = "disconnected"
                existing["connection_message"] = str(exc)
                existing["connection_checked_at"] = time.time()
            add_log(f"采集失败：{exc}")
            existing["logs"] = logs
            existing["updated_at"] = time.time()
            items = _load(_RECORDS_KEY)
            _save(_RECORDS_KEY, [existing if item.get("id") == existing["id"] else item for item in items])
        operation_logs.record("COLLECT", f"os-config:{host}", 500, int((time.time() - started) * 1000), str(exc))
        raise
    finally:
        transport.close()


def _ensure_gpu_host(record: dict[str, Any]) -> dict[str, Any]:
    from . import stress_hosts

    gpu_info = dict(record.get("gpu_info") or {})
    host_id = str(gpu_info.get("stress_host_id") or "")
    if not stress_hosts.get_host(host_id):
        host_id = ""
    system = record.get("system") or {}
    credential = get_record_credential(record["id"])
    payload = {
        "name": record.get("name") or record.get("host") or "GPU 主机",
        "host": record.get("host") or "",
        "port": int(record.get("port") or 22),
        "username": record.get("username") or "",
        "password": credential.get("password") or "",
        "transport": "ssh",
        "os": "linux",
        "system_type": "linux",
        "distro": str(system.get("distro") or system.get("id") or "generic").lower(),
        "detected_distro": str(system.get("distro") or system.get("id") or ""),
        "detected_system": str(system.get("pretty_name") or system.get("os_name") or ""),
        "os_version": str(system.get("version_id") or system.get("version") or ""),
        "arch": str(system.get("arch") or ""),
        "kinds": ["gpu"],
        "gpu_install_enabled": True,
        "gpu_profile_id": str(gpu_info.get("profile_id") or ""),
        "ascend_profile_id": str(gpu_info.get("profile_id") or "") if gpu_info.get("vendor") == "ascend" else "",
        "gpu_vendor": str(gpu_info.get("vendor") or ""),
        "note": f"操作系统配置记录 {record['id']}",
    }
    saved = stress_hosts.save_host(payload, host_id, preserve_status=True, reuse_endpoint=True)
    host = stress_hosts.get_host(saved["id"]) or saved
    gpu_info["stress_host_id"] = host["id"]
    record["gpu_info"] = gpu_info
    return host


def _match_gpu_profile(models: list[str]) -> dict[str, Any] | None:
    matches = _matching_gpu_profiles(models)
    return matches[0] if matches else None


def _matching_gpu_profiles(models: list[str]) -> list[dict[str, Any]]:
    from . import domestic_gpu_profiles, gpu_profiles

    normalized_models = [re.sub(r"\s+", " ", model).strip().upper() for model in models if model.strip()]
    matches: list[tuple[int, dict[str, Any]]] = []
    for profile in gpu_profiles.list_profiles() + domestic_gpu_profiles.list_profiles():
        score = 0
        for configured in profile.get("gpu_models") or []:
            candidate = re.sub(r"\s+", " ", str(configured)).strip().upper()
            for model in normalized_models:
                if candidate and (candidate in model or model in candidate):
                    score = max(score, 3)
                    continue
                candidate_tokens = {token for token in re.findall(r"[A-Z]+\d+[A-Z]*", candidate) if len(token) >= 3}
                model_tokens = {token for token in re.findall(r"[A-Z]+\d+[A-Z]*", model) if len(token) >= 3}
                if candidate_tokens & model_tokens:
                    score = max(score, 1)
        if score:
            matches.append((score, profile))
    matches.sort(key=lambda item: item[0], reverse=True)
    return [profile for _, profile in matches]


def _host_system_id(record: dict[str, Any]) -> str:
    system = record.get("system") or {}
    distro = str(system.get("distro") or system.get("id") or "generic").lower()
    version = str(system.get("version_id") or system.get("version") or "")
    pretty_name = str(system.get("pretty_name") or "")
    if distro == "ubuntu":
        return "ubuntu2404" if version.startswith("24.") else "ubuntu2204"
    if distro == "kylin":
        return "kylin-v10"
    if distro in {"rhel", "redhat", "centos", "rocky", "almalinux"}:
        return "rhel9"
    if distro == "openeuler":
        if version.startswith("24.03"):
            return "openeuler2403"
        return "openeuler2203sp4" if "SP4" in pretty_name.upper() else "openeuler2203sp3"
    return "generic"


def compatible_gpu_profiles(record: dict[str, Any], models: list[str] | None = None) -> list[dict[str, Any]]:
    from . import domestic_gpu_profiles, gpu_profiles

    system = record.get("system") or {}
    arch = str(system.get("arch") or "").lower()
    if not arch:
        kernel = str(system.get("kernel") or "").lower()
        arch = "aarch64" if "aarch64" in kernel or "arm64" in kernel else "x86_64" if "x86_64" in kernel else ""
    arch = "aarch64" if "arm" in arch or "aarch" in arch else "x86_64" if "x86" in arch or "amd" in arch else arch
    candidates = _matching_gpu_profiles(models) if models else []
    known_ids = {item.get("id") for item in candidates}
    candidates.extend(item for item in gpu_profiles.list_profiles() + domestic_gpu_profiles.list_profiles() if item.get("id") not in known_ids)
    system_id = _host_system_id(record)
    model_text = " ".join(models or []).upper()
    vendor = "ascend" if re.search(r"ASCEND|ATLAS|310P|310B|910B|NPU", model_text) else "nvidia" if re.search(r"NVIDIA|TESLA|GEFORCE|RTX|H100|H200|L20|L40", model_text) else ""
    return [
        profile for profile in candidates
        if (not vendor or (profile.get("vendor") or ("ascend" if str(profile.get("id", "")).startswith(("ascend-", "atlas-", "domestic-")) else "nvidia")) == vendor)
        and (not system_id or not profile.get("systems") or system_id in profile.get("systems") or "generic" in profile.get("systems"))
        if not arch or not profile.get("arch") or (
            "aarch64" if "arm" in str(profile.get("arch")).lower() or "aarch" in str(profile.get("arch")).lower()
            else "x86_64" if "x86" in str(profile.get("arch")).lower() or "amd" in str(profile.get("arch")).lower()
            else str(profile.get("arch")).lower()
        ) == arch
    ]


def _get_gpu_profile(profile_id: str) -> dict[str, Any]:
    from . import domestic_gpu_profiles, gpu_profiles

    try:
        return gpu_profiles.get_profile(profile_id)
    except ValueError:
        return domestic_gpu_profiles.get_profile(profile_id)


def _gpu_profile_vendor(profile: dict[str, Any]) -> str:
    return profile.get("vendor") or ("ascend" if profile.get("cann_version") or profile.get("firmware_url") or str(profile.get("id") or "").startswith(("ascend-", "atlas-", "domestic-")) else "nvidia")


def _apply_gpu_profile(gpu_info: dict[str, Any], profile: dict[str, Any], vendor: str) -> None:
    firmware_url = profile.get("firmware_url") or ""
    gpu_info.update({
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "driver_version": profile.get("driver_version") or "",
        "cuda_version": profile.get("cuda_version") or "",
        "cann_version": profile.get("cann_version") or "",
        "vendor": vendor,
        "nvidia_driver_version": profile.get("driver_version") or "" if vendor == "nvidia" else "",
        "nvidia_cuda_version": profile.get("cuda_version") or "" if vendor == "nvidia" else "",
        "ascend_driver_version": profile.get("driver_version") or "" if vendor == "ascend" else "",
        "ascend_cann_version": profile.get("cann_version") or "" if vendor == "ascend" else "",
        "ascend_firmware_version": firmware_url.split("npu-firmware_")[-1].split(".run")[0] if vendor == "ascend" and "npu-firmware_" in firmware_url else "",
    })


def _save_gpu_info(record_id: str, gpu_info: dict[str, Any]) -> dict[str, Any]:
    items = _load(_RECORDS_KEY)
    record = next((item for item in items if item.get("id") == record_id), None)
    if not record:
        raise ValueError("系统配置记录不存在")
    record["gpu_info"] = gpu_info
    record["updated_at"] = time.time()
    _save(_RECORDS_KEY, items)
    return _public_record(record)


def clear_gpu_job_reference(job_id: str) -> bool:
    items = _load(_RECORDS_KEY)
    changed = False
    for record in items:
        gpu_info = record.get("gpu_info")
        if not isinstance(gpu_info, dict) or gpu_info.get("last_job_id") != job_id:
            continue
        gpu_info.pop("last_job_id", None)
        record["updated_at"] = time.time()
        changed = True
    if changed:
        _save(_RECORDS_KEY, items)
    return changed


def _detect_gpu_component(host: dict[str, Any], vendor: str, component: str) -> dict[str, Any]:
    from . import stress_button_scripts

    action = {
        ("nvidia", "driver"): "check_nvidia_driver",
        ("nvidia", "cuda"): "check_nvidia_cuda",
        ("ascend", "driver"): "check_ascend_driver",
        ("ascend", "firmware"): "check_ascend_driver",
        ("ascend", "cann"): "check_ascend_cann",
    }.get((vendor, component))
    if not action:
        raise ValueError(f"不支持的 GPU 检测类型：{vendor}/{component}")
    config = stress_button_scripts.get_config(action)
    result = stress_button_scripts.execute(action, host, use_default=not config["enabled"])
    output = str(result.get("output") or "").strip()
    version = ""
    patterns = {
        "check_nvidia_driver": r"NVIDIA_DRIVER_VERSION=([0-9]+(?:\.[0-9]+)+)",
        "check_nvidia_cuda": r"CUDA_VERSION=([^\s]+)",
        "check_ascend_driver": r"(?:Version|version)\s*[:=]\s*([0-9][0-9A-Za-z._-]*)",
        "check_ascend_cann": r"(?:Version|version)\s*[:=]\s*([0-9][0-9A-Za-z._-]*)",
    }
    match = re.search(patterns[action], output)
    if match:
        version = match.group(1)
    if action == "check_nvidia_driver" and not version and not result.get("ok"):
        tools = host.get("tools") or {}
        environment = tools.get("gpu_environment") or {}
        cached_version = str(tools.get("cuda_driver_version") or environment.get("driver_version") or "")
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", cached_version):
            version = cached_version
            output = f"使用最近一次成功检测的 NVIDIA 驱动版本：{version}\n{output}"
            result = {**result, "ok": True}
    check_name = {
        "check_nvidia_driver": "NVIDIA 驱动",
        "check_nvidia_cuda": "CUDA Toolkit",
        "check_ascend_driver": "Ascend 驱动 / 固件",
        "check_ascend_cann": "Ascend CANN",
    }[action]
    return {
        "action": action, "vendor": vendor, "component": component,
        "check_name": check_name, "ok": bool(result.get("ok")),
        "version": version, "detail": output[-4000:], "error": "",
    }


def detect_gpu(record_id: str, vendor: str = "", component: str = "") -> dict[str, Any]:
    from . import gpu_profiles
    from .logpull.transports import SshTransport

    record = _internal_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    host = _ensure_gpu_host(record)
    transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
    models: list[str] = []
    try:
        for attempt in range(3):
            try:
                transport.connect()
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2)
        result = transport.run("nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null", timeout=30)
        if result.exit_code == 0 and result.stdout.strip():
            models = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        ascend_result = transport.run("npu-smi info 2>/dev/null || true", timeout=30)
        for line in (ascend_result.stdout or "").splitlines():
            if re.search(r"Ascend|Atlas|310P|310B|910B|A2|A3", line, re.IGNORECASE):
                models.append(re.sub(r"^[^:]+:\s*", "", line).strip())
        if not any(re.search(r"Ascend|Atlas|310P|310B|910B", model, re.IGNORECASE) for model in models):
            ascend_pci = transport.run("lspci -nn 2>/dev/null | grep -i 'Ascend' || true", timeout=30)
            models.extend(line.split(":", 2)[-1].strip() for line in (ascend_pci.stdout or "").splitlines() if line.strip())
        if not models:
            result = transport.run("lspci -nn 2>/dev/null | grep -i 'NVIDIA' || true", timeout=30)
            for line in (result.stdout or "").splitlines():
                description = line.split(":", 2)[-1].strip() if line.count(":") >= 2 else ""
                description = re.sub(r"\s*\[[0-9a-fA-F]{4}(?::[0-9a-fA-F]{4})?\]", "", description).strip()
                description = re.sub(r"^(?:VGA compatible controller|3D controller|Display controller|Processing accelerators)\s*:?\s*", "", description, flags=re.IGNORECASE).strip()
                if description and re.search(r"[A-Za-z]", description):
                    models.append(description)
    finally:
        transport.close()
    models = list(dict.fromkeys(models))
    profile = _match_gpu_profile(models)
    detection = None
    if vendor and component:
        try:
            detection = _detect_gpu_component(host, vendor, component)
            checks = {detection["check_name"]: {"ok": detection["ok"], "detail": detection["detail"]}}
            environment_error = ""
        except Exception as exc:
            checks = {}
            environment_error = str(exc)
    else:
        try:
            environment = gpu_profiles.detect_host_gpu(host["id"])
            checks = {item["name"]: item for item in environment.get("checks") or []}
            environment_error = ""
        except Exception as exc:
            checks = {}
            environment_error = str(exc)
    gpu_info = dict(record.get("gpu_info") or {})
    matching_profiles = compatible_gpu_profiles(record, models)
    selected_profile = next((item for item in matching_profiles if item.get("id") == gpu_info.get("profile_id")), None)
    profile = selected_profile or (matching_profiles[0] if matching_profiles else None)
    gpu_info.update({
        "models": models,
        "profile_id": (profile or {}).get("id") or "",
        "profile_name": (profile or {}).get("name") or "",
        "driver_version": (profile or {}).get("driver_version") or "",
        "cuda_version": (profile or {}).get("cuda_version") or "",
        "cann_version": (profile or {}).get("cann_version") or "",
        "firmware_version": ((profile or {}).get("firmware_url") or "").split("npu-firmware_")[-1].split(".run")[0] if "npu-firmware_" in ((profile or {}).get("firmware_url") or "") else "",
        "profiles": matching_profiles,
        "profile_mismatch": bool(gpu_info.get("profile_id") and not any(item.get("id") == gpu_info.get("profile_id") for item in matching_profiles)),
        "vendor": (profile or {}).get("vendor") or ("ascend" if any("Ascend" in model or "Atlas" in model for model in models) else "nvidia"),
        "checked_at": time.time(),
        "stress_host_id": host["id"],
        "environment_error": environment_error,
    })
    check_fields = {
        "NVIDIA 驱动": ("driver_installed", "nvidia_driver_version"),
        "CUDA Toolkit": ("cuda_installed", "nvidia_cuda_version"),
        "Ascend 驱动 / 固件": ("firmware_installed", "ascend_driver_version"),
        "Ascend CANN": ("ascend_cann_installed", "ascend_cann_version"),
    }
    for check_name, check in checks.items():
        if check_name not in check_fields:
            continue
        installed_field, version_field = check_fields[check_name]
        gpu_info[installed_field] = bool(check.get("ok"))
        if check_name == "NVIDIA 驱动" and check.get("ok"):
            match = re.search(r",\s*([0-9]+(?:\.[0-9]+)+)\s*$", str(check.get("detail") or ""))
            if match:
                gpu_info[version_field] = match.group(1)
        if check_name == "Ascend 驱动 / 固件":
            gpu_info["ascend_driver_installed"] = bool(check.get("ok"))
    if detection:
        field_map = {
            "NVIDIA 驱动": ("driver_installed", "nvidia_driver_version"),
            "CUDA Toolkit": ("cuda_installed", "nvidia_cuda_version"),
            "Ascend 驱动 / 固件": ("firmware_installed", "ascend_firmware_version"),
            "Ascend CANN": ("ascend_cann_installed", "ascend_cann_version"),
        }
        installed_field, version_field = field_map[detection["check_name"]]
        gpu_info[installed_field] = detection["ok"]
        if detection["version"]:
            gpu_info[version_field] = detection["version"]
        if detection["check_name"] == "Ascend 驱动 / 固件":
            gpu_info["ascend_driver_installed"] = detection["ok"]
            if detection["version"]:
                gpu_info["ascend_driver_version"] = detection["version"]
        gpu_info["last_detection"] = detection
    updated = _save_gpu_info(record_id, gpu_info)
    operation_logs.record("GPU_DETECT", f"os-config:{record_id}", 200, 0, f"检测到 GPU：{', '.join(models) or '无'}")
    return {"ok": True, "record": updated, "gpu_info": gpu_info, "detection": detection}


def install_gpu(record_id: str, profile_id: str = "", components: list[str] | None = None, vendor: str = "") -> dict[str, Any]:
    from . import domestic_gpu_profiles, gpu_profiles

    record = _internal_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    gpu_info = dict(record.get("gpu_info") or {})
    profile_id = str(profile_id or gpu_info.get("profile_id") or "")
    if not profile_id:
        raise ValueError("未匹配到 GPU 驱动组合，请检查 GPU 型号或手动选择版本")
    profile = _get_gpu_profile(profile_id)
    if vendor and profile.get("vendor") and profile["vendor"] != vendor:
        raise ValueError("所选驱动组合与组件厂商不匹配")
    profile_vendor = _gpu_profile_vendor(profile)
    components = components or (["driver", "cuda"] if profile_vendor == "nvidia" else ["driver", "firmware", "cann"])
    allowed_components = ("driver", "cuda") if profile_vendor == "nvidia" else ("firmware", "driver", "cann")
    if any(component not in allowed_components for component in components):
        raise ValueError("GPU 安装组件不正确")
    _apply_gpu_profile(gpu_info, profile, profile_vendor)
    record["gpu_info"] = gpu_info
    host = _ensure_gpu_host(record)
    gpu_info = {**gpu_info, **(record.get("gpu_info") or {})}
    job_id = gpu_profiles.manager.start_auto(host["id"], components, profile_id=profile_id) if profile_vendor == "nvidia" else gpu_profiles.manager.start_ascend(host["id"], profile_id, components)
    gpu_info["last_job_id"] = job_id
    _save_gpu_info(record_id, gpu_info)
    operation_logs.record("GPU_INSTALL", f"os-config:{record_id}", 200, 0, f"开始安装 {gpu_info.get('profile_name') or profile_id}")
    return {"ok": True, "job_id": job_id, "gpu_info": gpu_info}


def select_gpu_profile(record_id: str, profile_id: str) -> dict[str, Any]:
    from . import domestic_gpu_profiles, gpu_profiles

    record = _internal_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    profile = _get_gpu_profile(profile_id)
    gpu_info = dict(record.get("gpu_info") or {})
    _apply_gpu_profile(gpu_info, profile, _gpu_profile_vendor(profile))
    gpu_info["profile_mismatch"] = False
    updated = _save_gpu_info(record_id, gpu_info)
    return {"ok": True, "record": updated, "gpu_info": gpu_info}


def uninstall_gpu(record_id: str, components: list[str] | None = None, vendor: str = "") -> dict[str, Any]:
    from . import gpu_profiles

    record = _internal_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    host = _ensure_gpu_host(record)
    gpu_info = dict(record.get("gpu_info") or {})
    vendor = vendor or str(gpu_info.get("vendor") or "")
    components = components or (["firmware", "driver", "cann"] if vendor == "ascend" else ["driver", "cuda"])
    job_id = gpu_profiles.manager.start_uninstall_ascend(host["id"], components) if vendor == "ascend" else gpu_profiles.manager.start_uninstall(host["id"], components)
    gpu_info["last_job_id"] = job_id
    _save_gpu_info(record_id, gpu_info)
    operation_logs.record("GPU_UNINSTALL", f"os-config:{record_id}", 200, 0, "开始卸载 NVIDIA 驱动与 CUDA")
    return {"ok": True, "job_id": job_id, "gpu_info": gpu_info}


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


def export_record_zip(record_id: str) -> Path:
    import uuid
    import zipfile

    record = get_record(record_id)
    if not record:
        raise ValueError("系统配置记录不存在")
    save_collection_json(record)
    source_dir = collection_json_path(record).parent
    root_name = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(record.get("name") or record.get("host") or "host")).strip("._") or "host"
    export_dir = config.DATA_DIR / "os_config_records" / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    archive = export_dir / f"{root_name}_{uuid.uuid4().hex[:8]}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(source_dir.rglob("*")):
            if path.is_file():
                bundle.write(path, arcname=str(Path(root_name) / path.relative_to(source_dir)).replace("\\", "/"))
    return archive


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
