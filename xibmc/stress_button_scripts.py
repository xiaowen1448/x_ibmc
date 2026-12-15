"""测试主机按钮功能脚本：查看、编辑、启停与执行。"""

from __future__ import annotations

import json
import shlex
import threading
import time
import uuid
from typing import Any

from . import operation_logs, storage, stress_hosts

_KEY = "stress.button.scripts"
_LOCK = threading.RLock()

INSTALL_SCRIPT = r"""set -euo pipefail

# ===== 环境探测 =====
log() { printf '[xibmc-install] %s\n' "$*"; }
TOOL={tool}
SOURCE_URL={source_url}
SOURCE_DIR={source_dir}
INSTALL_ROOT=/usr/local/bin

log "target tool: $TOOL"
log "source: ${SOURCE_URL:-$SOURCE_DIR}"
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }

install_packages() {
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y "$@"
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y "$@"
  elif command -v yum >/dev/null 2>&1; then
    yum install -y "$@"
  elif command -v zypper >/dev/null 2>&1; then
    zypper --non-interactive install -y "$@"
  else
    log "no supported package manager"
    return 1
  fi
}

build_from_source() {
  local url="$1"
  local directory="$2"
  if [ -n "$url" ]; then
    install_packages git gcc g++ make pkg-config
    rm -rf "$directory"
    git clone --depth 1 "$url" "$directory"
  elif [ -d "$SOURCE_DIR" ]; then
    directory="$SOURCE_DIR"
  else
    log "source is unavailable: $url $SOURCE_DIR"
    return 1
  fi
  make -j"$(nproc)" -C "$directory"
  install -m 0755 "$directory/$TOOL" "$INSTALL_ROOT/$TOOL"
}

case "$TOOL" in
  stress-ng)
    log "installing stress-ng"
    if ! install_packages stress-ng; then
      build_from_source "$SOURCE_URL" /tmp/xibmc-stress-ng
    fi
    ;;
  gpu_burn)
    log "checking CUDA Toolkit"
    command -v nvcc >/dev/null 2>&1 || { log "nvcc is required for gpu_burn"; exit 2; }
    install_packages gcc g++ make git pkg-config
    build_from_source "$SOURCE_URL" /tmp/xibmc-gpu-burn
    ;;
  fio)
    log "installing fio"
    if ! install_packages fio; then
      build_from_source "$SOURCE_URL" /tmp/xibmc-fio
    fi
    ;;
  python3)
    install_packages python3
    ;;
  *)
    if command -v "$TOOL" >/dev/null 2>&1; then
      log "$TOOL already exists"
    else
      log "unknown tool: $TOOL"
      exit 3
    fi
    ;;
esac

command -v "$TOOL" >/dev/null 2>&1 || { log "$TOOL was not installed"; exit 4; }
log "installed: $(command -v "$TOOL")"
"""

UNINSTALL_SCRIPT = r"""set -euo pipefail

# ===== 环境探测 =====
log() { printf '[xibmc-uninstall] %s\n' "$*"; }
TOOL={tool}
INSTALL_ROOT=/usr/local/bin
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }

remove_package() {
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get remove -y "$1" || true
  elif command -v dnf >/dev/null 2>&1; then
    dnf remove -y "$1" || true
  elif command -v yum >/dev/null 2>&1; then
    yum remove -y "$1" || true
  elif command -v zypper >/dev/null 2>&1; then
    zypper --non-interactive remove -y "$1" || true
  fi
}

log "uninstalling $TOOL"
case "$TOOL" in
  stress-ng) remove_package stress-ng ;;
  fio) remove_package fio ;;
  gpu_burn) rm -rf /tmp/xibmc-gpu-burn ;;
esac

rm -f "$INSTALL_ROOT/$TOOL"
rm -f {paths}
rm -rf "/tmp/xibmc-stress-tools/custom_{tool_id}"
rm -rf "/tmp/xibmc-stress-tools/source_{source_id}" "/tmp/xibmc-stress-tools/source_{source_id}_{tool_id}"

if command -v "$TOOL" >/dev/null 2>&1; then
  log "warning: $TOOL is still available at $(command -v "$TOOL")"
else
  log "$TOOL removed"
fi
"""

LEGACY_SCRIPTS = {
    "install": "set -euo pipefail\n# 示例：验证工具已由自定义脚本安装\ncommand -v {tool}\n",
    "uninstall": "set -euo pipefail\n# 示例：删除已安装路径\nrm -f {paths}\n",
}

ACTIONS = {
    "install": {
        "label": "安装", "target": "源码工具 / 运行环境",
        "mode": "替换内置安装流程",
        "description": "启用后替代内置源码编译安装；脚本需自行完成编译、安装和权限设置。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {source_id} {source_dir} {source_url}",
        "default_script": INSTALL_SCRIPT,
    },
    "uninstall": {
        "label": "卸载", "target": "已安装工具文件",
        "mode": "替换内置卸载流程",
        "description": "启用后替代默认文件删除流程；脚本需返回非零以表示卸载失败。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {source_id} {paths}",
        "default_script": UNINSTALL_SCRIPT,
    },
    "check": {
        "label": "检测", "target": "工具 / GPU / 依赖可用性",
        "mode": "替换内置检测流程",
        "description": "退出码 0 表示可用，非零表示不可用；标准输出作为检测详情。",
        "placeholders": "{host} {port} {username} {tool} {tool_id}",
        "default_script": "set -euo pipefail\ncommand -v {tool}\n",
    },
    "stop_install": {
        "label": "停止", "target": "正在执行的安装任务",
        "mode": "内置停止前的清理脚本",
        "description": "先执行清理脚本，再终止安装进程；脚本失败会阻止停止操作。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {job_id}",
        "default_script": "set -euo pipefail\n# 示例：清理自定义安装进程和临时目录\npkill -f '[x]ibmc-custom-install' || true\nrm -rf /tmp/xibmc-custom-install\n",
    },
    "start": {
        "label": "启动任务", "target": "压力测试启动前检查",
        "mode": "内置启动前钩子",
        "description": "在内置可用性检测和任务启动前执行；失败时不会启动压力测试。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {run_id}",
        "default_script": "set -euo pipefail\n# 示例：启动前检查磁盘空间\ntest \"$(df -P / | awk 'NR==2 {print $4}')\" -gt 1024\n",
    },
    "stop": {
        "label": "停止任务", "target": "压力测试进程清理",
        "mode": "内置停止前清理钩子",
        "description": "在停止内置压力测试进程前执行，用于清理脚本启动的附属进程。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {run_id}",
        "default_script": "set -euo pipefail\n# 示例：清理脚本关联的临时进程\npkill -f '[x]ibmc-stress-helper' || true\n",
    },
}


def _load() -> dict[str, Any]:
    try:
        items = json.loads(storage.get_setting(_KEY, "{}"))
    except (TypeError, ValueError):
        items = {}
    return items if isinstance(items, dict) else {}


def list_configs() -> list[dict[str, Any]]:
    items = _load()
    configs = []
    for action, definition in ACTIONS.items():
        saved = items.get(action, {})
        script = saved.get("script", definition["default_script"])
        legacy = LEGACY_SCRIPTS.get(action)
        if legacy and str(script).strip() == legacy.strip():
            script = definition["default_script"]
        configs.append({
            "action": action, **definition,
            "enabled": bool(saved.get("enabled")),
            "script": script,
            "timeout": int(saved.get("timeout") or definition_timeout(action)),
            "customized": action in items and script != definition["default_script"],
        })
    return configs


def definition_timeout(action: str) -> int:
    return {"install": 3600, "uninstall": 600, "check": 120, "stop_install": 120, "start": 120, "stop": 120}[action]


def get_config(action: str) -> dict[str, Any]:
    config = next((item for item in list_configs() if item["action"] == action), None)
    if not config:
        raise ValueError("按钮功能不存在")
    return config


def save_config(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    get_config(action)
    script = str(payload.get("script") or "")
    if not script.strip():
        raise ValueError("功能脚本不能为空；停用功能可取消勾选“启用自定义脚本”")
    if "\x00" in script:
        raise ValueError("功能脚本包含非法空字符")
    timeout = int(payload.get("timeout") or definition_timeout(action))
    if not 1 <= timeout <= 86400:
        raise ValueError("超时时间必须在 1～86400 秒之间")
    items = _load()
    items[action] = {"enabled": bool(payload.get("enabled")), "script": script, "timeout": timeout}
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))
    operation_logs.record("CONFIG", f"button:{action}", 200, 0, f"按钮功能脚本已保存：{ACTIONS[action]['label']}")
    return get_config(action)


def reset_config(action: str) -> dict[str, Any]:
    get_config(action)
    items = _load()
    items.pop(action, None)
    storage.set_setting(_KEY, json.dumps(items, ensure_ascii=False))
    return get_config(action)


def context_for(host: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, str]:
    from . import stress_sources

    tools = host.get("tools") or {}
    tool = str(host.get("tool") or "")
    source_id = ""
    installed = []
    if tools.get("custom_tool"):
        tool = str(tools["custom_tool"].get("builtin_tool") or tools["custom_tool"].get("name") or tool)
        source_id = str(tools["custom_tool"].get("source_id") or "")
        installed.append(str(tools.get("custom_path") or ""))
    for deployed in (tools.get("custom_by_kind") or {}).values():
        source_id = source_id or str((deployed.get("custom_tool") or {}).get("source_id") or "")
        installed.append(str(deployed.get("custom_path") or ""))
    values = {
        "host": host.get("host") or "", "port": str(host.get("port") or 22),
        "username": host.get("username") or "", "tool": tool or "stress-ng",
        "tool_id": host.get("tool") or "", "source_id": source_id,
        "source_dir": "/tmp/xibmc-stress-tools", "paths": " ".join(filter(None, installed)),
        "source_url": "",
        **(extra or {}),
    }
    if source_id:
        source = stress_sources.get_source(source_id) or {}
        location = str(source.get("location") or "")
        values["source_url"] = location if location.startswith(("http://", "https://")) else ""
    return {key: str(value) for key, value in values.items()}


def render_script(action: str, host: dict[str, Any], extra: dict[str, Any] | None = None) -> tuple[str, int]:
    config = get_config(action)
    values = context_for(host, extra)
    script = config["script"]
    for key, value in values.items():
        script = script.replace("{" + key + "}", shlex.quote(value))
    return script, config["timeout"]


def execute(action: str, host: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    config = get_config(action)
    if not config["enabled"]:
        raise ValueError(f"按钮功能“{config['label']}”的自定义脚本未启用")
    if host.get("transport") != "ssh" or host.get("system_type") == "windows":
        raise ValueError("按钮功能脚本仅支持 Linux SSH 测试主机")
    script, timeout = render_script(action, host, extra)
    transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=60)
    transport.connect()
    try:
        if transport.os_family == "windows":
            raise ValueError("按钮功能脚本仅支持 Linux")
        remote = f"/tmp/xibmc-button-{action}-{uuid.uuid4().hex[:8]}.sh"
        transport.put_text(remote, script)
        result = transport.run_privileged(f"bash {shlex.quote(remote)}", timeout=timeout)
        transport.run(f"rm -f {shlex.quote(remote)}", timeout=15)
        output = (result.stdout or "") + (result.stderr or "")
        operation_logs.record("BUTTON", f"{action}:{host['id']}", 200 if result.exit_code == 0 else 500, 0, output[-1000:])
        return {"ok": result.exit_code == 0, "exit_code": result.exit_code, "output": output[-20000:], "action": action}
    finally:
        transport.close()


class ButtonInstallManager:
    _KEY = "stress.button.install.jobs"

    def __init__(self) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}

    def list(self, host_id: str = "") -> list[dict[str, Any]]:
        try:
            items = json.loads(storage.get_setting(self._KEY, "[]"))
        except (TypeError, ValueError):
            items = []
        return sorted([item for item in items if not host_id or item.get("host_id") == host_id], key=lambda item: item.get("created_at", 0), reverse=True)

    def start(self, host_id: str) -> str:
        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有按钮功能安装任务")
        job = {
            "id": uuid.uuid4().hex[:12], "host_id": host_id, "tool_id": "", "kind": "button_install",
            "status": "running", "progress": 10, "current_step": "script", "logs": [], "error": "",
            "steps": [{"key": "script", "title": "执行按钮功能安装脚本", "status": "running", "started_at": time.time(), "finished_at": 0}],
            "tools": {}, "created_at": time.time(), "updated_at": time.time(),
        }
        self._jobs[job["id"]] = job
        self._persist(job)
        stress_hosts.update_task_status(host_id, "安装工具中")
        threading.Thread(target=self._execute, args=(job,), daemon=True).start()
        return job["id"]

    def get(self, job_id: str) -> dict[str, Any] | None:
        return next((item for item in self.list() if item.get("id") == job_id), None)

    def cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if not job or job.get("status") != "running":
            return False
        host = stress_hosts.get_host(job["host_id"])
        if host and get_config("stop_install")["enabled"]:
            result = execute("stop_install", host, {"job_id": job_id})
            if not result["ok"]:
                raise RuntimeError(f"停止清理脚本失败：{result['output'][-1000:]}")
        if host:
            from .logpull.transports import SshTransport

            transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=30)
            transport.connect()
            try:
                transport.run_privileged(
                    "for pid in $(ps -eo pid=,args= | awk '/[x]ibmc-button-install-/ {print $1}'); do kill -TERM $pid 2>/dev/null || true; done",
                    timeout=30,
                )
            finally:
                transport.close()
        job.update(status="failed", error="用户取消按钮功能安装", finished_at=time.time())
        job["logs"].append("用户取消按钮功能安装")
        job["steps"][0].update(status="failed", finished_at=time.time())
        stress_hosts.update_task_status(job["host_id"], "安装失败")
        self._persist(job)
        return True

    def _persist(self, job: dict[str, Any]) -> None:
        with _LOCK:
            job["updated_at"] = time.time()
            items = [item for item in self.list() if item["id"] != job["id"]] + [job]
            storage.set_setting(self._KEY, json.dumps(items[-100:], ensure_ascii=False))

    def _execute(self, job: dict[str, Any]) -> None:
        host = stress_hosts.get_host(job["host_id"])
        try:
            result = execute("install", host)
            job["logs"].append(result["output"] or "按钮功能安装脚本执行完成")
            if job.get("status") != "running":
                self._persist(job)
                return
            if not result["ok"]:
                raise RuntimeError(f"按钮功能安装脚本失败（退出码 {result['exit_code']}）")
            job["progress"] = 100
            job["steps"][0]["status"] = "done"
            job["steps"][0]["finished_at"] = time.time()
            job["status"] = "done"
            tools = dict(host.get("tools") or {})
            tools["button_script_installed_at"] = time.time()
            tools["installed_at"] = time.time()
            stress_hosts.update_status(job["host_id"], "connected", "按钮功能安装脚本执行完成", tools)
            stress_hosts.update_task_status(job["host_id"], "已就绪")
        except Exception as exc:
            job.update(status="failed", error=str(exc))
            job["steps"][0].update(status="failed", finished_at=time.time())
            job["logs"].append(str(exc))
            stress_hosts.update_task_status(job["host_id"], "安装失败")
        self._persist(job)


manager = ButtonInstallManager()
