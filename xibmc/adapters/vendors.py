"""三厂商差异适配：华为 iBMC / 浪潮 ISBMC / 超聚变 iBMC。

均继承通用 RedfishAdapter，只声明能力集合与差异点。
新增厂商时参考本文件：声明 vendor / capabilities / note，并覆写差异方法。
"""

from __future__ import annotations

from typing import Any

from .base import (
    C_BIOS,
    C_BOOT,
    C_BOOT_ORDER,
    C_FIRMWARE,
    C_INFO,
    C_INVENTORY,
    C_KVM,
    C_MEDIA,
    C_POWER,
    C_RAID,
    C_SCREENSHOT,
    ConfirmRequired,
    NoVolumesResource,
    NotSupported,
)
from .redfish import (
    AuthError,
    RedfishAdapter,
    _brief,
    build_insert_media_payload,
    infer_transfer_protocol,
    split_iso_url,
)

_COMMON = (C_INFO, C_INVENTORY, C_POWER, C_BOOT, C_MEDIA, C_BIOS, C_BOOT_ORDER,
           C_FIRMWARE, C_RAID, C_KVM, C_SCREENSHOT)


# 华为 iBMC 支持的阵列级别（含标准 Redfish 之外的 ADM / Triple / 1E）
_HUAWEI_RAID_LEVELS = (
    "RAID0", "RAID1", "RAID5", "RAID6", "RAID10", "RAID50", "RAID60", "RAID1E",
    "RAID1(ADM)", "RAID10(ADM)", "RAID1Triple", "RAID10Triple",
)

# 华为阵列名限制：≤15 字节 ASCII（官方文档 EDOC1000126991/18dc5bdf）
_HUAWEI_NAME_MAX_BYTES = 15

# 初始化类型（Volume.Initialize 的 Type 取值）
_HUAWEI_INIT_TYPES = ("UnInit", "QuickInit", "FullInit", "RPI", "OPO", "Front", "Background")

# 缓存策略合法取值，用于在下发前拦截错误输入（避免固件报模糊的 400）
_HUAWEI_READ_POLICIES = ("NoReadAhead", "ReadAhead")
_HUAWEI_WRITE_POLICIES = ("WriteThrough", "WriteBackWithBBU", "WriteBack")
_HUAWEI_CACHE_POLICIES = ("CachedIO", "DirectIO")
_HUAWEI_ACCESS_POLICIES = ("ReadWrite", "ReadOnly", "Blocked")

# 需要 SpanNumber 的级别（官方：RAID10/50/60 时取值 2~8）
_HUAWEI_SPAN_LEVELS = ("RAID10", "RAID50", "RAID60", "RAID10(ADM)", "RAID10Triple")


class HuaweiOemStorageMixin:
    """华为 / 超聚变 iBMC 的 OEM 存储扩展（Redfish + Oem.Huawei）。

    超聚变由华为服务器业务拆分而来，iBMC 固件同源，Redfish OEM 命名空间
    **仍是 `Oem.Huawei`**（不是 `Oem.xFusion`），资源路径与字段名完全一致，
    因此两家共用本 mixin，差异只体现在各自的错误提示文案上。

    与标准 Redfish 的关键差异（依据华为官方接口文档 EDOC1000126991）：
    1. **建卷的 Drives 用数字 DriveID**，取自 `Oem.Huawei.DriveID`，
       不是标准写法的 `[{"@odata.id": ...}]`——这是本项目此前对华为/超聚变
       建卷必然失败、只能靠 storcli 降级的根本原因。
    2. **RAID 级别放 `Oem.Huawei.VolumeRaidLevel`**，不是顶层 `RAIDType`。
    3. **阵列名在 `Oem.Huawei.VolumeName`**，不是顶层 `Name`。
    4. **缓存策略 / 状态 / 级别在 `Oem.Huawei` 下**，顶层同名字段多为空。
    5. **物理盘挂在 Chassis 下**（`Chassis/{id}/Drives/{id}`），
       Storage 的 `Drives[]` 只给链接，需再逐个 GET。
    6. **写操作需 `If-Match`**（ETag），建卷/删除/初始化返回 202 + Task，需轮询。
    7. **热备盘通过 PATCH Drive 的 `HotspareType`**，不存在 SetHotSpare 这类 Action；
       局部热备额外要 `Oem.Huawei.SpareforLogicalDrives`。
    8. **RAID 级别无法在线迁移**（如 RAID1→RAID5），官方未暴露对应字段/Action，
       只能删除重建；`CapacityBytes` 也只能扩容不能收缩。

    ⚠️ 本 mixin 的华为/超聚变分支**尚未在真机验证**（当前环境中只有浪潮设备），
    字段名与取值均来自官方文档。真机首次使用时请先只跑「读取」类操作核对字段映射。
    """

    #: OEM 命名空间，超聚变子类可覆写（实测两家均为 Huawei）
    oem_namespace: str = "Huawei"

    def _oem(self, doc: dict[str, Any]) -> dict[str, Any]:
        """取出文档里的厂商 OEM 子字典，缺失时返回空字典。"""
        oem = (doc or {}).get("Oem") or {}
        val = oem.get(self.oem_namespace)
        return val if isinstance(val, dict) else {}

    # ------------------------- 级别 / 名称归一化 -------------------------
    @staticmethod
    def _normalize_level(level: Any) -> str:
        """归一化 RAID 级别，支持华为特有的 ADM / Triple / 1E。

        标准层只认 RAID0/1/5/6/10/50/60，会把 "1(ADM)"、"10Triple" 判为非法，
        而这些正是华为卡上常用的高可靠级别，故在此放宽。
        """
        raw = str(level or "").strip()
        if not raw:
            return ""
        upper = raw.upper().replace(" ", "")
        if not upper.startswith("RAID"):
            upper = "RAID" + upper
        for candidate in _HUAWEI_RAID_LEVELS:
            if candidate.upper() == upper:
                return candidate
        return ""

    @staticmethod
    def _check_volume_name(name: str) -> str:
        """校验阵列名：≤15 字节 ASCII。超限时给出明确原因而非让固件报模糊错误。"""
        name = (name or "").strip()
        if not name:
            return ""
        encoded = name.encode("ascii", errors="ignore")
        if len(encoded) != len(name.encode("utf-8", errors="ignore")):
            raise NotSupported(C_RAID, f"阵列名只能用 ASCII 字符，收到 {name!r}")
        if len(encoded) > _HUAWEI_NAME_MAX_BYTES:
            raise NotSupported(
                C_RAID,
                f"阵列名最长 {_HUAWEI_NAME_MAX_BYTES} 字节（当前 {len(encoded)}），请缩短 {name!r}",
            )
        return name

    @staticmethod
    def _check_choice(field: str, value: Any, allowed: tuple[str, ...]) -> str:
        """校验枚举取值，空值表示「不修改」。"""
        if value in (None, ""):
            return ""
        text = str(value).strip()
        for candidate in allowed:
            if candidate.lower() == text.lower():
                return candidate
        raise NotSupported(C_RAID, f"{field} 只能是 {'/'.join(allowed)}，收到 {value!r}")

    # ------------------------- 字段映射（注入 OEM） -------------------------
    def _map_drive(self, doc: dict[str, Any], path: str) -> dict[str, Any]:
        """在标准字段之上补充华为 OEM 字段。

        drive_id（数字）是建卷时的必填引用，务必取出；
        firmware_status 决定该盘当前能否用于建卷（UnconfiguredGood 才可占用）。
        """
        item = super()._map_drive(doc, path)
        oem = self._oem(doc)
        related = oem.get("RelatedArrayInfo") or {}
        item.update({
            "drive_id": oem.get("DriveID"),
            "firmware_status": oem.get("FirmwareStatus"),
            "temperature_celsius": oem.get("TemperatureCelsius"),
            "slot_number": oem.get("SlotNumber"),
            "position": oem.get("Position"),
            "drive_type": oem.get("Type"),
            "power_state": oem.get("PowerState"),
            "powered_hours": oem.get("HoursOfPoweredUp"),
            "rebuild_state": oem.get("RebuildState"),
            "rebuild_progress": oem.get("RebuildProgress"),
            "patrol_state": oem.get("PatrolState"),
            "spare_for_volumes": [
                v.get("@odata.id") for v in (oem.get("SpareforLogicalDrives") or [])
                if isinstance(v, dict) and v.get("@odata.id")
            ] or None,
            "member_of_volume": related.get("Members") or None,
            "free_space_mib": related.get("FreeBlocksSpaceMib"),
        })
        return item

    def _map_volume(self, doc: dict[str, Any], path: str) -> dict[str, Any]:
        """在标准字段之上补充华为 OEM 字段（策略、状态、名称、Spans）。"""
        item = super()._map_volume(doc, path)
        oem = self._oem(doc)
        # 华为把真实值放在 OEM 下，顶层同名字段常为空，故 OEM 优先
        item["name"] = oem.get("VolumeName") or item.get("name")
        item["raid_type"] = oem.get("VolumeRaidLevel") or item.get("raid_type")
        item["state"] = oem.get("State") or item.get("state")
        item["read_cache_policy"] = (
            oem.get("CurrentReadPolicy") or oem.get("DefaultReadPolicy") or item.get("read_cache_policy")
        )
        item["write_cache_policy"] = (
            oem.get("CurrentWritePolicy") or oem.get("DefaultWritePolicy") or item.get("write_cache_policy")
        )
        item.update({
            "default_read_policy": oem.get("DefaultReadPolicy"),
            "default_write_policy": oem.get("DefaultWritePolicy"),
            "cache_policy": oem.get("CurrentCachePolicy") or oem.get("DefaultCachePolicy"),
            "access_policy": oem.get("AccessPolicy"),
            "boot_enable": oem.get("BootEnable"),
            "boot_priority": oem.get("BootPriority"),
            "os_drive_name": oem.get("OSDriveName"),
            "initialization_mode": oem.get("InitializationMode"),
            "acceleration_method": oem.get("AccelerationMethod"),
            "rebuild_state": oem.get("RebuildState"),
            "bgi_enable": oem.get("BGIEnable"),
            "drive_cache_policy": oem.get("DriveCachePolicy"),
            "spans": [
                {
                    "name": s.get("SpanName"),
                    "drives": [
                        (d.get("@odata.id") if isinstance(d, dict) else d)
                        for d in (s.get("Drives") or [])
                    ],
                }
                for s in (oem.get("Spans") or [])
                if isinstance(s, dict)
            ] or None,
        })
        return item

    def _map_controller(self, storage_doc: dict[str, Any],
                        controllers: list[dict[str, Any]]) -> dict[str, Any]:
        """在标准字段之上补充华为 RAID 卡 OEM 属性。

        注意：OEM 字段在 Storage 文档层（与 StorageControllers 同级），
        不在 StorageControllers[0] 内部，取值时别找错层级。
        """
        item = super()._map_controller(storage_doc, controllers)
        hw = self._oem(storage_doc)
        cc = hw.get("VolumeConsistencyCheckConfig") or {}
        item.update({
            "jbod_state": hw.get("JBODState"),
            "copyback_state": hw.get("CopyBackState"),
            "smart_copyback_state": hw.get("SmarterCopyBackState"),
            "memory_size_mib": hw.get("MemorySizeMiB"),
            "maintain_pd_fail_history": hw.get("MaintainPDFailHistory"),
            "consistency_check_enabled": cc.get("Enabled"),
            "consistency_check_period_hours": cc.get("PeriodOfHours"),
        })
        return item

    # ------------------------- 建卷：OEM payload -------------------------
    async def _collect_drive_ids(self, drives: list[dict[str, Any]]) -> list[int]:
        """把物理盘路径解析成华为要求的数字 DriveID 列表。

        必须先 GET 每块盘取 `Oem.Huawei.DriveID`：`list_storage()` 返回的
        drives 只有 path/id，不含该字段。任何一块盘取不到 ID 就直接报错——
        静默降级成 @odata.id 会让固件返回难以定位的 400。
        """
        ids: list[int] = []
        missing: list[str] = []
        for d in drives:
            path = d.get("path")
            if not path:
                continue
            try:
                doc = await self._get(path)
            except Exception as exc:  # noqa: BLE001
                missing.append(f"{path}（读取失败：{_brief(exc)}）")
                continue
            drive_id = self._oem(doc).get("DriveID")
            if isinstance(drive_id, int):
                ids.append(drive_id)
            elif str(drive_id or "").strip().isdigit():
                ids.append(int(str(drive_id).strip()))
            else:
                missing.append(f"{path}（无 Oem.{self.oem_namespace}.DriveID）")
        if missing:
            raise NotSupported(
                C_RAID,
                f"无法获取物理盘的数字 DriveID：{'；'.join(missing)}。"
                f"建卷必须用 Oem.{self.oem_namespace}.DriveID，"
                "请确认固件版本，或改用 LiveCD 环境执行 storcli 配置",
            )
        return ids

    async def _build_volume_payload(self, spec: Any, level: str, drives: list[dict[str, Any]],
                                    ctrl: dict[str, Any]) -> dict[str, Any]:
        """构造华为格式建卷 payload。

        官方结构：顶层只放可选的 CapacityBytes / OptimumIOSizeBytes，
        其余全部放进 Oem.Huawei（Drives 为数字 ID 数组）。
        """
        drive_ids = await self._collect_drive_ids(drives)
        if not drive_ids:
            raise NotSupported(C_RAID, "未匹配到可用物理盘")

        hw: dict[str, Any] = {
            "Drives": drive_ids,
            "VolumeRaidLevel": level,
        }
        name = self._check_volume_name(getattr(spec, "name", "") or "")
        if name:
            hw["VolumeName"] = name

        read_policy = self._check_choice(
            "读缓存策略", getattr(spec, "read_cache_policy", None), _HUAWEI_READ_POLICIES
        )
        if read_policy:
            hw["DefaultReadPolicy"] = read_policy
        write_policy = self._check_choice(
            "写缓存策略", getattr(spec, "write_cache_policy", None), _HUAWEI_WRITE_POLICIES
        )
        if write_policy:
            hw["DefaultWritePolicy"] = write_policy
        cache_policy = self._check_choice(
            "IO 缓存策略", getattr(spec, "cache_policy", None), _HUAWEI_CACHE_POLICIES
        )
        if cache_policy:
            hw["DefaultCachePolicy"] = cache_policy
        access_policy = self._check_choice(
            "访问策略", getattr(spec, "access_policy", None), _HUAWEI_ACCESS_POLICIES
        )
        if access_policy:
            hw["AccessPolicy"] = access_policy

        init_type = self._check_choice(
            "初始化方式", getattr(spec, "init_type", None), _HUAWEI_INIT_TYPES
        )
        if init_type:
            hw["InitializationMode"] = init_type

        span_number = getattr(spec, "span_number", None)
        if span_number:
            span_number = int(span_number)
            if level in _HUAWEI_SPAN_LEVELS:
                # 官方：RAID10/50/60 的 SpanNumber 取值 2~8
                if not 2 <= span_number <= 8:
                    raise NotSupported(C_RAID, f"{level} 的 SpanNumber 只能是 2~8，收到 {span_number}")
            elif span_number != 1:
                raise NotSupported(C_RAID, f"{level} 不支持多 Span，SpanNumber 只能是 1，收到 {span_number}")
            hw["SpanNumber"] = span_number
        elif level in _HUAWEI_SPAN_LEVELS:
            # 不显式给 SpanNumber 时按盘数推算：每组最少 2 盘
            hw["SpanNumber"] = max(2, min(8, len(drive_ids) // 2))

        payload: dict[str, Any] = {"Oem": {self.oem_namespace: hw}}

        strip = getattr(spec, "strip_size_kb", None)
        if strip:
            # 官方条带大小范围 16384~1048576 字节
            size_bytes = int(strip) * 1024
            if not 16384 <= size_bytes <= 1048576:
                raise NotSupported(
                    C_RAID,
                    f"条带大小只能是 16KB~1MB（当前 {strip}KB），华为 iBMC 不接受该取值",
                )
            payload["OptimumIOSizeBytes"] = size_bytes

        cap_gb = getattr(spec, "capacity_gb", None)
        if cap_gb:
            # 官方要求 1MB 整数倍
            payload["CapacityBytes"] = int(int(float(cap_gb) * 1024**3) // (1024**2) * (1024**2))
        return payload

    # ------------------------- 阵列修改：OEM patch -------------------------
    def _build_volume_patch(self, spec: Any, vol: dict[str, Any]) -> dict[str, Any]:
        """构造华为格式阵列修改 payload（策略字段在 Oem.Huawei 下）。"""
        patch: dict[str, Any] = {}
        hw: dict[str, Any] = {}

        name = self._check_volume_name(getattr(spec, "name", None) or "")
        if name:
            hw["VolumeName"] = name

        read_policy = self._check_choice(
            "读缓存策略", getattr(spec, "read_cache_policy", None), _HUAWEI_READ_POLICIES
        )
        if read_policy:
            hw["DefaultReadPolicy"] = read_policy
        write_policy = self._check_choice(
            "写缓存策略", getattr(spec, "write_cache_policy", None), _HUAWEI_WRITE_POLICIES
        )
        if write_policy:
            hw["DefaultWritePolicy"] = write_policy
        cache_policy = self._check_choice(
            "IO 缓存策略", getattr(spec, "cache_policy", None), _HUAWEI_CACHE_POLICIES
        )
        if cache_policy:
            hw["DefaultCachePolicy"] = cache_policy
        access_policy = self._check_choice(
            "访问策略", getattr(spec, "access_policy", None), _HUAWEI_ACCESS_POLICIES
        )
        if access_policy:
            hw["AccessPolicy"] = access_policy

        boot_enable = getattr(spec, "boot_enable", None)
        if boot_enable is not None:
            hw["BootEnable"] = bool(boot_enable)
        drive_cache_policy = getattr(spec, "drive_cache_policy", None)
        if drive_cache_policy:
            hw["DriveCachePolicy"] = self._check_choice(
                "物理盘缓存策略", drive_cache_policy, ("Unchanged", "Enabled", "Disabled")
            )

        strip = getattr(spec, "strip_size_kb", None)
        if strip:
            size_bytes = int(strip) * 1024
            if not 16384 <= size_bytes <= 1048576:
                raise NotSupported(C_RAID, f"条带大小只能是 16KB~1MB（当前 {strip}KB）")
            patch["OptimumIOSizeBytes"] = size_bytes

        cap_gb = getattr(spec, "capacity_gb", None)
        if cap_gb:
            new_bytes = int(float(cap_gb) * 1024**3)
            old_bytes = int((vol.get("capacity_gb") or 0) * 1024**3)
            if new_bytes <= old_bytes:
                raise NotSupported(
                    C_RAID,
                    f"容量只能增大：当前 {vol.get('capacity_gb')} GB，请求 {cap_gb} GB。"
                    "华为 iBMC 不支持在线收缩，收缩需删除阵列重建",
                )
            patch["CapacityBytes"] = new_bytes // (1024**2) * (1024**2)  # 1MB 对齐

        if hw:
            patch["Oem"] = {self.oem_namespace: hw}
        return patch

    async def update_volume(self, spec: Any) -> None:
        """修改阵列。华为额外拦截「改 RAID 级别」——官方不支持在线迁移。"""
        level = getattr(spec, "level", None)
        if level:
            current = None
            vol_path = getattr(spec, "volume_path", "") or getattr(spec, "path", "")
            if vol_path:
                try:
                    current = (await self._find_volume(vol_path)).get("raid_type")
                except Exception:  # noqa: BLE001
                    current = None
            wanted = self._normalize_level(level)
            if current and wanted and wanted != current:
                raise NotSupported(
                    C_RAID,
                    f"华为/超聚变不支持在线变更 RAID 级别（当前 {current} → 请求 {wanted}）。"
                    "官方 Redfish 未暴露迁移接口，需删除阵列后按新级别重建，"
                    "或用 LiveCD 环境执行 storcli 在线迁移。删除会永久销毁数据，请确认已备份。",
                )
        await super().update_volume(spec)

    async def initialize_volume(self, volume_path: str, init_type: str, confirm: str = "") -> None:
        """初始化阵列，校验华为支持的 Type 取值。"""
        kind = self._check_choice("初始化方式", init_type, _HUAWEI_INIT_TYPES)
        await super().initialize_volume(volume_path, kind or init_type, confirm)

    async def set_drive_hotspare(self, drive_path: str, hotspare_type: str,
                                 volume_paths: list[str] | None = None) -> None:
        """设置/取消热备盘。局部热备需额外带 SpareforLogicalDrives。"""
        target = self._check_choice(
            "热备类型", hotspare_type, ("None", "Global", "Dedicated", "Auto Replace")
        )
        if target in ("Dedicated", "Auto Replace") and not volume_paths:
            raise NotSupported(
                C_RAID,
                f"局部热备（{target}）必须指定所属阵列 volume_paths",
            )
        doc, etag = await self._get_with_etag(drive_path)
        payload: dict[str, Any] = {"HotspareType": target}
        if target in ("Dedicated", "Auto Replace"):
            payload["Oem"] = {
                self.oem_namespace: {
                    "SpareforLogicalDrives": [{"@odata.id": p} for p in volume_paths or []]
                }
            }
        resp = await self._patch_raw(drive_path, payload, headers={"If-Match": etag} if etag else None)
        await self._await_task(resp)

    # ------------------------- RAID 卡修改 -------------------------
    async def update_controller(self, storage_path: str, spec: Any) -> None:
        """修改 RAID 卡属性：JBOD / CopyBack / 一致性检查。

        字段均在 Oem.Huawei 下（Storage 文档层）。注意 JBOD 使能会影响
        直通盘的呈现方式，开启前请确认不会干扰既有阵列。
        """
        if not storage_path:
            raise NotSupported(C_RAID, "未指定 RAID 卡路径")
        hw: dict[str, Any] = {}

        for attr, field in (
            ("jbod_state", "JBODState"),
            ("copyback_state", "CopyBackState"),
            ("smart_copyback_state", "SmarterCopyBackState"),
            ("maintain_pd_fail_history", "MaintainPDFailHistory"),
        ):
            val = getattr(spec, attr, None)
            if val is not None:
                hw[field] = self._check_choice(field, val, ("Enabled", "Disabled"))

        cc_enabled = getattr(spec, "consistency_check_enabled", None)
        cc_period = getattr(spec, "consistency_check_period_hours", None)
        if cc_enabled is not None or cc_period:
            cc: dict[str, Any] = {}
            if cc_enabled is not None:
                cc["Enabled"] = self._check_choice(
                    "一致性检查开关", cc_enabled, ("Enabled", "Disabled")
                ) == "Enabled"
            if cc_period:
                cc["PeriodOfHours"] = int(cc_period)
            hw["VolumeConsistencyCheckConfig"] = cc

        if not hw:
            raise NotSupported(
                C_RAID,
                "没有需要修改的 RAID 卡属性（jbod_state / copyback_state / "
                "smart_copyback_state / consistency_check_* 至少给一项）",
            )
        _doc, etag = await self._get_with_etag(storage_path)
        payload = {"Oem": {self.oem_namespace: hw}}
        resp = await self._patch_raw(storage_path, payload,
                                     headers={"If-Match": etag} if etag else None)
        await self._await_task(resp)


class HuaweiAdapter(HuaweiOemStorageMixin, RedfishAdapter):
    """华为 iBMC 适配器。
    
    特殊处理：
    - 虚拟媒体支持检查（部分老机型不支持）
    - 异步操作处理（202 Accepted）
    - OEM 路径备选
    - 安装后自动清理
    """

    vendor = "huawei"
    capabilities = _COMMON
    note = "新 RAID 卡（SP/PM、MegaRAID 9xxx）可走 Redfish Storage；老卡如 LSI SAS3008 不支持带外 RAID"

    async def _virtual_media_path(self) -> str:
        """华为 iBMC 虚拟媒体路径发现（带 OEM 备选）。"""
        try:
            return await super()._virtual_media_path()
        except NotSupported:
            # 尝试华为 OEM 路径
            oem_paths = [
                "/redfish/v1/Managers/1/VirtualMedia/Cd",
                "/redfish/v1/Managers/1/Oem/Huawei/VirtualMedia/Cd",
            ]
            for path in oem_paths:
                try:
                    await self._get(path)
                    return path
                except Exception:
                    continue
            raise NotSupported(C_MEDIA, "华为 iBMC 未找到可用的虚拟媒体路径")

    async def mount_media(
        self,
        iso_url: str,
        transfer_protocol: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        """挂载 ISO（带状态检查和异步任务处理）。

        华为 iBMC 官方文档（EDOC1100462772/2574d662）规定 Image 必选，
        TransferProtocolType 需与镜像协议一致（NFS/CIFS/HTTPS），
        UserName/Password 用于访问该 URI；响应为 202 + Task 资源。
        """
        path = await self._virtual_media_path()

        # 检查是否已挂载
        try:
            media = await self._get(path)
            if media.get("Inserted"):
                # 先卸载
                await self.unmount_media()
        except Exception:
            pass  # 忽略检查失败

        # 挂载 ISO（_post_raw 会统一把 401/403、浪潮式 500+HTML 识别为 AuthError）
        payload = build_insert_media_payload(iso_url, transfer_protocol, username, password)
        resp = await self._post_raw(f"{path}/Actions/VirtualMedia.InsertMedia", payload)

        # 处理异步响应：先跟 Task 状态（失败时能拿到固件给出的原因），再确认 Inserted
        if resp.status_code == 202:
            task = self._json_body(resp)
            if task.get("@odata.id"):
                await self._wait_task(task, timeout=60)
            await self._wait_media_ready(path, timeout=30)

    async def _wait_media_ready(self, path: str, timeout: int = 30) -> None:
        """等待虚拟媒体挂载完成。"""
        import asyncio
        start = asyncio.get_event_loop().time()
        while asyncio.get_event_loop().time() - start < timeout:
            try:
                media = await self._get(path)
                if media.get("Inserted") and media.get("Image"):
                    return
            except Exception:
                pass
            await asyncio.sleep(1)
        raise NotSupported(C_MEDIA, f"虚拟媒体挂载超时（{timeout}秒）")

    async def create_raid(self, spec: Any) -> None:
        try:
            await super().create_raid(spec)
        except NoVolumesResource as exc:
            # 仅「硬件不暴露 Volumes」才追加降级建议；参数校验类错误原样透出，
            # 否则用户会看到与真实原因无关的「老卡不支持」提示
            raise NotSupported(
                C_RAID,
                "华为老卡（如 LSI SAS3008）不暴露 Redfish Volumes，无法带外建卷；"
                "新卡（SP186/SP196）走 Oem.Huawei 建卷。降级：LiveCD 进 Linux 微系统执行 storcli，"
                f"或开机 Ctrl+R 手工配置。（{exc.hint or '无 Volumes 资源'}）",
            ) from exc


class InspurAdapter(RedfishAdapter):
    """浪潮 ISBMC 适配器。

    兼容两类固件：
    - 新版本：标准 Redfish（VirtualMedia 资源可用）
    - 老版本（如 NF5280M5，BMC 4.27.x）：虚拟媒体在 Managers/<id>/Vmedia，
      集合 Members 返回字符串数组，主机下电时 Processors/Memory/Thermal/Power
      直接返回 HTTP 500，凭据错误时返回 500 + HTML 而非 401。
    """

    vendor = "inspur"
    capabilities = _COMMON
    note = (
        "兼容老版本 ISBMC（NF5280M5 等）：虚拟媒体走 Managers/Vmedia，"
        "主机下电时 CPU/内存/传感器不可读，槽位数量由 Chassis Oem.DeviceMaxNum 提供"
    )

    # 老固件 Vmedia 集合中用于挂载的成员名
    _VMEDIA_GENERAL_NAMES = ("General", "Instance")

    async def _vmedia_collection(self) -> str | None:
        """定位老固件的 Vmedia 集合路径（Managers/<id>/Vmedia）。"""
        candidates = []
        if self._manager_path:
            candidates.append(f"{self._manager_path}/Vmedia")
        candidates.append("/redfish/v1/Managers/1/Vmedia")
        for path in candidates:
            try:
                await self._get(path)
                return path
            except Exception:
                continue
        return None

    async def _vmedia_general_path(self) -> str | None:
        """定位 Vmedia/General（承载 mount_cd 与远端镜像地址字段）。"""
        coll = await self._vmedia_collection()
        if not coll:
            return None
        try:
            data = await self._get(coll)
        except Exception:
            return None
        for oid in self._member_ids(data):
            if any(name.lower() in oid.lower() for name in self._VMEDIA_GENERAL_NAMES):
                if "General" in oid:
                    return oid
        # 未匹配到 General 时退回首成员
        ids = self._member_ids(data)
        return ids[0] if ids else None

    @staticmethod
    def _split_iso_url(iso_url: str) -> tuple[str, str, str]:
        """把 ISO URL 拆成 (服务器地址, 源路径, 共享类型)，供老固件 Vmedia 使用。"""
        return split_iso_url(iso_url)

    async def mount_media(
        self,
        iso_url: str,
        transfer_protocol: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        """挂载 ISO。

        依次尝试：
        1. 老固件 Vmedia/General（PATCH mount_cd + 远端镜像地址）—— NF5280M5 实测形态
        2. 标准 Redfish VirtualMedia.InsertMedia
        3. 浪潮私有 /api/* 接口（更老固件）
        """
        assert self._client is not None, "adapter 未 connect"
        errors: list[str] = []

        # --- 方式 1：老固件 Vmedia/General ---
        general = await self._vmedia_general_path()
        if general:
            server, source_path, share_type = self._split_iso_url(iso_url)
            if transfer_protocol:
                share_type = transfer_protocol
            payload = {
                "mount_cd": 1,
                "cd_remote_server_address": server,
                "cd_remote_source_path": source_path,
                "cd_remote_share_type": share_type,
            }
            # 老固件需要访问镜像源的凭据时才下发（HTTP 匿名共享通常无需）
            if username:
                payload["cd_remote_user_name"] = username
            if password:
                payload["cd_remote_password"] = password
            try:
                await self._patch(general, payload)
                await self._wait_media_ready_inspur(general, timeout=25)
                return
            except AuthError:
                raise
            except Exception as exc:
                errors.append(f"Vmedia/General: {_brief(exc)}")

        # --- 方式 2：标准 Redfish VirtualMedia ---
        try:
            path = await self._virtual_media_path()
            payload = build_insert_media_payload(iso_url, transfer_protocol, username, password)
            resp = await self._post_raw(f"{path}/Actions/VirtualMedia.InsertMedia", payload)
            if resp.status_code == 202:
                task = self._json_body(resp)
                if task.get("@odata.id"):
                    await self._wait_task(task, timeout=60)
            return
        except NotSupported as exc:
            errors.append(f"VirtualMedia: {exc.hint or '未暴露资源'}")
        except AuthError:
            raise
        except Exception as exc:
            errors.append(f"VirtualMedia: {_brief(exc)}")

        # --- 方式 3：浪潮私有 /api 接口（更老固件） ---
        # 协议按镜像地址推断；本项目默认用 HTTP 提供 ISO（浪潮 NF5280M5 实测可用）
        proto = transfer_protocol or infer_transfer_protocol(iso_url)
        for path, payload in (
            ("/api/settings/vm_instance", {
                "Image": iso_url, "TransferProtocolType": proto, "WriteProtected": True,
            }),
            ("/api/VirtualMedia/CD/Actions/Insert", {
                "Image": iso_url, "MediaType": "CD", "TransferProtocol": proto,
            }),
        ):
            if username:
                payload["UserName"] = username
            if password:
                payload["Password"] = password
            try:
                resp = await self._client.post(path, json=payload)
                if resp.status_code in (200, 201, 202, 204):
                    await self._wait_media_ready_inspur(None, timeout=25)
                    return
                errors.append(f"{path}: HTTP {resp.status_code}")
            except Exception as exc:
                errors.append(f"{path}: {_brief(exc)}")

        raise NotSupported(
            C_MEDIA,
            "浪潮 ISBMC 虚拟媒体挂载失败，已尝试 Vmedia/General、标准 VirtualMedia 与私有 /api 接口。"
            f"细节：{'; '.join(errors) or '无'}",
        )

    async def unmount_media(self) -> None:
        """卸载 ISO：老固件写 mount_cd=0，标准固件走 EjectMedia，私有接口兜底。"""
        assert self._client is not None, "adapter 未 connect"

        general = await self._vmedia_general_path()
        if general:
            try:
                await self._patch(general, {"mount_cd": 0, "cd_remote_server_address": "",
                                            "cd_remote_source_path": ""})
                return
            except AuthError:
                raise
            except Exception:
                pass

        try:
            path = await self._virtual_media_path()
            try:
                await self._post(f"{path}/Actions/VirtualMedia.EjectMedia", {})
                return
            except Exception:
                await self._post(f"{path}/Actions/VirtualMedia.InsertMedia", {"Image": None})
                return
        except NotSupported:
            pass
        except AuthError:
            raise
        except Exception:
            pass

        for path, method in (
            ("/api/settings/vm_instance", "delete"),
            ("/api/VirtualMedia/CD/Actions/Eject", "post"),
        ):
            try:
                resp = (await self._client.delete(path) if method == "delete"
                        else await self._client.post(path, json={}))
                if resp.status_code in (200, 204):
                    return
            except Exception:
                continue
        # 全部失败但不抛异常：可能本就未挂载

    async def _wait_media_ready_inspur(self, general_path: str | None, timeout: int = 25) -> None:
        """等待浪潮虚拟媒体就绪；老固件读 Vmedia/General 的 mount_cd 字段。"""
        import asyncio

        loop = asyncio.get_event_loop()
        start = loop.time()
        while loop.time() - start < timeout:
            if general_path:
                try:
                    data = await self._get(general_path)
                    if data.get("mount_cd") or data.get("cd_remote_source_path"):
                        return
                except Exception:
                    pass
            try:
                resp = await self._client.get("/api/settings/vm_instance")
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("Image") and data.get("Inserted", True):
                        return
            except Exception:
                pass
            await asyncio.sleep(1)
        # 超时不抛异常：部分浪潮机型无法回读挂载状态

    async def get_inventory(self) -> dict[str, Any]:
        """采集库存；老固件主机下电时用 Chassis Oem.DeviceMaxNum 补充槽位数量。"""
        inv = await super().get_inventory()

        # 槽位数量回退（NF5280M5 下电时 CPU/内存明细为 500，但 Chassis Oem 可读）
        try:
            cid = await self._chassis_id()
            if cid:
                chassis = await self._get(cid)
                max_num = self._oem(chassis).get("DeviceMaxNum") or {}
                if max_num:
                    inv["slots"] = {
                        "cpu": max_num.get("CPUNum"),
                        "memory": max_num.get("MemoryNum"),
                        "disk": max_num.get("DiskNum"),
                        "pcie": max_num.get("PCIeNum"),
                        "psu": max_num.get("PowerSupplyNum"),
                        "fan": max_num.get("FanNum"),
                        "bbu": max_num.get("BackupBatteryUnitNum"),
                    }
                    # CPU 颗数在明细不可读时用槽位数兜底提示
                    if not (inv.get("cpu") or {}).get("count") and max_num.get("CPUNum"):
                        inv.setdefault("cpu", {})
                        inv["cpu"]["max_slots"] = max_num.get("CPUNum")
        except Exception:
            pass

        # 型号/序列号回退：老固件 System.Model 可用，但 BiosVersion 为 "NA"
        if inv.get("warnings"):
            inv["warnings"] = list(inv["warnings"])
        installed = [dimm for dimm in inv.get("dimms", []) if dimm.get("capacity_gb")]
        inv["memory"]["installed_dimm_count"] = len(installed)
        inv["memory"]["empty_dimm_count"] = len(inv.get("dimms", [])) - len(installed)
        if not inv.get("drives"):
            inv["warnings"].append(
                "浪潮 ISBMC 未通过 Redfish 返回硬盘成员；已读取机型槽位信息，"
                "仅凭槽位数无法判断各槽位硬盘型号与序列号"
            )
        return inv

    async def create_raid(self, spec: Any) -> None:
        try:
            await super().create_raid(spec)
        except NotSupported as exc:
            raise NotSupported(
                "raid",
                "浪潮部分机型 RAID 卡未暴露 Redfish Volumes（NF5280M5 老固件 Storages 成员"
                "在主机下电时返回 500），需按机型确认；"
                f"降级：LiveCD 执行 storcli 或开机 Ctrl+R 配置。（{exc.hint or '无 Volumes 资源'}）",
            ) from exc


class XfusionAdapter(HuaweiOemStorageMixin, RedfishAdapter):
    """超聚变 iBMC 适配器。
    
    特殊处理：
    - 虚拟媒体能力受限（部分机型）
    - 异步操作处理
    - 安装后自动清理
    """

    vendor = "xfusion"
    capabilities = _COMMON
    note = "Redfish 支持较完整；部分机型虚拟媒体能力受限"

    def _oem(self, doc: dict[str, Any]) -> dict[str, Any]:
        oem = (doc or {}).get("Oem") or {}
        value = oem.get("xFusion") or oem.get("Huawei")
        return value if isinstance(value, dict) else {}

    async def get_info(self) -> dict[str, Any]:
        info = await super().get_info()
        sys = await self._system_doc()
        oem = (sys.get("Oem") or {}).get("xFusion") or {}
        product = self._clean(oem.get("ProductName") or oem.get("ProductAlias"))
        if product:
            info["model"] = product
            info["product_name"] = product
        serial = self._clean(oem.get("SystemSerialNumber"))
        if not serial:
            try:
                chassis = await self._get(await self._chassis_id())
                mainboard = (chassis.get("Oem") or {}).get("xFusion", {}).get("Mainboard") or {}
                serial = self._clean(mainboard.get("SerialNumber"))
            except Exception:
                pass
        if serial:
            info["serial"] = serial
        return info

    async def _virtual_media_path(self) -> str:
        """超聚变 iBMC 虚拟媒体路径发现（带 OEM 备选）。"""
        try:
            return await super()._virtual_media_path()
        except NotSupported:
            # 尝试超聚变 OEM 路径
            oem_paths = [
                "/redfish/v1/Managers/1/VirtualMedia/Cd",
                "/redfish/v1/Managers/1/Oem/Xfusion/VirtualMedia/Cd",
            ]
            for path in oem_paths:
                try:
                    await self._get(path)
                    return path
                except Exception:
                    continue
            raise NotSupported(C_MEDIA, "超聚变 iBMC 未找到可用的虚拟媒体路径")

    async def mount_media(
        self,
        iso_url: str,
        transfer_protocol: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        """挂载 ISO（带状态检查和异步任务处理）。

        超聚变 iBMC 沿用华为同源固件，InsertMedia 同样返回 202 + Task；
        TransferProtocolType 需与镜像协议一致，UserName/Password 用于访问镜像源。
        """
        path = await self._virtual_media_path()

        # 检查是否已挂载
        try:
            media = await self._get(path)
            if media.get("Inserted"):
                await self.unmount_media()
        except Exception:
            pass

        # 挂载 ISO（_post_raw 会统一把 401/403 识别为 AuthError）
        payload = build_insert_media_payload(iso_url, transfer_protocol, username, password)
        resp = await self._post_raw(f"{path}/Actions/VirtualMedia.InsertMedia", payload)

        # 处理异步响应：先跟 Task 状态（能拿到固件拒绝原因），再确认 Inserted
        if resp.status_code == 202:
            task = self._json_body(resp)
            if task.get("@odata.id"):
                await self._wait_task(task, timeout=60)
            await self._wait_media_ready(path, timeout=30)

    async def _wait_media_ready(self, path: str, timeout: int = 30) -> None:
        """等待虚拟媒体挂载完成。"""
        import asyncio
        start = asyncio.get_event_loop().time()
        while asyncio.get_event_loop().time() - start < timeout:
            try:
                media = await self._get(path)
                if media.get("Inserted") and media.get("Image"):
                    return
            except Exception:
                pass
            await asyncio.sleep(1)
        raise NotSupported(C_MEDIA, f"虚拟媒体挂载超时（{timeout}秒）")

    async def create_raid(self, spec: Any) -> None:
        try:
            await super().create_raid(spec)
        except NoVolumesResource as exc:
            # 仅「硬件不暴露 Volumes」才追加降级建议；参数校验类错误原样透出
            raise NotSupported(
                C_RAID,
                "超聚变新卡（SR450C-M 等 MegaRAID）支持 Redfish 带外建卷；"
                "SAS3008 等 HBA 直通卡不暴露 Volumes，无法带外配置。"
                f"降级：LiveCD 执行 storcli 或开机 Ctrl+R。（{exc.hint or '无 Volumes 资源'}）",
            ) from exc
