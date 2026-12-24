"""测试主机按钮功能脚本：查看、编辑、启停与执行。"""

from __future__ import annotations

import hashlib
import json
import shlex
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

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

INSTALL_GPU_BURN_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-gpu-burn] %s\n' "$*"; }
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
    exit 2
  fi
}

export PATH=/usr/local/cuda/bin${PATH:+:$PATH}
export LD_LIBRARY_PATH=/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
command -v nvcc >/dev/null 2>&1 || { log "CUDA Toolkit is required before installing gpu_burn"; exit 3; }
install_packages git gcc g++ make
GPU_BURN_URL={gpu_burn_url}
GPU_BURN_DIR=/tmp/xibmc-gpu-burn
rm -rf "$GPU_BURN_DIR"
git clone --depth 1 "$GPU_BURN_URL" "$GPU_BURN_DIR"
make -j"$(nproc)" -C "$GPU_BURN_DIR"
install -m 0755 "$GPU_BURN_DIR/gpu_burn" /usr/local/bin/gpu_burn
ln -sf /usr/local/bin/gpu_burn /usr/bin/gpu_burn
/usr/local/bin/gpu_burn --help >/dev/null 2>&1 || true
log "installed: $(command -v gpu_burn)"
"""

UNINSTALL_GPU_BURN_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-gpu-burn] %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }
rm -f /usr/local/bin/gpu_burn /usr/bin/gpu_burn
rm -rf /tmp/xibmc-gpu-burn
log "gpu_burn removed"
"""

INSTALL_NVIDIA_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-nvidia] %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }

DRIVER_URL={driver_url}
CUDA_URL={cuda_url}
DRIVER_LOCAL={driver_local_path}
CUDA_LOCAL={cuda_local_path}
DRIVER_VERSION={driver_version}
CUDA_VERSION={cuda_version}
[ -n "$DRIVER_URL" ] || { log "driver_url is empty"; exit 2; }
[ -n "$CUDA_URL" ] || { log "cuda_url is empty"; exit 3; }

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
    exit 4
  fi
}

if command -v apt-get >/dev/null 2>&1; then
  install_packages build-essential dkms libglvnd-dev curl wget ca-certificates
else
  install_packages gcc gcc-c++ make kernel-devel kernel-headers dkms curl wget ca-certificates
fi

DRIVER_RUN=/tmp/NVIDIA-DRIVER-${DRIVER_VERSION}.run
CUDA_RUN=/tmp/NVIDIA-CUDA-${CUDA_VERSION}.run
if [ -n "$DRIVER_LOCAL" ]; then
  cp "$DRIVER_LOCAL" "$DRIVER_RUN"
else
  curl -fL --retry 3 "$DRIVER_URL" -o "$DRIVER_RUN"
fi
if [ -n "$CUDA_LOCAL" ]; then
  cp "$CUDA_LOCAL" "$CUDA_RUN"
else
  curl -fL --retry 3 "$CUDA_URL" -o "$CUDA_RUN"
fi
chmod +x "$DRIVER_RUN" "$CUDA_RUN"

log "installing NVIDIA driver ${DRIVER_VERSION}"
"$DRIVER_RUN" --silent --dkms --no-cc-version-check
log "installing CUDA Toolkit ${CUDA_VERSION}"
"$CUDA_RUN" --silent --toolkit --override

mkdir -p /usr/local/bin
ln -sfn /usr/local/cuda/bin/nvcc /usr/local/bin/nvcc
cat >/etc/profile.d/xibmc-cuda.sh <<'EOF'
export PATH=/usr/local/cuda/bin${PATH:+:$PATH}
export LD_LIBRARY_PATH=/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
EOF
chmod 0644 /etc/profile.d/xibmc-cuda.sh
ldconfig
rm -f "$DRIVER_RUN" "$CUDA_RUN"
touch /tmp/xibmc-gpu-reboot-required

command -v nvidia-smi >/dev/null 2>&1 || { log "nvidia-smi is missing after installation"; exit 5; }
command -v nvcc >/dev/null 2>&1 || { log "nvcc is missing from PATH after installation"; exit 6; }
nvcc --version >/dev/null 2>&1 || { log "nvcc is not executable after installation"; exit 7; }
log "NVIDIA driver and CUDA installed; reboot may be required"
"""

UNINSTALL_NVIDIA_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-nvidia] %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }

if [ -x /usr/local/cuda/bin/cuda-uninstaller ]; then
  /usr/local/cuda/bin/cuda-uninstaller --silent || true
fi
if [ -x /usr/bin/nvidia-uninstall ]; then
  /usr/bin/nvidia-uninstall --silent || true
fi
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get remove -y 'nvidia*' 'cuda*' || true
elif command -v dnf >/dev/null 2>&1; then
  dnf remove -y 'nvidia*' 'cuda*' || true
elif command -v yum >/dev/null 2>&1; then
  yum remove -y 'nvidia*' 'cuda*' || true
fi
rm -rf /usr/local/cuda*
rm -f /usr/local/bin/nvcc
rm -f /etc/profile.d/xibmc-cuda.sh /tmp/xibmc-gpu-reboot-required
ldconfig || true
log "NVIDIA driver and CUDA removed; reboot may be required"
"""

INSTALL_ASCEND_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-ascend] %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }

FIRMWARE_URL={firmware_url}
DRIVER_URL={driver_url}
CANN_URL={cann_url}
FIRMWARE_LOCAL={firmware_local_path}
DRIVER_LOCAL={driver_local_path}
CANN_LOCAL={cann_local_path}
CANN_OPS_URL={cann_ops_url}
CANN_OPS_LOCAL={cann_ops_local_path}
ASCEND_USER={ascend_user}
ASCEND_GROUP={ascend_group}
COMPONENTS={components}

install_packages() {
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y "$@"
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y "$@"
  elif command -v yum >/dev/null 2>&1; then
    yum install -y "$@"
  else
    log "no supported package manager"
    exit 2
  fi
}

install_packages curl wget tar gzip bash python3 net-tools pciutils
mkdir -p /tmp/xibmc-ascend
fetch_run() {
  local url="$1" local_path="$2" target="$3"
  if [ -n "$local_path" ] && [ -f "$local_path" ]; then
    cp "$local_path" "$target"
  else
    [ -n "$url" ] || { log "missing runfile url"; return 1; }
    curl -fL --retry 3 "$url" -o "$target"
  fi
  chmod +x "$target"
}

ensure_ascend_user() {
  if ! getent group "$ASCEND_GROUP" >/dev/null 2>&1; then
    groupadd "$ASCEND_GROUP"
  fi
  if ! id "$ASCEND_USER" >/dev/null 2>&1; then
    useradd -g "$ASCEND_GROUP" -d "/home/$ASCEND_USER" -m "$ASCEND_USER" -s /bin/bash
  fi
  log "Ascend user ready: $ASCEND_USER:$ASCEND_GROUP"
}

verify_driver() {
  command -v npu-smi >/dev/null 2>&1 || { log "npu-smi is missing"; exit 3; }
  npu-smi info
}

require_ascend_device() {
  command -v lspci >/dev/null 2>&1 || { log "lspci is missing"; return 1; }
  if ! lspci -nn 2>/dev/null | grep -qiE 'ascend|npu|19e5'; then
    log "未检测到昇腾 NPU 设备（lspci 无 Ascend/NPU 设备），停止安装"
    return 1
  fi
}

require_ascend_driver() {
  command -v npu-smi >/dev/null 2>&1 || { log "Ascend driver is not installed (npu-smi missing)"; return 1; }
  npu-smi info >/dev/null 2>&1 || { log "Ascend NPU is not ready"; return 1; }
}

install_cann_ops() {
  local index url local_path filename target
  local -a ops_urls ops_locals
  mapfile -t ops_urls <<< "$CANN_OPS_URL"
  mapfile -t ops_locals <<< "$CANN_OPS_LOCAL"
  for index in "${!ops_urls[@]}"; do
    url="${ops_urls[$index]}"
    local_path="${ops_locals[$index]:-}"
    [ -n "$url" ] || continue
    [ "$url" = "$CANN_URL" ] && continue
    filename="${url##*/}"
    target="/tmp/xibmc-ascend/$filename"
    log "installing Ascend CANN operator package: $filename"
    fetch_run "$url" "$local_path" "$target"
    "$target" --install --quiet
  done
}

case ",$COMPONENTS," in
  *,driver,*|*,firmware,*) ensure_ascend_user ;;
esac

case ",$COMPONENTS," in
  *,driver,*|*,firmware,*|*,cann,*) require_ascend_device ;;
esac

case ",$COMPONENTS," in
  *,driver,*)
    log "installing Ascend driver"
    fetch_run "$DRIVER_URL" "$DRIVER_LOCAL" /tmp/xibmc-ascend/driver.run
    /tmp/xibmc-ascend/driver.run --full
    verify_driver
    ;;
esac
case ",$COMPONENTS," in
  *,firmware,*)
    log "installing Ascend firmware"
    fetch_run "$FIRMWARE_URL" "$FIRMWARE_LOCAL" /tmp/xibmc-ascend/firmware.run
    /tmp/xibmc-ascend/firmware.run --full
    verify_driver
    ;;
esac
case ",$COMPONENTS," in
  *,cann,*)
    require_ascend_driver
    log "installing Ascend CANN Toolkit and operators"
    fetch_run "$CANN_URL" "$CANN_LOCAL" /tmp/xibmc-ascend/cann.run
    /tmp/xibmc-ascend/cann.run --install --quiet
    install_cann_ops
    ;;
esac

cat >/etc/profile.d/xibmc-ascend.sh <<'EOF'
if [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  . /usr/local/Ascend/ascend-toolkit/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
  . /usr/local/Ascend/cann/set_env.sh
fi
export PATH=/usr/local/Ascend/ascend-toolkit/latest/bin:/usr/local/Ascend/cann/latest/bin${PATH:+:$PATH}
export LD_LIBRARY_PATH=/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/cann/latest/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
EOF
chmod 0644 /etc/profile.d/xibmc-ascend.sh
ldconfig || true

case ",$COMPONENTS," in
  *,driver,*|*,firmware,*) verify_driver ;;
esac
case ",$COMPONENTS," in
  *,cann,*)
    [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ] && . /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true
    [ -f /usr/local/Ascend/cann/set_env.sh ] && . /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true
    CECC="$(command -v ccec 2>/dev/null || true)"
    [ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ] && CECC=/usr/local/Ascend/ascend-toolkit/latest/bin/ccec
    [ -n "$CECC" ] || { log "CANN compiler is missing"; exit 4; }
    "$CECC" --version
    python3 -c "import acl; print('ACL_SOC_NAME=' + acl.get_soc_name())"
    ;;
esac
rm -rf /tmp/xibmc-ascend
log "Ascend components installed: $COMPONENTS"
"""

ASCEND_COMMON_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-ascend] %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }

FIRMWARE_URL={firmware_url}
DRIVER_URL={driver_url}
CANN_URL={cann_url}
FIRMWARE_LOCAL={firmware_local_path}
DRIVER_LOCAL={driver_local_path}
CANN_LOCAL={cann_local_path}
CANN_OPS_URL={cann_ops_url}
CANN_OPS_LOCAL={cann_ops_local_path}
ASCEND_USER={ascend_user}
ASCEND_GROUP={ascend_group}
COMPONENTS={components}

install_packages() {
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y "$@"
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y "$@"
  elif command -v yum >/dev/null 2>&1; then
    yum install -y "$@"
  else
    log "no supported package manager"
    exit 2
  fi
}

fetch_run() {
  local url="$1" local_path="$2" target="$3"
  if [ -n "$local_path" ] && [ -f "$local_path" ]; then
    cp "$local_path" "$target"
  else
    [ -n "$url" ] || { log "missing runfile url"; return 1; }
    curl -fL --retry 3 "$url" -o "$target"
  fi
  chmod +x "$target"
}

ensure_ascend_user() {
  if ! getent group "$ASCEND_GROUP" >/dev/null 2>&1; then
    groupadd "$ASCEND_GROUP"
  fi
  if ! id "$ASCEND_USER" >/dev/null 2>&1; then
    useradd -g "$ASCEND_GROUP" -d "/home/$ASCEND_USER" -m "$ASCEND_USER" -s /bin/bash
  fi
  log "Ascend user ready: $ASCEND_USER:$ASCEND_GROUP"
}

verify_driver() {
  command -v npu-smi >/dev/null 2>&1 || { log "npu-smi is missing"; exit 3; }
  npu-smi info
}

require_ascend_device() {
  command -v lspci >/dev/null 2>&1 || { log "lspci is missing"; return 1; }
  if ! lspci -nn 2>/dev/null | grep -qiE 'ascend|npu|19e5'; then
    log "未检测到昇腾 NPU 设备（lspci 无 Ascend/NPU 设备），停止安装"
    return 1
  fi
}

require_ascend_driver() {
  command -v npu-smi >/dev/null 2>&1 || { log "Ascend driver is not installed (npu-smi missing)"; return 1; }
  npu-smi info >/dev/null 2>&1 || { log "Ascend NPU is not ready"; return 1; }
}

install_cann_ops() {
  local index url local_path filename target
  local -a ops_urls ops_locals
  mapfile -t ops_urls <<< "$CANN_OPS_URL"
  mapfile -t ops_locals <<< "$CANN_OPS_LOCAL"
  for index in "${!ops_urls[@]}"; do
    url="${ops_urls[$index]}"
    local_path="${ops_locals[$index]:-}"
    [ -n "$url" ] || continue
    [ "$url" = "$CANN_URL" ] && continue
    filename="${url##*/}"
    target="/tmp/xibmc-ascend/$filename"
    log "installing Ascend CANN operator package: $filename"
    fetch_run "$url" "$local_path" "$target"
    "$target" --install --quiet
  done
}
"""

ASCEND_FETCH_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
mkdir -p /tmp/xibmc-ascend
case ",$COMPONENTS," in
  *,driver,*)
    log "fetching Ascend driver"
    fetch_run "$DRIVER_URL" "$DRIVER_LOCAL" /tmp/xibmc-ascend/driver.run
    ;;
esac
case ",$COMPONENTS," in
  *,firmware,*)
    log "fetching Ascend firmware"
    fetch_run "$FIRMWARE_URL" "$FIRMWARE_LOCAL" /tmp/xibmc-ascend/firmware.run
    ;;
esac
log "Ascend driver and firmware packages ready"
"""

ASCEND_CONFIGURE_USER_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
install_packages net-tools pciutils
ensure_ascend_user
"""

ASCEND_INSTALL_DRIVER_DEPENDENCIES_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
log "checking Ascend driver dependencies"
missing=0
for cmd in ifconfig lspci gcc make dkms; do
  if command -v "$cmd" >/dev/null 2>&1; then
    log "[OK] $cmd: $(command -v "$cmd")"
  else
    log "[MISSING] $cmd"
    missing=1
  fi
done
if [ -d "/lib/modules/$(uname -r)/build" ]; then
  log "[OK] kernel headers: /lib/modules/$(uname -r)/build"
else
  log "[MISSING] kernel headers: /lib/modules/$(uname -r)/build"
  missing=1
fi
if [ "$missing" -ne 0 ]; then
  log "installing missing Ascend driver dependencies"
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y net-tools pciutils build-essential dkms "linux-headers-$(uname -r)" curl wget tar gzip bash python3 python3-pip
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y net-tools pciutils gcc gcc-c++ make dkms "kernel-devel-$(uname -r)" "kernel-headers-$(uname -r)" elfutils-libelf-devel curl wget tar gzip bash python3 python3-pip
  elif command -v yum >/dev/null 2>&1; then
    yum install -y net-tools pciutils gcc gcc-c++ make dkms "kernel-devel-$(uname -r)" "kernel-headers-$(uname -r)" elfutils-libelf-devel curl wget tar gzip bash python3 python3-pip
  else
    log "no supported package manager"
    exit 2
  fi
else
  log "all Ascend driver dependencies are already installed"
fi
log "verifying Ascend driver dependencies"
for cmd in ifconfig lspci gcc make dkms; do
  command -v "$cmd" >/dev/null 2>&1 || { log "dependency still missing after installation: $cmd"; exit 1; }
done
[ -d "/lib/modules/$(uname -r)/build" ] || { log "kernel headers still missing after installation"; exit 1; }
log "Ascend driver dependencies are ready"
"""

ASCEND_INSTALL_DRIVER_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
install_packages net-tools pciutils
require_ascend_device
ensure_ascend_user
mkdir -p /tmp/xibmc-ascend
[ -f /tmp/xibmc-ascend/driver.run ] || fetch_run "$DRIVER_URL" "$DRIVER_LOCAL" /tmp/xibmc-ascend/driver.run
[ -f /tmp/xibmc-ascend/firmware.run ] || fetch_run "$FIRMWARE_URL" "$FIRMWARE_LOCAL" /tmp/xibmc-ascend/firmware.run
log "installing Ascend driver"
/tmp/xibmc-ascend/driver.run --full
verify_driver
log "installing Ascend firmware"
/tmp/xibmc-ascend/firmware.run --full
verify_driver
"""

ASCEND_INSTALL_DEPENDENCIES_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
log "installing Ascend CANN dependencies"
install_packages curl wget tar gzip bash python3 python3-pip net-tools pciutils
"""

ASCEND_INSTALL_CANN_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
require_ascend_device
require_ascend_driver
mkdir -p /tmp/xibmc-ascend
log "installing Ascend CANN Toolkit and operators"
fetch_run "$CANN_URL" "$CANN_LOCAL" /tmp/xibmc-ascend/cann.run
/tmp/xibmc-ascend/cann.run --install --quiet
install_cann_ops
"""

ASCEND_VERIFY_CANN_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
[ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ] && . /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true
[ -f /usr/local/Ascend/cann/set_env.sh ] && . /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true
CECC="$(command -v ccec 2>/dev/null || true)"
[ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ] && CECC=/usr/local/Ascend/ascend-toolkit/latest/bin/ccec
[ -n "$CECC" ] || { log "CANN compiler is missing"; exit 4; }
"$CECC" --version
python3 -c "import acl; print('ACL_SOC_NAME=' + acl.get_soc_name())"
log "Ascend CANN verified"
"""

INSTALL_ASCEND_ORCHESTRATOR_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
install_packages net-tools pciutils
log "phase: fetch driver and firmware"
mkdir -p /tmp/xibmc-ascend
case ",$COMPONENTS," in
  *,driver,*) fetch_run "$DRIVER_URL" "$DRIVER_LOCAL" /tmp/xibmc-ascend/driver.run ;;
esac
case ",$COMPONENTS," in
  *,firmware,*) fetch_run "$FIRMWARE_URL" "$FIRMWARE_LOCAL" /tmp/xibmc-ascend/firmware.run ;;
esac
case ",$COMPONENTS," in
  *,driver,*|*,firmware,*) ensure_ascend_user ;;
esac
require_ascend_device
case ",$COMPONENTS," in
  *,driver,*)
    log "phase: install driver"
    /tmp/xibmc-ascend/driver.run --full
    verify_driver
    ;;
esac
case ",$COMPONENTS," in
  *,firmware,*)
    log "phase: install firmware"
    /tmp/xibmc-ascend/firmware.run --full
    verify_driver
    ;;
esac
case ",$COMPONENTS," in
  *,driver,*|*,firmware,*) verify_driver ;;
esac
case ",$COMPONENTS," in
  *,cann,*)
    require_ascend_driver
    log "phase: install CANN dependencies"
    install_packages curl wget tar gzip bash python3 python3-pip net-tools pciutils
    log "phase: install CANN Toolkit and operators"
    fetch_run "$CANN_URL" "$CANN_LOCAL" /tmp/xibmc-ascend/cann.run
    /tmp/xibmc-ascend/cann.run --install --quiet
    install_cann_ops
    [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ] && . /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true
    [ -f /usr/local/Ascend/cann/set_env.sh ] && . /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true
    CECC="$(command -v ccec 2>/dev/null || true)"
    [ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ] && CECC=/usr/local/Ascend/ascend-toolkit/latest/bin/ccec
    [ -n "$CECC" ] || { log "CANN compiler is missing"; exit 4; }
    "$CECC" --version
    python3 -c "import acl; print('ACL_SOC_NAME=' + acl.get_soc_name())"
    ;;
esac
cat >/etc/profile.d/xibmc-ascend.sh <<'EOF'
if [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  . /usr/local/Ascend/ascend-toolkit/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
  . /usr/local/Ascend/cann/set_env.sh
fi
export PATH=/usr/local/Ascend/ascend-toolkit/latest/bin:/usr/local/Ascend/cann/latest/bin${PATH:+:$PATH}
export LD_LIBRARY_PATH=/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/cann/latest/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
EOF
chmod 0644 /etc/profile.d/xibmc-ascend.sh
ldconfig || true
rm -rf /tmp/xibmc-ascend
log "Ascend components installed: $COMPONENTS"
"""

UNINSTALL_ASCEND_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-ascend] %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }
COMPONENTS={components}

case ",$COMPONENTS," in
  *,cann,*)
    for uninstaller in /usr/local/Ascend/ascend-toolkit/latest/bin/ascend-toolkit-uninstall /usr/local/Ascend/cann/latest/bin/ascend-toolkit-uninstall; do
      [ -x "$uninstaller" ] && "$uninstaller" --silent || true
    done
    rm -rf /usr/local/Ascend/ascend-toolkit /usr/local/Ascend/cann
    ;;
esac
case ",$COMPONENTS," in
  *,driver,*)
    [ -x /usr/local/Ascend/driver/uninstall.sh ] && /usr/local/Ascend/driver/uninstall.sh --silent || true
    rm -rf /usr/local/Ascend/driver
    ;;
esac
case ",$COMPONENTS," in
  *,firmware,*)
    for uninstaller in /usr/local/Ascend/firmware/uninstall.sh /usr/local/Ascend/npu-firmware/uninstall.sh; do
      [ -x "$uninstaller" ] && "$uninstaller" --silent || true
    done
    rm -rf /usr/local/Ascend/firmware /usr/local/Ascend/npu-firmware
    ;;
esac
rm -f /etc/profile.d/xibmc-ascend.sh
ldconfig || true
log "Ascend components removed: $COMPONENTS"
"""

ASCEND_UNINSTALL_CANN_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
for uninstaller in /usr/local/Ascend/ascend-toolkit/latest/bin/ascend-toolkit-uninstall /usr/local/Ascend/cann/latest/bin/ascend-toolkit-uninstall; do
  [ -x "$uninstaller" ] && "$uninstaller" --silent || true
done
rm -rf /usr/local/Ascend/ascend-toolkit /usr/local/Ascend/cann
log "Ascend CANN removed"
"""

ASCEND_UNINSTALL_DRIVER_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
[ -x /usr/local/Ascend/driver/uninstall.sh ] && /usr/local/Ascend/driver/uninstall.sh --silent || true
rm -rf /usr/local/Ascend/driver
log "Ascend driver removed"
for uninstaller in /usr/local/Ascend/firmware/uninstall.sh /usr/local/Ascend/npu-firmware/uninstall.sh; do
  [ -x "$uninstaller" ] && "$uninstaller" --silent || true
done
rm -rf /usr/local/Ascend/firmware /usr/local/Ascend/npu-firmware
log "Ascend firmware removed"
"""

ASCEND_VERIFY_UNINSTALL_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
case ",$COMPONENTS," in
  *,cann,*)
    if command -v ccec >/dev/null 2>&1 || [ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ]; then
      log "CANN compiler is still present"
      exit 1
    fi
    ;;
esac
case ",$COMPONENTS," in
  *,driver,*|*,firmware,*)
    if command -v npu-smi >/dev/null 2>&1; then
      log "npu-smi is still present"
      exit 1
    fi
    ;;
esac
rm -f /etc/profile.d/xibmc-ascend.sh
ldconfig || true
log "Ascend selected components removed"
"""

INSTALL_ASCEND_SCRIPT = INSTALL_ASCEND_ORCHESTRATOR_SCRIPT

UNINSTALL_ASCEND_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
case ",$COMPONENTS," in
  *,cann,*)
    for uninstaller in /usr/local/Ascend/ascend-toolkit/latest/bin/ascend-toolkit-uninstall /usr/local/Ascend/cann/latest/bin/ascend-toolkit-uninstall; do
      [ -x "$uninstaller" ] && "$uninstaller" --silent || true
    done
    rm -rf /usr/local/Ascend/ascend-toolkit /usr/local/Ascend/cann
    ;;
esac
case ",$COMPONENTS," in
  *,driver,*)
    [ -x /usr/local/Ascend/driver/uninstall.sh ] && /usr/local/Ascend/driver/uninstall.sh --silent || true
    rm -rf /usr/local/Ascend/driver
    ;;
esac
case ",$COMPONENTS," in
  *,firmware,*)
    for uninstaller in /usr/local/Ascend/firmware/uninstall.sh /usr/local/Ascend/npu-firmware/uninstall.sh; do
      [ -x "$uninstaller" ] && "$uninstaller" --silent || true
    done
    rm -rf /usr/local/Ascend/firmware /usr/local/Ascend/npu-firmware
    ;;
esac
case ",$COMPONENTS," in
  *,cann,*)
    if command -v ccec >/dev/null 2>&1 || [ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ]; then
      log "CANN compiler is still present"
      exit 1
    fi
    ;;
esac
case ",$COMPONENTS," in
  *,driver,*|*,firmware,*)
    if command -v npu-smi >/dev/null 2>&1; then
      log "npu-smi is still present"
      exit 1
    fi
    ;;
esac
rm -f /etc/profile.d/xibmc-ascend.sh
ldconfig || true
log "Ascend components removed: $COMPONENTS"
"""

CHECK_ASCEND_SCRIPT = ASCEND_COMMON_SCRIPT + r"""
verify_driver
[ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ] && . /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true
[ -f /usr/local/Ascend/cann/set_env.sh ] && . /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true
CECC="$(command -v ccec 2>/dev/null || true)"
[ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ] && CECC=/usr/local/Ascend/ascend-toolkit/latest/bin/ccec
[ -n "$CECC" ] || { log "CANN compiler is missing"; exit 4; }
"$CECC" --version
python3 -c "import acl; print('ACL_SOC_NAME=' + acl.get_soc_name())"
log "Ascend driver, firmware and CANN verified"
"""

CHECK_ASCEND_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-ascend-check] %s\n' "$*"; }
command -v npu-smi >/dev/null 2>&1 || { log "npu-smi missing"; exit 1; }
npu-smi info
if command -v ccec >/dev/null 2>&1 || [ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ]; then
  log "CANN toolkit available"
else
  log "CANN toolkit missing"
  exit 2
fi
"""

CHECK_NVIDIA_DRIVER_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-nvidia-driver-check] %s\n' "$*"; }
NVIDIA_SMI="$(command -v nvidia-smi || true)"
[ -n "$NVIDIA_SMI" ] || [ ! -x /usr/bin/nvidia-smi ] || NVIDIA_SMI=/usr/bin/nvidia-smi
[ -n "$NVIDIA_SMI" ] || [ ! -x /usr/local/bin/nvidia-smi ] || NVIDIA_SMI=/usr/local/bin/nvidia-smi
if [ -n "$NVIDIA_SMI" ]; then
  "$NVIDIA_SMI" --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null || true
  version="$("$NVIDIA_SMI" --query-gpu=driver_version --format=csv,noheader,nounits 2>/dev/null | head -1 || true)"
else
  version=""
fi
if [ -z "$version" ]; then
  version="$(modinfo -F version nvidia 2>/dev/null || true)"
fi
if [ -z "$version" ]; then
  version="$(sed -n 's/.*NVRM version: NVIDIA \([^ ]*\).*/\1/p' /proc/driver/nvidia/version 2>/dev/null | head -1)"
fi
if [ -z "$version" ] && [ -r /sys/module/nvidia/version ]; then
  version="$(head -1 /sys/module/nvidia/version)"
fi
printf '%s\n' "$version" | grep -Eq '^[0-9]+([.][0-9]+)+$' || version=""
[ -n "$version" ] || { log "NVIDIA driver version not found"; exit 2; }
log "NVIDIA_DRIVER_VERSION=$version"
log "=== NVIDIA kernel modules ==="
lsmod 2>/dev/null | grep -E '^(nvidia|nvidia_uvm|nvidia_nvlink|nvidia_nvswitch)' || true
log "=== NVLink topology ==="
[ -z "$NVIDIA_SMI" ] || "$NVIDIA_SMI" topo -m 2>&1 || true
log "=== NVLink status ==="
[ -z "$NVIDIA_SMI" ] || "$NVIDIA_SMI" nvlink -s 2>&1 || true
active_links="$([ -z "$NVIDIA_SMI" ] || "$NVIDIA_SMI" nvlink -s 2>/dev/null | grep -c 'Active' || true)"
log "NVLINK_ACTIVE_LINKS=${active_links:-0}"
log "=== NVLink counters ==="
[ -z "$NVIDIA_SMI" ] || "$NVIDIA_SMI" nvlink -c 2>&1 || true
if compgen -G '/dev/nvidia-nvswitch*' >/dev/null 2>&1; then
  log "NVSwitch modules detected"
  ls -l /dev/nvidia-nvswitch* 2>/dev/null || true
else
  log "No NVSwitch modules; direct NVLink mesh or NVLink unavailable"
fi
"""

CHECK_CUDA_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-cuda-check] %s\n' "$*"; }
NVCC="$(command -v nvcc 2>/dev/null || true)"
[ -x /usr/local/cuda/bin/nvcc ] && NVCC=/usr/local/cuda/bin/nvcc
[ -n "$NVCC" ] || { log "nvcc missing"; exit 1; }
"$NVCC" --version
version="$("$NVCC" --version | sed -n 's/.*release \([0-9.]*\).*/\1/p' | tail -1)"
[ -n "$version" ] || { log "CUDA version not found"; exit 2; }
log "CUDA_VERSION=$version"
"""

CHECK_ASCEND_DRIVER_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-ascend-driver-check] %s\n' "$*"; }
command -v npu-smi >/dev/null 2>&1 || { log "npu-smi missing"; exit 1; }
npu-smi info
version="$(npu-smi info 2>/dev/null | sed -n '1s/.*Version:[[:space:]]*\([^[:space:]]*\).*/\1/p')"
[ -n "$version" ] && log "ASCEND_DRIVER_VERSION=$version" || true
"""

CHECK_ASCEND_CANN_SCRIPT = r"""set -euo pipefail
log() { printf '[xibmc-ascend-cann-check] %s\n' "$*"; }
[ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ] && . /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true
CECC="$(command -v ccec 2>/dev/null || true)"
[ -x /usr/local/Ascend/ascend-toolkit/latest/bin/ccec ] && CECC=/usr/local/Ascend/ascend-toolkit/latest/bin/ccec
[ -n "$CECC" ] || { log "ccec missing"; exit 1; }
"$CECC" --version
python3 -c "import acl; print('ACL_SOC_NAME=' + acl.get_soc_name())"
"""

LEGACY_SCRIPTS = {
    "install": "set -euo pipefail\n# 示例：验证工具已由自定义脚本安装\ncommand -v {tool}\n",
    "uninstall": "set -euo pipefail\n# 示例：删除已安装路径\nrm -f {paths}\n",
}

ACTIONS = {
    "install": {
        "label": "安装测试工具", "target": "压力测试 / 测试主机 / 工具配置 / 安装工具",
        "mode": "替换内置安装流程",
        "description": "启用后替代内置源码编译安装；脚本需自行完成编译、安装和权限设置。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {source_id} {source_dir} {source_url}",
        "default_script": INSTALL_SCRIPT,
    },
    "uninstall": {
        "label": "卸载测试工具", "target": "压力测试 / 测试主机 / 工具配置 / 卸载工具",
        "mode": "替换内置卸载流程",
        "description": "启用后替代默认文件删除流程；脚本需返回非零以表示卸载失败。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {source_id} {paths}",
        "default_script": UNINSTALL_SCRIPT,
    },
    "check": {
        "label": "检测测试工具", "target": "压力测试 / 测试主机 / 工具配置 / 检测工具",
        "mode": "替换内置检测流程",
        "description": "退出码 0 表示可用，非零表示不可用；标准输出作为检测详情。",
        "placeholders": "{host} {port} {username} {tool} {tool_id}",
        "default_script": "set -euo pipefail\ncommand -v {tool}\n",
    },
    "stop_install": {
        "label": "停止工具安装", "target": "压力测试 / 测试主机 / 工具配置 / 停止安装",
        "mode": "内置停止前的清理脚本",
        "description": "先执行清理脚本，再终止安装进程；脚本失败会阻止停止操作。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {job_id}",
        "default_script": "set -euo pipefail\n# 示例：清理自定义安装进程和临时目录\npkill -f '[x]ibmc-custom-install' || true\nrm -rf /tmp/xibmc-custom-install\n",
    },
    "start": {
        "label": "任务启动前检查", "target": "压力测试 / 测试主机 / 压力测试任务 / 启动前检查",
        "mode": "内置启动前钩子",
        "description": "在内置可用性检测和任务启动前执行；失败时不会启动压力测试。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {run_id}",
        "default_script": "set -euo pipefail\n# 示例：启动前检查磁盘空间\ntest \"$(df -P / | awk 'NR==2 {print $4}')\" -gt 1024\n",
    },
    "stop": {
        "label": "任务停止清理", "target": "压力测试 / 测试主机 / 压力测试任务 / 停止清理",
        "mode": "内置停止前清理钩子",
        "description": "在停止内置压力测试进程前执行，用于清理脚本启动的附属进程。",
        "placeholders": "{host} {port} {username} {tool} {tool_id} {run_id}",
        "default_script": "set -euo pipefail\n# 示例：清理脚本关联的临时进程\npkill -f '[x]ibmc-stress-helper' || true\n",
    },
    "install_gpu_burn": {
        "label": "安装 gpu-burn", "target": "压力测试 / 测试主机 / GPU 驱动 / gpu-burn",
        "mode": "自动安装 gpu-burn 源码工具",
        "description": "安装编译依赖、克隆 gpu-burn、编译并安装到 /usr/local/bin。",
        "placeholders": "{host} {port} {username} {gpu_burn_url}",
        "default_script": INSTALL_GPU_BURN_SCRIPT,
    },
    "uninstall_gpu_burn": {
        "label": "卸载 gpu-burn", "target": "压力测试 / 测试主机 / GPU 驱动 / gpu-burn",
        "mode": "卸载 gpu-burn 工具与源码目录",
        "description": "删除 gpu_burn 可执行文件和临时源码目录。",
        "placeholders": "{host} {port} {username}",
        "default_script": UNINSTALL_GPU_BURN_SCRIPT,
    },
    "install_nvidia": {
        "label": "安装 NVIDIA 驱动 / CUDA", "target": "操作系统配置 / 主机列表 / GPU 驱动 / NVIDIA 驱动",
        "mode": "自动安装 NVIDIA 驱动与 CUDA Toolkit",
        "description": "根据主机关联的 GPU 版本配置下载并静默安装驱动和 CUDA。",
        "placeholders": "{host} {port} {username} {gpu_profile_id} {driver_version} {cuda_version} {driver_url} {cuda_url} {driver_local_path} {cuda_local_path}",
        "default_script": INSTALL_NVIDIA_SCRIPT,
    },
    "uninstall_nvidia": {
        "label": "卸载 NVIDIA 驱动 / CUDA", "target": "操作系统配置 / 主机列表 / GPU 驱动 / NVIDIA 驱动",
        "mode": "卸载 NVIDIA 驱动与 CUDA Toolkit",
        "description": "调用 NVIDIA/CUDA 官方卸载器并清理包管理器和 profile 配置。",
        "placeholders": "{host} {port} {username}",
        "default_script": UNINSTALL_NVIDIA_SCRIPT,
    },
    "install_ascend": {
        "label": "一键安装昇腾驱动 / CANN", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "自动创建昇腾用户并安装驱动、固件和 CANN",
        "description": "驱动安装已包含固件，随后安装 CANN；可上传本地 Runfile 或从官方地址下载。",
        "placeholders": "{host} {port} {username} {ascend_profile_id} {driver_version} {cann_version} {firmware_url} {driver_url} {cann_url} {cann_ops_url} {firmware_local_path} {driver_local_path} {cann_local_path} {cann_ops_local_path} {ascend_user} {ascend_group} {components}",
        "default_script": INSTALL_ASCEND_SCRIPT,
    },
    "ascend_fetch_packages": {
        "label": "获取昇腾固件与驱动", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "下载或复制昇腾驱动 / 固件 Runfile",
        "description": "按配置获取驱动和固件 Runfile，并暂存到 /tmp/xibmc-ascend。",
        "placeholders": "{host} {port} {username} {ascend_profile_id} {firmware_url} {driver_url} {firmware_local_path} {driver_local_path} {components}",
        "default_script": ASCEND_FETCH_SCRIPT,
    },
    "ascend_configure_user": {
        "label": "配置昇腾用户属组", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "创建昇腾运行用户和用户属组",
        "description": "按官方要求创建或复用昇腾用户属组，默认 HwHiAiUser。",
        "placeholders": "{host} {port} {username} {ascend_user} {ascend_group}",
        "default_script": ASCEND_CONFIGURE_USER_SCRIPT,
    },
    "ascend_install_driver_dependencies": {
        "label": "安装昇腾驱动依赖环境", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "检测并安装昇腾驱动系统依赖",
        "description": "检测 net-tools、pciutils、编译工具、DKMS 和内核头文件，缺失时自动安装并复查。",
        "placeholders": "{host} {port} {username}",
        "default_script": ASCEND_INSTALL_DRIVER_DEPENDENCIES_SCRIPT,
    },
    "ascend_install_driver": {
        "label": "安装昇腾驱动（含固件）", "target": "压力测试 / 测试主机 / GPU 驱动 / 昇腾驱动",
        "mode": "安装昇腾驱动和固件并验证",
        "description": "自动配置用户属组，安装驱动和固件 Runfile，并调用 npu-smi 验证。",
        "placeholders": "{host} {port} {username} {ascend_profile_id} {firmware_url} {driver_url} {firmware_local_path} {driver_local_path} {ascend_user} {ascend_group} {components}",
        "default_script": ASCEND_INSTALL_DRIVER_SCRIPT,
    },
    "ascend_install_dependencies": {
        "label": "安装昇腾 CANN 依赖", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "安装 CANN 系统依赖",
        "description": "安装 curl、wget、Python 3 等 CANN 离线安装依赖。",
        "placeholders": "{host} {port} {username}",
        "default_script": ASCEND_INSTALL_DEPENDENCIES_SCRIPT,
    },
    "ascend_install_cann": {
        "label": "安装昇腾 CANN", "target": "压力测试 / 测试主机 / GPU 驱动 / 昇腾 CANN",
        "mode": "安装 CANN Toolkit 与算子包",
        "description": "获取并安装 CANN Toolkit 和对应算子包 Runfile。",
        "placeholders": "{host} {port} {username} {ascend_profile_id} {cann_url} {cann_ops_url} {cann_local_path} {cann_ops_local_path} {components}",
        "default_script": ASCEND_INSTALL_CANN_SCRIPT,
    },
    "ascend_verify_cann": {
        "label": "验证昇腾 CANN", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "验证 CANN Toolkit 与算子包",
        "description": "加载昇腾环境，调用 ccec 和 Python acl 模块验证 CANN。",
        "placeholders": "{host} {port} {username}",
        "default_script": ASCEND_VERIFY_CANN_SCRIPT,
    },
    "uninstall_ascend": {
        "label": "一键卸载昇腾驱动 / CANN", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "卸载昇腾组件",
        "description": "调用昇腾官方卸载器并清理安装目录和环境变量。",
        "placeholders": "{host} {port} {username} {components}",
        "default_script": UNINSTALL_ASCEND_SCRIPT,
    },
    "ascend_uninstall_cann": {
        "label": "卸载昇腾 CANN", "target": "压力测试 / 测试主机 / GPU 驱动 / 昇腾 CANN",
        "mode": "卸载 CANN Toolkit 与算子包",
        "description": "调用昇腾官方卸载器并清理 CANN 安装目录。",
        "placeholders": "{host} {port} {username}",
        "default_script": ASCEND_UNINSTALL_CANN_SCRIPT,
    },
    "ascend_uninstall_driver": {
        "label": "卸载昇腾驱动（含固件）", "target": "压力测试 / 测试主机 / GPU 驱动 / 昇腾驱动",
        "mode": "卸载昇腾驱动和固件",
        "description": "调用昇腾驱动和固件官方卸载器并清理对应目录。",
        "placeholders": "{host} {port} {username}",
        "default_script": ASCEND_UNINSTALL_DRIVER_SCRIPT,
    },
    "ascend_verify_uninstall": {
        "label": "验证昇腾卸载结果", "target": "远端 Linux 昇腾测试主机",
        "hidden": True,
        "mode": "验证所选昇腾组件已卸载",
        "description": "检查 npu-smi、ccec 和昇腾环境配置是否已清理。",
        "placeholders": "{host} {port} {username} {components}",
        "default_script": ASCEND_VERIFY_UNINSTALL_SCRIPT,
    },
    "check_ascend": {
        "label": "检测昇腾环境", "target": "压力测试 / 测试主机 / GPU 驱动 / 昇腾环境检测",
        "mode": "检测昇腾环境",
        "description": "检测 npu-smi 和 CANN 编译器是否可用。",
        "placeholders": "{host} {port} {username}",
        "default_script": CHECK_ASCEND_SCRIPT,
    },
    "check_nvidia_driver": {
        "label": "检测 NVIDIA 驱动", "target": "操作系统配置 / 主机列表 / GPU 驱动 / NVIDIA 驱动",
        "mode": "检测 NVIDIA 驱动、NVLink 与版本",
        "description": "调用 nvidia-smi 检测驱动、GPU 型号、驱动版本、NVLink 拓扑/状态/计数器及 NVIDIA 内核模组。",
        "placeholders": "{host} {port} {username}",
        "default_script": CHECK_NVIDIA_DRIVER_SCRIPT,
    },
    "check_nvidia_cuda": {
        "label": "检测 CUDA Toolkit", "target": "操作系统配置 / 主机列表 / GPU 驱动 / CUDA",
        "mode": "检测 CUDA Toolkit 与版本",
        "description": "调用 nvcc 检测 CUDA Toolkit 可用性和版本。",
        "placeholders": "{host} {port} {username}",
        "default_script": CHECK_CUDA_SCRIPT,
    },
    "check_ascend_driver": {
        "label": "检测昇腾驱动", "target": "远端 Linux 昇腾 GPU 主机",
        "hidden": True,
        "mode": "检测昇腾驱动与固件",
        "description": "调用 npu-smi info 同时检测昇腾驱动、固件和设备信息。",
        "placeholders": "{host} {port} {username}",
        "default_script": CHECK_ASCEND_DRIVER_SCRIPT,
    },
    "check_ascend_cann": {
        "label": "检测昇腾 CANN", "target": "远端 Linux 昇腾 GPU 主机",
        "hidden": True,
        "mode": "检测昇腾 CANN 编译器",
        "description": "加载昇腾环境，调用 ccec 和 Python acl 模块检测 CANN Toolkit 与算子包可用性。",
        "placeholders": "{host} {port} {username}",
        "default_script": CHECK_ASCEND_CANN_SCRIPT,
    },
}

_DEFAULT_ENABLED_ACTIONS = {
    "install_gpu_burn", "uninstall_gpu_burn", "install_nvidia", "uninstall_nvidia",
    "install_ascend", "uninstall_ascend", "check_ascend", "check_nvidia_driver", "check_nvidia_cuda",
    "check_ascend_driver", "check_ascend_cann", "ascend_fetch_packages", "ascend_configure_user",
    "ascend_install_driver_dependencies", "ascend_install_driver", "ascend_install_dependencies", "ascend_install_cann", "ascend_verify_cann",
    "ascend_uninstall_cann", "ascend_uninstall_driver", "ascend_verify_uninstall",
}


def _load() -> dict[str, Any]:
    try:
        items = json.loads(storage.get_setting(_KEY, "{}"))
    except (TypeError, ValueError):
        items = {}
    return items if isinstance(items, dict) else {}


def list_configs(include_hidden: bool = False) -> list[dict[str, Any]]:
    items = _load()
    configs = []
    for action, definition in ACTIONS.items():
        if definition.get("hidden") and not include_hidden:
            continue
        saved = items.get(action, {})
        script = saved.get("script", definition["default_script"])
        legacy = LEGACY_SCRIPTS.get(action)
        if legacy and str(script).strip() == legacy.strip():
            script = definition["default_script"]
        configs.append({
            "action": action, **definition,
            "enabled": bool(saved.get("enabled", action in _DEFAULT_ENABLED_ACTIONS)),
            "script": script,
            "timeout": int(saved.get("timeout") or definition_timeout(action)),
            "customized": action in items and script != definition["default_script"],
        })
    return configs


def definition_timeout(action: str) -> int:
    return {
        "install": 3600, "uninstall": 600, "check": 120, "stop_install": 120, "start": 120, "stop": 120,
        "install_gpu_burn": 1800, "uninstall_gpu_burn": 300,
        "install_nvidia": 7200, "uninstall_nvidia": 1800,
        "install_ascend": 7200, "uninstall_ascend": 1800, "check_ascend": 120,
        "ascend_fetch_packages": 3600, "ascend_configure_user": 120,
        "ascend_install_driver_dependencies": 1800, "ascend_install_driver": 5400,
        "ascend_install_dependencies": 1800, "ascend_install_cann": 7200, "ascend_verify_cann": 120,
        "ascend_uninstall_cann": 1800, "ascend_uninstall_driver": 3600, "ascend_verify_uninstall": 120,
        "check_nvidia_driver": 120, "check_nvidia_cuda": 120,
        "check_ascend_driver": 120, "check_ascend_cann": 120,
    }[action]


def get_config(action: str) -> dict[str, Any]:
    config = next((item for item in list_configs(include_hidden=True) if item["action"] == action), None)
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
    from . import gpu_profiles, stress_sources, stress_tools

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
        "gpu_burn_url": "https://github.com/gpu-burn/gpu_burn.git",
        "gpu_profile_id": host.get("gpu_profile_id") or "",
        "driver_version": "",
        "cuda_version": "",
        "cann_version": "",
        "driver_url": "",
        "cuda_url": "",
        "cann_url": "",
        "driver_local_path": "",
        "cuda_local_path": "",
        "ascend_profile_id": "",
        "firmware_url": "",
        "firmware_local_path": "",
        "cann_local_path": "",
        "cann_ops_url": "",
        "cann_ops_local_path": "",
        "ascend_user": "HwHiAiUser",
        "ascend_group": "HwHiAiUser",
        "components": "driver,firmware,cann",
    }
    if not values["gpu_profile_id"] and host.get("tool"):
        tool = stress_tools.get_tool(host.get("tool") or "") or {}
        values["gpu_profile_id"] = tool.get("gpu_profile_id") or ""
    if values["gpu_profile_id"]:
        try:
            profile = gpu_profiles.get_profile(values["gpu_profile_id"])
        except ValueError:
            profile = {}
        values.update({
            "driver_version": profile.get("driver_version") or "",
            "cuda_version": profile.get("cuda_version") or "",
            "driver_url": profile.get("driver_url") or "",
            "cuda_url": profile.get("cuda_url") or "",
        })
    ascend_profile_id = str(extra.get("ascend_profile_id") or host.get("ascend_profile_id") or "") if extra else str(host.get("ascend_profile_id") or "")
    if ascend_profile_id:
        from . import domestic_gpu_profiles

        try:
            ascend_profile = domestic_gpu_profiles.get_profile(ascend_profile_id)
        except ValueError:
            ascend_profile = {}
        values.update({
            "ascend_profile_id": ascend_profile_id,
            "firmware_url": ascend_profile.get("firmware_url") or "",
            "driver_url": ascend_profile.get("driver_url") or "",
            "cann_url": ascend_profile.get("cann_url") or "",
            "cann_ops_url": ascend_profile.get("cann_ops_url") or "",
            "driver_version": ascend_profile.get("driver_version") or "",
            "cann_version": ascend_profile.get("cann_version") or "",
            "ascend_user": ascend_profile.get("ascend_user") or "HwHiAiUser",
            "ascend_group": ascend_profile.get("ascend_group") or "HwHiAiUser",
        })
    values.update(extra or {})
    if source_id:
        source = stress_sources.get_source(source_id) or {}
        location = str(source.get("location") or "")
        values["source_url"] = location if location.startswith(("http://", "https://")) else ""
    return {key: str(value) for key, value in values.items()}


def render_script(action: str, host: dict[str, Any], extra: dict[str, Any] | None = None, use_default: bool = False) -> tuple[str, int]:
    config = get_config(action)
    values = context_for(host, extra)
    script = config["default_script"] if use_default else config["script"]
    for key, value in values.items():
        script = script.replace("{" + key + "}", shlex.quote(value))
    return script, config["timeout"]


def _upload_local_gpu_packages(transport: Any, host: dict[str, Any], extra: dict[str, Any]) -> dict[str, str]:
    from . import gpu_profiles

    values = context_for(host, extra)
    packages = gpu_profiles.list_packages()
    remote_root = f"/tmp/xibmc-gpu-button-{uuid.uuid4().hex[:8]}"
    transport.run(f"mkdir -p {shlex.quote(remote_root)}", timeout=30)
    uploaded: dict[str, str] = {}
    for component in ("driver", "cuda"):
        expected = values.get(f"{component}_version") or ""
        package = next((item for item in packages if item.get("kind") == component and item.get("version") == expected and item.get("valid")), None)
        if not package:
            continue
        remote = f"{remote_root}/{Path(package['path']).name}"
        transport.put_file(remote, package["path"])
        uploaded[f"{component}_local_path"] = remote
    return uploaded


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _remote_sha256(transport: Any, remote_path: str) -> str:
    result = transport.run(f"sha256sum -- {shlex.quote(remote_path)}", timeout=120)
    if result.exit_code != 0:
        return ""
    return (result.stdout or "").strip().split()[0] if (result.stdout or "").strip() else ""


def _upload_local_ascend_packages(
    transport: Any,
    host: dict[str, Any],
    extra: dict[str, Any],
    progress_callback: Any = None,
) -> dict[str, str]:
    from . import gpu_profiles
    from . import domestic_gpu_packages, domestic_gpu_profiles

    values = context_for(host, extra)
    selected = {item for item in values.get("components", "driver,firmware,cann").split(",") if item}
    remote_root = "/tmp/xibmc-ascend-packages"
    transport.run(f"mkdir -p {shlex.quote(remote_root)}", timeout=30)
    uploaded: dict[str, str] = {}

    def report(component: str, package: dict[str, Any], status: str, percent: int, sent: int, total: int, sha256: str, message: str, phase: str) -> None:
        if progress_callback:
            progress_callback({
                "component": component,
                "file": Path(package["path"]).name,
                "remote_path": f"{remote_root}/{Path(package['path']).name}",
                "phase": phase,
                "status": status,
                "percent": percent,
                "uploaded": sent,
                "total": total,
                "sha256": sha256,
                "message": message,
            })

    def upload(component: str, package: dict[str, Any]) -> str:
        local_path = str(package["path"])
        filename = Path(local_path).name
        remote = f"{remote_root}/{filename}"
        total = Path(local_path).stat().st_size
        local_hash = _file_sha256(local_path)
        report(component, package, "verifying", 0, 0, total, local_hash, f"校验本地文件 SHA-256：{filename} {local_hash}", "upload_progress")
        remote_hash = _remote_sha256(transport, remote)
        if remote_hash and remote_hash == local_hash:
            report(component, package, "skipped", 100, total, total, local_hash, f"文件已存在且 SHA-256 一致，跳过上传：{filename}", "upload_progress")
            return remote
        if remote_hash:
            report(component, package, "uploading", 0, 0, total, local_hash, f"远端文件 SHA-256 不一致，重新上传：{filename}", "upload_progress")
        else:
            report(component, package, "uploading", 0, 0, total, local_hash, f"开始上传安装包文件：{filename}（{total / 1048576:.1f} MiB）", "upload_progress")
        last_report = [time.monotonic(), -1]

        def callback(sent: int, total_bytes: int) -> None:
            percent = round(sent * 100 / total_bytes) if total_bytes else 0
            now = time.monotonic()
            if percent - last_report[1] >= 2 or now - last_report[0] >= 1 or percent >= 100:
                report(
                    component, package, "uploading", percent, sent, total_bytes, local_hash,
                    f"上传安装包文件：{filename} {sent / 1048576:.1f}/{total_bytes / 1048576:.1f} MiB（{percent}%）",
                    "upload_progress",
                )
                last_report[:] = [now, percent]

        transport.put_file(remote, local_path, callback=callback)
        uploaded_hash = _remote_sha256(transport, remote)
        if uploaded_hash != local_hash:
            raise RuntimeError(f"安装包上传后 SHA-256 校验失败：{filename}")
        report(component, package, "done", 100, total, total, local_hash, f"安装包上传完成，SHA-256 校验一致：{filename}", "upload_progress")
        return remote

    def ensure_package(component: str, kind: str, url: str, filename: str) -> dict[str, Any] | None:
        package = next((item for item in gpu_profiles.list_packages() if item.get("kind") == kind and item.get("name") == filename and item.get("valid")), None)
        if package:
            if progress_callback:
                total = Path(package["path"]).stat().st_size
                progress_callback({
                    "component": component,
                    "file": Path(package["path"]).name,
                    "remote_path": "",
                    "phase": "download_progress",
                    "status": "done",
                    "percent": 100,
                    "downloaded": total,
                    "total": total,
                    "sha256": "",
                    "message": f"本地{component}安装包已存在，无需下载：{Path(package['path']).name}",
                })
            return package
        if not url.endswith(".run"):
            raise RuntimeError(f"未找到本地 {component} 安装包，且下载地址不是有效的 .run 文件")
        profile_id = values.get("ascend_profile_id") or host.get("ascend_profile_id") or ""
        if not profile_id:
            raise RuntimeError(f"未找到本地 {component} 安装包，且任务未关联昇腾版本配置")
        profile = domestic_gpu_profiles.get_profile(profile_id)
        job = domestic_gpu_packages.start_download(profile, component, url=url)
        if progress_callback:
            progress_callback({
                "component": component,
                "file": filename,
                "remote_path": "",
                "phase": "download_progress",
                "status": "downloading",
                "percent": job.get("progress") or 0,
                "uploaded": job.get("downloaded_bytes") or 0,
                "total": job.get("total_bytes") or 0,
                "sha256": "",
                "message": f"本地{component}安装包缺失，开始下载：{filename}",
            })
        last_percent = -1
        while job.get("status") in ("running", "pausing", "paused"):
            if job.get("status") == "paused":
                raise RuntimeError(f"{component} 安装包下载已暂停，请继续下载后重试")
            time.sleep(1)
            job = next((item for item in domestic_gpu_packages.list_jobs() if item.get("id") == job.get("id")), job)
            percent = int(job.get("progress") or 0)
            if percent != last_percent and progress_callback:
                progress_callback({
                    "component": component,
                    "file": filename,
                    "remote_path": "",
                    "phase": "download_progress",
                    "status": "downloading",
                    "percent": percent,
                    "uploaded": job.get("downloaded_bytes") or 0,
                    "total": job.get("total_bytes") or 0,
                    "sha256": "",
                    "message": f"下载本地{component}安装包：{filename}（{percent}%）",
                })
            last_percent = percent
        if job.get("status") != "success":
            raise RuntimeError(f"{component} 安装包下载失败：{job.get('error') or job.get('status')}")
        package = next((item for item in gpu_profiles.list_packages() if item.get("kind") == kind and item.get("name") == filename and item.get("valid")), None)
        if package and progress_callback:
            total = Path(package["path"]).stat().st_size
            progress_callback({
                "component": component,
                "file": Path(package["path"]).name,
                "remote_path": "",
                "phase": "download_progress",
                "status": "done",
                "percent": 100,
                "downloaded": total,
                "total": total,
                "sha256": "",
                "message": f"{component}安装包下载完成：{Path(package['path']).name}",
            })
        return package

    for component, kind in (("firmware", "ascend_firmware"), ("driver", "ascend_driver"), ("cann", "ascend_cann")):
        if component not in selected:
            continue
        url = values.get(f"{component}_url") or ""
        filename = unquote(Path(urlparse(url).path).name) if url else ""
        package = ensure_package(component, kind, url, filename) if filename else None
        if not package:
            raise RuntimeError(f"本地 {component} 安装包不可用：{filename or '未配置文件名'}")
        uploaded[f"{component}_local_path"] = upload(component, package)
    ops_locals: list[str] = []
    if "cann" not in selected:
        uploaded["cann_ops_local_path"] = ""
        return uploaded
    for url in values.get("cann_ops_url", "").splitlines():
        url = url.strip()
        if not url:
            ops_locals.append("")
            continue
        if url == values.get("cann_url"):
            ops_locals.append(uploaded.get("cann_local_path", ""))
            continue
        filename = unquote(Path(urlparse(url).path).name)
        package = ensure_package("cann", "ascend_cann", url, filename)
        if not package:
            raise RuntimeError(f"本地 CANN 算子包不可用：{filename}")
        ops_locals.append(upload("cann", package))
    uploaded["cann_ops_local_path"] = "\n".join(ops_locals)
    return uploaded


def execute(
    action: str,
    host: dict[str, Any],
    extra: dict[str, Any] | None = None,
    use_default: bool = False,
    progress_callback: Any = None,
) -> dict[str, Any]:
    from .logpull.transports import SshTransport

    config = get_config(action)
    if not config["enabled"] and not use_default:
        raise ValueError(f"按钮功能“{config['label']}”的自定义脚本未启用")
    if host.get("transport") != "ssh" or host.get("system_type") == "windows":
        raise ValueError("按钮功能脚本仅支持 Linux SSH 测试主机")
    transport = SshTransport(host["host"], host.get("port") or 22, host["username"], host["password"], timeout=60)
    transport.connect()
    try:
        if transport.os_family == "windows":
            raise ValueError("按钮功能脚本仅支持 Linux")
        script_extra = dict(extra or {})
        if action == "install_nvidia":
            script_extra.update(_upload_local_gpu_packages(transport, host, script_extra))
        if action in {"install_ascend", "ascend_fetch_packages", "ascend_install_driver", "ascend_install_cann"}:
            if not script_extra.get("components"):
                if action == "ascend_install_cann":
                    script_extra["components"] = "cann"
                elif action in {"ascend_fetch_packages", "ascend_install_driver"}:
                    script_extra["components"] = "driver,firmware"
                else:
                    script_extra["components"] = "driver,firmware,cann"
            if action == "ascend_install_driver":
                values = context_for(host, script_extra)
                for component in ("driver", "firmware"):
                    url = values.get(f"{component}_url") or ""
                    filename = unquote(Path(urlparse(url).path).name) if url else ""
                    if filename:
                        script_extra[f"{component}_local_path"] = f"/tmp/xibmc-ascend-packages/{filename}"
            else:
                script_extra.update(_upload_local_ascend_packages(transport, host, script_extra, progress_callback))
        script, timeout = render_script(action, host, script_extra, use_default=use_default)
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

    def start(self, host_id: str, action: str = "install") -> str:
        host = stress_hosts.get_host(host_id)
        if not host:
            raise ValueError("测试主机不存在")
        config = get_config(action)
        if not config["enabled"]:
            raise ValueError(f"按钮功能“{config['label']}”的自定义脚本未启用")
        if any(item.get("host_id") == host_id and item.get("status") == "running" for item in self.list()):
            raise ValueError("该主机已有按钮功能任务")
        job = {
            "id": uuid.uuid4().hex[:12], "host_id": host_id, "tool_id": "", "kind": "button_install", "action": action,
            "status": "running", "progress": 10, "current_step": config["label"], "logs": [], "error": "",
            "steps": [{"key": "script", "title": f"执行{config['label']}脚本", "status": "running", "started_at": time.time(), "finished_at": 0}],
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
            action = job.get("action") or "install"

            def report_upload(state: dict[str, Any]) -> None:
                job["upload_progress"] = state
                job["logs"].append(state.get("message") or "驱动文件上传中")
                self._persist(job)

            result = execute(action, host, progress_callback=report_upload)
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
            if action == "install_gpu_burn":
                tools["gpu_burn"] = True
            elif action == "uninstall_gpu_burn":
                tools["gpu_burn"] = False
            elif action == "install_nvidia":
                tools["cuda_driver"] = True
                tools["cuda_toolkit"] = True
            elif action == "uninstall_nvidia":
                tools["cuda_driver"] = False
                tools["cuda_toolkit"] = False
            elif action == "install_ascend":
                tools["ascend_driver"] = True
                tools["ascend_firmware"] = True
                tools["ascend_cann"] = True
            elif action == "uninstall_ascend":
                tools["ascend_driver"] = False
                tools["ascend_firmware"] = False
                tools["ascend_cann"] = False
            elif action == "ascend_install_driver":
                tools["ascend_driver"] = True
                tools["ascend_firmware"] = True
            elif action == "ascend_uninstall_driver":
                tools["ascend_driver"] = False
                tools["ascend_firmware"] = False
            elif action == "ascend_install_cann":
                tools["ascend_cann"] = True
            elif action == "ascend_uninstall_cann":
                tools["ascend_cann"] = False
            stress_hosts.update_status(job["host_id"], "connected", "按钮功能安装脚本执行完成", tools)
            stress_hosts.update_task_status(job["host_id"], "已就绪")
        except Exception as exc:
            job.update(status="failed", error=str(exc))
            job["steps"][0].update(status="failed", finished_at=time.time())
            job["logs"].append(str(exc))
            stress_hosts.update_task_status(job["host_id"], "安装失败")
        self._persist(job)


manager = ButtonInstallManager()
