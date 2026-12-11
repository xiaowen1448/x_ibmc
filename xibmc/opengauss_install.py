"""openGauss 远程安装引擎。

安装流程参考 GaussInstaller，改为由 x_ibmc 参数化驱动，支持 SSH
探测、流式日志、任务持久化与加密凭据复用。
"""

from __future__ import annotations

import re
import shlex
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

try:
    import paramiko
except ImportError:
    paramiko = None


BASE_URL = "https://opengauss.obs.cn-south-1.myhuaweicloud.com"

VERSIONS = [
    {"value": "7.0.0-RC2", "label": "7.0.0-RC2", "description": "候选版本，包含新特性", "recommended": False},
    {"value": "7.0.0-RC1", "label": "7.0.0-RC1", "description": "候选版本，包含新特性", "recommended": False},
    {"value": "6.0.2(LTS)", "label": "6.0.2(LTS)", "description": "推荐版本，性能与安全增强", "recommended": True},
    {"value": "6.0.0(LTS)", "label": "6.0.0(LTS)", "description": "稳定长期支持版本", "recommended": False},
    {"value": "6.0.0-RC1", "label": "6.0.0-RC1", "description": "候选版本", "recommended": False},
    {"value": "5.0.3(LTS)", "label": "5.0.3(LTS)", "description": "成熟稳定版本", "recommended": False},
    {"value": "5.0.2(LTS)", "label": "5.0.2(LTS)", "description": "稳定版本", "recommended": False},
    {"value": "5.0.1(LTS)", "label": "5.0.1(LTS)", "description": "稳定版本", "recommended": False},
    {"value": "5.0.0(LTS)", "label": "5.0.0(LTS)", "description": "稳定版本", "recommended": False},
]

_VERSION_NUMBERS = {
    "7.0.0-RC2": "7.0.0-RC2",
    "7.0.0-RC1": "7.0.0-RC1",
    "6.0.2(LTS)": "6.0.2",
    "6.0.0(LTS)": "6.0.0",
    "6.0.0-RC1": "6.0.0-RC1",
    "5.0.3(LTS)": "5.0.3",
    "5.0.2(LTS)": "5.0.2",
    "5.0.1(LTS)": "5.0.1",
    "5.0.0(LTS)": "5.0.0",
}

LogFn = Callable[[str], None]


@dataclass
class OpenGaussHost:
    host: str
    username: str = "root"
    password: str = ""
    port: int = 22


def validate_version(version: str) -> str:
    if version not in _VERSION_NUMBERS:
        raise ValueError(f"不支持的 openGauss 版本: {version}")
    return version


def validate_password(password: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9@._-]{8,64}", password or ""):
        raise ValueError("数据库密码需为 8-64 位字母、数字或 @ . _ - 字符")
    return password


def validate_hostname(hostname: str) -> str:
    hostname = (hostname or "").strip()
    if hostname and not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", hostname):
        raise ValueError("主机名格式不正确")
    return hostname


def build_download_url(version: str, arch: str, os_version: str) -> str:
    version = validate_version(version)
    version_num = _VERSION_NUMBERS[version]
    arch = "aarch64" if arch.lower() in {"aarch64", "arm64"} else "x86_64"
    if os_version not in {"20.03", "22.03"}:
        raise ValueError(f"不支持的 openEuler 版本: {os_version}")

    if version_num.startswith("5.") or version_num == "6.0.0-RC1":
        if os_version == "22.03":
            arch_dir = "arm_2203" if arch == "aarch64" else "x86_openEuler_2203"
        else:
            arch_dir = "arm" if arch == "aarch64" else "x86_openEuler"
        return f"{BASE_URL}/{version_num}/{arch_dir}/openGauss-{version_num}-openEuler-64bit-all.tar.gz"

    os_name = f"openEuler{os_version}"
    arch_path = "arm" if arch == "aarch64" else "x86"
    return f"{BASE_URL}/{version_num}/{os_name}/{arch_path}/openGauss-All-{version_num}-{os_name}-{arch}.tar.gz"


def render_install_script(version: str, password: str, hostname: str = "") -> str:
    version = validate_version(version)
    password = validate_password(password)
    hostname = validate_hostname(hostname)
    template = r'''#!/bin/bash
set -Eeuo pipefail
trap 'echo "[ERROR] line=$LINENO command=$BASH_COMMAND"' ERR

DEFAULT_PASSWORD=__PASSWORD__
HOSTNAME=__HOSTNAME__
SELECTED_VERSION=__VERSION__
BASE_URL="https://opengauss.obs.cn-south-1.myhuaweicloud.com"
INSTALL_DIR="/opt/software/openGauss"

detect_system_version() {
    if [[ ! -f /etc/openEuler-release ]]; then
        echo "[ERROR] 当前系统不是 openEuler"
        exit 1
    fi
    local release_info
    release_info=$(cat /etc/openEuler-release)
    echo "$release_info"
    if [[ "$release_info" =~ 22\.03 ]]; then
        SYSTEM_OS_VERSION="22.03"
    elif [[ "$release_info" =~ 20\.03 ]]; then
        SYSTEM_OS_VERSION="20.03"
    else
        echo "[ERROR] 仅支持 openEuler 20.03 / 22.03"
        exit 1
    fi
}

detect_architecture() {
    case "$(uname -m)" in
        x86_64) SYSTEM_ARCH="x86_64" ;;
        aarch64) SYSTEM_ARCH="aarch64" ;;
        *) echo "[ERROR] 不支持的架构: $(uname -m)"; exit 1 ;;
    esac
}

build_download_url() {
    local version_num="${SELECTED_VERSION/(LTS)/}"
    if [[ "$version_num" =~ ^5\. ]] || [[ "$version_num" == "6.0.0-RC1" ]]; then
        local arch_dir
        if [[ "$SYSTEM_OS_VERSION" == "22.03" ]]; then
            if [[ "$SYSTEM_ARCH" == "aarch64" ]]; then arch_dir="arm_2203"; else arch_dir="x86_openEuler_2203"; fi
        else
            if [[ "$SYSTEM_ARCH" == "aarch64" ]]; then arch_dir="arm"; else arch_dir="x86_openEuler"; fi
        fi
        echo "${BASE_URL}/${version_num}/${arch_dir}/openGauss-${version_num}-openEuler-64bit-all.tar.gz"
    else
        local os_name="openEuler${SYSTEM_OS_VERSION}"
        local arch_path="x86"
        [[ "$SYSTEM_ARCH" == "aarch64" ]] && arch_path="arm"
        echo "${BASE_URL}/${version_num}/${os_name}/${arch_path}/openGauss-All-${version_num}-${os_name}-${SYSTEM_ARCH}.tar.gz"
    fi
}

get_local_ip() {
    local ip
    ip=$(ip route get 1 2>/dev/null | awk '{print $7}' | head -1 || true)
    if [[ -z "$ip" || "$ip" == "1" ]]; then
        ip=$(hostname -I 2>/dev/null | awk '{print $1}' || true)
    fi
    echo "${ip:-127.0.0.1}"
}

echo "=== x_ibmc openGauss 自动安装 ==="
echo "版本: $SELECTED_VERSION"
detect_system_version
detect_architecture
DOWNLOAD_URL=$(build_download_url)
echo "系统: openEuler $SYSTEM_OS_VERSION / $SYSTEM_ARCH"
echo "下载地址: $DOWNLOAD_URL"

if [[ -z "$HOSTNAME" ]]; then
    HOSTNAME=$(hostname)
fi
if [[ ! "$HOSTNAME" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$ ]]; then
    echo "[ERROR] 主机名格式不正确: $HOSTNAME"
    exit 1
fi

echo "[1/8] 安装依赖"
if command -v dnf >/dev/null 2>&1; then
    dnf install -y tar expect libaio-devel readline-devel libedit-devel libxml2-devel lz4-devel numactl-devel unixODBC-devel java-1.8.0-openjdk-devel wget
else
    yum install -y tar expect libaio-devel readline-devel libedit-devel libxml2-devel lz4-devel numactl-devel unixODBC-devel java-1.8.0-openjdk-devel wget
fi

echo "[2/8] 准备安装目录"
mkdir -p "$INSTALL_DIR/script"
cd "$INSTALL_DIR"

echo "[3/8] 下载安装包"
ARCHIVE=$(basename "$DOWNLOAD_URL")
if [[ ! -f "$ARCHIVE" ]] || [[ $(stat -c%s "$ARCHIVE") -lt 1000000 ]]; then
    wget -c "$DOWNLOAD_URL" -O "$ARCHIVE"
fi

echo "[4/8] 解压安装包"
tar -zxf "$ARCHIVE"
VERSION_NUM="${SELECTED_VERSION/(LTS)/}"
if [[ "$VERSION_NUM" =~ ^5\. ]] || [[ "$VERSION_NUM" == "6.0.0-RC1" ]]; then
OM_FILE=$(find . -name "openGauss-${VERSION_NUM}-openEuler-64bit-om.tar.gz" -o -name "openGauss-*-openEuler-64bit-om.tar.gz" | head -1 || true)
else
OM_FILE=$(find . -name "openGauss-OM-${VERSION_NUM}-openEuler${SYSTEM_OS_VERSION}-*.tar.gz" -o -name "openGauss-OM-*-openEuler${SYSTEM_OS_VERSION}-*.tar.gz" | head -1 || true)
fi
if [[ -n "$OM_FILE" ]]; then
    tar -zxf "$OM_FILE"
else
    echo "[ERROR] 未找到 OM 安装包"
    exit 1
fi

echo "[5/8] 生成集群配置"
LOCAL_IP=$(get_local_ip)
if [[ "$HOSTNAME" != "$(hostname)" ]]; then
    echo "设置系统主机名: $HOSTNAME"
    hostnamectl set-hostname "$HOSTNAME"
    echo "$HOSTNAME" > /etc/hostname
fi
cat > cluster_config.xml <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<ROOT>
  <CLUSTER>
    <PARAM name="clusterName" value="dbCluster" />
    <PARAM name="nodeNames" value="${HOSTNAME}" />
    <PARAM name="gaussdbAppPath" value="/opt/huawei/install/app" />
    <PARAM name="gaussdbLogPath" value="/var/log/omm" />
    <PARAM name="tmpMppdbPath" value="/opt/huawei/tmp" />
    <PARAM name="gaussdbToolPath" value="/opt/huawei/install/om" />
    <PARAM name="corePath" value="/opt/huawei/corefile" />
    <PARAM name="backIp1s" value="${LOCAL_IP}" />
  </CLUSTER>
  <DEVICELIST>
    <DEVICE sn="${HOSTNAME}">
      <PARAM name="name" value="${HOSTNAME}" />
      <PARAM name="azName" value="AZ1" />
      <PARAM name="azPriority" value="1" />
      <PARAM name="backIp1" value="${LOCAL_IP}" />
      <PARAM name="sshIp1" value="${LOCAL_IP}" />
      <PARAM name="dataNum" value="1" />
      <PARAM name="dataPortBase" value="15400" />
      <PARAM name="dataNode1" value="/opt/huawei/install/data/dn" />
      <PARAM name="dataNode1_syncNum" value="0" />
    </DEVICE>
  </DEVICELIST>
</ROOT>
EOF

if [[ "$SYSTEM_OS_VERSION" == "20.03" && ! -L /usr/lib64/libreadline.so.7 && -f /usr/lib64/libreadline.so.8 ]]; then
    ln -s libreadline.so.8 /usr/lib64/libreadline.so.7
fi

chmod 755 -R /opt/software
echo "[6/8] 执行预安装"
cd "$INSTALL_DIR/script"
expect <<EOF
set timeout -1
log_user 1
spawn ./gs_preinstall -U omm -G dbgrp -X $INSTALL_DIR/cluster_config.xml
expect {
    -re "Are you sure you want to create the user.*\\(yes/no\\)\\?" { send "yes\r"; exp_continue }
    -re "Please enter password for cluster user.*Password:" { send "${DEFAULT_PASSWORD}\r"; exp_continue }
    -re "Password:" { send "${DEFAULT_PASSWORD}\r"; exp_continue }
    "Preinstallation succeeded" { exit 0 }
    "Preinstallation failed" { exit 1 }
    eof { exit 1 }
}
EOF

echo "[7/8] 执行数据库安装"
su - omm <<OMMSUDO
cd $INSTALL_DIR
expect <<EOF
set timeout -1
log_user 1
spawn gs_install -X $INSTALL_DIR/cluster_config.xml
expect {
    -re "Please enter password for database:.*" { send "${DEFAULT_PASSWORD}\r"; exp_continue }
    -re "Please repeat for database:.*" { send "${DEFAULT_PASSWORD}\r"; exp_continue }
    -re "Password:.*" { send "${DEFAULT_PASSWORD}\r"; exp_continue }
    "Installation succeeded" { exit 0 }
    "completed successfully" { exit 0 }
    "Installation failed" { exit 1 }
    eof { exit 1 }
}
EOF
export GAUSSHOME=/opt/huawei/install/app
export PATH=\$GAUSSHOME/bin:\$PATH
export LD_LIBRARY_PATH=\$GAUSSHOME/lib:\$LD_LIBRARY_PATH
gs_om -t status
OMMSUDO

echo "[8/8] 安装完成"
echo "版本: $SELECTED_VERSION"
echo "主机: $HOSTNAME"
echo "IP: $LOCAL_IP"
echo "端口: 15400"
echo "用户: omm"
echo "XIBMC_OPENGAUSS_INSTALL_OK"
'''
    return (
        template.replace("__PASSWORD__", shlex.quote(password))
        .replace("__HOSTNAME__", shlex.quote(hostname))
        .replace("__VERSION__", shlex.quote(version))
    )


def _shq(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


class OpenGaussInstaller:
    def __init__(self, host: OpenGaussHost, log: LogFn | None = None):
        if paramiko is None:
            raise RuntimeError("paramiko 未安装，请执行 pip install paramiko")
        self.host = host
        self.log = log or (lambda _: None)
        self.client: Any = None
        self.channel: Any = None
        self.sudo_mode = "none"

    def connect(self) -> None:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            self.host.host,
            port=self.host.port,
            username=self.host.username,
            password=self.host.password,
            timeout=20,
            banner_timeout=20,
            auth_timeout=20,
            look_for_keys=False,
            allow_agent=False,
        )
        self.client = client
        self._detect_sudo()

    def close(self) -> None:
        if self.channel:
            self.channel.close()
            self.channel = None
        if self.client:
            self.client.close()
            self.client = None

    def cancel(self) -> None:
        if self.channel:
            self.channel.close()
            self.channel = None

    def _detect_sudo(self) -> None:
        code, out, _ = self._run("id -u", show=False)
        if code == 0 and out.strip() == "0":
            self.sudo_mode = "root"
            return
        code, out, _ = self._run("sudo -n whoami", show=False)
        if code == 0 and out.strip() == "root":
            self.sudo_mode = "sudo_nopw"
            return
        code, out, _ = self._run(f"echo {_shq(self.host.password)} | sudo -S whoami", show=False)
        if code == 0 and out.strip() == "root":
            self.sudo_mode = "sudo_pw"
            return
        self.sudo_mode = "none"

    def _wrap(self, command: str) -> str:
        if self.sudo_mode == "root":
            return command
        if self.sudo_mode == "sudo_nopw":
            return f"sudo -n bash -c {_shq(command)}"
        if self.sudo_mode == "sudo_pw":
            return f"echo {_shq(self.host.password)} | sudo -S bash -c {_shq(command)}"
        return command

    def _run(self, command: str, timeout: int = 120, show: bool = True) -> tuple[int, str, str]:
        if not self.client:
            raise RuntimeError("SSH 未连接")
        _, stdout, stderr = self.client.exec_command(self._wrap(command), timeout=timeout)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        code = stdout.channel.recv_exit_status()
        if show:
            if out:
                self.log(out.rstrip())
            if err:
                self.log(f"[stderr] {err.rstrip()}")
        return code, out, err

    def test_connection(self) -> dict[str, Any]:
        self.connect()
        code, out, err = self._run("printf 'connected:%s\\n' \"$(hostname)\"", show=False)
        return {
            "ok": code == 0,
            "hostname": out.strip().removeprefix("connected:"),
            "error": err.strip(),
            "sudo": self.sudo_mode,
        }

    def probe(self) -> dict[str, Any]:
        self.connect()
        _, os_release, _ = self._run("cat /etc/os-release", show=False)
        _, arch, _ = self._run("uname -m", show=False)
        _, hostname, _ = self._run("hostname", show=False)
        _, local_ip, _ = self._run("hostname -I", show=False)
        _, memory, _ = self._run("free -m", show=False)
        _, disk, _ = self._run("df -BG /opt 2>/dev/null || df -BG /", show=False)
        _, installed, _ = self._run("command -v gsql || true", show=False)
        _, port, _ = self._run("ss -lntp 2>/dev/null | grep ':15400 ' || true", show=False)

        os_version = ""
        if "openeuler" in os_release.lower():
            match = re.search(r"VERSION_ID=\"?(\d+\.\d+)", os_release)
            if match:
                os_version = match.group(1)
        arch = arch.strip()
        supported = os_version in {"20.03", "22.03"} and arch in {"x86_64", "aarch64"}
        memory_match = re.search(r"Mem:\s+(\d+)", memory)
        disk_match = re.search(r"(\d+)\s+(\d+)\s+(\d+)", disk)
        return {
            "ok": supported,
            "supported": supported,
            "os_name": "openEuler" if "openeuler" in os_release.lower() else "Unknown",
            "os_version": os_version,
            "arch": arch,
            "hostname": hostname.strip(),
            "local_ip": (local_ip.split() or [""])[0],
            "memory_mb": int(memory_match.group(1)) if memory_match else None,
            "disk": disk.strip(),
            "disk_free_gb": int(disk_match.group(3).rstrip("G")) if disk_match else None,
            "opengauss_installed": bool(installed.strip()),
            "port_15400_listening": bool(port.strip()),
            "sudo": self.sudo_mode,
            "error": "" if supported else "仅支持 openEuler 20.03 / 22.03，架构需为 x86_64 或 aarch64",
        }

    def install(self, script: str) -> int:
        if not self.client:
            raise RuntimeError("SSH 未连接")
        remote_path = f"/tmp/xibmc-opengauss-{uuid.uuid4().hex}.sh"
        sftp = self.client.open_sftp()
        try:
            self.log(f"上传安装脚本到 {remote_path}")
            with sftp.file(remote_path, "w") as remote_file:
                remote_file.write(script)
            sftp.chmod(remote_path, 0o700)
        finally:
            sftp.close()

        channel = self.client.get_transport().open_session()
        self.channel = channel
        channel.get_pty()
        channel.exec_command(self._wrap(f"bash {_shq(remote_path)}"))
        deadline = time.time() + 3 * 60 * 60
        try:
            while time.time() < deadline:
                if channel.recv_ready():
                    data = channel.recv(65536)
                    if data:
                        self.log(data.decode("utf-8", errors="replace").rstrip())
                if channel.recv_stderr_ready():
                    data = channel.recv_stderr(65536)
                    if data:
                        self.log(data.decode("utf-8", errors="replace").rstrip())
                if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                    break
                time.sleep(0.1)
            else:
                raise TimeoutError("openGauss 安装超过 3 小时")
            return channel.recv_exit_status()
        finally:
            try:
                self._run(f"rm -f {_shq(remote_path)}", show=False)
            except Exception:
                pass
            self.channel = None
            channel.close()
