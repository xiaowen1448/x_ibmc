"""按机器渲染无人值守应答文件（Phase B）。

对应实施方案 Phase B，也是 ``hierarchy.py`` 一直引用却不存在的 ``profiles.py``。

设计参照 ``D:\\Installer``（Go）：

- Installer 只用 ``X-System-Serial-Number`` 一个头寻址，模板里
  ``{{.Hostname}}``/``{{.MGIP}}`` 等变量靠 Go 结构体注入；
- 这里用 ``pxe_machines`` 表做同一件事，但变量来自**档案 + 全局默认值**两层，
  且密码哈希、RAID %pre、%post 回调都由后端生成，现场只填 Excel。

渲染入口是 ``unattended.generate_unattended_config``（5 种应答文件格式、
按机器定制 hostname/网络/分区/时区都已实现），本模块负责：

1. 把档案行拼成它的入参（``MachineProfile``）；
2. 按需注入 kickstart 的 ``%pre``（RAID）与 ``%post``（装机完成回调）；
3. 用 ``persist=False`` 渲染，**不落盘**——anaconda 每次请求都来要一次，
   落盘会在 data/unattended 里堆垃圾文件。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from .. import storage
from .. import unattended
from . import iso_catalog

log = logging.getLogger("xibmc.pxe_local.profiles")

# 全局默认值存在 settings 里的 key 前缀
SET_PREFIX = "pxe_provision."

_DEFAULTS: dict[str, Any] = {
    "admin_password": "Admin@123",
    "username": "",
    "timezone": "Asia/Shanghai",
    "dns": "",
    "partition_method": "automatic",
    "partition_custom": "",
    "partition_plan": {},
    "extra_params": {},
    "install_timeout_minutes": 45,
    # 带外（BMC）网络：档案填了 ipmi_ip/mask 就在装机时设成静态（对齐 Installer）
    "bmc_network_enabled": True,
    # 是否顺带执行 ipmitool chassis bootdev disk（默认关，引导顺序由装机编排管）
    "bmc_set_bootdev": False,
}


def defaults() -> dict[str, Any]:
    """全局装机默认值（settings 覆盖）。

    注意 ``admin_password`` 以密文存 settings（``crypto.encrypt``），
    这里返回明文仅供内部渲染使用；对外的接口一律走 ``public_defaults()``。
    """
    out: dict[str, Any] = {}
    for key, default in _DEFAULTS.items():
        raw = storage.get_setting(SET_PREFIX + key, "")
        if raw == "" or raw is None:
            out[key] = default
            continue
        if key == "admin_password":
            out[key] = _decrypt_password(raw)
            continue
        if isinstance(default, bool):
            out[key] = str(raw).lower() in ("1", "true", "yes", "on")
        elif isinstance(default, int):
            try:
                out[key] = int(raw)
            except ValueError:
                out[key] = default
        elif isinstance(default, dict):
            try:
                out[key] = json.loads(raw)
            except (ValueError, TypeError):
                out[key] = default
        else:
            out[key] = raw
    return out


def public_defaults() -> dict[str, Any]:
    """给前端/API 的默认值：密码只回 ``has_admin_password``，绝不明文回显。"""
    out = {k: v for k, v in defaults().items() if k != "admin_password"}
    out["has_admin_password"] = bool(defaults().get("admin_password"))
    return out


def save_defaults(data: dict[str, Any]) -> dict[str, Any]:
    """保存全局默认值（只认已知键）；返回脱密前的公开视图。"""
    for key in _DEFAULTS:
        if key not in data or data[key] is None:
            continue
        value = data[key]
        if key == "admin_password":
            value = _encrypt_password(str(value))
        elif isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        storage.set_setting(SET_PREFIX + key, str(value))
    return public_defaults()


def _encrypt_password(password: str) -> str:
    """root 密码落 settings 前加密（与 BMC 密码同一套 XOR+base64）。"""
    if not password:
        return ""
    try:
        from .. import crypto
        return crypto.encrypt(password)
    except Exception:  # noqa: BLE001 - 加密不可用时退回明文，至少功能不坏
        return password


def _decrypt_password(token: str) -> str:
    if not token:
        return ""
    try:
        from .. import crypto
        return crypto.decrypt(token)
    except Exception:  # noqa: BLE001
        return token


def resolve_os_id(value: Any) -> str:
    """把档案里的 os_id 解析成 catalog 的 OS id。

    接受三种写法：
    - catalog id 本身（``rocky-9`` / ``ubuntu-22.04``）；
    - ``pxe_isos`` 的自增 id（数字）→ 按 ISO 的 family/version 猜；
    - 发行版名（``centos`` / ``ubuntu``）→ 取该家族最新版本。
    """
    from ..catalog.os_images import OS_CATALOG, get_os
    text = str(value or "").strip()
    if not text:
        return ""
    if get_os(text):
        return text
    if text.isdigit():
        rec = storage.get_pxe_iso(int(text))
        if rec is not None:
            guessed = _guess_catalog_os(rec)
            if guessed:
                return guessed
    low = text.lower()
    candidates = [o for o in OS_CATALOG if o.get("family") == low or o.get("id", "").startswith(low)]
    if candidates:
        # 取版本号最大的一个（新版本优先）
        return candidates[-1]["id"]
    return ""


def _guess_catalog_os(rec: dict[str, Any]) -> str:
    """按 ISO 目录条目的 family/version 猜 catalog id。"""
    from ..catalog.os_images import OS_CATALOG
    family = (rec.get("os_family") or "").lower()
    version = (rec.get("version") or rec.get("os_variant") or "").lower()
    for entry in OS_CATALOG:
        eid = entry.get("id", "")
        if not eid.startswith(family):
            continue
        if version and version.split(".")[0] in eid:
            return eid
    for entry in OS_CATALOG:
        if entry.get("id", "").startswith(family):
            return entry["id"]
    return ""


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _plan_for_row(row: dict[str, Any]) -> Optional[dict[str, Any]]:
    """按档案的 ``os_id`` 选一条装机方案；没有可用方案返回 None。

    返回 None 时调用方继续用全局默认值——没建方案的现场行为不变。
    """
    from . import install_plans
    os_type, version = install_plans.os_type_from_os_id(row.get("os_id") or "")
    if not os_type:
        return None
    return install_plans.resolve(os_type, version)


@dataclass
class MachineProfile:
    """一台机器的装机上下文：档案 + 全局默认值合并后的渲染入参。"""

    serial_number: str
    hostname: str = ""
    os_id: str = ""
    admin_password: str = ""
    username: str = ""
    timezone: str = "Asia/Shanghai"
    dhcp: bool = False
    mg_ip: str = ""
    mg_mask: str = ""
    mg_gw: str = ""
    dns: str = ""
    mg_nic_mac: str = ""
    # 本次引导实际使用的网卡 MAC（由 DHCP 观测按来源 IP 反查）。
    # 档案里的 mg_nic_mac 是"管理网卡"，多网卡服务器上引导网卡未必是它，
    # 所以单独一个字段，render() 时优先用它匹配网卡。
    boot_mac: str = ""
    ipmi_ip: str = ""
    ipmi_mask: str = ""
    ipmi_gw: str = ""
    ipmi_channel: int = 0
    partition_method: str = "automatic"
    partition_custom: str = ""
    partition_plan: dict[str, Any] = field(default_factory=dict)
    extra_params: dict[str, Any] = field(default_factory=dict)
    raid_spec: dict[str, Any] = field(default_factory=dict)
    plan_network: dict[str, Any] = field(default_factory=dict)
    plan_id: int = 0
    plan_name: str = ""
    bmc_network_enabled: bool = True
    bmc_set_bootdev: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    # ---------- 构造 ----------

    @classmethod
    def from_machine(cls, row: dict[str, Any],
                     overrides: Optional[dict[str, Any]] = None) -> "MachineProfile":
        """从 ``pxe_machines`` 行构造；overrides 为单次任务级的方案覆盖。

        先按机器的 ``os_id`` 选一条**装机方案**（``install_plans.resolve``），
        选到就用方案里的分区 / root 密码 / 用户 / 时区 / DNS / 网络覆盖全局默认值；
        选不到时 ``cfg`` 就是全局默认值，行为与引入方案前完全一致。
        """
        row = row or {}
        cfg = defaults()
        plan_network: dict[str, Any] = {}
        plan_raid: dict[str, Any] = {}
        plan_id = 0
        plan_name = ""
        plan = _plan_for_row(row)
        if plan:
            from . import install_plans
            os_type, version = install_plans.os_type_from_os_id(row.get("os_id") or "")
            cfg = install_plans.effective(os_type, version)
            plan_network = cfg.get("plan_network") or {}
            plan_raid = cfg.get("plan_raid_spec") or {}
            plan_id = int(cfg.get("plan_id") or 0)
            plan_name = str(cfg.get("plan_name") or "")
        net = row.get("network") if isinstance(row.get("network"), dict) else {}
        raid = row.get("raid_spec") if isinstance(row.get("raid_spec"), dict) else {}
        ov = overrides or {}

        def pick(key: str, *alt_keys: str, default: Any = "") -> Any:
            """按 任务覆盖 → 机器 network → 档案行 的顺序取值。

            ``alt_keys`` 是同义字段名（如档案里写 ``ip`` 而模板要 ``mg_ip``），
            不是默认值——早期版本把它们当默认值用，结果掩码/网关被渲染成
            字面量 "mask"/"gateway"。
            """
            for k in (key, *alt_keys):
                for src in (ov, net, row):
                    if isinstance(src, dict) and src.get(k) not in (None, ""):
                        return src[k]
            return default

        mg_ip = pick("mg_ip", "ip") or ""
        dhcp = not bool(mg_ip)
        profile = cls(
            serial_number=str(row.get("serial_number") or ""),
            hostname=str(pick("hostname") or row.get("device_label") or ""),
            os_id=resolve_os_id(pick("os_id")),
            admin_password=str(ov.get("admin_password") or cfg["admin_password"]),
            username=str(ov.get("username") or cfg["username"] or ""),
            timezone=str(ov.get("timezone") or cfg["timezone"]),
            dhcp=bool(ov.get("dhcp", dhcp)),
            mg_ip=mg_ip,
            mg_mask=str(pick("mg_mask", "mask", "netmask", default="255.255.255.0")),
            mg_gw=str(pick("mg_gw", "gateway", "gw")),
            dns=str(pick("dns", "dns1", "nameserver", "dnsserver") or cfg["dns"]),
            mg_nic_mac=str(row.get("mg_nic_mac") or ""),
            ipmi_ip=str(pick("ipmi_ip", "bmc_ip")),
            ipmi_mask=str(pick("ipmi_mask", "bmc_mask")),
            ipmi_gw=str(pick("ipmi_gw", "bmc_gw")),
            ipmi_channel=_as_int(pick("ipmi_channel", "bmc_channel")),
            partition_method=str(ov.get("partition_method") or cfg["partition_method"]),
            partition_custom=str(ov.get("partition_custom") or cfg["partition_custom"]),
            partition_plan=dict(ov.get("partition_plan") or cfg["partition_plan"] or {}),
            extra_params=dict(ov.get("extra_params") or cfg["extra_params"] or {}),
            raid_spec=dict(ov.get("raid_spec") or raid or plan_raid or {}),
            plan_network=dict(plan_network),
            plan_id=plan_id,
            plan_name=plan_name,
            bmc_network_enabled=bool(ov.get("bmc_network_enabled",
                                            cfg["bmc_network_enabled"])),
            bmc_set_bootdev=bool(ov.get("bmc_set_bootdev", cfg["bmc_set_bootdev"])),
            raw=row,
        )
        return profile

    # ---------- 派生 ----------

    @property
    def os_info(self) -> dict[str, Any]:
        from ..catalog.os_images import get_os
        return get_os(self.os_id) or {}

    @property
    def install_method(self) -> str:
        return self.os_info.get("install_method") or ""

    @property
    def answer_filename(self) -> str:
        """应答文件在客户端眼里的名字（iPXE/grub 里引用）。"""
        return {
            "kickstart": "ks.cfg",
            "preseed": "preseed.cfg",
            "autoinstall": "user-data",
            "autoyast": "autoinst.xml",
            "autounattend": "autounattend.xml",
        }.get(self.install_method, "ks.cfg")

    def network(self) -> dict[str, Any]:
        """业务网配置。优先级：档案静态 IP > 装机方案的网络 > DHCP。"""
        if self.dhcp or not self.mg_ip:
            net = self.plan_network or {}
            if net and not net.get("dhcp", True) and net.get("ip"):
                return {
                    "dhcp": False,
                    "ip": str(net.get("ip") or ""),
                    "mask": str(net.get("mask") or self.mg_mask or "255.255.255.0"),
                    "gateway": str(net.get("gateway") or self.mg_gw or ""),
                    "dns1": str(net.get("dns") or self.dns or "114.114.114.114"),
                }
            return {"dhcp": True}
        return {
            "dhcp": False,
            "ip": self.mg_ip,
            "mask": self.mg_mask,
            "gateway": self.mg_gw,
            "dns1": self.dns or "114.114.114.114",
        }

    def partition(self) -> dict[str, Any]:
        """转成 unattended.generate_unattended_config 的 partition 入参。

        优先级：结构化分区表（前端「分区定义」保存的 partition_plan）>
        kickstart 自定义指令串 > 自动分区。结构化方案带 version/disks/partitions，
        由 xibmc/partition.py 按目标 OS 渲染成各自语法。
        """
        if self.partition_plan and self.partition_plan.get("partitions"):
            plan = dict(self.partition_plan)
            plan["method"] = "structured"
            return plan
        if self.partition_method == "custom" and self.partition_custom:
            return {"method": "custom", "custom": self.partition_custom}
        return {"method": "automatic"}

    def bmc_network_plan(self) -> Any:
        """带外网络方案；档案没填 ipmi_* 时是 enabled=False 的空方案。"""
        from . import bmcnet
        return bmcnet.BmcNetworkPlan.from_machine(self.raw, {
            "bmc_network_enabled": self.bmc_network_enabled,
            "bmc_set_bootdev": self.bmc_set_bootdev,
        })

    def boot_parameter(self, answer_url: str) -> str:
        """该机器在内核命令行上需要的应答文件参数。"""
        method = self.install_method
        if method == "kickstart":
            return f"inst.ks={answer_url} inst.ks.sendmac inst.ks.sendsn"
        if method == "preseed":
            return f"auto=true priority=critical url={answer_url}"
        if method == "autoinstall":
            return f"autoinstall ds=nocloud-net;s={answer_url}/"
        if method == "autoyast":
            return f"autoyast={answer_url}"
        return ""

    # ---------- 渲染 ----------

    def render(self, base_url: str, target_ip: str = "",
               pre_script: str = "", post_script: str = "",
               persist: bool = False) -> dict[str, Any]:
        """渲染应答文件。

        Args:
            base_url: 对客户端可见的 x_ibmc 根地址（如 http://10.1.0.2:8787）
            target_ip: 目标机器 IP，用于挑选同网段的本机地址
            pre_script: kickstart %pre 片段（RAID 等，Phase C 提供）；
                        留空时若档案里配了 raid_spec 会自动生成
            post_script: kickstart %post 片段（装机完成回调）
            persist: 是否把文件落盘到 data/unattended（默认否，见模块 docstring）
            boot_mac: 引导网卡 MAC。autoinstall 用它匹配网卡——服务器普遍
                      4 网卡起步，按 ``name: "e*"`` 通配会把静态地址同时配到
                      所有网卡，第二块开始就地址冲突，subiquity 直接中断装机。
        """
        if not self.os_id:
            raise ValueError(f"机器 {self.serial_number} 未指定可识别的操作系统（os_id）")
        result = unattended.generate_unattended_config(
            os_id=self.os_id,
            hostname=self.hostname or self.serial_number,
            admin_password=self.admin_password,
            network=self.network(),
            partition=self.partition(),
            timezone=self.timezone,
            extra_params=self.extra_params,
            target_ip=target_ip,
            persist=persist,
            username=self.username,
            mac=self.boot_mac or "",
        )
        content = result.get("config_content") or ""
        pre_parts: list[str] = []
        if pre_script.strip():
            pre_parts.append(pre_script.strip())
        elif self.raid_spec:
            # 档案里配了 RAID 方案 → 自动生成 %pre（工具包从 /pxe/soft/ 下载）
            from . import raid
            plan = raid.RaidPlan.from_dict(self.raid_spec)
            if plan.enabled:
                pre_parts.append(raid.render_pre_script(
                    plan, soft_base_url=f"{base_url.rstrip('/')}/pxe/soft").strip())
        # 带外网络：与 RAID 合成同一个 %pre 段，避免出现两个 %pre（kickstart 允许
        # 但排查时分不清日志归属）。RAID 与带外互不依赖，顺序无所谓。
        bmc_plan = self.bmc_network_plan()
        if bmc_plan.enabled and bmc_plan.is_complete():
            from . import bmcnet
            pre_parts.append(bmcnet.render_pre_script(
                bmc_plan,
                soft_base_url=f"{base_url.rstrip('/')}/pxe/soft",
                os_family=(self.os_info or {}).get("family", ""),
            ).strip())
        pre_script = "\n\n".join(p for p in pre_parts if p)

        if self.install_method == "kickstart":
            content = _inject_kickstart(content, pre_script, post_script)
            result["config_content"] = content
        elif self.install_method == "preseed" and pre_script:
            content = _inject_preseed_early(content, pre_script)
            result["config_content"] = content
        elif self.install_method == "autoinstall" and pre_script:
            content = _inject_autoinstall_early(content, pre_script)
            result["config_content"] = content
        result["serial_number"] = self.serial_number
        result["os_id"] = self.os_id
        result["answer_filename"] = self.answer_filename
        return result

    def summary(self) -> dict[str, Any]:
        """看板/调试用的机器装机摘要（不含密码）。"""
        return {
            "serial_number": self.serial_number,
            "hostname": self.hostname,
            "os_id": self.os_id,
            "os_name": self.os_info.get("name", ""),
            "install_method": self.install_method,
            "dhcp": self.dhcp,
            "mg_ip": self.mg_ip,
            "mg_mask": self.mg_mask,
            "mg_gw": self.mg_gw,
            "mg_nic_mac": self.mg_nic_mac,
            "raid_spec": self.raid_spec,
            "plan_id": self.plan_id,
            "plan_name": self.plan_name,
            "bmc_network": self.bmc_network_plan().summary(),
            "boot_parameter": self.boot_parameter("<answer-url>"),
        }


# ============================ 应答文件注入 ============================

def _inject_kickstart(content: str, pre_script: str, post_script: str) -> str:
    """把 %pre / %post 片段注入 kickstart。

    %pre 插在 ``%packages`` 之前（kickstart 要求脚本段在 packages 之前），
    %post 直接追加在末尾（允许多个 %post 段）。
    """
    out = content
    if pre_script.strip():
        block = _script_section("pre", pre_script)
        marker = "\n%packages"
        idx = out.find(marker)
        if idx >= 0:
            out = out[:idx] + "\n" + block + out[idx:]
        else:
            out = block + "\n" + out
    if post_script.strip():
        out = out.rstrip("\n") + "\n\n" + _script_section("post", post_script)
    return out


def _script_section(kind: str, script: str) -> str:
    body = script.rstrip("\n")
    return f"%{kind} --log=/root/ks-{kind}-xibmc.log\n{body}\n%end"


def _inject_preseed_early(content: str, script: str) -> str:
    """Debian preseed：用 preseed/early_command 在分区前执行。"""
    line = f"d-i preseed/early_command string {script.strip()}"
    if "preseed/early_command" in content:
        return content
    return content.rstrip("\n") + "\n\n# x_ibmc: RAID / 前置准备\n" + line + "\n"


def _inject_autoinstall_early(content: str, script: str) -> str:
    """Ubuntu autoinstall（cloud-init）：注入 early-commands。"""
    if "early-commands" in content:
        return content
    lines = script.strip().splitlines()
    body = "\n".join("    " + ln for ln in lines)
    block = "early-commands:\n" + body + "\n"
    return content.rstrip("\n") + "\n\n# x_ibmc: RAID / 前置准备\n" + block


# ============================ 单例 ============================

_shared: Optional[MachineProfile] = None


def profile_for(serial: str, overrides: Optional[dict[str, Any]] = None
                ) -> Optional[MachineProfile]:
    """按序列号取档案并构造渲染上下文；档案不存在返回 None。"""
    row = storage.get_pxe_machine(serial)
    if row is None:
        return None
    from . import machines
    enriched = machines.registry()._enrich(dict(row))
    return MachineProfile.from_machine(enriched or row, overrides)
