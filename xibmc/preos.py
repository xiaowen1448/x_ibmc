"""预启动环境（Pre-OS Environment）管理模块。

支持生成自定义的 Linux PE 配置，用于：
1. PXE 引导到预启动环境
2. 在 PE 中执行 RAID CLI 创建阵列
3. 重启后进入无人值守安装

实现说明：早期版本把条件分支写成 Mako 的 ``% if ... % endif``，渲染却走
``string.Template.safe_substitute``，结果所有分支原样输出（raid0/1/5/6/10/50/60
七条 add vd 全写进脚本）、``jbod_mode`` / ``network_dhcp`` 等参数被丢弃，
生成的 bash 不可执行。现在改为在 Python 侧做分支、用 f-string 拼装，
每种参数组合只产出它该有的那几行。
"""

from __future__ import annotations

import time
from pathlib import Path
from string import Template
from typing import Any, Optional

from . import config, storage

# 预启动环境配置目录
PREOS_DIR = config.DATA_DIR / "preos"
PREOS_DIR.mkdir(parents=True, exist_ok=True)

# 脚本目录
SCRIPTS_DIR = PREOS_DIR / "scripts"
SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)

# 支持的 RAID 级别（storcli/perccli 的 type= 值）
RAID_LEVELS = ("0", "1", "5", "6", "10", "50", "60")

# 默认 StorCLI 安装位置（不同厂商打包路径略有差异，用 which 兜底）
_STORCLI_HINT = '/opt/MegaRAID/storcli/storcli64'


def _script_url(task_id: str) -> str:
    """脚本访问 URL。

    旧实现直接用 ``config.HOST:config.PORT``，在 PE 里往往不可达
    （PE 与 x_ibmc 不在同一网段/网卡）。这里优先用本机 PXE 服务
    按监听网卡解析出来的媒体地址，再退回配置值。
    """
    base = ""
    try:
        from .pxe_local import get_config, resolve_media_base_url
        base, _warn = resolve_media_base_url(get_config().get("nic_ip", ""))
    except Exception:  # noqa: BLE001 - 解析失败时退回静态配置
        base = ""
    if not base or base.startswith("http://:"):
        base = f"http://{config.HOST}:{config.PORT}" if config.HOST else ""
    if not base:
        return f"/api/preos/scripts/{task_id}"
    return f"{base.rstrip('/')}/api/preos/scripts/{task_id}"


# ============================================================================
# RAID 配置脚本
# ============================================================================

def render_raid_script(
    hostname: str,
    raid_level: str,
    drives: list[str],
    volume_name: str = "RAID_Volume",
    jbod_mode: bool = False,
) -> str:
    """生成 StorCLI RAID 配置脚本内容（纯函数，便于测试）。"""
    level = str(raid_level or "").strip()
    if level not in RAID_LEVELS:
        raise ValueError(f"不支持的 RAID 级别: {raid_level}（可选 {'/'.join(RAID_LEVELS)}）")
    drive_list = [str(d).strip() for d in (drives or []) if str(d).strip()]
    if not drive_list:
        raise ValueError("必须指定参与阵列的磁盘（如 ['0:0','0:1','0:2']）")
    drives_str = ",".join(drive_list)

    jbod_block = ""
    if jbod_mode:
        jbod_block = """
# 将磁盘设置为 JBOD 模式（部分固件要求先 JBOD 再建 RAID）
log "设置磁盘为 JBOD 模式..."
for enc in $($STORCLI /$CONTROLLER /eall show | grep -E "^EID:" | awk '{print $2}'); do
    for slot in $($STORCLI /$CONTROLLER /e$enc /sall show | grep -E "^SLOT:" | awk '{print $2}'); do
        $STORCLI /$CONTROLLER /e$enc /s$slot set jbod || log "JBOD 设置失败: E${enc}/S${slot}"
    done
done
"""

    return f"""#!/bin/bash
# StorCLI RAID 配置脚本
# 生成时间: {time.strftime("%Y-%m-%d %H:%M:%S")}
# 服务器: {hostname}

set -u

STORCLI="${{STORCLI:-{_STORCLI_HINT}}}"
LOG_FILE="/var/log/storcli_raid_setup.log"

log() {{
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}}

log "=========================================="
log "开始 RAID 配置（级别 {level}，卷 {volume_name}）"
log "=========================================="

# 检查 StorCLI 是否存在
if [ ! -x "$STORCLI" ]; then
    FOUND=$(command -v storcli64 || command -v storcli || true)
    if [ -z "$FOUND" ]; then
        log "错误: StorCLI 未找到（$STORCLI）"
        exit 1
    fi
    STORCLI="$FOUND"
fi

# 获取控制器信息
log "检测 RAID 控制器..."
CONTROLLER=$($STORCLI /call show | grep -E "^c[0-9]+" | head -1 | awk '{{print $1}}')

if [ -z "$CONTROLLER" ]; then
    log "错误: 未找到 RAID 控制器"
    exit 1
fi

log "找到控制器: $CONTROLLER"

# 获取物理磁盘列表
log "检测物理磁盘..."
$STORCLI /$CONTROLLER /eall /sall show | tee -a "$LOG_FILE"

# 删除现有配置（如果存在）
log "清理现有 RAID 配置..."
$STORCLI /$CONTROLLER /vall del force || log "无需清理或清理失败（继续）"
{jbod_block}
# 创建 RAID 阵列
log "创建 RAID {level} 阵列（磁盘 {drives_str}）..."
if ! $STORCLI /$CONTROLLER add vd type=raid{level} drives={drives_str} name="{volume_name}"; then
    log "错误: 创建 RAID {level} 失败"
    exit 1
fi

# 等待阵列初始化
log "等待阵列就绪..."
sleep 5

# 显示阵列信息
log "RAID 阵列信息:"
$STORCLI /$CONTROLLER /vall show | tee -a "$LOG_FILE"

# 初始化阵列（后台）
log "开始后台初始化..."
$STORCLI /$CONTROLLER /vall start init || log "初始化启动失败（不影响使用，继续）"

log "=========================================="
log "RAID 配置完成"
log "=========================================="

# 标记配置完成
touch /tmp/raid_config_done

exit 0
"""


# ============================================================================
# 预启动环境启动脚本
# ============================================================================

def render_boot_script(
    remote_scripts_url: str,
    network_dhcp: bool = True,
    ip_address: str = "",
    subnet_mask: str = "",
    gateway: str = "",
    dns_server: str = "",
    wait_for_init: bool = False,
    set_boot_to_disk: bool = True,
) -> str:
    """生成预启动环境引导脚本内容（纯函数，便于测试）。"""
    if network_dhcp:
        net_block = "dhclient -v || true"
    else:
        if not (ip_address and subnet_mask):
            raise ValueError("静态网络必须同时提供 ip_address 与 subnet_mask")
        mask_prefix = _mask_to_prefix(subnet_mask)
        dns_line = f'echo "nameserver {dns_server}" > /etc/resolv.conf' if dns_server else ""
        gw_line = f"ip route add default via {gateway} || true" if gateway else ""
        net_block = (
            f"ip addr add {ip_address}/{mask_prefix} dev eth0 || true\n"
            f"{gw_line}\n{dns_line}".rstrip()
        )

    download_block = ""
    if remote_scripts_url:
        base = remote_scripts_url.rstrip("/")
        download_block = f"""
log "下载远程脚本..."
mkdir -p /opt/scripts
wget -q -O /opt/scripts/raid_setup.sh "{base}/raid_setup.sh" || log "警告: 下载 RAID 脚本失败"
chmod +x /opt/scripts/raid_setup.sh || true
"""

    wait_block = ""
    if wait_for_init:
        wait_block = """
    log "等待阵列初始化完成..."
    STORCLI="${STORCLI:-%s}"
    if [ -x "$STORCLI" ]; then
        for i in $(seq 1 60); do
            STATUS=$($STORCLI /c0 /vall show | grep -E "Init" | awk '{print $4}' | head -1)
            if [ "$STATUS" = "Done" ] || [ -z "$STATUS" ]; then
                log "初始化完成"
                break
            fi
            log "初始化进度: $STATUS"
            sleep 10
        done
    fi
""" % _STORCLI_HINT

    boot_block = ""
    if set_boot_to_disk:
        boot_block = """
    log "设置下次启动设备为硬盘..."
    if command -v efibootmgr >/dev/null 2>&1; then
        BOOT_NUM=$(efibootmgr | grep -Ei "Boot[0-9a-f]{4}\\*? *(Hard|HDD|Disk)" | head -1 | sed 's/^Boot\\([0-9A-Fa-f]\\{4\\}\\).*/\\1/')
        if [ -n "$BOOT_NUM" ]; then
            efibootmgr -o "$BOOT_NUM" || true
        fi
    fi
"""

    return f"""#!/bin/bash
# 预启动环境引导脚本
# 生成时间: {time.strftime("%Y-%m-%d %H:%M:%S")}

set -u

LOG_FILE="/var/log/preos_boot.log"

log() {{
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}}

log "=========================================="
log "预启动环境启动"
log "=========================================="

# 配置网络
log "配置网络..."
{net_block}

# 等待网络就绪
sleep 3
{download_block}
# 执行 RAID 配置
log "执行 RAID 配置..."
if [ -f /opt/scripts/raid_setup.sh ]; then
    /opt/scripts/raid_setup.sh
    RAID_RC=$?
else
    log "错误: RAID 配置脚本不存在"
    RAID_RC=1
fi

if [ "$RAID_RC" -eq 0 ] && [ -f /tmp/raid_config_done ]; then
    log "RAID 配置成功"
{wait_block}
    # 重启进入安装阶段
    log "准备重启进入操作系统安装..."
    sleep 5
{boot_block}
    log "系统重启..."
    reboot -f
else
    log "错误: RAID 配置失败（rc=$RAID_RC）"
    # 进入 shell 进行调试
    exec /bin/bash
fi
"""


def _mask_to_prefix(mask: str) -> int:
    """点分掩码 → CIDR 前缀长度。"""
    parts = str(mask or "").split(".")
    if len(parts) != 4:
        raise ValueError(f"非法子网掩码: {mask}")
    bits = "".join(f"{int(p):08b}" for p in parts)
    if "01" in bits:
        raise ValueError(f"非法子网掩码（不连续）: {mask}")
    return bits.count("1")


# ============================================================================
# PXE 配置模板（多阶段）
# ============================================================================

PXE_PREOS_CONFIG_TEMPLATE = """DEFAULT preos
PROMPT 0
TIMEOUT 30

LABEL preos
    KERNEL ${kernel}
    INITRD ${initrd}
    APPEND ${append}
"""


# ============================================================================
# 配置生成函数
# ============================================================================

def generate_raid_script(
    hostname: str,
    raid_level: str,
    drives: list[str],
    volume_name: str = "RAID_Volume",
    jbod_mode: bool = False,
) -> dict[str, Any]:
    """生成 StorCLI RAID 配置脚本。

    Args:
        hostname: 服务器主机名
        raid_level: RAID 级别 (0, 1, 5, 6, 10, 50, 60)
        drives: 磁盘列表，格式如 ["0:0", "0:1", "0:2"]
        volume_name: 卷名称
        jbod_mode: 是否先设置为 JBOD 模式

    Returns:
        脚本信息 {task_id, script_path, script_content, script_url}
    """
    task_id = f"raid_{hostname}_{int(time.time())}"
    script_path = SCRIPTS_DIR / f"{task_id}_raid_setup.sh"
    content = render_raid_script(hostname, raid_level, drives, volume_name, jbod_mode)
    script_path.write_text(content, encoding="utf-8")
    script_path.chmod(0o755)
    return {
        "task_id": task_id,
        "script_path": str(script_path),
        "script_content": content,
        "script_url": _script_url(task_id),
    }


def generate_preos_boot_script(
    hostname: str,
    remote_scripts_url: str,
    network_dhcp: bool = True,
    ip_address: str = "",
    subnet_mask: str = "",
    gateway: str = "",
    dns_server: str = "",
    wait_for_init: bool = False,
    set_boot_to_disk: bool = True,
) -> dict[str, Any]:
    """生成预启动环境引导脚本。

    Args:
        hostname: 服务器主机名
        remote_scripts_url: 远程脚本 URL（x_ibmc 上脚本的基地址）
        network_dhcp: 是否使用 DHCP
        ip_address: 静态 IP 地址
        subnet_mask: 子网掩码（点分）
        gateway: 网关
        dns_server: DNS 服务器
        wait_for_init: 是否等待 RAID 初始化完成
        set_boot_to_disk: 是否设置下次启动为硬盘

    Returns:
        脚本信息 {task_id, script_path, script_content, script_url}
    """
    task_id = f"preos_{hostname}_{int(time.time())}"
    script_path = SCRIPTS_DIR / f"{task_id}_boot.sh"
    content = render_boot_script(
        remote_scripts_url=remote_scripts_url,
        network_dhcp=network_dhcp,
        ip_address=ip_address,
        subnet_mask=subnet_mask,
        gateway=gateway,
        dns_server=dns_server,
        wait_for_init=wait_for_init,
        set_boot_to_disk=set_boot_to_disk,
    )
    script_path.write_text(content, encoding="utf-8")
    script_path.chmod(0o755)
    return {
        "task_id": task_id,
        "script_path": str(script_path),
        "script_content": content,
        "script_url": _script_url(task_id),
    }


def generate_pxe_preos_config(
    kernel: str,
    initrd: str,
    append: str,
) -> dict[str, Any]:
    """生成预启动环境的 PXE 配置。

    Args:
        kernel: 内核路径
        initrd: initrd 路径
        append: 内核参数

    Returns:
        配置信息 {config_path, config_content}
    """
    from . import pxe as pxe_svc

    template = Template(PXE_PREOS_CONFIG_TEMPLATE)
    content = template.safe_substitute(
        kernel=kernel,
        initrd=initrd,
        append=append,
    )

    cfg_dir = pxe_svc.iso_dir() / "pxelinux.cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cfg_dir / "default"
    cfg_path.write_text(content, encoding="utf-8")

    return {
        "config_path": str(cfg_path),
        "config_content": content,
    }


def get_raid_script(task_id: str) -> Optional[dict[str, Any]]:
    """获取 RAID 配置脚本。"""
    script_file = SCRIPTS_DIR / f"{task_id}_raid_setup.sh"
    if not script_file.exists():
        return None
    return {
        "task_id": task_id,
        "script_path": str(script_file),
        "script_content": script_file.read_text(encoding="utf-8"),
    }


def get_boot_script(task_id: str) -> Optional[dict[str, Any]]:
    """获取引导脚本。"""
    script_file = SCRIPTS_DIR / f"{task_id}_boot.sh"
    if not script_file.exists():
        return None
    return {
        "task_id": task_id,
        "script_path": str(script_file),
        "script_content": script_file.read_text(encoding="utf-8"),
    }


def list_scripts() -> list[dict[str, Any]]:
    """列出所有脚本。"""
    scripts = []
    for script_file in SCRIPTS_DIR.glob("*.sh"):
        name = script_file.name[: -len(".sh")]
        # 文件名形如 raid_<host>_<ts>_raid_setup / preos_<host>_<ts>_boot
        if name.endswith("_raid_setup"):
            script_type, task_id = "raid", name[: -len("_raid_setup")]
        elif name.endswith("_boot"):
            script_type, task_id = "boot", name[: -len("_boot")]
        else:
            script_type, task_id = "unknown", name
        scripts.append({
            "task_id": task_id,
            "script_type": script_type,
            "script_path": str(script_file),
            "created_at": script_file.stat().st_mtime,
        })
    return sorted(scripts, key=lambda x: x["created_at"], reverse=True)


def delete_script(task_id: str) -> bool:
    """删除脚本。"""
    deleted = False
    for script_file in SCRIPTS_DIR.glob(f"{task_id}_*.sh"):
        script_file.unlink()
        deleted = True
    return deleted
