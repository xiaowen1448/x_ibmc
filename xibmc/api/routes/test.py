"""厂商接口测试路由（不入库，直接用提供的凭据测试 iBMC 能力）。

凭据策略：请求中未显式提供账号密码时，按厂商使用「默认密码配置」中的凭据；
厂商未知（generic）时依次尝试各厂商默认凭据，解决老版本浪潮认证失败返回
HTTP 500 而非 401、无法预判正确凭据的问题。
"""

from __future__ import annotations

import io
from urllib.parse import quote
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ... import credentials, discovery, hardware as hardware_svc, pxe as pxe_svc, report as report_svc
from ...adapters.base import ConfirmRequired, NotSupported
from ...adapters.redfish import AuthError, _brief, infer_transfer_protocol
from ...registry import build

router = APIRouter(prefix="/test", tags=["test"])


class TestRequest(BaseModel):
    host: str
    vendor: str = "generic"
    username: str = ""
    password: str = ""
    port: int | None = None


class PowerRequest(TestRequest):
    action: str  # on / off / cycle / reset


class BootRequest(TestRequest):
    device: str  # pxe / cd / hdd / none


class BootOrderRequest(TestRequest):
    order: list[str]  # 引导顺序设备名列表


class MountIsoRequest(TestRequest):
    iso_url: str = ""
    iso_name: str | None = None  # 若提供则从本地 ISO 库解析 URL
    iso_path: str | None = None  # 若提供则为本机 ISO 完整路径，复制到 ISO 库后挂载

    # 访问镜像源的协议与凭据（对应 Redfish InsertMedia 的
    # TransferProtocolType / UserName / Password）——注意这不是 BMC 登录凭据
    transfer_protocol: str | None = None
    media_username: str | None = None
    media_password: str | None = None


class BiosSetRequest(TestRequest):
    attributes: dict[str, Any] = {}


class FirmwareRequest(TestRequest):
    url: str


class TestRaidCreateRequest(TestRequest):
    """接口测试页建卷请求（不入库，直连目标）。"""
    controller: str = ""
    level: str
    drives: list[str] = Field(default_factory=list)
    name: str = ""
    strip_size_kb: int | None = None
    capacity_gb: float | None = None
    read_cache_policy: str | None = None
    write_cache_policy: str | None = None
    cache_policy: str | None = None
    access_policy: str | None = None
    init_type: str | None = None
    span_number: int | None = None


class TestVolumeUpdateRequest(TestRequest):
    """修改阵列属性请求。至少给一个可改字段，否则接口拒绝。"""
    volume_path: str
    name: str | None = None
    strip_size_kb: int | None = None
    capacity_gb: float | None = None
    read_cache_policy: str | None = None
    write_cache_policy: str | None = None
    cache_policy: str | None = None
    access_policy: str | None = None
    drive_cache_policy: str | None = None
    boot_enable: bool | None = None


class TestVolumeDeleteRequest(TestRequest):
    """删除阵列请求。破坏性：confirm 必须等于阵列名称。"""
    volume_path: str
    confirm: str = ""


class TestVolumeInitRequest(TestRequest):
    """初始化阵列请求。破坏性：confirm 必须等于阵列名称。"""
    volume_path: str
    init_type: str = "QuickInit"
    confirm: str = ""


class TestDriveHotspareRequest(TestRequest):
    """设置/取消热备盘请求。"""
    drive_path: str
    hotspare_type: str = "global"   # none / global / dedicated
    volume_paths: list[str] = Field(default_factory=list)


class TestDriveLedRequest(TestRequest):
    """硬盘定位灯请求。"""
    drive_path: str
    blinking: bool = True


class TestControllerUpdateRequest(TestRequest):
    """修改 RAID 卡属性请求。"""
    storage_path: str
    jbod_state: str | None = None
    copyback_state: str | None = None
    smart_copyback_state: str | None = None
    maintain_pd_fail_history: str | None = None
    consistency_check_enabled: str | None = None
    consistency_check_period_hours: int | None = None


class PxeGenerateRequest(BaseModel):
    iso_name: str
    kernel: str = ""
    initrd: str = ""
    append: str = ""


class ScanRequest(BaseModel):
    """接口测试页的网卡扫描请求：指定网段或地址范围。"""
    mode: str = "cidr"
    cidr: str | None = None
    start: str | None = None
    end: str | None = None
    vendor: str = "huawei"          # 决定默认探测端口
    ports: list[int] | None = None  # 显式指定探测端口（优先于 vendor 默认端口）
    timeout: float = 1.0
    resolve_vendor: bool = True


def _adapter(req: TestRequest, username: str | None = None, password: str | None = None):
    """根据测试请求构造适配器（不入库）。"""
    record = {
        "host": req.host,
        "port": req.port,
        "vendor": req.vendor,
        "username": username if username is not None else req.username,
    }
    pw = password if password is not None else req.password
    return build(record, pw)


async def _with_creds(
    req: TestRequest,
    op: Callable[[Any], Awaitable[Any]],
) -> tuple[Any, str, str, str]:
    """用合适凭据执行一次带外操作，必要时自动回退尝试其他厂商默认凭据。

    返回 (结果, 实际厂商, 实际用户名, 保留位)。
    """
    vendor = req.vendor or "generic"
    # 显式同时提供账号密码时直接使用，不做回退（尊重用户输入）
    if req.username and req.password:
        adapter = _adapter(req)
        try:
            async with adapter:
                return await op(adapter), vendor, adapter.username, ""
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=f"认证失败：{exc}") from exc

    # 只带账号（接口测试页从扫描结果取到的建议账号）：用该账号 + 厂商默认密码，
    # 失败再回退厂商默认账号；vendor 未知时继续回退各厂商默认凭据。
    # 命中运行期缓存时只用已验证的那一组，避免对老 BMC 反复建连。
    tried: list[str] = []
    last_err = ""
    for username, password in credentials.candidates_for_host(req.host, vendor, req.username):
        tried.append(username)
        adapter = _adapter(req, username=username, password=password)
        try:
            async with adapter:
                result = await op(adapter)
            credentials.remember(req.host, vendor, username, password)
            return result, vendor, username, ""
        except AuthError as exc:
            last_err = str(exc)
            continue
        except Exception as exc:  # noqa: BLE001
            # 连接层失败（超时/SSL/TCP）与凭据无关，直接抛出避免无谓重试
            raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc

    if not tried:
        raise HTTPException(
            status_code=400,
            detail=f"厂商 {vendor} 未配置默认凭据，请在「配置 → iBMC 默认密码配置」中设置后重试",
        )
    raise HTTPException(
        status_code=401,
        detail=f"认证失败：已尝试账号 {', '.join(tried)}。{last_err}"
               f"请在「配置 → iBMC 默认密码配置」中核对 {vendor} 的默认账号密码。",
    )


@router.post("/scan")
async def test_scan(req: ScanRequest) -> dict[str, Any]:
    """接口测试页扫描：按网段/范围发现 iBMC，并用默认凭据识别真实厂商。

    返回列表中每台设备附带 vendor 与建议账号，前端选中后直接按厂商测试，
    无需手工输入地址与账号密码。
    """
    ports = [p for p in (req.ports or []) if isinstance(p, int) and 0 < p < 65536]
    if not ports:
        ports = discovery.vendor_ports(req.vendor)
    try:
        found = await discovery.scan(
            mode=req.mode,
            cidr=req.cidr,
            start=req.start,
            end=req.end,
            ports=ports,
            timeout=req.timeout,
            resolve_vendor=req.resolve_vendor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    devices = []
    for host in found:
        hint = host.get("cred_hint") or {}
        rf = host.get("redfish") or {}
        vendor = host.get("vendor") or "generic"
        username = hint.get("username") or credentials.creds_for(vendor)[0]
        devices.append({
            "host": host["host"],
            "vendor": vendor,
            "vendor_label": credentials.VENDOR_LABELS.get(vendor, vendor),
            "username": username,
            "port": hint.get("port") or (rf.get("port") or 443),
            "model": hint.get("model") or rf.get("product") or "",
            "serial": hint.get("serial") or "",
            "vendor_text": rf.get("vendor_text") or "",
            "redfish_version": rf.get("redfish_version") or "",
            "open_ports": host.get("open_ports") or [],
        })
    return {"ok": True, "count": len(devices), "devices": devices, "ports": ports}


# ------------------------------ 信息查询 ------------------------------

@router.post("/connect")
async def test_connect(req: TestRequest) -> dict[str, Any]:
    """连接测试：建立会话并读取系统基本信息 + 电源状态。"""
    async def op(adapter: Any) -> dict[str, Any]:
        info = await adapter.get_info()
        power = await adapter.get_power()
        return {"info": info, "power_state": power}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


@router.post("/inventory")
async def test_inventory(req: TestRequest) -> dict[str, Any]:
    """库存测试：采集 CPU / 内存 / 硬盘 / RAID 卡 / 网卡 / PCIe / 电源 / 传感器。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"inventory": await adapter.get_inventory()}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


@router.post("/hardware")
async def test_hardware(req: TestRequest) -> dict[str, Any]:
    """采集整机硬件详情：基本信息、标准化硬件视图和原始库存。"""
    async def op(adapter: Any) -> dict[str, Any]:
        info = await adapter.get_info()
        inventory = await adapter.get_inventory()
        return {
            "info": info,
            "inventory": inventory,
            "hardware": hardware_svc.normalize_hardware(info, inventory),
        }

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host,
                "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


@router.post("/hardware/export")
async def test_hardware_export(req: TestRequest) -> StreamingResponse:
    """采集单台完整硬件配置并导出 Excel。"""
    async def op(adapter: Any) -> dict[str, Any]:
        info = await adapter.get_info()
        inventory = await adapter.get_inventory()
        record = {
            "bmc_id": "",
            "name": info.get("model") or req.host,
            "host": req.host,
            "vendor": req.vendor,
            "ok": True,
            "info": info,
            "inventory": inventory,
        }
        return {"data": report_svc.workbook_bytes([record]), "record": record}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc

    filename = report_svc.serial_report_filename(result["record"])
    return StreamingResponse(
        io.BytesIO(result["data"]),
        media_type=report_svc.XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": (
            f"attachment; filename=hardware.xlsx; filename*=UTF-8''{quote(filename)}"
        )},
    )


# ------------------------------ 电源 ------------------------------

@router.post("/power")
async def test_power(req: PowerRequest) -> dict[str, Any]:
    """电源控制：上电 / 下电 / 电源循环 / 强制重启。"""
    if req.action not in ("on", "off", "cycle", "reset"):
        raise HTTPException(status_code=400, detail="action 必须为 on/off/cycle/reset")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.set_power(req.action)
        return {"action": req.action}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


# ------------------------------ 启动项 ------------------------------

@router.post("/boot")
async def test_boot(req: BootRequest) -> dict[str, Any]:
    """启动项设置：PXE / 光驱 / 硬盘 / 清除（一次性）。"""
    if req.device not in ("pxe", "cd", "hdd", "none"):
        raise HTTPException(status_code=400, detail="device 必须为 pxe/cd/hdd/none")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.set_boot(req.device, once=True)
        return {"device": req.device}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


# ------------------------------ 虚拟媒体 ------------------------------

@router.post("/mount-iso")
async def test_mount_iso(req: MountIsoRequest) -> dict[str, Any]:
    """挂载 ISO 镜像（虚拟媒体）。

    ISO 来源优先级：iso_name（本地 ISO 库）→ iso_path（本机路径，复制到 ISO 库）→ iso_url。
    transfer_protocol / media_username / media_password 是「访问镜像源」的协议与凭据，
    与 BMC 登录凭据无关；缺省时由适配器按 URL scheme 推断协议、匿名访问。
    """
    copied: dict[str, Any] = {}
    if req.iso_name:
        iso_url = pxe_svc.iso_url(req.iso_name)
    elif req.iso_path:
        try:
            copied = pxe_svc.copy_local_iso_to_service(req.iso_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        iso_url = copied["url"]
    else:
        iso_url = req.iso_url
    if not iso_url:
        raise HTTPException(
            status_code=400, detail="iso_url / iso_name / iso_path 至少提供一个"
        )

    protocol = req.transfer_protocol or infer_transfer_protocol(iso_url)

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.mount_media(
            iso_url, protocol, req.media_username, req.media_password
        )
        out: dict[str, Any] = {
            "iso_url": iso_url,
            "transfer_protocol": protocol,
            "media_has_credentials": bool(req.media_username or req.media_password),
        }
        if copied:
            out["iso_name"] = copied.get("name", "")
            out["copied"] = copied.get("status") == "copied"
        return out

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


@router.post("/unmount-iso")
async def test_unmount_iso(req: TestRequest) -> dict[str, Any]:
    """卸载虚拟媒体。"""
    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.unmount_media()
        return {}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


# ------------------------------ BIOS ------------------------------

@router.post("/bios")
async def test_bios(req: TestRequest) -> dict[str, Any]:
    """读取 BIOS 属性。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"bios": await adapter.get_bios()}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


@router.post("/bios-set")
async def test_bios_set(req: BiosSetRequest) -> dict[str, Any]:
    """设置 BIOS 属性（谨慎，需重启生效）。"""
    if not req.attributes:
        raise HTTPException(status_code=400, detail="attributes 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.set_bios(req.attributes)
        return {"attributes": req.attributes}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


async def _storage_action(req: TestRequest, op: Callable[[Any], Awaitable[Any]]) -> dict[str, Any]:
    """执行一次存储类带外操作，并统一映射异常为 HTTP 状态码。

    状态码约定（存储端点较多，集中在此避免重复且不一致）：
    - ConfirmRequired → 400：破坏性操作缺少二次确认，是请求问题不是设备问题
    - NotSupported    → 501：该机型/RAID 卡做不了，附带降级建议
    - HTTPException   → 原样透传（如 _with_creds 抛的 401）
    - 其余            → 502：连接/协议等意外错误
    """
    try:
        result, vendor, username, _ = await _with_creds(req, op)
    except ConfirmRequired as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc
    payload = result if isinstance(result, dict) else {"result": result}
    return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **payload}


# ------------------------------ 存储 / RAID ------------------------------

@router.post("/storage")
async def test_storage(req: TestRequest) -> dict[str, Any]:
    """列出 RAID 卡（含固件版本、缓存、支持的级别、JBOD/一致性检查状态）。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"controllers": await adapter.list_storage()}

    return await _storage_action(req, op)


@router.post("/storage/drives")
async def test_storage_drives(req: TestRequest) -> dict[str, Any]:
    """列出物理硬盘详情（容量/介质/型号/SN/健康/热备角色/固件状态/温度/槽位）。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"drives": await adapter.list_drives()}

    return await _storage_action(req, op)


@router.post("/storage/volumes")
async def test_storage_volumes(req: TestRequest) -> dict[str, Any]:
    """列出 RAID 阵列详情（级别/容量/条带/读写缓存策略/状态/成员盘/进行中操作）。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"volumes": await adapter.list_volumes()}

    return await _storage_action(req, op)


@router.post("/storage/raid")
async def test_storage_raid_create(req: TestRaidCreateRequest) -> dict[str, Any]:
    """创建阵列。华为/超聚变走 Oem.Huawei 结构（成员盘用数字 DriveID）。"""
    if not req.level:
        raise HTTPException(status_code=400, detail="level 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.create_raid(req)
        return {
            "created": {
                "level": req.level,
                "name": req.name,
                "controller": req.controller,
                "drives": req.drives,
                "strip_size_kb": req.strip_size_kb,
                "init_type": req.init_type,
                "span_number": req.span_number,
            }
        }

    return await _storage_action(req, op)


@router.post("/storage/volume/update")
async def test_storage_volume_update(req: TestVolumeUpdateRequest) -> dict[str, Any]:
    """修改阵列：名称 / 读写缓存策略 / IO 策略 / 条带 / 在线扩容。

    不支持改 RAID 级别（华为/超聚变无在线迁移接口），适配层会显式拦截并说明。
    """
    if not req.volume_path:
        raise HTTPException(status_code=400, detail="volume_path 不能为空")
    if not any((
        req.name, req.strip_size_kb, req.capacity_gb, req.read_cache_policy,
        req.write_cache_policy, req.cache_policy, req.access_policy,
        req.drive_cache_policy, req.boot_enable is not None,
    )):
        raise HTTPException(status_code=400, detail="至少提供一个要修改的字段")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.update_volume(req)
        return {"updated": req.volume_path}

    return await _storage_action(req, op)


@router.post("/storage/volume/delete")
async def test_storage_volume_delete(req: TestVolumeDeleteRequest) -> dict[str, Any]:
    """删除阵列。**数据永久丢失**，必须传 confirm=阵列名称。"""
    if not req.volume_path:
        raise HTTPException(status_code=400, detail="volume_path 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.delete_volume(req.volume_path, req.confirm)
        return {"deleted": req.volume_path}

    return await _storage_action(req, op)


@router.post("/storage/volume/initialize")
async def test_storage_volume_initialize(req: TestVolumeInitRequest) -> dict[str, Any]:
    """初始化阵列。**数据被覆盖**，必须传 confirm=阵列名称。"""
    if not req.volume_path:
        raise HTTPException(status_code=400, detail="volume_path 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.initialize_volume(req.volume_path, req.init_type, req.confirm)
        return {"initialized": req.volume_path, "init_type": req.init_type}

    return await _storage_action(req, op)


@router.post("/storage/drive/hotspare")
async def test_storage_drive_hotspare(req: TestDriveHotspareRequest) -> dict[str, Any]:
    """设置/取消热备盘（全局 / 局部 / 取消）。局部热备需指定所属阵列。"""
    if not req.drive_path:
        raise HTTPException(status_code=400, detail="drive_path 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.set_drive_hotspare(req.drive_path, req.hotspare_type, req.volume_paths or None)
        return {"drive": req.drive_path, "hotspare_type": req.hotspare_type}

    return await _storage_action(req, op)


@router.post("/storage/drive/led")
async def test_storage_drive_led(req: TestDriveLedRequest) -> dict[str, Any]:
    """点亮/熄灭硬盘定位灯（现场找盘用，不改动数据）。"""
    if not req.drive_path:
        raise HTTPException(status_code=400, detail="drive_path 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.set_drive_led(req.drive_path, req.blinking)
        return {"drive": req.drive_path, "indicator_led": "Blinking" if req.blinking else "Off"}

    return await _storage_action(req, op)


@router.post("/storage/controller/update")
async def test_storage_controller_update(req: TestControllerUpdateRequest) -> dict[str, Any]:
    """修改 RAID 卡属性：JBOD / CopyBack / 一致性检查开关与周期。"""
    if not req.storage_path:
        raise HTTPException(status_code=400, detail="storage_path 不能为空")
    if not any((
        req.jbod_state, req.copyback_state, req.smart_copyback_state,
        req.maintain_pd_fail_history, req.consistency_check_enabled,
        req.consistency_check_period_hours,
    )):
        raise HTTPException(status_code=400, detail="至少提供一个要修改的 RAID 卡属性")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.update_controller(req.storage_path, req)
        return {"updated_controller": req.storage_path}

    return await _storage_action(req, op)


# ------------------------------ 固件升级 ------------------------------

@router.post("/firmware")
async def test_firmware(req: FirmwareRequest) -> dict[str, Any]:
    """固件升级（破坏性，需提供固件镜像 URL）。"""
    if not req.url:
        raise HTTPException(status_code=400, detail="url 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.update_firmware(req.url)
        return {"url": req.url}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


# ------------------------------ 远程控制台 ------------------------------

@router.post("/console")
async def test_console(req: TestRequest) -> dict[str, Any]:
    """获取远程控制台（KVM）入口 URL。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"url": await adapter.get_console_url()}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


# ------------------------------ BIOS 引导顺序 ------------------------------

@router.post("/boot-order")
async def test_boot_order(req: TestRequest) -> dict[str, Any]:
    """读取 BIOS 引导顺序。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"order": await adapter.get_boot_order()}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


@router.post("/boot-order-set")
async def test_boot_order_set(req: BootOrderRequest) -> dict[str, Any]:
    """设置 BIOS 引导顺序（需重启生效）。"""
    if not req.order:
        raise HTTPException(status_code=400, detail="order 不能为空")

    async def op(adapter: Any) -> dict[str, Any]:
        await adapter.set_boot_order(req.order)
        return {"order": req.order}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


# ------------------------------ 控制台截图 ------------------------------

@router.post("/screenshot")
async def test_screenshot(req: TestRequest) -> dict[str, Any]:
    """抓取远程控制台画面截图（返回 base64 图片）。"""
    async def op(adapter: Any) -> dict[str, Any]:
        return {"screenshot": await adapter.get_screenshot()}

    try:
        result, vendor, username, _ = await _with_creds(req, op)
        return {"ok": True, "vendor": vendor, "host": req.host, "used_username": username, **result}
    except NotSupported as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{exc.__class__.__name__}: {_brief(exc)}") from exc


# ------------------------------ PXE / ISO 服务 ------------------------------

@router.get("/pxe/status")
async def test_pxe_status() -> dict[str, Any]:
    """PXE 服务状态：可用 ISO 列表、媒体基础 URL。"""
    return {"ok": True, **pxe_svc.service_status()}


@router.post("/pxe/generate")
async def test_pxe_generate(req: PxeGenerateRequest) -> dict[str, Any]:
    """生成 PXE 启动配置（pxelinux.cfg/default）。"""
    if not req.iso_name:
        raise HTTPException(status_code=400, detail="iso_name 不能为空")
    cfg = pxe_svc.generate_pxe_config(
        iso_name=req.iso_name,
        kernel=req.kernel,
        initrd=req.initrd,
        append=req.append,
    )
    return {"ok": True, **cfg}
