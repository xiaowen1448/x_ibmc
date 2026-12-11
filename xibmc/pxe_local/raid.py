"""RAID 自动化：带外 Redfish 规格 + kickstart ``%pre`` 脚本生成。

对应实施方案 Phase C。两条路径，同一份规格：

1. **带外（推荐）**：``to_adapter_spec()`` 把规格转成 ``models.RaidSpec``，
   由 BMC 适配器（Redfish / 华为 OEM / 浪潮老固件）在装机**前**建好阵列。
   不依赖任何 CLI 工具，也不占安装时间；要求 BMC 可达且适配器支持
   （``registry.capabilities_for(vendor)`` 含 ``raid``）。
2. **%pre CLI（兜底）**：``render_pre_script()`` 生成 kickstart ``%pre`` 片段，
   在安装程序跑分区之前用 storcli / perccli / arcconf / megacli / hpssacli 建阵列。
   工具包由本服务托管在 ``/pxe/soft/``（前端「安装源 → 文件上传」），
   ``%pre`` 里缺失时自动 wget 下来——对应 Installer README 里
   「不改 ISO 就 wget cli 包」的做法。

规格字段同时服务两条路径，因此前端只有一份「RAID 方案」要填。

与 Installer 的差异（它的坑我们避开）：
- Installer 把控制器 id、lan channel、网卡名、DNS、root 密码全硬编码在 ks 模板里；
  这里全部来自机器档案或方案参数。
- Installer 的磁盘探测段是交互式的（多盘时 ``read -p``），无人值守会卡死；
  这里严格非交互，每一步都打日志（kickstart.md 的经验：ks 下载到 /tmp 随机名，
  ``if/fi`` 不闭合会卡住）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional

log = logging.getLogger("xibmc.pxe_local.raid")

# 支持的 CLI 工具（auto = 按 PATH 顺序自动挑选第一个可用的）
TOOLS = ("auto", "storcli", "perccli", "arcconf", "megacli", "hpssacli")

# RAID 级别 → 最少成员盘
_MIN_DRIVES = {
    "raid0": 1, "raid1": 2, "raid1e": 3, "raid5": 3, "raid6": 4,
    "raid10": 4, "raid50": 6, "raid60": 8,
}

# 各级别对应的 CLI type= 值（storcli/perccli/megacli 用 RAID0/RAID1...）
_CLI_TYPE = {"raid0": "RAID0", "raid1": "RAID1", "raid1e": "RAID1E", "raid5": "RAID5",
             "raid6": "RAID6", "raid10": "RAID10", "raid50": "RAID50", "raid60": "RAID60"}

# CLI 可执行文件名 → soft 目录里的文件名（多数一致，megacli 习惯叫 megacli64）
_BINARY_NAMES = {
    "storcli": "storcli64",
    "perccli": "perccli64",
    "arcconf": "arcconf",
    "megacli": "megacli",
    "hpssacli": "hpssacli",
}


@dataclass
class RaidPlan:
    """一份 RAID 方案（带外与 %pre 共用）。"""

    level: str = "raid1"
    drives: list[str] = field(default_factory=list)   # storcli 风格 ["0:0","0:1"]
    controller: str = ""                              # 带外控制器 id；CLI 默认自动探测
    tool: str = "auto"
    volume_name: str = "RAID_Volume"
    hotspare: str = ""                                # 热备盘（可选）
    init: bool = True
    write_cache: str = ""                             # WB / WT（CLI 侧；带外走 Redfish 策略）
    span_number: int = 0
    enabled: bool = True

    # ---------- 构造 / 序列化 ----------

    @classmethod
    def from_dict(cls, data: Any) -> "RaidPlan":
        """容错解析：接受 dict / None / JSON 字符串 / 已是 RaidPlan。"""
        if isinstance(data, RaidPlan):
            return data
        if isinstance(data, str):
            import json
            try:
                data = json.loads(data)
            except (ValueError, TypeError):
                data = {}
        data = data or {}
        drives = data.get("drives") or []
        if isinstance(drives, str):
            drives = [d.strip() for d in re.split(r"[,\s;]+", drives) if d.strip()]
        try:
            span = int(data.get("span_number") or 0)
        except (TypeError, ValueError):
            span = 0
        return cls(
            level=str(data.get("level") or "raid1").strip().lower().replace("raid", "raid", 1),
            drives=[str(d).strip() for d in drives if str(d).strip()],
            controller=str(data.get("controller") or "").strip(),
            tool=str(data.get("tool") or "auto").strip().lower(),
            volume_name=str(data.get("volume_name") or "RAID_Volume").strip() or "RAID_Volume",
            hotspare=str(data.get("hotspare") or "").strip(),
            init=bool(data.get("init", True)),
            write_cache=str(data.get("write_cache") or "").strip().upper(),
            span_number=span,
            enabled=bool(data.get("enabled", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level, "drives": self.drives, "controller": self.controller,
            "tool": self.tool, "volume_name": self.volume_name, "hotspare": self.hotspare,
            "init": self.init, "write_cache": self.write_cache,
            "span_number": self.span_number, "enabled": self.enabled,
        }

    # ---------- 校验 ----------

    def normalize_level(self) -> str:
        """把 raid5 / RAID5 / 5 统一成 raid5。"""
        raw = re.sub(r"[^0-9a-z]", "", str(self.level or "").lower())
        if not raw:
            return ""
        if not raw.startswith("raid"):
            raw = "raid" + raw
        return raw if raw in _MIN_DRIVES else ""

    def validate(self) -> list[str]:
        """返回错误列表；空列表表示可用于装机。"""
        errors: list[str] = []
        level = self.normalize_level()
        if not level:
            errors.append(f"不支持的 RAID 级别: {self.level}"
                          f"（可选 {'/'.join(_MIN_DRIVES)}）")
            return errors
        need = _MIN_DRIVES[level]
        if len(self.drives) < need:
            errors.append(f"{level} 至少需要 {need} 块成员盘，当前 {len(self.drives)} 块")
        for d in self.drives:
            if not re.fullmatch(r"\d+:\d+", d):
                errors.append(f"盘位格式应为 控制器:盘位（如 0:0），收到 {d}")
        if self.hotspare and not re.fullmatch(r"\d+:\d+", self.hotspare):
            errors.append(f"热备盘格式应为 控制器:盘位（如 0:0），收到 {self.hotspare}")
        if self.tool not in TOOLS:
            errors.append(f"未知 RAID 工具: {self.tool}（可选 {'/'.join(TOOLS)}）")
        if self.write_cache and self.write_cache not in ("WB", "WT"):
            errors.append("write_cache 只能是 WB 或 WT")
        if self.span_number and level in ("raid10", "raid50", "raid60"):
            if not 2 <= self.span_number <= 8:
                errors.append("RAID10/50/60 的 span_number 只能是 2~8")
        return errors

    # ---------- 带外 ----------

    def to_adapter_spec(self) -> Any:
        """转成适配器的 ``models.RaidSpec``（走 Redfish 建卷）。"""
        from ..models import RaidSpec
        errors = self.validate()
        if errors:
            raise ValueError("；".join(errors))
        level = self.normalize_level()
        drives = list(self.drives)
        if self.hotspare and self.hotspare not in drives:
            drives.append(self.hotspare)
        return RaidSpec(
            controller=self.controller or "",
            level=level,
            drives=drives,
            name=self.volume_name[:15],
            write_cache_policy=("WriteBackWithBBU" if self.write_cache == "WB"
                                else "WriteThrough" if self.write_cache == "WT" else None),
            init_type=("QuickInit" if self.init else None),
            span_number=self.span_number or None,
        )

    def summary(self) -> dict[str, Any]:
        level = self.normalize_level() or self.level
        return {"level": level, "drives": self.drives, "tool": self.tool,
                "volume_name": self.volume_name, "hotspare": self.hotspare,
                "controller": self.controller, "enabled": self.enabled}


# ============================ %pre 脚本生成 ============================

def _shell_single_quote(value: str) -> str:
    return "'" + str(value or "").replace("'", "'\\''") + "'"


def _tool_download_block(tool: str, soft_base_url: str) -> str:
    """CLI 缺失时从 /pxe/soft/ 下载（Installer 的做法）。"""
    if not soft_base_url:
        return ""
    binary = _BINARY_NAMES.get(tool, tool)
    return f"""
# 工具不在 PATH 里则从 x_ibmc 的 soft 目录取（上传到「安装源 → 文件上传」）
if ! command -v ${{CLI}} >/dev/null 2>&1; then
    mkdir -p /usr/local/bin
    if wget -q -O /usr/local/bin/{binary} "{soft_base_url.rstrip('/')}/{binary}"; then
        chmod +x /usr/local/bin/{binary}
        export PATH=$PATH:/usr/local/bin
        log "已从 {soft_base_url.rstrip('/')} 下载 {binary}"
    else
        log "错误: 找不到 {tool}，且下载失败（{soft_base_url.rstrip('/')}/{binary}）"
        exit 1
    fi
fi
"""


def _pick_tool_block() -> str:
    """tool=auto 时按顺序挑第一个可用的 CLI。"""
    order = " ".join(_BINARY_NAMES[t] for t in TOOLS if t != "auto")
    return f"""
# 自动挑选可用的 RAID CLI（storcli → perccli → arcconf → megacli → hpssacli）
pick_cli() {{
    for c in {order}; do
        if command -v "$c" >/dev/null 2>&1; then echo "$c"; return 0; fi
    done
    return 1
}}
CLI=$(pick_cli) || {{ log "错误: 未找到任何 RAID CLI（storcli/perccli/arcconf/megacli/hpssacli）"; exit 1; }}
log "使用 RAID CLI: $CLI"
case "$CLI" in
    storcli*|perccli*) FAMILY=broadcom ;;
    arcconf)          FAMILY=adaptec ;;
    megacli*)         FAMILY=megaraid ;;
    hpssacli)         FAMILY=hp ;;
    *)                FAMILY=unknown ;;
esac
log "阵列卡家族: $FAMILY"
"""


def _controller_block(family_var: str = "$FAMILY") -> str:
    """自动探测控制器 id（不同 CLI 的展示格式不同）。"""
    return """
# 探测控制器 id
detect_controller() {
    case "$1" in
        broadcom)
            # storcli/perccli: "c0" / "c1"
            $CLI show 2>/dev/null | grep -E '^c[0-9]+' | head -1 | awk '{print $1}'
            ;;
        adaptec)
            # arcconf: "Controller 1"
            $CLI getconfig 2>/dev/null | grep -E '^Controller [0-9]+' | head -1 | awk '{print $2}'
            ;;
        megaraid)
            # megacli 用 -aN，N 通常是 0
            echo 0
            ;;
        hp)
            # hpssacli: "Slot 0"
            $CLI controller all show 2>/dev/null | grep -E 'Slot [0-9]+' | head -1 | awk '{print $2}'
            ;;
    esac
}
CTRL=$(detect_controller "$FAMILY")
if [ -z "$CTRL" ]; then
    log "错误: 未探测到 RAID 控制器"
    exit 1
fi
log "控制器: $CTRL"
"""


def _has_existing_block() -> str:
    """幂等：已有逻辑卷就跳过，避免重复执行把盘清掉（重装场景常见）。"""
    return """
# 幂等检查：已有逻辑卷则直接跳过（重复执行不会清盘）
has_logical() {
    case "$FAMILY" in
        broadcom)
            $CLI /c$CTRL /vall show 2>/dev/null | grep -qE '^c[0-9]+/v[0-9]+'
            ;;
        adaptec)
            ! $CLI getconfig $CTRL ld 2>/dev/null | grep -qw 'No logical'
            ;;
        megaraid)
            $CLI -LDInfo -Lall -a$CTRL 2>/dev/null | grep -q 'Virtual Drive'
            ;;
        hp)
            $CLI controller slot=$CTRL ld all show 2>/dev/null | grep -q 'logicaldrive'
            ;;
        *)
            return 1
            ;;
    esac
}
if has_logical; then
    log "已存在逻辑卷，跳过 RAID 创建（如需重建请先删除阵列）"
    exit 0
fi
"""


def _create_block(plan: RaidPlan) -> str:
    """按家族生成建卷命令。"""
    level = plan.normalize_level()
    vd_type = _CLI_TYPE.get(level, "RAID1")
    drives = ",".join(plan.drives)
    hotspare = plan.hotspare
    cache = plan.write_cache
    name = plan.volume_name

    # ---- broadcom（storcli / perccli）----
    broadcom = [f'log "创建 {vd_type}（成员 {drives}）..."']
    args = [f'$CLI /c$CTRL add vd type={vd_type} drives={drives}']
    if hotspare:
        args.append(f'PDperArray=1')
        broadcom.append(f'$CLI /c$CTRL add pdtype=hotspares drives={hotspare} || log "热备盘设置失败（继续）"')
    if cache == "WB":
        args.append("wb")
    elif cache == "WT":
        args.append("wt")
    args.append(f'name={name}')
    broadcom.append("if ! " + " ".join(args) + "; then")
    broadcom.append('    log "错误: 创建阵列失败"')
    broadcom.append("    exit 1")
    broadcom.append("fi")
    if plan.init:
        broadcom.append('log "启动后台初始化..."')
        broadcom.append('$CLI /c$CTRL /vall start init || log "初始化启动失败（不影响使用，继续）"')

    # ---- adaptec（arcconf）----
    adaptec = [f'log "创建 {vd_type}（成员 {drives}）..."']
    # arcconf 的级别写法是 RAID5/RAID10 等；盘位用空格分隔
    a_args = [f'$CLI create $CTRL logicaldrive {vd_type} max 1 {drives.replace(",", " ")}']
    if cache == "WB":
        a_args.append("WT WB")
    elif cache == "WT":
        a_args.append("WT")
    if hotspare:
        a_args.append(f'raw {hotspare}')
    a_args.append("noprompt")
    adaptec.append("if ! " + " ".join(a_args) + "; then")
    adaptec.append('    log "错误: 创建阵列失败"')
    adaptec.append("    exit 1")
    adaptec.append("fi")

    # ---- LSI megacli ----
    mega = [f'log "创建 {vd_type}（成员 {drives}）..."']
    encl = ";".join(sorted({d.split(":")[0] for d in plan.drives}))
    slots = ",".join(d.split(":")[1] for d in plan.drives)
    m_args = [f'$CLI -CfgLDAdd -{vd_type.replace("RAID", "R")}',
              f'[{encl}:{slots}]', '-a$CTRL']
    if cache == "WB":
        m_args.append("WB")
    elif cache == "WT":
        m_args.append("WT")
    if plan.init:
        m_args.append("Force")
    mega.append("if ! " + " ".join(m_args) + "; then")
    mega.append('    log "错误: 创建阵列失败"')
    mega.append("    exit 1")
    mega.append("fi")

    # ---- HPE hpssacli ----
    hp = [f'log "创建 {vd_type}（成员 {drives}）..."']
    ports = " ".join(d.split(":")[1] for d in plan.drives)
    hp.append(f'if ! $CLI controller slot=$CTRL create type=ld raidset={vd_type} '
              f'drives={ports}; then')
    hp.append('    log "错误: 创建阵列失败"')
    hp.append("    exit 1")
    hp.append("fi")

    return f"""
case "$FAMILY" in
    broadcom)
{chr(10).join("        " + ln for ln in broadcom)}
        ;;
    adaptec)
{chr(10).join("        " + ln for ln in adaptec)}
        ;;
    megaraid)
{chr(10).join("        " + ln for ln in mega)}
        ;;
    hp)
{chr(10).join("        " + ln for ln in hp)}
        ;;
    *)
        log "错误: 未知阵列卡家族 $FAMILY，无法自动建 RAID"
        exit 1
        ;;
esac

# 让内核重新扫描，确保安装程序能看到新盘
log "重新扫描 SCSI 总线..."
for h in /sys/class/scsi_host/host*; do
    echo "- - -" > "$h/scan" 2>/dev/null || true
done
sleep 3

log "RAID 创建完成，当前块设备："
lsblk 2>/dev/null | tee -a "$LOG_FILE" || ls /dev/sd* 2>/dev/null || true

touch /tmp/raid_config_done
exit 0
"""


def render_pre_script(plan: Any, soft_base_url: str = "",
                      tool_override: str = "") -> str:
    """生成 kickstart ``%pre`` 片段（bash，非交互）。

    Args:
        plan: ``RaidPlan`` / dict
        soft_base_url: RAID CLI 工具包的下载基地址（通常是 ``http://<本机>:8787/pxe/soft``）
        tool_override: 临时指定 CLI（auto/storcli/perccli/arcconf/megacli/hpssacli）
    """
    plan = RaidPlan.from_dict(plan)
    if not plan.enabled:
        return ""
    errors = plan.validate()
    if errors:
        # 方案不合法时不要让 %pre 静默失败——显式报错并中止，比装到一半才发现好
        body = "\n".join(f'echo "[x_ibmc] RAID 方案无效: {e}"' for e in errors)
        return (f'log() {{ echo "[x_ibmc] $1"; }}\n{body}\n'
                'echo "[x_ibmc] 请修正机器档案里的 raid_spec 后重试"\nexit 1')

    if tool_override:
        plan.tool = tool_override

    header = f"""# x_ibmc 自动 RAID（{plan.normalize_level()}，成员 {",".join(plan.drives)}）
# 由 xibmc/pxe_local/raid.py 生成；非交互，每步打日志便于排查
set -u
LOG_FILE=/var/log/xibmc-raid.log
log() {{ echo "[x_ibmc-raid $(date '+%H:%M:%S')] $1" | tee -a "$LOG_FILE"; }}

log "=========================================="
log "开始 RAID 配置：{plan.normalize_level()} / {",".join(plan.drives)}"
log "=========================================="
"""

    tool_block = ""
    if plan.tool == "auto":
        tool_block = _pick_tool_block()
    else:
        binary = _BINARY_NAMES.get(plan.tool, plan.tool)
        tool_block = f"""
CLI={_shell_single_quote(binary)}
FAMILY={_shell_single_quote({"storcli": "broadcom", "perccli": "broadcom",
                             "arcconf": "adaptec", "megacli": "megaraid",
                             "hpssacli": "hp"}.get(plan.tool, "unknown"))}
log "使用 RAID CLI: $CLI（{plan.tool}）"
"""
        tool_block += _tool_download_block(plan.tool, soft_base_url)
    if plan.tool == "auto" and soft_base_url:
        # auto 模式无法预知要下载哪个包，这里给一句提示
        tool_block += ('\nlog "提示: 若上面的 CLI 都找不到，请把对应工具包上传到 '
                       f'{soft_base_url.rstrip("/")}"\n')

    body = (header + tool_block + _controller_block() + _has_existing_block()
            + _create_block(plan))
    return body


# ============================ 单例 ============================

_shared: Optional[RaidPlan] = None


def plan_from_machine(row: dict[str, Any]) -> Optional[RaidPlan]:
    """从机器档案行取 RAID 方案；未配置或 disabled 返回 None。

    同时接受 enriched 行的 ``raid_spec``（dict）和 storage 原始行的
    ``raid_spec_json``（JSON 字符串）——调用方常常直接拿 ``get_pxe_machine()``
    的原始行，只认前者会让带外建 RAID  silently 跳过。
    """
    if not isinstance(row, dict):
        return None
    spec = row.get("raid_spec")
    if not isinstance(spec, dict):
        raw = row.get("raid_spec_json") or ""
        if raw:
            import json
            try:
                spec = json.loads(raw)
            except (ValueError, TypeError):
                spec = {}
    if not isinstance(spec, dict) or not spec:
        return None
    plan = RaidPlan.from_dict(spec)
    return plan if plan.enabled else None
