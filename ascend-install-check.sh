set -euo pipefail
log() { printf '[xibmc-ascend] %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { log "must run as root"; exit 1; }

FIRMWARE_URL=''
DRIVER_URL=''
CANN_URL={cann_url}
FIRMWARE_LOCAL=''
DRIVER_LOCAL=''
CANN_LOCAL=''
CANN_OPS_URL='https://example.test/toolkit.run
https://example.test/ops.run'
CANN_OPS_LOCAL=''
ASCEND_USER=HwHiAiUser
ASCEND_GROUP=HwHiAiUser
COMPONENTS=driver,firmware,cann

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
