"""NVIDIA 驱动 / CUDA 版本矩阵、安装包管理与压力测试主机环境安装。"""

from __future__ import annotations

import json
import re
import shlex
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from . import config, operation_logs, storage, stress_hosts

PACKAGE_ROOT = config.DATA_DIR / "gpu_packages"
PACKAGE_ROOT.mkdir(parents=True, exist_ok=True)

# Linux 下 CUDA Toolkit 的最低驱动版本；驱动包与 Toolkit 均按 CPU 架构、OS 仓库选择。
PROFILES = [
    {
        "id": "nvidia-570-cuda128",
        "name": "NVIDIA 570.148.08 + CUDA 12.8",
        "driver_version": "570.148.08",
        "cuda_version": "12.8",
        "minimum_driver": "525.60.13",
        "arch": "x86_64",
        "driver_url": "https://download.nvidia.com/XFree86/Linux-x86_64/570.148.08/NVIDIA-Linux-x86_64-570.148.08.run",
        "cuda_url": "https://developer.download.nvidia.com/compute/cuda/12.8.1/local_installers/cuda_12.8.1_570.26.01_linux.run",
        "reference": "gpu-install-linux/host_10.40（麒麟 L20）；host_1.4（CUDA 12.8）",
        "tested": ["Kylin V10 SP3 / NVIDIA L20", "Ubuntu 22.04 / NVIDIA"],
        "systems": ["ubuntu2204", "kylin-v10", "rhel9", "generic"],
        "gpu_models": ["NVIDIA L20", "NVIDIA A100", "NVIDIA A800", "NVIDIA V100"],
    },
    {
        "id": "nvidia-580-cuda130",
        "name": "NVIDIA 580.167.08 + CUDA 13.0",
        "driver_version": "580.167.08",
        "cuda_version": "13.0",
        "minimum_driver": "580.65.06",
        "arch": "x86_64",
        "driver_url": "https://download.nvidia.com/XFree86/Linux-x86_64/580.167.08/NVIDIA-Linux-x86_64-580.167.08.run",
        "cuda_url": "https://developer.download.nvidia.com/compute/cuda/13.0.2/local_installers/cuda_13.0.2_580.95.05_linux.run",
        "reference": "gpu-install-linux/packages/nvidia/NVIDIA-Linux-x86_64-580.167.08.run",
        "tested": ["NVIDIA 580 驱动包（CUDA 13.0 组合待目标机验证）"],
        "systems": ["ubuntu2204", "ubuntu2404", "generic"],
        "gpu_models": ["NVIDIA RTX 40 系列", "NVIDIA H100", "NVIDIA H200", "NVIDIA B200", "NVIDIA GB200"],
    },
    {
        "id": "nvidia-550-cuda124",
        "name": "NVIDIA 550.54.15 + CUDA 12.4",
        "driver_version": "550.54.15",
        "cuda_version": "12.4",
        "minimum_driver": "550.54.15",
        "arch": "x86_64",
        "driver_url": "https://download.nvidia.com/XFree86/Linux-x86_64/550.54.15/NVIDIA-Linux-x86_64-550.54.15.run",
        "cuda_url": "https://developer.download.nvidia.com/compute/cuda/12.4.1/local_installers/cuda_12.4.1_550.54.15_linux.run",
        "reference": "NVIDIA CUDA Linux 安装包命名规则",
        "tested": ["CUDA 12.4 兼容组合（待目标机验证）"],
        "systems": ["ubuntu2204", "kylin-v10", "rhel9", "generic"],
        "gpu_models": ["NVIDIA T4", "NVIDIA A100", "NVIDIA A800", "NVIDIA V100"],
    },
]

SYSTEMS = [
    {"id": "ubuntu2204", "label": "Ubuntu 22.04", "arch": "x86_64", "repository": "ubuntu2204"},
    {"id": "ubuntu2404", "label": "Ubuntu 24.04", "arch": "x86_64", "repository": "ubuntu2404"},
    {"id": "kylin-v10", "label": "Kylin V10 SP3", "arch": "x86_64", "repository": "rhel9"},
    {"id": "rhel9", "label": "RHEL / Rocky / AlmaLinux 9", "arch": "x86_64", "repository": "rhel9"},
    {"id": "generic", "label": "通用 Linux x86_64", "arch": "x86_64", "repository": "generic"},
]

REFERENCE_CHAPTERS = [
    {"title": "系统与 GPU 侦察", "reference": "host_10.40/01_recon.py、host_1.4/08_verify_all.py", "tests": "OS / 内核 / 架构 / GPU 型号 / 当前驱动 / nouveau 状态"},
    {"title": "编译依赖与 nouveau", "reference": "host_10.40/02_deps.py、03_blacklist_nouveau.py", "tests": "gcc、make、DKMS、kernel-devel / headers、initramfs"},
    {"title": "驱动上传与安装", "reference": "host_10.40/04_upload_driver.py、06_install_driver.py", "tests": "570.148.08 .run、--dkms、多用户模式、恢复桌面、nvidia-smi"},
    {"title": "CUDA Toolkit 与环境变量", "reference": "host_1.4/07_install_cuda_12.8.py、08_verify_all.py", "tests": "CUDA 12.8、nvcc --version、/usr/local/cuda、PATH / LD_LIBRARY_PATH"},
    {"title": "GPU 压力测试参考", "reference": "GPU驱动安装流程详解.md §7.3、host_10.24/reports", "tests": "GPU 利用率、温度、功耗、XID / ECC、gpu_burn 30 分钟"},
]


def _setting(name: str, default: Any) -> Any:
    try:
        return json.loads(storage.get_setting(f"stress.gpu.{name}", json.dumps(default)))
    except (TypeError, ValueError):
        return default


def _save_setting(name: str, value: Any) -> None:
    storage.set_setting(f"stress.gpu.{name}", json.dumps(value, ensure_ascii=False))


def list_profiles() -> list[dict[str, Any]]:
    custom = _setting("profiles", [])
    return [
        {
            **item,
            "chapters": item.get("chapters") or REFERENCE_CHAPTERS,
            "systems": item.get("systems") or [system["id"] for system in SYSTEMS],
            "gpu_models": item.get("gpu_models") or ["待目标机验证"],
        }
        for item in PROFILES + [entry for entry in custom if isinstance(entry, dict)]
    ]


def get_profile(profile_id: str) -> dict[str, Any]:
    profile = next((item for item in list_profiles() if item.get("id") == profile_id), None)
    if not profile:
        raise ValueError("GPU 兼容版本配置不存在")
    return profile


def save_profile(payload: dict[str, Any]) -> dict[str, Any]:
    required = ("name", "driver_version", "cuda_version", "minimum_driver", "arch", "driver_url", "cuda_url")
    profile = {key: str(payload.get(key) or "").strip() for key in required}
    if not all(profile.values()):
        raise ValueError("请完整填写驱动、CUDA、最低驱动、架构和下载地址")
    if profile["arch"] not in ("x86_64", "aarch64"):
        raise ValueError("NVIDIA .run 安装包仅支持 x86_64 / aarch64")
    if not profile["driver_url"].startswith("https://") or not profile["cuda_url"].startswith("https://"):
        raise ValueError("下载地址必须使用 HTTPS")
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", profile["driver_version"]):
        raise ValueError("NVIDIA 驱动版本格式不正确")
    if not re.fullmatch(r"\d+\.\d+", profile["cuda_version"]):
        raise ValueError("CUDA 版本格式应为例如 12.8")
    profile.update({
        "id": "custom-" + uuid.uuid4().hex[:10],
        "reference": str(payload.get("reference") or "用户自定义版本组合"),
        "tested": ["自定义配置，安装前请确认 GPU 与内核兼容"],
    })
    items = _setting("profiles", [])
    items.append(profile)
    _save_setting("profiles", items)
    return profile


def package_directories() -> list[Path]:
    directories = [PACKAGE_ROOT]
    for value in _setting("package_directories", []):
        if isinstance(value, str) and Path(value).is_dir():
            directories.append(Path(value))
    return directories


def register_package_directory(path: str) -> dict[str, Any]:
    directory = Path(path).expanduser().resolve()
    if not directory.is_dir():
        raise ValueError("本地安装包目录不存在")
    items = [item for item in _setting("package_directories", []) if isinstance(item, str)]
    if str(directory) not in items:
        items.append(str(directory))
        _save_setting("package_directories", items)
    return {"ok": True, "directory": str(directory)}


def _package(path: Path, directory: Path) -> dict[str, Any]:
    stat = path.stat()
    lowered = path.name.lower()
    kind = "driver" if lowered.startswith("nvidia-linux-") else "cuda" if lowered.startswith("cuda_") else "other"
    versions = re.findall(r"(?<!\d)(\d+\.\d+(?:\.\d+)?)", path.name)
    version = ""
    for candidate in versions:
        if (kind == "driver" and candidate.count(".") == 2) or (kind == "cuda" and candidate.count(".") == 1):
            version = candidate
            break
    return {
        "id": str(path.resolve()), "name": path.name, "path": str(path.resolve()),
        "kind": kind, "version": version, "size_bytes": stat.st_size,
        "modified_at": stat.st_mtime, "directory": str(directory),
    }


def list_packages() -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for directory in package_directories():
        for path in directory.rglob("*.run"):
            if path.is_file():
                item = _package(path, directory)
                found.setdefault(f"{item['kind']}:{item['name']}:{item['size_bytes']}", item)
    return sorted(found.values(), key=lambda item: (item["kind"], item["name"]))


def import_package(path: str) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError("本地安装包不存在")
    if source.suffix.lower() != ".run":
        raise ValueError("目前支持 NVIDIA 驱动和 CUDA Toolkit 的 .run 安装包")
    if source.parent != PACKAGE_ROOT.resolve():
        register_package_directory(str(source.parent))
    item = _package(source, source.parent)
    if item["kind"] == "other":
        raise ValueError("无法识别安装包类型，文件名应以 NVIDIA-Linux- 或 cuda_ 开头")
    return item


async def save_uploaded_package(filename: str, stream: Any) -> dict[str, Any]:
    if not filename.lower().endswith(".run"):
        raise ValueError("仅支持 .run 安装包")
    safe_name = Path(filename).name
    if safe_name != filename or ".." in safe_name:
        raise ValueError("安装包文件名不合法")
    destination = PACKAGE_ROOT / safe_name
    temporary = destination.with_suffix(destination.suffix + ".part")
    size = 0
    try:
        with temporary.open("wb") as target:
            while chunk := await stream.read(1024 * 1024):
                target.write(chunk)
                size += len(chunk)
        if size < 1024:
            raise ValueError("安装包为空或已损坏")
        temporary.replace(destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return import_package(str(destination))


def package_by_id(package_id: str) -> dict[str, Any]:
    package = next((item for item in list_packages() if item["id"] == package_id), None)
    if not package:
        raise ValueError("安装包不存在，请先导入本地包或从版本配置联网下载")
    return package


def validate_selection(profile: dict[str, Any], driver_id: str, cuda_id: str, components: list[str]) -> None:
    if not components or any(item not in ("driver", "cuda") for item in components):
        raise ValueError("请至少选择 NVIDIA 驱动或 CUDA 开发环境")
    for component, package_id in (("driver", driver_id), ("cuda", cuda_id)):
        if component not in components:
            continue
        package = package_by_id(package_id)
        if package["kind"] != component:
            raise ValueError(f"{package['name']} 不是{'驱动' if component == 'driver' else 'CUDA'}安装包")
        expected = profile[f"{component}_version"]
        if package["version"] and package["version"] != expected:
            raise ValueError(f"版本不兼容：配置需要 {component.upper()} {expected}，安装包为 {package['version']}")
        if not package["version"]:
            raise ValueError("安装包文件名不包含版本号，无法验证兼容性")


class GpuJobManager:
    _KEY = "stress.gpu.jobs"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._restored = False

    def restore(self) -> None:
        if self._restored:
            return
        self._restored = True
        for item in _setting("jobs", []):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            if item.get("status") == "running":
                item.update(status="failed", error="服务重启，GPU 安装任务已中断", finished_at=time.time())
            self._jobs[item["id"]] = item

    def list(self, host_id: str = "") -> list[dict[str, Any]]:
        self.restore()
        return sorted(
            [dict(item) for item in self._jobs.values() if not host_id or item.get("host_id") == host_id],
            key=lambda item: item.get("created_at", 0), reverse=True,
        )

    def get(self, job_id: str) -> dict[str, Any] | None:
        self.restore()
        item = self._jobs.get(job_id)
        return dict(item) if item else None

    def start(self, host_id: str, profile_id: str, driver_id: str, cuda_id: str,
              components: list[str], install_cuda: bool = True, reboot_after: bool = False) -> str:
        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        if host.get("transport") != "ssh" or host.get("system_type") == "windows":
            raise ValueError("NVIDIA 安装仅支持 Linux SSH 测试主机")
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有 GPU 安装任务正在运行")
        profile = get_profile(profile_id)
        validate_selection(profile, driver_id, cuda_id, components)
        job = self._new_job("install", host_id=host_id, profile=profile, components=components,
                            driver_id=driver_id, cuda_id=cuda_id, install_cuda=install_cuda,
                            reboot_after=reboot_after)
        job["steps"] = [
            {"key": "connect", "title": "连接主机并检查系统 / GPU", "status": "pending"},
            {"key": "driver", "title": f"安装 NVIDIA 驱动 {profile['driver_version']}", "status": "pending"},
            {"key": "cuda", "title": f"安装 CUDA Toolkit {profile['cuda_version']}", "status": "pending"},
            {"key": "verify", "title": "验证 nvidia-smi / nvcc 并记录版本", "status": "pending"},
        ]
        self._persist(job)
        threading.Thread(target=self._install, args=(job,), daemon=True).start()
        return job["id"]

    def download(self, profile_id: str, component: str, system_version: str = "generic") -> str:
        if component not in ("driver", "cuda"):
            raise ValueError("安装包类型必须是 driver 或 cuda")
        profile = get_profile(profile_id)
        system = next((item for item in SYSTEMS if item["id"] == system_version), None)
        if not system:
            raise ValueError("不支持的系统版本")
        if system_version not in profile.get("systems", []):
            raise ValueError(f"{profile['name']} 未标注适配 {system['label']}")
        job = self._new_job("download", profile=profile, components=[component], system_version=system_version)
        job["url"] = profile[f"{component}_url"]
        job["filename"] = Path(profile[f"{component}_url"]).name
        self._persist(job)
        threading.Thread(target=self._download, args=(job,), daemon=True).start()
        return job["id"]

    def _new_job(self, kind: str, **extra: Any) -> dict[str, Any]:
        now = time.time()
        return {
            "id": uuid.uuid4().hex[:12], "kind": kind, "status": "running", "progress": 0,
            "logs": [], "steps": [], "error": "", "created_at": now, "updated_at": now,
            "finished_at": 0, **extra,
        }

    def _persist(self, job: dict[str, Any]) -> None:
        with self._lock:
            job["updated_at"] = time.time()
            self._jobs[job["id"]] = job
            items = [dict(item) for item in self._jobs.values()]
            _save_setting("jobs", sorted(items, key=lambda item: item.get("created_at", 0))[-100:])

    def log(self, job: dict[str, Any], text: str, progress: int | None = None) -> None:
        with self._lock:
            job["logs"].append(f"[{time.strftime('%H:%M:%S')}] {str(text)[-6000:]}")
            job["logs"] = job["logs"][-1500:]
            if progress is not None:
                job["progress"] = progress
            self._persist(job)

    def step(self, job: dict[str, Any], key: str, status: str) -> None:
        item = next((step for step in job["steps"] if step["key"] == key), None)
        if not item:
            return
        now = time.time()
        item["status"] = status
        item.setdefault("started_at", now if status == "running" else 0)
        item["finished_at"] = now if status in ("done", "failed", "skipped") else 0
        self._persist(job)

    def _download(self, job: dict[str, Any]) -> None:
        destination = PACKAGE_ROOT / job["filename"]
        temporary = destination.with_suffix(destination.suffix + ".part")
        try:
            request = Request(job["url"], headers={"User-Agent": "xibmc-gpu-package-manager/1.0"})
            self.log(job, f"开始下载 {job['url']}", 2)
            with urlopen(request, timeout=60) as response, temporary.open("wb") as target:
                total = int(response.headers.get("Content-Length") or 0)
                received = 0
                last_report = 0.0
                while chunk := response.read(1024 * 1024):
                    target.write(chunk)
                    received += len(chunk)
                    now = time.monotonic()
                    if now - last_report >= 1:
                        percent = round(received * 100 / total) if total else 0
                        self.log(job, f"已下载 {received / 1048576:.1f} MiB" + (f" / {total / 1048576:.1f} MiB ({percent}%)" if total else ""), min(percent, 99))
                        last_report = now
            temporary.replace(destination)
            package = import_package(str(destination))
            job["package"] = package
            job["status"] = "done"
            job["progress"] = 100
            self.log(job, f"下载完成：{destination}", 100)
            operation_logs.record("GPU_DOWNLOAD", job["id"], 200, 0, f"GPU 安装包下载完成：{destination.name}")
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            job.update(status="failed", error=str(exc))
            self.log(job, f"下载失败：{exc}")
            operation_logs.record("GPU_DOWNLOAD", job["id"], 500, 0, str(exc))
        finally:
            self._persist(job)

    def _install(self, job: dict[str, Any]) -> None:
        from .logpull.transports import SshTransport

        transport = None
        started = time.time()
        try:
            host = stress_hosts.get_host(job["host_id"])
            if not host:
                raise ValueError("测试主机不存在")
            self.step(job, "connect", "running")
            transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=60)
            transport.connect()
            if transport.os_family == "windows":
                raise ValueError("NVIDIA 安装仅支持 Linux")
            check = transport.run("uname -m; uname -r; cat /etc/os-release; command -v nvidia-smi || true; command -v nvcc || true", timeout=30)
            self.log(job, check.stdout or check.stderr)
            arch = transport.run("uname -m", timeout=15).stdout.strip()
            if arch != job["profile"]["arch"]:
                raise ValueError(f"架构不兼容：配置为 {job['profile']['arch']}，目标机为 {arch}")
            if transport.run("id -u", timeout=15).stdout.strip() != "0":
                transport.run("sudo -n true", timeout=15)
            self.step(job, "connect", "done")
            self.log(job, f"开始安装 {job['profile']['name']}，安装期间请勿关闭页面", 20)
            remote_root = "/tmp/xibmc-gpu-install"
            upload_root = f"/tmp/xibmc-gpu-upload-{job['id']}"
            transport.run(f"mkdir -p {shlex.quote(upload_root)}", timeout=30)
            transport.run_privileged(f"mkdir -p {shlex.quote(remote_root)}", timeout=30)
            if "driver" in job["components"]:
                self.step(job, "driver", "running")
                package = package_by_id(job["driver_id"])
                uploaded = f"{upload_root}/{Path(package['path']).name}"
                transport.put_file(uploaded, package["path"])
                transport.run_privileged(f"mv {shlex.quote(uploaded)} {shlex.quote(remote_root)}/", timeout=60)
                remote = f"{remote_root}/{Path(package['path']).name}"
                driver_script = self._driver_script(remote, job["profile"]["driver_version"])
                transport.put_text(f"{upload_root}/install-driver.sh", driver_script)
                transport.run_privileged(f"mv {shlex.quote(upload_root + '/install-driver.sh')} {shlex.quote(remote_root)}/", timeout=30)
                result = transport.run_privileged(f"bash {remote_root}/install-driver.sh", timeout=1800)
                self.log(job, (result.stdout or "") + (result.stderr or ""))
                if result.exit_code != 0:
                    raise RuntimeError("NVIDIA 驱动安装失败，请检查 /var/log/nvidia-installer.log")
                self.step(job, "driver", "done")
            else:
                self.step(job, "driver", "skipped")
            if "cuda" in job["components"]:
                self.step(job, "cuda", "running")
                package = package_by_id(job["cuda_id"])
                uploaded = f"{upload_root}/{Path(package['path']).name}"
                transport.put_file(uploaded, package["path"])
                transport.run_privileged(f"mv {shlex.quote(uploaded)} {shlex.quote(remote_root)}/", timeout=60)
                remote = f"{remote_root}/{Path(package['path']).name}"
                cuda_script = self._cuda_script(remote, job["profile"]["cuda_version"])
                transport.put_text(f"{upload_root}/install-cuda.sh", cuda_script)
                transport.run_privileged(f"mv {shlex.quote(upload_root + '/install-cuda.sh')} {shlex.quote(remote_root)}/", timeout=30)
                result = transport.run_privileged(f"bash {remote_root}/install-cuda.sh", timeout=3600)
                self.log(job, (result.stdout or "") + (result.stderr or ""))
                if result.exit_code != 0:
                    raise RuntimeError(f"CUDA Toolkit 安装失败，请检查 {remote_root}/cuda-install.log")
                self.step(job, "cuda", "done")
            else:
                self.step(job, "cuda", "skipped")
            self.step(job, "verify", "running")
            verification = transport.run(
                "nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>&1; "
                "if [ -x /usr/local/cuda/bin/nvcc ]; then /usr/local/cuda/bin/nvcc --version; fi",
                timeout=60,
            )
            self.log(job, verification.stdout or verification.stderr)
            if "driver" in job["components"] and verification.exit_code != 0:
                raise RuntimeError("驱动安装后 nvidia-smi 仍不可用；如刚禁用 nouveau，请重启主机后重试")
            self.step(job, "verify", "done")
            tools = dict(stress_hosts.get_host(job["host_id"]).get("tools") or {})
            tools["gpu_environment"] = {
                "profile_id": job["profile"]["id"], "profile": job["profile"]["name"],
                "driver_version": job["profile"]["driver_version"],
                "cuda_version": job["profile"]["cuda_version"],
                "installed_at": time.time(), "job_id": job["id"],
            }
            stress_hosts.update_status(job["host_id"], "connected", "NVIDIA GPU 环境已就绪", tools)
            if job.get("reboot_after"):
                self.log(job, "安装完成，3 秒后重启主机；请等待主机恢复后重新登录", 95)
                transport.run_privileged("nohup sh -c 'sleep 3; reboot' >/dev/null 2>&1 &", timeout=10)
            job.update(status="done", progress=100, tools=tools.get("gpu_environment"), finished_at=time.time())
            self.log(job, f"NVIDIA GPU 环境安装完成（耗时 {int(time.time() - started)} 秒）", 100)
            operation_logs.record("GPU_INSTALL", job["host_id"], 200, int((time.time() - started) * 1000), job["profile"]["name"])
        except Exception as exc:
            failed_step = next((step for step in reversed(job["steps"]) if step["status"] == "running"), None)
            if failed_step:
                self.step(job, failed_step["key"], "failed")
            job.update(status="failed", error=str(exc), finished_at=time.time())
            self.log(job, f"安装失败：{exc}")
            operation_logs.record("GPU_INSTALL", job.get("host_id", ""), 500, int((time.time() - started) * 1000), str(exc))
        finally:
            if transport:
                transport.close()
            self._persist(job)

    @staticmethod
    def _driver_script(remote: str, version: str) -> str:
        return f"""set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
if command -v apt-get >/dev/null; then
  apt-get update
  apt-get install -y build-essential dkms "linux-headers-$(uname -r)"
elif command -v dnf >/dev/null; then
  dnf install -y gcc make dkms "kernel-devel-$(uname -r)" elfutils-libelf-devel
elif command -v yum >/dev/null; then
  yum install -y gcc make dkms "kernel-devel-$(uname -r)" elfutils-libelf-devel
else
  echo 'Unsupported package manager' >&2; exit 2
fi
cat > /etc/modprobe.d/blacklist-nouveau.conf <<'EOF'
blacklist nouveau
options nouveau modeset=0
EOF
if command -v update-initramfs >/dev/null; then update-initramfs -u -k "$(uname -r)";
elif command -v dracut >/dev/null; then dracut --force; fi
restore_desktop() {{ systemctl isolate graphical.target 2>/dev/null || true; }}
trap restore_desktop EXIT
systemctl isolate multi-user.target 2>/dev/null || true
sh {shlex.quote(remote)} --silent --accept-license --no-questions --dkms --no-x-check --no-nouveau-check
modprobe nvidia
modprobe nvidia_uvm
modprobe nvidia_modeset
cat > /etc/modprobe.d/nvidia-drm-nomodeset.conf <<'EOF'
options nvidia-drm modeset=0
EOF
nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
test "$(nvidia-smi --query-gpu=driver_version --format=csv,noheader,nounits | head -1)" = "{version}"
"""

    @staticmethod
    def _cuda_script(remote: str, version: str) -> str:
        prefix = f"/usr/local/cuda-{version}"
        return f"""set -euo pipefail
mkdir -p {shlex.quote(prefix)}
sh {shlex.quote(remote)} --silent --toolkit --toolkitpath={shlex.quote(prefix)} --no-opengl-libs
ln -sfn {shlex.quote(prefix)} /usr/local/cuda
cat > /etc/profile.d/xibmc-cuda-{version}.sh <<'EOF'
export PATH={prefix}/bin${{PATH:+:${{PATH}}}}
export LD_LIBRARY_PATH={prefix}/lib64${{LD_LIBRARY_PATH:+:${{LD_LIBRARY_PATH}}}}
EOF
{prefix}/bin/nvcc --version
"""


manager = GpuJobManager()
