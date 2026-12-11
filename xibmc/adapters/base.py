"""统一带外操作抽象接口。

所有厂商适配器实现同一套语义，上层（编排层/API）只依赖本接口。
差异（资源路径、属性名、枚举值）全部下沉到子类。
"""

from __future__ import annotations

from abc import ABC
from typing import Any

# 能力（Capability）标识
C_INFO = "info"                  # 资产/状态采集
C_INVENTORY = "inventory"        # 库存明细（CPU/内存/硬盘/RAID 卡/网卡）
C_POWER = "power"                # 电源
C_BOOT = "boot"                  # 一次性/持久启动设备
C_MEDIA = "virtual_media"        # 虚拟媒体（挂 ISO）
C_BIOS = "bios"                  # BIOS 配置
C_BOOT_ORDER = "boot_order"      # BIOS 引导顺序
C_RAID = "raid"                  # RAID 配置（带外）
C_FIRMWARE = "firmware"          # 固件升级
C_KVM = "kvm"                    # 远程控制台
C_SCREENSHOT = "screenshot"      # 控制台截图


class NotSupported(Exception):
    """能力不支持时抛出；上层据此走降级路径或提示人工介入。"""

    def __init__(self, feature: str, hint: str = ""):
        self.feature = feature
        self.hint = hint
        super().__init__(f"{feature} 不支持" + (f"：{hint}" if hint else ""))


class ConfirmRequired(Exception):
    """破坏性操作缺少二次确认时抛出（删除阵列 / 初始化阵列）。

    与 NotSupported 分开：前者是「你没确认，我不做」（HTTP 400），
    后者是「这机型做不了」（HTTP 501）。混淆会让用户误以为设备不支持。
    """

    def __init__(self, action: str, hint: str = ""):
        self.action = action
        self.hint = hint
        super().__init__(f"{action} 需要二次确认" + (f"：{hint}" if hint else ""))


class NoVolumesResource(NotSupported):
    """RAID 卡未暴露 Volumes 资源（老卡 / HBA 直通卡）时抛出。

    单独成类是为了让厂商适配器只针对「硬件真做不了」追加降级建议，
    而参数校验类错误（阵列名超长、条带非法、缺 DriveID）能原样透出——
    否则用户会看到「老卡不支持带外建卷」这种与真实原因无关的误导提示。
    """


class BmcAdapter(ABC):
    vendor: str = "base"
    capabilities: tuple[str, ...] = ()

    def __init__(self, record: dict[str, Any], password: str = ""):
        self.record = record
        self.password = password
        self.host: str = record["host"]
        self.port: int | None = record.get("port")
        self.username: str = record.get("username", "")

    def supports(self, feature: str) -> bool:
        return feature in self.capabilities

    # 生命周期
    async def __aenter__(self) -> "BmcAdapter":
        await self.connect()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def connect(self) -> None:
        """建立会话（Redfish 为无状态 Basic Auth，可留空）。"""

    async def close(self) -> None:
        """释放资源。"""

    # 能力方法
    async def get_info(self) -> dict[str, Any]:
        raise NotSupported(C_INFO)

    async def get_inventory(self) -> dict[str, Any]:
        """采集库存明细：CPU / 内存 / 硬盘 / RAID 卡 / 网卡。"""
        raise NotSupported(C_INVENTORY)

    async def get_power(self) -> str:
        raise NotSupported(C_POWER)

    async def set_power(self, action: str) -> None:
        raise NotSupported(C_POWER)

    async def set_boot(self, device: str, once: bool = True) -> None:
        raise NotSupported(C_BOOT)

    async def mount_media(
        self,
        iso_url: str,
        transfer_protocol: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        """挂载 ISO 到虚拟光驱。

        transfer_protocol / username / password 对应 Redfish InsertMedia 的
        TransferProtocolType / UserName / Password 字段（访问镜像 URI 所需）。
        transfer_protocol 缺省时由 iso_url 的 scheme 推断。
        """
        raise NotSupported(C_MEDIA)

    async def unmount_media(self) -> None:
        raise NotSupported(C_MEDIA)

    async def list_storage(self) -> list[dict[str, Any]]:
        raise NotSupported(C_RAID)

    async def list_drives(self) -> list[dict[str, Any]]:
        """枚举物理硬盘详情（容量/介质/型号/序列号/健康/热备角色/固件状态）。"""
        raise NotSupported(C_RAID)

    async def list_volumes(self) -> list[dict[str, Any]]:
        """枚举 RAID 阵列详情（级别/容量/条带/缓存策略/状态/成员盘）。"""
        raise NotSupported(C_RAID)

    async def create_raid(self, spec: Any) -> None:
        raise NotSupported(C_RAID)

    async def update_volume(self, spec: Any) -> None:
        """修改阵列属性（名称 / 读写缓存策略 / IO 策略 / 在线扩容）。"""
        raise NotSupported(C_RAID)

    async def delete_volume(self, volume_path: str, confirm: str = "") -> None:
        """删除阵列。破坏性操作，需 confirm 校验，数据不可恢复。"""
        raise NotSupported(C_RAID)

    async def initialize_volume(self, volume_path: str, init_type: str, confirm: str = "") -> None:
        """初始化阵列。破坏性操作，需 confirm 校验，数据被覆盖。"""
        raise NotSupported(C_RAID)

    async def set_drive_hotspare(self, drive_path: str, hotspare_type: str,
                                 volume_paths: list[str] | None = None) -> None:
        """设置/取消热备盘：None / Global / Dedicated。"""
        raise NotSupported(C_RAID)

    async def set_drive_led(self, drive_path: str, blinking: bool) -> None:
        """点亮/熄灭硬盘定位灯，用于现场找盘。"""
        raise NotSupported(C_RAID)

    async def update_controller(self, storage_path: str, spec: Any) -> None:
        """修改 RAID 卡属性（JBOD 模式 / CopyBack / 一致性检查周期）。"""
        raise NotSupported(C_RAID)

    async def update_firmware(self, url: str) -> None:
        raise NotSupported(C_FIRMWARE)

    async def get_bios(self) -> dict[str, Any]:
        """读取 BIOS 当前属性（Attributes 字典）。"""
        raise NotSupported(C_BIOS)

    async def set_bios(self, attributes: dict[str, Any]) -> None:
        """批量设置 BIOS 属性（写入后通常需重启生效）。"""
        raise NotSupported(C_BIOS)

    async def get_console_url(self) -> str:
        """返回远程控制台（KVM / Web 控制台）入口 URL。"""
        raise NotSupported(C_KVM)

    async def get_boot_order(self) -> list[str]:
        """读取 BIOS 引导顺序，返回设备名列表（按优先级）。"""
        raise NotSupported(C_BOOT_ORDER)

    async def set_boot_order(self, order: list[str]) -> None:
        """设置 BIOS 引导顺序，order 为设备名列表（按优先级）。"""
        raise NotSupported(C_BOOT_ORDER)

    async def get_screenshot(self) -> dict[str, Any]:
        """抓取远程控制台画面截图。

        返回 {"format": "png"|"jpeg", "data": base64 字符串} 或 URL。
        """
        raise NotSupported(C_SCREENSHOT)
