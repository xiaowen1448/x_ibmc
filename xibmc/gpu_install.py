"""Linux GPU 驱动自动安装模块。

通过 SSH 登录目标 Linux 主机，按以下流程安装 NVIDIA GPU 驱动：

1. recon      — 侦察系统/显卡/依赖
2. deps       — 安装 gcc/make/dkms/kernel-headers
3. blacklist  — 禁用 nouveau，重建 initramfs
4. upload     — 上传 NVIDIA .run 驱动文件
5. reboot     — 重启并等待 SSH 恢复
6. install    — 停止显示管理器，静默安装驱动，恢复桌面
7. verify     — nvidia-smi 验证

参考项目：D:\\xiaowen_1448\\gpu-install-linux
"""

from __future__ import annotations

import io
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

try:
    import paramiko
except ImportError:  # pragma: no cover
    paramiko = None  # type: ignore[assignment]


# ------------------------------ 数据结构 ------------------------------

@dataclass
class GpuHost:
    host: str
    username: str = "root"
    password: str = ""
    port: int = 22


@dataclass
class InstallResult:
    step: str
    ok: bool
    output: str = ""
    error: str = ""


LogFn = Callable[[str], None]


# ------------------------------ SSH 执行器 ------------------------------

class SshExecutor:
    """封装 paramiko SSH 连接，支持 sudo 自动提权。"""

    def __init__(self, h: GpuHost, log: LogFn | None = None):
        if paramiko is None:
            raise RuntimeError("paramiko 未安装，请执行 pip install paramiko")
        self.h = h
        self._log = log or (lambda _: None)
        self._client = None
        self._sudo_mode: str | None = None  # root / sudo_nopw / sudo_pw / none

    def connect(self) -> None:
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        c.connect(
            self.h.host,
            port=self.h.port,
            username=self.h.username,
            password=self.h.password,
            timeout=20,
            banner_timeout=20,
            auth_timeout=20,
            look_for_keys=False,
            allow_agent=False,
        )
        self._client = c
        self._detect_sudo()

    def close(self) -> None:
        if self._client:
            self._client.close()
            self._client = None

    def __enter__(self) -> "SshExecutor":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- sudo 检测 ----
    def _detect_sudo(self) -> None:
        rc, out, _ = self._exec_raw("id -u")
        if out.strip() == "0":
            self._sudo_mode = "root"
            self._log("[sudo] 已是 root")
            return
        rc, out, _ = self._exec_raw("sudo -n whoami 2>&1")
        if rc == 0 and out.strip() == "root":
            self._sudo_mode = "sudo_nopw"
            self._log("[sudo] 免密 sudo")
            return
        rc, out, _ = self._exec_raw(f"echo {_shq(self.h.password)} | sudo -S whoami 2>&1")
        if rc == 0 and "root" in out:
            self._sudo_mode = "sudo_pw"
            self._log("[sudo] 密码 sudo")
            return
        self._sudo_mode = "none"
        self._log("[sudo] 无法提权，命令将以普通用户执行")

    def _wrap(self, cmd: str) -> str:
        if self._sudo_mode == "root":
            return cmd
        if self._sudo_mode == "sudo_nopw":
            return f"sudo -n bash -c {_shq(cmd)}"
        if self._sudo_mode == "sudo_pw":
            return f"echo {_shq(self.h.password)} | sudo -S bash -c {_shq(cmd)}"
        return cmd

    def _exec_raw(self, cmd: str, timeout: int = 120) -> tuple[int, str, str]:
        if not self._client:
            raise RuntimeError("SSH 未连接")
        stdin, stdout, stderr = self._client.exec_command(
            cmd, timeout=timeout, get_pty=False
        )
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        return rc, out, err

    def run(self, cmd: str, timeout: int = 120, show: bool = True) -> tuple[int, str, str]:
        real = self._wrap(cmd)
        rc, out, err = self._exec_raw(real, timeout=timeout)
        if show:
            if out:
                self._log(out)
            if err:
                self._log(f"[stderr] {err}")
            self._log(f"[exit] {rc}")
        return rc, out, err

    def run_many(self, cmds: list[str], timeout: int = 120) -> None:
        for cmd in cmds:
            self._log(f"\n==== $ {cmd}")
            self.run(cmd, timeout=timeout)

    # ---- 文件上传 ----
    def upload(self, local_path: str, remote_path: str) -> None:
        if not self._client:
            raise RuntimeError("SSH 未连接")
        sftp = self._client.open_sftp()
        try:
            self._log(f"上传 {local_path} -> {remote_path}")
            sftp.put(local_path, remote_path)
        finally:
            sftp.close()

    # ---- 等待 SSH 恢复 ----
    def wait_for_ssh(self, timeout: int = 600) -> bool:
        self._log(f"等待 SSH 恢复（最多 {timeout} 秒）...")
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                self.close()
                self.connect()
                rc, out, _ = self.run("echo ok", show=False)
                if rc == 0 and "ok" in out:
                    self._log("[✓] SSH 已恢复")
                    return True
            except Exception:
                pass
            time.sleep(5)
        self._log("[✗] SSH 恢复超时")
        return False


def _shq(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


# ------------------------------ 安装流程 ------------------------------

# 安装步骤定义
STEPS = [
    ("recon", "侦察系统信息"),
    ("deps", "安装依赖（gcc/make/dkms/kernel-headers）"),
    ("blacklist", "禁用 nouveau 驱动"),
    ("upload", "上传 NVIDIA 驱动文件"),
    ("reboot", "重启系统"),
    ("install", "安装 NVIDIA 驱动"),
    ("verify", "验证驱动安装（nvidia-smi）"),
]


# ------------------------------ 多系统步骤规则 ------------------------------
# 针对不同 OS 家族，deps / blacklist 等步骤的命令模板不同。
# recon / upload / reboot / install / verify 基本通用。

def _deps_cmd_rhel() -> str:
    return (
        "if command -v dnf >/dev/null 2>&1; then "
        "dnf install -y gcc make dkms kernel-devel-$(uname -r) kernel-headers-$(uname -r) elfutils-libelf-devel; "
        "elif command -v yum >/dev/null 2>&1; then "
        "yum install -y gcc make dkms kernel-devel-$(uname -r) kernel-headers-$(uname -r) elfutils-libelf-devel; "
        "else echo 'no yum/dnf found'; exit 1; fi"
    )


def _deps_cmd_debian() -> str:
    return (
        "apt-get update && "
        "apt-get install -y gcc make dkms linux-headers-$(uname -r) build-essential pkg-config"
    )


def _deps_cmd_suse() -> str:
    return (
        "zypper --non-interactive install -y gcc make dkms "
        "kernel-default-devel kernel-devel 2>/dev/null || "
        "zypper --non-interactive install -y gcc make dkms kernel-devel"
    )


def _deps_cmd_generic() -> str:
    return (
        "if command -v apt-get >/dev/null 2>&1; then "
        + _deps_cmd_debian() + "; "
        "elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then "
        + _deps_cmd_rhel() + "; "
        "elif command -v zypper >/dev/null 2>&1; then "
        + _deps_cmd_suse() + "; "
        "else echo 'unknown package manager'; exit 1; fi"
    )


def _blacklist_initramfs_cmd() -> str:
    return (
        "if command -v update-initramfs >/dev/null 2>&1; then "
        "update-initramfs -u -k $(uname -r) 2>&1 | tail -10; "
        "elif command -v dracut >/dev/null 2>&1; then "
        "dracut --force 2>&1 | tail -10; "
        "elif command -v mkinitrd >/dev/null 2>&1; then "
        "mkinitrd 2>&1 | tail -10; "
        "else echo 'no initramfs tool found, skipping rebuild'; fi"
    )


# 每个 OS 家族的步骤规则：{step_key: command_or_none}
# None 表示沿用通用实现
OS_STEP_RULES: dict[str, dict[str, str | None]] = {
    "rhel": {
        "deps": _deps_cmd_rhel(),
        "blacklist": None,  # 通用脚本会自动选 dracut/mkinitrd
    },
    "debian": {
        "deps": _deps_cmd_debian(),
        "blacklist": None,
    },
    "suse": {
        "deps": _deps_cmd_suse(),
        "blacklist": None,
    },
    "domestic": {  # openEuler / 麒麟 / UOS，多为 RHEL 系
        "deps": _deps_cmd_rhel(),
        "blacklist": None,
    },
    "generic": {
        "deps": _deps_cmd_generic(),
        "blacklist": None,
    },
}


def os_step_rule(os_family: str, step: str) -> str | None:
    """获取指定 OS 家族某步骤的命令模板，找不到则回退 generic。"""
    rules = OS_STEP_RULES.get(os_family) or OS_STEP_RULES["generic"]
    if step in rules:
        return rules[step]
    return OS_STEP_RULES["generic"].get(step)


def detect_os_family(os_release: str) -> str:
    """根据 /etc/os-release 内容判断 OS 家族。"""
    text = os_release.lower()
    if any(k in text for k in ("rhel", "centos", "rocky", "almalinux", "fedora", "openeuler", "anolis")):
        return "rhel"
    if any(k in text for k in ("ubuntu", "debian", "kali", "mint")):
        return "debian"
    if any(k in text for k in ("sles", "opensuse", "suse")):
        return "suse"
    if any(k in text for k in ("kylin", "uos", "uniontech")):
        return "domestic"
    return "generic"


def detect_pkg_mgr(os_release: str) -> str:
    """根据 OS 家族推断包管理器。"""
    fam = detect_os_family(os_release)
    return {
        "rhel": "dnf/yum",
        "debian": "apt-get",
        "suse": "zypper",
        "domestic": "dnf/yum",
        "generic": "auto",
    }.get(fam, "auto")


class GpuInstaller:
    """GPU 驱动安装编排器。"""

    def __init__(self, host: GpuHost, driver_path: str = "", log: LogFn | None = None,
                 os_family: str = "auto"):
        self.host = host
        self.driver_path = driver_path
        self.os_family = os_family  # auto / rhel / debian / suse / domestic / generic
        self._log = log or (lambda _: None)
        self.step_logs: dict[str, str] = {}
        self.current_step: str = ""
        self.finished = False

    def log(self, msg: str) -> None:
        self._log(msg)
        if self.current_step:
            self.step_logs.setdefault(self.current_step, "")
            self.step_logs[self.current_step] += msg + "\n"

    # ---- 0. SSH 连接测试 ----
    def test_connection(self) -> InstallResult:
        """仅测试 SSH 连通性与认证，不做任何修改。"""
        import time as _t
        start = _t.time()
        try:
            with SshExecutor(self.host, log=self.log) as ssh:
                rc, out, _ = ssh.run("echo xibmc-ok && id -u && whoami", show=False)
            latency = round((_t.time() - start) * 1000)
            if rc == 0 and "xibmc-ok" in out:
                sudo_mode = getattr(ssh, "_sudo_mode", "unknown")
                return InstallResult(
                    step="test",
                    ok=True,
                    output=f"连接成功（{latency}ms），sudo 模式: {sudo_mode}",
                )
            return InstallResult(step="test", ok=False, error=f"命令执行异常 (rc={rc})")
        except Exception as exc:  # noqa: BLE001
            return InstallResult(step="test", ok=False, error=f"{exc.__class__.__name__}: {exc}")

    # ---- 0.5 系统探测（识别 OS 家族 / 包管理器 / GPU / 驱动状态） ----
    def probe(self) -> InstallResult:
        """探测目标主机环境，返回结构化信息并自动设置 os_family。"""
        self.current_step = "probe"
        self.log("=== 探测目标主机环境 ===")
        cmds = {
            "uname": "uname -a",
            "os_release": "cat /etc/os-release 2>/dev/null || cat /etc/redhat-release 2>/dev/null || echo unknown",
            "kernel": "uname -r",
            "arch": "uname -m",
            "gpu": "lspci -nn 2>/dev/null | grep -iE 'vga|3d|display|nvidia' || echo 'NO GPU found'",
            "modules": "lsmod 2>/dev/null | grep -iE 'nvidia|nouveau' || echo 'no nvidia/nouveau loaded'",
            "nvidia_smi": "which nvidia-smi >/dev/null 2>&1 && nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>&1 || echo 'nvidia-smi missing'",
            "pkg_mgr": "command -v apt-get dnf yum zypper 2>/dev/null | xargs -n1 basename 2>/dev/null | tr '\\n' ' ' || echo 'none'",
            "gcc": "gcc --version 2>/dev/null | head -1 || echo 'no gcc'",
            "make": "make --version 2>/dev/null | head -1 || echo 'no make'",
            "dkms": "dkms --version 2>/dev/null || echo 'no dkms'",
            "default_target": "systemctl get-default 2>/dev/null || echo 'unknown'",
            "disk_root": "df -h / 2>&1 | tail -1",
        }
        results: dict[str, str] = {}
        with SshExecutor(self.host, log=self.log) as ssh:
            for key, cmd in cmds.items():
                rc, out, _ = ssh.run(cmd, timeout=30, show=False)
                results[key] = out.strip()

        os_family = detect_os_family(results.get("os_release", ""))
        if self.os_family == "auto" or not self.os_family:
            self.os_family = os_family
        pkg_mgr = detect_pkg_mgr(results.get("os_release", ""))

        gpu_present = "NO GPU found" not in results.get("gpu", "")
        nvidia_loaded = "nvidia" in results.get("modules", "").lower()
        nouveau_loaded = "nouveau" in results.get("modules", "").lower()
        driver_installed = "nvidia-smi missing" not in results.get("nvidia_smi", "")

        self.log(f"[探测] OS 家族: {os_family} | 包管理器: {pkg_mgr}")
        self.log(f"[探测] 内核: {results.get('kernel', '?')} | 架构: {results.get('arch', '?')}")
        self.log(f"[探测] GPU: {'已检测到' if gpu_present else '未检测到'}")
        self.log(f"[探测] nouveau 已加载: {nouveau_loaded} | nvidia 已加载: {nvidia_loaded}")
        self.log(f"[探测] nvidia-smi: {'已安装' if driver_installed else '未安装'}")

        info = {
            "os_family": os_family,
            "os_release": results.get("os_release", ""),
            "kernel": results.get("kernel", ""),
            "arch": results.get("arch", ""),
            "pkg_mgr": pkg_mgr,
            "gpu_present": gpu_present,
            "gpu_info": results.get("gpu", ""),
            "nouveau_loaded": nouveau_loaded,
            "nvidia_loaded": nvidia_loaded,
            "driver_installed": driver_installed,
            "nvidia_smi": results.get("nvidia_smi", ""),
            "gcc": results.get("gcc", ""),
            "make": results.get("make", ""),
            "dkms": results.get("dkms", ""),
            "default_target": results.get("default_target", ""),
            "disk_root": results.get("disk_root", ""),
        }
        import json as _json
        return InstallResult(
            step="probe",
            ok=True,
            output=_json.dumps(info, ensure_ascii=False),
        )

    # ---- 1. 侦察 ----
    def recon(self) -> InstallResult:
        self.current_step = "recon"
        self.log("=== 步骤 1/7: 侦察系统信息 ===")
        cmds = [
            "uname -a",
            "cat /etc/os-release 2>/dev/null | head -12",
            "lspci -nn 2>/dev/null | grep -iE 'vga|3d|display|nvidia' || echo 'NO GPU found'",
            "lsmod 2>/dev/null | grep -iE 'nvidia|nouveau' || echo 'no nvidia/nouveau loaded'",
            "which nvidia-smi && nvidia-smi 2>&1 | head -20 || echo 'nvidia-smi missing'",
            "which gcc; gcc --version 2>/dev/null | head -1; which make; which dkms || echo 'no dkms'",
            "systemctl get-default",
            "df -h / 2>&1 | head -5",
        ]
        with SshExecutor(self.host, log=self.log) as ssh:
            # 先单独取 os-release 用于识别 OS 家族
            rc, os_rel, _ = ssh.run("cat /etc/os-release 2>/dev/null || cat /etc/redhat-release 2>/dev/null || echo unknown", timeout=30, show=False)
            if self.os_family == "auto" or not self.os_family:
                self.os_family = detect_os_family(os_rel)
            self.log(f"[侦察] 识别到 OS 家族: {self.os_family}")
            ssh.run_many(cmds, timeout=60)
        return InstallResult(step="recon", ok=True)

    # ---- 2. 依赖安装 ----
    def deps(self) -> InstallResult:
        self.current_step = "deps"
        os_family = self.os_family or "auto"
        self.log(f"=== 步骤 2/7: 安装依赖（OS 家族: {os_family}）===")
        # 获取 OS 专用依赖安装命令；auto/generic 使用自动探测命令
        cmd = os_step_rule(os_family if os_family != "auto" else "generic", "deps")
        if not cmd:
            cmd = os_step_rule("generic", "deps")
        with SshExecutor(self.host, log=self.log) as ssh:
            rc, _, _ = ssh.run(cmd, timeout=600)
        ok = rc == 0
        return InstallResult(step="deps", ok=ok, error="" if ok else "依赖安装失败")

    # ---- 3. 禁用 nouveau ----
    def blacklist_nouveau(self) -> InstallResult:
        self.current_step = "blacklist"
        self.log("=== 步骤 3/7: 禁用 nouveau ===")
        script = r"""
set -e
cat > /etc/modprobe.d/blacklist-nouveau.conf <<'EOF'
blacklist nouveau
options nouveau modeset=0
EOF
# 更新 grub
CFG=/etc/default/grub
if [ -f "$CFG" ] && ! grep -q 'rd.driver.blacklist=nouveau' "$CFG"; then
  if grep -q '^GRUB_CMDLINE_LINUX_DEFAULT=' "$CFG"; then
    sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT="\(.*\)"/GRUB_CMDLINE_LINUX_DEFAULT="\1 rd.driver.blacklist=nouveau nouveau.modeset=0"/' "$CFG"
  else
    echo 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash rd.driver.blacklist=nouveau nouveau.modeset=0"' >> "$CFG"
  fi
fi
sed -i 's/  */ /g' "$CFG"
# 重建 initramfs
if command -v update-initramfs >/dev/null 2>&1; then
  update-initramfs -u -k $(uname -r) 2>&1 | tail -10
elif command -v dracut >/dev/null 2>&1; then
  dracut --force 2>&1 | tail -10
elif command -v mkinitrd >/dev/null 2>&1; then
  mkinitrd 2>&1 | tail -10
fi
echo 'nouveau blacklisted'
"""
        with SshExecutor(self.host, log=self.log) as ssh:
            rc, _, _ = ssh.run(script, timeout=300)
        ok = rc == 0
        return InstallResult(step="blacklist", ok=ok)

    # ---- 4. 上传驱动 ----
    def upload_driver(self) -> InstallResult:
        self.current_step = "upload"
        self.log("=== 步骤 4/7: 上传驱动文件 ===")
        if not self.driver_path or not os.path.isfile(self.driver_path):
            return InstallResult(
                step="upload", ok=False, error=f"驱动文件不存在: {self.driver_path}"
            )
        remote_path = f"/tmp/{Path(self.driver_path).name}"
        with SshExecutor(self.host, log=self.log) as ssh:
            ssh.upload(self.driver_path, remote_path)
            ssh.run(f"chmod +x {remote_path} && ls -lh {remote_path}", timeout=30)
        self.remote_driver = remote_path
        return InstallResult(step="upload", ok=True)

    # ---- 5. 重启 ----
    def reboot(self) -> InstallResult:
        self.current_step = "reboot"
        self.log("=== 步骤 5/7: 重启系统 ===")
        try:
            with SshExecutor(self.host, log=self.log) as ssh:
                ssh.run("nohup reboot >/dev/null 2>&1 &", timeout=10, show=False)
        except Exception:
            pass  # 重启时连接可能直接断开
        self.log("已发送重启命令，等待 SSH 恢复...")
        with SshExecutor(self.host, log=self.log) as ssh:
            ok = ssh.wait_for_ssh(timeout=600)
        return InstallResult(step="reboot", ok=ok)

    # ---- 6. 安装驱动 ----
    def install(self) -> InstallResult:
        self.current_step = "install"
        self.log("=== 步骤 6/7: 安装 NVIDIA 驱动 ===")
        remote_driver = getattr(self, "remote_driver", "")
        if not remote_driver:
            # 尝试从 /tmp 找
            return InstallResult(step="install", ok=False, error="未找到已上传的驱动文件，请先执行上传步骤")

        script = f"""
set -e
# 停止显示管理器
systemctl isolate multi-user.target 2>/dev/null || true
sleep 3
# 静默安装（dkms，不配置 X）
sh {remote_driver} --silent --accept-license --no-questions --dkms --no-x-check --no-nouveau-check 2>&1 | tail -30
# 加载模块
modprobe nvidia nvidia_uvm nvidia_modeset 2>/dev/null || true
lsmod | grep -i nvidia | head
# nvidia-drm modeset=0（保留 BMC 显示）
cat > /etc/modprobe.d/nvidia-drm-nomodeset.conf <<'EOF'
options nvidia-drm modeset=0
EOF
echo 'driver install done'
"""
        with SshExecutor(self.host, log=self.log) as ssh:
            rc, _, _ = ssh.run(script, timeout=900)
        ok = rc == 0
        return InstallResult(step="install", ok=ok, error="" if ok else "驱动安装失败")

    # ---- 7. 验证 ----
    def verify(self) -> InstallResult:
        self.current_step = "verify"
        self.log("=== 步骤 7/7: 验证驱动安装 ===")
        with SshExecutor(self.host, log=self.log) as ssh:
            rc, out, _ = ssh.run("nvidia-smi 2>&1", timeout=60)
        ok = rc == 0 and "NVIDIA" in out
        # 恢复图形界面
        with SshExecutor(self.host, log=self.log) as ssh:
            ssh.run(
                "systemctl set-default graphical.target 2>/dev/null; "
                "systemctl isolate graphical.target 2>/dev/null || true",
                timeout=60, show=False,
            )
        return InstallResult(step="verify", ok=ok, output=out)

    # ---- 全流程 ----
    def run_all(self, skip: list[str] | None = None) -> list[InstallResult]:
        skip = skip or []
        results: list[InstallResult] = []
        for step, _ in STEPS:
            if step in skip:
                continue
            self.current_step = step
            method = getattr(self, step if step != "blacklist" else "blacklist_nouveau")
            result = method()
            results.append(result)
            if not result.ok:
                self.log(f"[✗] 步骤 {step} 失败，终止安装")
                break
            self.log(f"[✓] 步骤 {step} 完成")
        self.finished = True
        return results
