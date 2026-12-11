"""带外（BMC）网络自动配置：kickstart ``%pre`` 片段生成。

对应 ``D:\\Installer`` 的做法——它的 ks 模板 ``%pre`` 段用 ipmitool 把 BMC
设成静态 IP，这样机器上架通电后带外即可达，现场不用一台台拿笔记本直连
设 IPMI。上游片段（``docs/kickstart.md``）：

    ipmitool raw 0x0c 0x02 0x08 0x04 0x00 0x00 | grep -qw '02'   # dhcp
    if [ "$?" -eq 0 ];then
        ipmitool lan set 8 ipsrc static
    fi
    ipmitool lan set 8 ipaddr {{.IPMIIP}}
    ipmitool lan set 8 netmask {{.IPMIMask}}
    ipmitool lan set 8 defgw ipaddr {{.IPMIGw}}

我们保留同样的落地方式（``%pre`` CLI，工具通用、不挑厂商），但避开上游的
几个硬伤：

- **LAN channel 写死 8**。不同厂商/固件的专用网口 channel 不一定是 8
  （共享网口通常是 1）。这里自动探测 1~11，探测不到才退回配置值。
- **``$?`` 判断紧跟管道**。``ipmitool ... | grep -qw`` 之后 ``$?`` 取到的
  是 grep 的退出码，不是 ipmitool 的；且管道下 ipmitool 失败会被 grep 吞掉。
  这里直接读 ``IP Address Source`` 字段判断。
- **IP/Mask/GW 三项齐全才渲染**。网关在同网段时并非必需，这里只要求 ip+mask。
- **``ipmitool chassis bootdev`` 默认关闭**。上游把它注释掉了，我们的装机
  编排本来就通过带外 ``set_boot`` 管引导顺序，重复设置只会互相覆盖。
- **交互式磁盘探测**（上游 ``%pre`` 里的 ``read -p``）在无人值守下会卡死；
  本模块不碰磁盘，也不需要交互。

与 ``raid.py`` 的分工：RAID 优先走带外 Redfish 建卷，``%pre`` 只是兜底；
带外网络没有等价的 Redfish 抽象（``BmcAdapter`` 协议里没有
``set_bmc_network``），因此 ``%pre`` 是唯一落地路径，也是上游验证过的那条。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

log = logging.getLogger("xibmc.pxe_local.bmcnet")

# 支持的工具（auto = 系统里有哪个用哪个；目前只有 ipmitool 一条路）
TOOLS = ("auto", "ipmitool")

# soft 目录里的 ipmitool 静态包名（按发行版家族给不同提示）
_IPMITOOL_BINARY = "ipmitool"

# 自动探测的 LAN channel 范围（含常见的共享网口 1 与专用网口 8）
_CHANNEL_RANGE = range(1, 12)

_DEFAULT_CHANNEL = 8


@dataclass
class BmcNetworkPlan:
    """一份带外网络方案（IP / 掩码 / 网关 / LAN channel）。"""

    ip: str = ""
    mask: str = ""
    gateway: str = ""
    channel: int = 0                 # 0 = 自动探测
    set_bootdev: bool = False        # 顺手固定引导顺序（默认关，见模块 docstring）
    enabled: bool = True

    # ---------- 构造 ----------

    @classmethod
    def from_machine(cls, row: dict[str, Any],
                     overrides: Optional[dict[str, Any]] = None) -> "BmcNetworkPlan":
        """从 ``pxe_machines`` 行构造；overrides 为单次任务级的方案覆盖。

        字段名对齐 Installer 的 Excel 列：IPMIIP / IPMIMask / IPMIGateWay。
        三项都不填时返回 ``enabled=False`` 的空方案——现场没规划带外网段
        就不该动 BMC 网络。
        """
        row = row or {}
        ov = overrides or {}

        def pick(*keys: str) -> str:
            for k in keys:
                for src in (ov, row):
                    if isinstance(src, dict) and str(src.get(k) or "").strip():
                        return str(src.get(k)).strip()
            return ""

        ip = pick("ipmi_ip", "bmc_ip", "ipmiip")
        mask = pick("ipmi_mask", "bmc_mask", "ipmimask", "ipmi_netmask")
        gw = pick("ipmi_gw", "bmc_gw", "ipmigateway", "ipmi_gateway")
        if not (ip or mask or gw):
            return cls(enabled=False)

        raw_channel = pick("ipmi_channel", "bmc_channel")
        try:
            channel = int(raw_channel) if raw_channel else 0
        except (TypeError, ValueError):
            channel = 0

        return cls(
            ip=ip,
            mask=mask,
            gateway=gw,
            channel=channel,
            set_bootdev=str(ov.get("bmc_set_bootdev", "")).lower()
            in ("1", "true", "yes", "on"),
            enabled=bool(ov.get("bmc_network_enabled", True)),
        )

    @classmethod
    def from_dict(cls, data: Any) -> "BmcNetworkPlan":
        """容错解析：dict / None / JSON 字符串 / 已是 BmcNetworkPlan。"""
        if isinstance(data, BmcNetworkPlan):
            return data
        if isinstance(data, str):
            import json
            try:
                data = json.loads(data)
            except (ValueError, TypeError):
                data = {}
        data = data or {}
        try:
            channel = int(data.get("channel") or 0)
        except (TypeError, ValueError):
            channel = 0
        return cls(
            ip=str(data.get("ip") or "").strip(),
            mask=str(data.get("mask") or "").strip(),
            gateway=str(data.get("gateway") or "").strip(),
            channel=channel,
            set_bootdev=bool(data.get("set_bootdev", False)),
            enabled=bool(data.get("enabled", True)),
        )

    # ---------- 序列化 / 摘要 ----------

    def to_dict(self) -> dict[str, Any]:
        return {"ip": self.ip, "mask": self.mask, "gateway": self.gateway,
                "channel": self.channel, "set_bootdev": self.set_bootdev,
                "enabled": self.enabled}

    def summary(self) -> dict[str, Any]:
        return {**self.to_dict(), "complete": self.is_complete(),
                "errors": self.validate()}

    # ---------- 判定 ----------

    def is_complete(self) -> bool:
        """ip + mask 齐全即可渲染；网关同网段时可缺省。"""
        return bool(self.ip and self.mask)

    def validate(self) -> list[str]:
        """返回错误列表；空列表表示可用于装机。"""
        if not self.enabled:
            return []
        errors: list[str] = []
        if not self.ip:
            errors.append("缺少带外 IP（ipmi_ip）")
        elif not _is_ip(self.ip):
            errors.append(f"带外 IP 不合法: {self.ip}")
        if not self.mask:
            errors.append("缺少带外掩码（ipmi_mask）")
        elif not _is_netmask(self.mask):
            errors.append(f"带外掩码不合法: {self.mask}")
        if self.gateway and not _is_ip(self.gateway):
            errors.append(f"带外网关不合法: {self.gateway}")
        if self.channel and not 1 <= self.channel <= 11:
            errors.append(f"LAN channel 只能是 1~11（0 表示自动探测），收到 {self.channel}")
        return errors

    def effective_channel(self) -> int:
        """配置了 channel 用它，否则退回常见默认值（脚本里仍会先自动探测）。"""
        return self.channel or _DEFAULT_CHANNEL


# ============================ %pre 脚本生成 ============================

def _is_ip(text: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def _is_netmask(text: str) -> bool:
    import ipaddress
    try:
        return ipaddress.ip_network(f"0.0.0.0/{text}", strict=False).prefixlen >= 0
    except ValueError:
        return False


def _shell_single_quote(value: str) -> str:
    return "'" + str(value or "").replace("'", "'\\''") + "'"


def _tool_block(soft_base_url: str, os_family: str) -> str:
    """确保 %pre 环境里有 ipmitool。

    顺序：PATH → 发行版包管理器 → x_ibmc 的 soft 目录。
    第三条对应 Installer README「不改 ISO 就 wget cli 包」的做法。

    日志函数叫 ``bmclog`` 而不是 ``log``：RAID 段也定义了一个 ``log``，
    两段合并进同一个 ``%pre`` 时后定义的会覆盖前一个，日志就全写进同一个文件，
    排查时分不清是谁打的。
    """
    lines = [
        "# 确保有 ipmitool：PATH → 包管理器 → x_ibmc soft 目录",
        'if ! command -v ipmitool >/dev/null 2>&1; then',
        '    bmclog "ipmitool 不在 PATH，尝试用包管理器安装..."',
    ]
    pkg = ("apt-get" if str(os_family or "").lower() in
           ("debian", "ubuntu", "kylin", "uos", "deepin") else "yum")
    lines += [
        f'    if command -v {pkg} >/dev/null 2>&1; then',
        f'        {pkg} install -y ipmitool >/dev/null 2>&1 || true',
        '    fi',
    ]
    if soft_base_url:
        base = soft_base_url.rstrip("/")
        lines += [
            'fi',
            'if ! command -v ipmitool >/dev/null 2>&1; then',
            f'    if wget -q -O /usr/local/bin/{_IPMITOOL_BINARY} "{base}/{_IPMITOOL_BINARY}"; then',
            f'        chmod +x /usr/local/bin/{_IPMITOOL_BINARY}',
            f'        export PATH=$PATH:/usr/local/bin',
            f'        bmclog "已从 {base} 下载 ipmitool"',
            '    fi',
            'fi',
        ]
    else:
        lines.append('fi')
    lines += [
        'if ! command -v ipmitool >/dev/null 2>&1; then',
        '    bmclog "错误: 没有 ipmitool，无法配置带外网络（可上传静态包到 '
        + (soft_base_url.rstrip("/") if soft_base_url else "soft 目录") + '）"',
        '    exit 1',
        'fi',
    ]
    return "\n".join(lines)


def _channel_block(plan: BmcNetworkPlan) -> str:
    """LAN channel 自动探测 + 幂等检查 + 设置。"""
    channels = " ".join(str(c) for c in _CHANNEL_RANGE)
    ip = _shell_single_quote(plan.ip)
    mask = _shell_single_quote(plan.mask)
    gw = _shell_single_quote(plan.gateway)
    hint = plan.effective_channel()

    block = f"""
# LAN channel 自动探测（不同厂商专用网口不一定是 {hint}）
detect_channel() {{
    for ch in {channels}; do
        if ipmitool lan print "$ch" >/dev/null 2>&1; then
            echo "$ch"
            return 0
        fi
    done
    return 1
}}
CH=$(detect_channel)
if [ -z "$CH" ]; then
    bmclog "错误: 未探测到 IPMI LAN channel"
    exit 1
fi
bmclog "使用 LAN channel: $CH"

# 读当前值（字段名带前导空格，用 sed 抓比 awk 稳妥）
lan_field() {{
    ipmitool lan print "$CH" 2>/dev/null \\
        | sed -n "s/^$1[[:space:]]*:[[:space:]]*//p" | head -1
}}
CUR_IP=$(lan_field "IP Address")
CUR_SRC=$(lan_field "IP Address Source")
bmclog "当前带外: ip=${{CUR_IP:-未知}} source=${{CUR_SRC:-未知}}"

# 幂等：已经是目标 IP 就跳过（重装 / 重复执行不该反复改带外）
if [ "$CUR_IP" = {ip} ]; then
    bmclog "带外 IP 已是 {plan.ip}，跳过设置"
else
    # 只有确实是 DHCP 才切静态；直接 set 会让某些固件把源清成 None
    case "$CUR_SRC" in
        *[Dd][Hh][Cc][Pp]*)
            bmclog "带外当前是 DHCP，切换为静态..."
            ipmitool lan set "$CH" ipsrc static || bmclog "警告: 切换 ipsrc 失败（继续）"
            ;;
    esac

    bmclog "设置带外 IP: {plan.ip}  掩码: {plan.mask}"
    if ! ipmitool lan set "$CH" ipaddr {ip}; then
        bmclog "错误: 设置带外 IP 失败"
        exit 1
    fi
    if ! ipmitool lan set "$CH" netmask {mask}; then
        bmclog "错误: 设置带外掩码失败"
        exit 1
    fi
"""
    if plan.gateway:
        block += f"""    if ! ipmitool lan set "$CH" defgw ipaddr {gw}; then
        bmclog "错误: 设置带外网关失败"
        exit 1
    fi
"""
    block += """fi
"""
    if plan.set_bootdev:
        block += """
# 固定引导顺序到硬盘（默认关闭，装机编排已通过带外 set_boot 管理）
ipmitool chassis bootdev disk options=efiboot,persistent \\
    || bmclog "警告: 设置 bootdev 失败（不影响装机，继续）"
"""
    block += f"""
# 回读校验
NEW_IP=$(lan_field "IP Address")
if [ "$NEW_IP" = {ip} ]; then
    bmclog "带外网络配置完成: {plan.ip}/{plan.mask}"
else
    bmclog "警告: 带外 IP 回读为 ${{NEW_IP:-空}}，期望 {plan.ip}（请人工复核）"
fi
"""
    return block


def render_pre_script(plan: Any, soft_base_url: str = "",
                      os_family: str = "") -> str:
    """生成 kickstart ``%pre`` 片段（bash，非交互）。

    Args:
        plan: ``BmcNetworkPlan`` / dict / ``pxe_machines`` 行
        soft_base_url: ipmitool 静态包的下载基地址（``http://<本机>:8787/pxe/soft``）
        os_family: 目标系统家族，决定用 apt-get 还是 yum 装 ipmitool

    方案未启用或字段不齐时返回空串；方案不合法时返回一段显式报错并 ``exit 1``
    的脚本——静默跳过一次，现场就要多爬一次机柜。
    """
    if isinstance(plan, dict) and not _looks_like_plan(plan):
        plan = BmcNetworkPlan.from_machine(plan)
    else:
        plan = BmcNetworkPlan.from_dict(plan)

    if not plan.enabled:
        return ""
    if not plan.is_complete():
        # 只填了一半（例如只有 IP 没掩码）→ 不猜，直接告知
        log.info("带外网络方案不完整（ip=%r mask=%r），跳过", plan.ip, plan.mask)
        return ""

    errors = plan.validate()
    if errors:
        body = "\n".join(f'echo "[x_ibmc] 带外网络方案无效: {e}"' for e in errors)
        return (f'bmclog() {{ echo "[x_ibmc] $1"; }}\n{body}\n'
                'echo "[x_ibmc] 请修正机器档案里的 ipmi_ip/ipmi_mask 后重试"\nexit 1')

    header = f"""# x_ibmc 自动带外网络（{plan.ip}/{plan.mask}）
# 由 xibmc/pxe_local/bmcnet.py 生成；非交互，每步打日志便于排查
set -u
BMC_LOG=/var/log/xibmc-bmcnet.log
bmclog() {{ echo "[x_ibmc-bmcnet $(date '+%H:%M:%S')] $1" | tee -a "$BMC_LOG"; }}

bmclog "=========================================="
bmclog "开始带外网络配置：{plan.ip}/{plan.mask}"
bmclog "=========================================="
"""
    return header + _tool_block(soft_base_url, os_family) + _channel_block(plan)


def _looks_like_plan(data: dict[str, Any]) -> bool:
    """区分「方案 dict」与「pxe_machines 行」。"""
    keys = {str(k).lower() for k in data}
    return bool(keys & {"ip", "mask", "gateway", "channel", "set_bootdev", "enabled"})


# ============================ 单例 ============================

def plan_from_machine(row: dict[str, Any],
                      overrides: Optional[dict[str, Any]] = None
                      ) -> Optional[BmcNetworkPlan]:
    """从机器档案行取带外网络方案；未配置返回 None。

    同时接受 enriched 行的平铺字段和 storage 原始行——调用方常常直接拿
    ``get_pxe_machine()`` 的原始行，字段名一致所以两种都认。
    """
    if not isinstance(row, dict):
        return None
    plan = BmcNetworkPlan.from_machine(row, overrides)
    return plan if plan.enabled else None
