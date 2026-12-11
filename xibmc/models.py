"""数据模型（Pydantic v2）。API 出入参与内部实体统一在这里定义。"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Vendor(str, Enum):
    mock = "mock"          # 内置模拟器，免真机自测
    generic = "generic"    # 通用 Redfish
    huawei = "huawei"      # 华为 iBMC
    inspur = "inspur"      # 浪潮 ISBMC
    xfusion = "xfusion"    # 超聚变 iBMC
    lenovo = "lenovo"      # Lenovo XClarity Controller
    h3c = "h3c"            # H3C HDM
    dell = "dell"          # Dell iDRAC
    ipmi = "ipmi"          # IPMI 2.0 兜底


class PowerAction(str, Enum):
    on = "on"
    off = "off"
    reset = "reset"
    cycle = "cycle"
    nmi = "nmi"


class BootDevice(str, Enum):
    pxe = "pxe"
    cd = "cd"
    hdd = "hdd"
    none = "none"


class ScanMode(str, Enum):
    cidr = "cidr"      # 按网段（如 192.168.0.0/24）
    range = "range"    # 按地址范围（如 192.168.0.10 - 192.168.0.50）


# ----------------------------- 请求体 -----------------------------

class BmcIn(BaseModel):
    name: str
    host: str
    vendor: Vendor = Vendor.mock
    username: str = ""
    password: str = ""
    port: Optional[int] = None
    tags: list[str] = Field(default_factory=list)


class PowerRequest(BaseModel):
    action: PowerAction


class BootRequest(BaseModel):
    device: BootDevice = BootDevice.pxe
    once: bool = True


class MediaRequest(BaseModel):
    iso_url: str
    eject: bool = False


class RaidSpec(BaseModel):
    """建卷规格。

    华为/超聚变走 Oem.Huawei 结构（Drives 用数字 DriveID），其余厂商走标准 Redfish。
    可选字段留空表示「交给固件默认值」，不下发该键。
    """
    controller: str
    level: str
    drives: list[str] = Field(default_factory=list)
    name: str = ""
    # ---- 以下为可选高级参数（华为/超聚变支持，其余厂商多数忽略）----
    strip_size_kb: Optional[int] = None          # 条带大小，华为限 16KB~1MB
    capacity_gb: Optional[float] = None          # 卷容量（GB），留空则用满全部成员盘
    read_cache_policy: Optional[str] = None      # NoReadAhead / ReadAhead
    write_cache_policy: Optional[str] = None     # WriteThrough / WriteBackWithBBU / WriteBack
    cache_policy: Optional[str] = None           # CachedIO / DirectIO
    access_policy: Optional[str] = None          # ReadWrite / ReadOnly / Blocked
    init_type: Optional[str] = None              # UnInit / QuickInit / FullInit / ...
    span_number: Optional[int] = None            # RAID10/50/60 的 Span 数（2~8）


class RaidRequest(BaseModel):
    spec: RaidSpec


class VolumeUpdateSpec(BaseModel):
    """修改已有阵列的属性。至少给一项，否则接口会拒绝（无可修改字段）。

    注意：不支持改 RAID 级别——华为/超聚变 Redfish 未暴露在线迁移接口，
    只能删除重建；适配层会显式拦截并说明原因。
    """
    volume_path: str
    name: Optional[str] = None
    strip_size_kb: Optional[int] = None
    capacity_gb: Optional[float] = None          # 仅可增大，收缩会被拒绝
    read_cache_policy: Optional[str] = None
    write_cache_policy: Optional[str] = None
    cache_policy: Optional[str] = None
    access_policy: Optional[str] = None
    drive_cache_policy: Optional[str] = None     # Unchanged / Enabled / Disabled
    boot_enable: Optional[bool] = None


class VolumeDeleteRequest(BaseModel):
    """删除阵列。破坏性操作：confirm 必须等于阵列名称，数据不可恢复。"""
    volume_path: str
    confirm: str = ""


class VolumeInitRequest(BaseModel):
    """初始化阵列。破坏性操作：confirm 必须等于阵列名称，数据被覆盖。"""
    volume_path: str
    init_type: str = "QuickInit"
    confirm: str = ""


class DriveHotspareRequest(BaseModel):
    """设置/取消热备盘。dedicated 需给 volume_paths 指定所属阵列。"""
    drive_path: str
    hotspare_type: str = "global"                # none / global / dedicated
    volume_paths: list[str] = Field(default_factory=list)


class DriveLedRequest(BaseModel):
    """点亮/熄灭硬盘定位灯（现场找盘用）。"""
    drive_path: str
    blinking: bool = True


class ControllerUpdateSpec(BaseModel):
    """修改 RAID 卡属性。至少给一项。

    JBOD 使能会改变直通盘的呈现方式，开启前确认不会干扰既有阵列。
    """
    storage_path: str
    jbod_state: Optional[str] = None             # Enabled / Disabled
    copyback_state: Optional[str] = None
    smart_copyback_state: Optional[str] = None
    maintain_pd_fail_history: Optional[str] = None
    consistency_check_enabled: Optional[str] = None
    consistency_check_period_hours: Optional[int] = None


class ProvisionRequest(BaseModel):
    os_id: str
    iso_name: Optional[str] = None          # 从 ISO 目录中选择的镜像文件名
    iso_url: Optional[str] = None           # 或直接给可访问 URL
    iso_path: Optional[str] = None          # 本地 ISO 文件路径（用于本地文件挂载）
    hostname: Optional[str] = None
    network: Optional[dict] = None
    auto_cleanup: bool = False              # 安装完成后是否自动清理（卸载ISO、恢复硬盘启动）
    cleanup_delay: int = 1800               # 清理延迟时间（秒），默认30分钟
    boot_method: str = "cd"                 # 引导方式: cd (虚拟光驱) 或 pxe (网络引导)
    admin_password: Optional[str] = None  # 管理员密码（用于无人值守安装）；留空则用系统级默认密码
    partition: Optional[dict] = None        # 分区配置
    timezone: str = "Asia/Shanghai"         # 时区
    extra_params: Optional[dict] = None     # 额外参数（传递给无人值守配置生成器）


class DiscoveryRequest(BaseModel):
    mode: ScanMode = ScanMode.cidr
    cidr: Optional[str] = None              # mode=cidr 时使用
    start: Optional[str] = None             # mode=range 时使用
    end: Optional[str] = None               # mode=range 时使用
    vendor: str = "huawei"                  # 决定使用哪套厂商默认端口扫描
    model: Optional[str] = None             # 机型 key（记录参考，可选）
    timeout: float = 1.0
    # 指纹无法确定厂商（generic）时，用各厂商默认凭据登录后补充识别真实厂商
    resolve_vendor: bool = True


# ----------------------------- 响应体 -----------------------------

class BmcOut(BaseModel):
    id: str
    name: str
    host: str
    vendor: str
    username: str
    port: Optional[int] = None
    tags: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    created_at: str
    last_seen: Optional[str] = None


class ServerState(BaseModel):
    power_state: str = "unknown"
    model: Optional[str] = None
    manufacturer: Optional[str] = None
    serial: Optional[str] = None
    bios_version: Optional[str] = None
    bmc_version: Optional[str] = None
    # 以下为硬件信息补全字段（老固件取不到时为 None，不影响原有字段）
    hostname: Optional[str] = None            # ComputerSystem.HostName
    uuid: Optional[str] = None                # ComputerSystem.UUID
    part_number: Optional[str] = None         # System.PartNumber / SKU
    total_memory_gb: Optional[float] = None   # MemorySummary.TotalSystemMemoryGiB
    processor_count: Optional[int] = None     # ProcessorSummary.Count
    product_name: Optional[str] = None
    asset_tag: Optional[str] = None
    product_location: Optional[str] = None
    board_id: Optional[str] = None
    mainboard_vendor: Optional[str] = None
    mainboard_model: Optional[str] = None
    mainboard_name: Optional[str] = None
    cpld_version: Optional[str] = None
    psu_version: Optional[str] = None
    bmc_oem_version: Optional[str] = None
    mainboard_serial: Optional[str] = None
    mainboard_part_number: Optional[str] = None
    pcb_version: Optional[str] = None
    mainboard_manufacture_date: Optional[str] = None
    ibmc_main_uboot: Optional[str] = None
    ibmc_backup_uboot: Optional[str] = None
    raw: dict = Field(default_factory=dict)


class ModelMatch(BaseModel):
    """机型匹配结果：state.model → 机型库条目。"""

    matched: bool = False
    key: Optional[str] = None
    name: Optional[str] = None
    vendor: Optional[str] = None
    detail: Optional[dict] = None           # 命中的机型库完整条目


class IdentifyResult(BaseModel):
    bmc_id: str
    state: ServerState
    model_match: ModelMatch = ModelMatch()
    inventory: Optional[dict] = None         # 实机库存（CPU/内存/硬盘/RAID 卡/网卡）


class TaskOut(BaseModel):
    id: str
    kind: str
    status: str
    targets: list[str] = Field(default_factory=list)
    params: dict = Field(default_factory=dict)
    message: str = ""
    progress: int = 0
    result: Optional[dict] = None
    created_at: str
    updated_at: str


class ThreeStageInstallRequest(BaseModel):
    """三阶段安装请求：PXE 预启动环境 + RAID 配置 + 无人值守安装"""
    bmc_ids: list[str]
    hostname: str
    os_id: str
    
    # 预启动环境配置
    pe_iso_name: str = "linux_pe.iso"
    pe_kernel: str = "vmlinuz"
    pe_initrd: str = "initrd.img"
    pe_append: str = "root=live:CDLABEL=LINUX_PE"
    pe_timeout: int = 600  # 预启动环境执行超时时间（秒）
    
    # RAID 配置
    raid_config: dict = {
        "level": "5",
        "drives": ["0:0", "0:1", "0:2"],
        "volume_name": "RAID_Volume",
        "jbod_mode": False,
    }
    wait_for_raid_init: bool = True
    
    # 操作系统安装配置
    iso_name: Optional[str] = None
    iso_url: Optional[str] = None
    iso_path: Optional[str] = None
    admin_password: Optional[str] = None  # 留空则用「默认密码」页配置的系统级密码
    network: Optional[dict] = None
    partition: Optional[dict] = None
    timezone: str = "Asia/Shanghai"
    extra_params: Optional[dict] = None
    
    # 安装后清理
    auto_cleanup: bool = False
    cleanup_delay: int = 1800


# --------------------------- 资产库（镜像/驱动/工具） ---------------------------

class AssetIn(BaseModel):
    kind: Literal["image", "driver", "tool"]
    name: str
    path: str = ""
    meta: dict = Field(default_factory=dict)


class AssetOut(BaseModel):
    id: str
    kind: str
    name: str
    path: str = ""
    meta: dict = Field(default_factory=dict)
    created_at: str
