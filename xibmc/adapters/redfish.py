"""通用 Redfish 适配器（DMTF 标准，三家新固件均支持）。

传输层：httpx.AsyncClient + Basic Auth。BMC 多为自签证书，默认跳过校验（可配置）。
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx

from .. import config
from .base import (
    BmcAdapter,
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

# 统一动作 → Redfish ResetType
_RESET_MAP = {
    "on": "On",
    "off": "ForceOff",
    "reset": "ForceRestart",
    "cycle": "PowerCycle",
    "nmi": "Nmi",
}

# 统一启动设备 → Redfish BootSourceOverrideTarget
_BOOT_MAP = {"pxe": "Pxe", "cd": "Cd", "hdd": "Hdd", "none": "None"}

def _system_product_name(doc: dict[str, Any]) -> str:
    """整机产品名优先使用 OEM 名称，避免把主板型号当作服务器型号。"""
    oem = doc.get("Oem") if isinstance(doc.get("Oem"), dict) else {}
    for namespace in ("Huawei", "xFusion"):
        values = oem.get(namespace) if isinstance(oem.get(namespace), dict) else {}
        product = str(values.get("ProductName") or values.get("ProductAlias") or "").strip()
        if not product:
            continue
        alias = str(values.get("ProductAlias") or "").strip()
        if alias and alias.casefold() not in product.casefold():
            product = f"{product}({alias})"
        return product
    return str(doc.get("Model") or "").strip()


# Redfish 未返回 ProductName 的板卡，用厂商部件编码补全产品名称。
_BOARD_PRODUCT_NAMES_BY_PART = {
    "0302Y201": "XC470C-M-8i 4G",
}

# Redfish 标准 RAIDType 取值
_RAID_TYPES = ("RAID0", "RAID1", "RAID5", "RAID6", "RAID10", "RAID50", "RAID60")


def _oem_data(doc: dict[str, Any]) -> dict[str, Any]:
    """读取厂商 OEM 数据，浪潮 ISBMC 使用 Oem.BMC。"""
    values = (doc or {}).get("Oem") or {}
    for key in ("BMC", "xFusion", "Huawei", "Inspur"):
        value = values.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _board_product_name(doc: dict[str, Any]) -> str:
    """板卡产品名可能位于顶层或任意厂商 OEM 命名空间。"""
    candidates = [doc.get("ProductName"), doc.get("CardModel")]
    for oem in (doc.get("Oem") or {}).values():
        if isinstance(oem, dict):
            candidates.extend([
                oem.get("ProductName"), oem.get("CardModel"),
                oem.get("CardName"), oem.get("BoardModel"),
            ])
    for value in candidates:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def normalize_raid_type(level: str | None) -> str:
    """把 'raid1' / 'RAID-1' / '1' 等写法归一到 Redfish 的 RAIDType。"""
    norm = re.sub(r"[^0-9a-z]", "", (level or "").lower())
    if norm.startswith("raid"):
        norm = norm[4:]
    candidate = f"RAID{norm}"
    return candidate if candidate in _RAID_TYPES else ""


# URL scheme → Redfish TransferProtocolType
_PROTOCOL_MAP = {
    "http": "HTTP",
    "https": "HTTPS",
    "nfs": "NFS",
    "cifs": "CIFS",
}


def infer_transfer_protocol(iso_url: str) -> str:
    """由 ISO 地址的 scheme 推断 TransferProtocolType，未知 scheme 按 HTTP 处理。"""
    from urllib.parse import urlparse

    scheme = (urlparse(iso_url or "").scheme or "http").lower()
    return _PROTOCOL_MAP.get(scheme, "HTTP")


def split_iso_url(iso_url: str) -> tuple[str, str, str]:
    """把 ISO 地址拆成 (服务器地址, 源路径, 共享类型)。

    浪潮老固件的 Vmedia 接口需要拆开传；服务器地址带非默认端口。
    """
    from urllib.parse import urlparse

    parsed = urlparse(iso_url)
    share_type = _PROTOCOL_MAP.get((parsed.scheme or "http").lower(), "HTTP")
    server = parsed.hostname or ""
    if parsed.port and parsed.port not in (80, 443):
        server = f"{server}:{parsed.port}"
    return server, parsed.path or "/", share_type


def build_insert_media_payload(
    iso_url: str,
    transfer_protocol: str | None = None,
    username: str | None = None,
    password: str | None = None,
) -> dict[str, Any]:
    """构建 VirtualMedia.InsertMedia 请求体。

    对齐华为 iBMC 官方文档：Image 必选；TransferProtocolType 需与镜像协议一致；
    UserName / Password 仅在访问该 URI 需要凭据时下发。
    """
    payload: dict[str, Any] = {
        "Image": iso_url,
        "TransferProtocolType": transfer_protocol or infer_transfer_protocol(iso_url),
    }
    if username:
        payload["UserName"] = username
    if password:
        payload["Password"] = password
    return payload


def _brief(exc: Exception) -> str:
    """把异常压缩成一行简短描述，**不含异常类名**（调用方自行拼接）。

    - HTTP 状态错误：只保留「HTTP xxx」与目标路径，丢弃冗长的 MDN 提示链接
    - 连接类错误：httpx 的 str() 常为空，改为可读文案，避免只显示类名
    """
    name = exc.__class__.__name__

    # HTTP 状态错误：提取状态码与请求路径
    if name == "HTTPStatusError":
        resp = getattr(exc, "response", None)
        req = getattr(exc, "request", None)
        code = getattr(resp, "status_code", "?")
        url = getattr(req, "url", None)
        path = url.path if url is not None else ""
        return f"HTTP {code}{(' ' + path) if path else ''}"

    # 连接层错误：str() 多为空，给出面向运维的可读说明
    _CONN_MSG = {
        "ConnectError": "无法建立连接（设备离线、端口不通或 TLS 握手失败）",
        "ConnectTimeout": "连接超时（设备未响应，请确认带外地址可达且设备已上电）",
        "ReadTimeout": "读取超时（设备响应过慢，可稍后重试）",
        "WriteTimeout": "写入超时（设备响应过慢，可稍后重试）",
        "PoolTimeout": "连接池等待超时（并发过高，可稍后重试）",
        "RemoteProtocolError": "设备异常断开连接（未返回完整响应）",
    }
    if name in _CONN_MSG:
        text = str(exc).strip()
        return f"{_CONN_MSG[name]}{'：' + text if text else ''}"

    text = str(exc).replace("\n", " ").strip()
    if len(text) > 120:
        text = text[:120] + "…"
    return text or name


def _task_messages(task: dict[str, Any]) -> str:
    """从 Redfish Task 资源提取可读的失败消息，拼成一行；无消息返回空串。"""
    msgs = task.get("Messages") or []
    parts: list[str] = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        text = m.get("Message") or m.get("MessageId") or ""
        if text:
            parts.append(str(text).replace("\n", " ").strip())
    joined = "；".join(p for p in parts if p)
    if len(joined) > 200:
        joined = joined[:200] + "…"
    return f"：{joined}" if joined else ""


class AuthError(Exception):
    """凭据错误（HTTP 401/403，或浪潮老版本认证失败返回的 500）。"""


class RedfishAdapter(BmcAdapter):
    vendor = "generic"
    capabilities = (C_INFO, C_INVENTORY, C_POWER, C_BOOT, C_MEDIA, C_BIOS, C_BOOT_ORDER,
                    C_FIRMWARE, C_RAID, C_KVM, C_SCREENSHOT)

    def __init__(self, record: dict[str, Any], password: str = ""):
        super().__init__(record, password)
        authority = f"{self.host}:{self.port}" if self.port else self.host
        self.base_url = f"https://{authority}"
        self._client: httpx.AsyncClient | None = None
        self._system_path: str | None = None
        self._manager_path: str | None = None
        self._manager_probed: bool = False
        self._chassis_path: str | None = None
        self._collect_warnings: list[str] = []
        self._root: dict[str, Any] | None = None
        self._system_cache: dict[str, Any] | None = None

    # ------------------------- 生命周期 -------------------------
    async def connect(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            auth=(self.username, self.password),
            verify=config.VERIFY_TLS,
            # 连接阶段短超时（快速判定设备可达性），读取阶段放宽：
            # 慢速 BMC（如浪潮 CS5280F3）单个资源可达 16 秒，统一用短超时
            # 会让部分分区被截断并静默跳过，造成采集结果时有时无。
            timeout=httpx.Timeout(
                config.DEFAULT_TIMEOUT,
                read=getattr(config, "READ_TIMEOUT", config.DEFAULT_TIMEOUT),
                write=config.DEFAULT_TIMEOUT,
            ),
            headers={"Accept": "application/json"},
            trust_env=False,  # 不走系统代理，BMC 在内网直连
        )
        root = await self._get("/redfish/v1/")
        members = root.get("Systems", {}).get("@odata.id")
        systems = await self._get(members) if members else {}
        urls = self._member_ids(systems)
        if urls:
            self._system_path = urls[0]
        # 缓存服务根，供懒加载使用（避免重复请求）
        self._root = root

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _oem(self, doc: dict[str, Any]) -> dict[str, Any]:
        return _oem_data(doc)

    async def _get_members(self, paths: list[str]) -> list[dict[str, Any] | None]:
        """有界并发读取成员，保持输入顺序；认证失败立即向上抛。"""
        sem = asyncio.Semaphore(config.INVENTORY_CONCURRENCY)

        async def fetch(path: str) -> dict[str, Any] | None:
            async with sem:
                try:
                    return await self._get(path)
                except AuthError:
                    raise
                except Exception:
                    return None

        return list(await asyncio.gather(*(fetch(path) for path in paths)))

    async def manager_path(self) -> str | None:
        """懒加载 Manager 路径。

        老版本 BMC 的 HTTPS 并发连接数很低（浪潮 ISBMC 尤甚），
        因此 connect() 只读服务根与 Systems，Manager 在真正需要时才读取。
        """
        if self._manager_path is None and not self._manager_probed:
            self._manager_probed = True
            try:
                ref = (self._root or {}).get("Managers", {}).get("@odata.id")
                mgr = await self._get(ref or "/redfish/v1/Managers")
                ids = self._member_ids(mgr)
                if ids:
                    self._manager_path = ids[0]
            except Exception:
                pass
        return self._manager_path

    # ------------------------- 内部工具 -------------------------
    @staticmethod
    def _member_ids(collection: dict[str, Any]) -> list[str]:
        """归一化 Redfish 集合的 Members 为 @odata.id 列表。

        兼容三种形态：
        - 标准：[{"@odata.id": "/redfish/v1/Chassis/1"}]
        - 浪潮老版本（如 NF5280M5）：["/redfish/v1/Chassis/1"]  # 纯字符串
        - 带附加字段：[{"@odata.id": "...", "type": "shared"}]
        """
        out: list[str] = []
        for m in (collection or {}).get("Members", []) or []:
            if isinstance(m, str):
                if m:
                    out.append(m)
            elif isinstance(m, dict):
                oid = m.get("@odata.id")
                if oid:
                    out.append(oid)
        return out

    def _raise_for_status(self, resp: "httpx.Response") -> None:
        """统一状态码检查：把认证失败（含浪潮老版本的 500+HTML）识别为 AuthError。"""
        code = resp.status_code
        if code in (401, 403):
            raise AuthError(f"认证失败（HTTP {code}）：账号或密码错误，用户名 {self.username!r}")
        if code == 500:
            ctype = resp.headers.get("content-type", "")
            body = resp.text[:200]
            # 浪潮老版本 ISBMC 凭据错误时返回 500 + HTML 错误页（非 JSON）
            if "json" not in ctype and ("<html" in body.lower() or "Internal Server Error" in body):
                raise AuthError(
                    f"疑似认证失败（HTTP 500 + HTML）：浪潮老版本 iBMC 凭据错误时返回 500，"
                    f"请检查用户名/密码（当前 {self.username!r}）"
                )
        resp.raise_for_status()

    async def _get(self, path: str) -> dict[str, Any]:
        assert self._client is not None, "adapter 未 connect"
        resp = await self._client.get(path)
        self._raise_for_status(resp)
        try:
            return resp.json()
        except UnicodeDecodeError:
            # 部分厂商（如浪潮）响应含非 UTF-8 字节，降级用 replace 解码
            return json.loads(resp.content.decode("utf-8", errors="replace"))
        except ValueError:
            # 200 但返回非 JSON（极少数老固件），返回空字典避免崩溃
            return {}

    async def _post(self, path: str, payload: dict[str, Any]) -> None:
        assert self._client is not None, "adapter 未 connect"
        resp = await self._client.post(path, json=payload)
        self._raise_for_status(resp)

    async def _post_raw(self, path: str, payload: dict[str, Any]) -> "httpx.Response":
        """POST 并返回原始响应（供调用方处理 202 + Task 异步语义）。"""
        assert self._client is not None, "adapter 未 connect"
        resp = await self._client.post(path, json=payload)
        self._raise_for_status(resp)
        return resp

    def _json_body(self, resp: "httpx.Response") -> dict[str, Any]:
        """尽力解析响应体为 JSON，失败返回空字典（老固件可能返回非 JSON）。"""
        try:
            data = resp.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            try:
                data = json.loads(resp.content.decode("utf-8", errors="replace"))
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

    async def _patch(self, path: str, payload: dict[str, Any]) -> None:
        assert self._client is not None, "adapter 未 connect"
        resp = await self._client.patch(path, json=payload)
        self._raise_for_status(resp)

    async def _get_with_etag(self, path: str) -> tuple[dict[str, Any], str | None]:
        """GET 并返回 (文档, ETag)。

        华为/超聚变要求 PATCH 携带 If-Match（取自资源的 ETag），否则返回 428/412。
        标准 Redfish 也支持该语义，拿不到 ETag 时返回 None，由调用方决定是否降级。
        """
        assert self._client is not None, "adapter 未 connect"
        resp = await self._client.get(path)
        self._raise_for_status(resp)
        etag = resp.headers.get("ETag") or resp.headers.get("etag")
        return self._json_body(resp), etag

    async def _patch_raw(self, path: str, payload: dict[str, Any],
                         headers: dict[str, str] | None = None) -> "httpx.Response":
        """PATCH 并返回原始响应，支持自定义头（If-Match）与 202+Task 异步语义。"""
        assert self._client is not None, "adapter 未 connect"
        resp = await self._client.patch(path, json=payload, headers=headers or None)
        self._raise_for_status(resp)
        return resp

    async def _delete_raw(self, path: str) -> "httpx.Response":
        """DELETE 并返回原始响应（删除阵列多为 202 + Task）。"""
        assert self._client is not None, "adapter 未 connect"
        resp = await self._client.delete(path)
        self._raise_for_status(resp)
        return resp

    def _system(self) -> str:
        if not self._system_path:
            raise NotSupported(C_INFO, "未能定位到 ComputerSystem 资源")
        return self._system_path

    async def _system_doc(self) -> dict[str, Any]:
        """读取 ComputerSystem 文档，同一适配器生命周期内缓存。

        get_info / get_inventory / get_power / set_boot 等都会读同一份文档，
        老版本 BMC 的 HTTPS 并发上限很低（浪潮 ISBMC 尤其明显），
        重复请求会打满连接导致后续调用 TLS 握手被中断，故在此缓存。
        """
        if self._system_cache is None:
            self._system_cache = await self._get(self._system())
        return self._system_cache

    # ------------------------- 能力实现 -------------------------
    @staticmethod
    def _clean(value: Any) -> Any:
        """把厂商占位值（"NA"/"N/A"/空串/纯空白）归一为 None。

        老固件（浪潮 ISBMC、部分华为版本）用 "NA" 表示"此字段未实现"，
        原样透出会让前端把 "NA" 当成真实固件版本号展示。
        """
        if value is None:
            return None
        text = str(value).strip()
        if text in ("", "NA", "N/A", "None", "null", "-"):
            return None
        return text

    async def get_info(self) -> dict[str, Any]:
        sys = await self._system_doc()
        bmc_version = None
        manager: dict[str, Any] = {}
        try:
            mgr_path = await self.manager_path()
            if mgr_path:
                manager = await self._get(mgr_path)
                bmc_version = self._clean(manager.get("FirmwareVersion"))
        except Exception:
            pass
        model = _system_product_name(sys) or self._clean(sys.get("Name") or sys.get("Manufacturer"))
        # 浪潮老版本 BiosVersion 可能为 "NA"，视为无值
        bios_version = self._clean(sys.get("BiosVersion"))
        mem_summary = sys.get("MemorySummary") or {}
        proc_summary = sys.get("ProcessorSummary") or {}
        total_mem = mem_summary.get("TotalSystemMemoryGiB")
        if total_mem in (None, "", "NA"):
            # 部分机型只给 TotalSystemMemoryMiB（老固件 / 鲲鹏），换算成 GB
            total_mib = mem_summary.get("TotalSystemMemoryMiB")
            total_mem = round(int(total_mib) / 1024) if total_mib not in (None, "") else None
        # 主机名：System.HostName 拿不到时回退 Manager 的 HostName（BMC 自身域名）
        hostname = self._clean(sys.get("HostName"))
        if not hostname:
            try:
                mgr_path = await self.manager_path()
                if mgr_path:
                    hostname = self._clean((await self._get(mgr_path)).get("HostName"))
            except Exception:
                pass
        # 部件号 / SKU：System 上没有时机箱上常有（超聚变/华为的 PartNumber）
        part_number = self._clean(sys.get("PartNumber") or sys.get("SKU"))
        product = await self._product_info(sys, manager)
        return {
            "power_state": sys.get("PowerState", "unknown"),
            "model": model,
            "manufacturer": self._clean(sys.get("Manufacturer")),
            "serial": self._clean(sys.get("SerialNumber")),
            "bios_version": bios_version,
            "bmc_version": bmc_version,
            # bmc_firmware 与 bmc_version 同值：扫描结果摘要（deep._config_from）
            # 与前端"设备详情"读的是 bmc_firmware，只给一个名字必然有一边取不到
            "bmc_firmware": bmc_version,
            "hostname": hostname,
            "uuid": self._clean(sys.get("UUID")),
            "part_number": part_number,
            **product,
            "total_memory_gb": total_mem if isinstance(total_mem, (int, float)) else None,
            "processor_count": proc_summary.get("Count"),
            "raw": {"system": sys.get("@odata.id")},
        }

    async def _product_info(self, sys: dict[str, Any],
                            manager: dict[str, Any]) -> dict[str, Any]:
        """采集产品、主板和 iBMC UBoot 等资产信息。"""
        sys_oem = self._oem(sys)
        manager_oem = self._oem(manager)
        chassis: dict[str, Any] = {}
        try:
            chassis = await self._get(await self._chassis_id())
        except AuthError:
            raise
        except Exception:
            pass
        chassis_oem = self._oem(chassis)

        mainboard: dict[str, Any] = {}
        try:
            cid = await self._chassis_id()
            boards_path = chassis_oem.get("Boards", {}).get("@odata.id") or f"{cid}/Boards"
            boards = await self._get(boards_path)
            for oid in self._member_ids(boards):
                board = await self._get(oid)
                board_type = str(board.get("DeviceType") or board.get("Description") or "").casefold()
                board_id = str(board.get("Id") or "").casefold()
                if board_type == "mainboard" or (
                    "mainboard" in board_id and "raid" not in board_id and "ocp" not in board_id
                ):
                    mainboard = board
                    break
        except AuthError:
            raise
        except Exception:
            pass
        if not mainboard:
            candidate = chassis_oem.get("Mainboard")
            if isinstance(candidate, dict):
                mainboard = candidate

        uboot_main = None
        uboot_backup = None
        try:
            firmware_paths = [
                "/redfish/v1/UpdateService/FirmwareInventory",
                "/redfish/v1/UpdateService/SoftwareInventory",
            ]
            for path in firmware_paths:
                try:
                    collection = await self._get(path)
                except AuthError:
                    raise
                except Exception:
                    continue
                for oid in self._member_ids(collection):
                    try:
                        firmware = await self._get(oid)
                    except AuthError:
                        raise
                    except Exception:
                        continue
                    name = str(firmware.get("Name") or firmware.get("SoftwareId") or
                               firmware.get("Id") or "").casefold()
                    if "uboot" not in name:
                        continue
                    version = self._clean(firmware.get("Version"))
                    if not version:
                        continue
                    if "backup" in name or "备" in name:
                        uboot_backup = version
                    else:
                        uboot_main = version
                if uboot_main or uboot_backup:
                    break
        except AuthError:
            raise
        except Exception:
            pass

        return {
            "product_name": _system_product_name(sys) or self._clean(chassis_oem.get("ProductName")),
            "asset_tag": self._clean(sys.get("AssetTag") or chassis.get("AssetTag")),
            "product_location": self._clean(
                chassis_oem.get("DeviceLocation") or chassis.get("DeviceLocator") or
                sys_oem.get("DeviceLocation") or manager_oem.get("DeviceLocation")
            ),
            "board_id": self._clean(mainboard.get("BoardId")),
            "mainboard_vendor": self._clean(mainboard.get("Manufacturer")),
            "mainboard_model": self._clean(
                mainboard.get("ProductName") or mainboard.get("BoardName") or
                mainboard.get("Model")
            ),
            "mainboard_name": self._clean(mainboard.get("BoardName")),
            "cpld_version": self._clean(
                mainboard.get("CPLDVersion") or sys_oem.get("CPLDVersion")
            ),
            "mainboard_serial": self._clean(mainboard.get("SerialNumber")),
            "mainboard_part_number": self._clean(
                mainboard.get("PartNumber") or mainboard.get("BoardPartNum")
            ),
            "psu_version": self._clean(sys_oem.get("PSUVersion")),
            "bmc_oem_version": self._clean(sys_oem.get("BMCVersion")),
            "pcb_version": self._clean(mainboard.get("PCBVersion")),
            "mainboard_manufacture_date": self._clean(mainboard.get("ManufactureDate")),
            "ibmc_main_uboot": uboot_main,
            "ibmc_backup_uboot": uboot_backup,
        }

    async def get_inventory(self) -> dict[str, Any]:
        """尽力从 Redfish 采集库存明细，各分区独立容错（失败置空不影响其他）。"""
        self._collect_warnings = []
        sys = await self._system_doc()
        inv: dict[str, Any] = {
            "cpu": {},
            "processors": [],
            "memory": {},
            "dimms": [],
            "drives": [],
            "controllers": [],
            "volumes": [],
            "nics": [],
            "pci_devices": [],
            "psus": [],
            "motherboards": [],
            "boards": [],
            "network_adapters": [],
            "network_ports": [],
            "bbus": [],
            "gpus": [],
            "bmc_config": {},
            "firmware": [],
            "sensors": {"temperatures": [], "fans": []},
            "slots": {},
        }

        try:
            chassis = await self._get(await self._chassis_id())
            mainboard = self._oem(chassis).get("Mainboard")
            if isinstance(mainboard, dict) and mainboard:
                inv["motherboards"].append({
                    "name": mainboard.get("BoardName") or "Mainboard",
                    "model": mainboard.get("BoardName"),
                    "serial": mainboard.get("SerialNumber"),
                    "manufacturer": self._oem(chassis).get("BoardManufacturer"),
                    "part_number": mainboard.get("PartNumber"),
                    "health": (chassis.get("Status") or {}).get("Health"),
                })
        except Exception:
            pass

        # CPU
        try:
            path = sys.get("Processors", {}).get("@odata.id")
            if path:
                data = await self._get(path)
                member_ids = self._member_ids(data)
                models = []
                cores = threads = 0
                max_speed = None
                for proc in await self._get_members(member_ids):
                    if proc is None:
                        continue
                    models.append(proc.get("Model"))
                    oem = self._oem(proc)
                    inv["processors"].append({
                        "name": proc.get("Name") or proc.get("Id"),
                        "socket": proc.get("Socket"),
                        "model": proc.get("Model"),
                        "manufacturer": proc.get("Manufacturer"),
                        "serial": proc.get("SerialNumber") or oem.get("SerialNumber"),
                        "part_number": proc.get("PartNumber") or oem.get("PartNumber"),
                        "total_cores": proc.get("TotalCores"),
                        "total_threads": proc.get("TotalThreads"),
                        "enabled_cores": proc.get("TotalEnabledCores"),
                        "enabled_threads": oem.get("TotalEnabledThreads"),
                        "processor_id": (proc.get("ProcessorId") or {}).get("IdentificationRegisters"),
                        "max_speed_mhz": proc.get("MaxSpeedMHz"),
                        "current_speed_mhz": proc.get("CurrentSpeedMHz") or oem.get("FrequencyMHz"),
                        "tdp_watts": proc.get("TDPWatts"),
                        "l3_cache_kib": oem.get("L3CacheKiB"),
                        "l1_cache_kib": oem.get("L1CacheKiB"),
                        "l2_cache_kib": oem.get("L2CacheKiB"),
                        "other_parameters": oem.get("OtherParameters"),
                        "state": (proc.get("Status") or {}).get("State"),
                        "temperature_celsius": oem.get("Temperature"),
                        "health": (proc.get("Status") or {}).get("Health"),
                    })
                    cores += int(proc.get("TotalCores") or 0)
                    threads += int(proc.get("TotalThreads") or 0)
                    if proc.get("MaxSpeedMHz"):
                        max_speed = proc.get("MaxSpeedMHz")
                summary = data.get("ProcessorSummary") or sys.get("ProcessorSummary") or {}
                count = len(models) or int(summary.get("Count") or 0)
                inv["cpu"] = {
                    "count": count or None,
                    "model": next((m for m in models if m and m != "NA"), None) or summary.get("Model"),
                    "total_cores": cores or None,
                    "total_threads": threads or None,
                    "max_speed_mhz": max_speed,
                    "summary": summary,
                }
                if not models and member_ids:
                    self._collect_warnings.append("CPU 明细读取失败（设备可能处于下电状态）")
                elif models and summary.get("Count") and len(models) != int(summary["Count"]):
                    # 读到的颗数与 Summary 不符：说明有处理器读失败，
                    # 不提示的话核数统计会偏小且看不出原因
                    self._collect_warnings.append(
                        f"CPU 明细不全：读到 {len(models)} 颗，摘要声明 {summary['Count']} 颗"
                        "（设备可能处于下电状态）"
                    )
        except Exception as exc:
            self._collect_warnings.append(f"CPU 资源不可用：{_brief(exc)}")

        # 内存（逐条 DIMM 明细）
        try:
            path = sys.get("Memory", {}).get("@odata.id")
            summary = sys.get("MemorySummary") or {}
            total_gb = summary.get("TotalSystemMemoryGiB")
            total_mib = summary.get("TotalSystemMemoryMiB")
            if path:
                data = await self._get(path)
                summary = data.get("MemorySummary") or summary
                total_gb = total_gb or summary.get("TotalSystemMemoryGiB")
                total_mib = total_mib or summary.get("TotalSystemMemoryMiB")
                for dimm in await self._get_members(self._member_ids(data)):
                    if dimm is None:
                        continue
                    inv["dimms"].append({
                        "name": dimm.get("Name"),
                        "capacity_gb": (dimm.get("CapacityMiB") or 0) // 1024,
                        "capacity_mb": dimm.get("CapacityMiB"),
                        "type": dimm.get("MemoryDeviceType"),
                        "speed_mhz": dimm.get("OperatingSpeedMhz"),
                        "configured_speed_mts": dimm.get("OperatingSpeedMhz"),
                        "max_speed_mhz": max(dimm.get("AllowedSpeedsMHz") or [dimm.get("OperatingSpeedMhz") or 0]) or None,
                        "max_speed_mts": max(dimm.get("AllowedSpeedsMHz") or [dimm.get("OperatingSpeedMhz") or 0]) or None,
                        "manufacturer": dimm.get("Manufacturer"),
                        "part_number": dimm.get("PartNumber"),
                        "serial": dimm.get("SerialNumber"),
                        "device_locator": dimm.get("DeviceLocator") or dimm.get("Name"),
                        "rank_count": dimm.get("RankCount"),
                        "data_width_bits": dimm.get("DataWidthBits"),
                        "firmware": dimm.get("FirmwareRevision"),
                        "voltage_mv": self._oem(dimm).get("MinVoltageMillivolt"),
                        "type_detail": self._oem(dimm).get("TypeDetail") or self._oem(dimm).get("Rank"),
                        "bom_number": self._oem(dimm).get("BomNumber"),
                        "manufacturing_date": self._oem(dimm).get("ManufacturingDate"),
                        "position": self._oem(dimm).get("Position"),
                        "ecc_count": self._oem(dimm).get("EccCount"),
                        "rank": self._oem(dimm).get("Rank"),
                        "installed": bool(dimm.get("CapacityMiB")),
                        "health": (dimm.get("Status") or {}).get("Health"),
                    })
            # 总量兜底：Summary 没给 GiB 时先用 MiB 换算，再用逐条 DIMM 累加，
            # 否则"内存"一行只能显示"—"，而明细其实采到了
            if not total_gb and total_mib:
                total_gb = round(int(total_mib) / 1024)
            if not total_gb and inv["dimms"]:
                total_gb = sum(d.get("capacity_gb") or 0 for d in inv["dimms"]) or None
            inv["memory"] = {
                "total_gb": total_gb,
                "health": (summary.get("Status") or {}).get("Health"),
                "dimm_count": len(inv["dimms"]),
            }
            if not inv["dimms"] and path:
                self._collect_warnings.append("内存明细读取失败（设备可能处于下电状态）")
        except Exception as exc:
            self._collect_warnings.append(f"内存资源不可用：{_brief(exc)}")

        # RAID 卡 + 硬盘（优先走 Systems/Storage；为空时回退 Chassis/PCIeDevices + Drives）
        # 浪潮老版本把集合放在 .../Storages（复数），且成员可能返回 500，需逐项容错
        try:
            path = (sys.get("Storage") or {}).get("@odata.id")
            if not path:
                path = f"{self._system()}/Storages"
            data = await self._get(path)
            controller_ids = self._member_ids(data)
            controllers = await self._get_members(controller_ids)
            drive_ids = []
            for ctrl in controllers:
                for drive in (ctrl or {}).get("Drives", []) or []:
                    drive_id = drive if isinstance(drive, str) else (drive or {}).get("@odata.id")
                    if drive_id:
                        drive_ids.append(drive_id)
            drive_docs = dict(zip(drive_ids, await self._get_members(drive_ids)))
            for oid, ctrl in zip(controller_ids, controllers):
                if ctrl is None:
                    # 单项失败会让 controllers/drives 少一条，必须留痕：
                    # 否则"采集成功但只有一半盘"与"设备就这么多盘"无法区分
                    self._collect_warnings.append(f"存储控制器 {oid} 读取失败：请求失败或超时")
                    continue
                if not ctrl:
                    continue
                for controller in ctrl.get("StorageControllers") or [{}]:
                    controller_oem = self._oem(controller)
                    inv["controllers"].append({
                        "path": oid,
                        "board_path": (controller_oem.get("AssociatedCard") or {}).get("@odata.id"),
                        "product_name": _board_product_name(controller),
                        "name": controller.get("Name") or ctrl.get("Name"),
                        "model": controller.get("Model") or controller.get("CardModel"),
                        "device_model": controller.get("CardModel") or controller.get("Model"),
                        "manufacturer": controller.get("Manufacturer") or controller.get("CardManufacturer"),
                        "serial": controller.get("SerialNumber"),
                        "part_number": controller.get("PartNumber"),
                        "firmware": controller.get("FirmwareVersion"),
                        "cache_mib": (controller.get("CacheSummary") or {}).get("TotalCacheSizeMiB"),
                        "speed_gbps": controller.get("SpeedGbps"),
                        "supported_raid_levels": controller_oem.get("SupportedRAIDLevels") or controller.get("SupportedRAIDTypes"),
                        "work_mode": controller_oem.get("Mode") or controller.get("WorkMode"),
                        "sas_address": controller_oem.get("SASAddress"),
                        "stripe_min_bytes": controller_oem.get("MinStripeSizeBytes"),
                        "stripe_max_bytes": controller_oem.get("MaxStripeSizeBytes"),
                        "cache_pinned": controller_oem.get("CachePinnedState"),
                        "copyback": controller_oem.get("CopyBackState"),
                        "smart_copyback": controller_oem.get("SmarterCopyBackState"),
                        "jbod_enabled": controller_oem.get("JBODState"),
                        "configuration_version": controller_oem.get("ConfigurationVersion"),
                        "bbu_name": controller_oem.get("CapacitanceName"),
                        "bbu_state": (controller_oem.get("CapacitanceStatus") or {}).get("State"),
                        "bbu_health": (controller_oem.get("CapacitanceStatus") or {}).get("Health"),
                        "maintain_pd_fail_history": controller_oem.get("MaintainPDFailHistory"),
                        "boot_devices": controller_oem.get("BootDevices"),
                        "memory_size_mib": controller_oem.get("MemorySizeMiB"),
                        "pcie_link_width": controller_oem.get("PCIeLinkWidth"),
                        "bdf": controller_oem.get("BDF"),
                        "oob_supported": controller_oem.get("OOBSupport"),
                        "controller_type": controller_oem.get("Type"),
                        "health": (controller.get("Status") or {}).get("Health"),
                    })
                for d in ctrl.get("Drives", []) or []:
                    d_oid = d if isinstance(d, str) else (d or {}).get("@odata.id")
                    if not d_oid:
                        continue
                    dd = drive_docs.get(d_oid)
                    if dd is None:
                        self._collect_warnings.append(f"硬盘 {d_oid} 读取失败：请求失败或超时")
                        continue
                    inv["drives"].append({
                        "name": dd.get("Name"),
                        "model": dd.get("Model"),
                        "capacity_gb": round((dd.get("CapacityBytes") or 0) / 1024 ** 3),
                        "media": dd.get("MediaType"),
                        "protocol": dd.get("Protocol"),
                        "manufacturer": dd.get("Manufacturer"),
                        "serial": dd.get("SerialNumber"),
                        "part_number": dd.get("PartNumber"),
                        "firmware": dd.get("Revision") or dd.get("FirmwareVersion"),
                        "health": (dd.get("Status") or {}).get("Health"),
                    })
        except AuthError:
            raise
        except Exception as exc:
            self._collect_warnings.append(f"存储资源不可用：{_brief(exc)}")

        # 硬盘回退：Chassis/<id>/Drives（部分机型 Storage 资源为空但 Chassis Drives 有数据）
        try:
            detailed_drives = await self.list_drives()
            if detailed_drives:
                inv["drives"] = detailed_drives
            inv["volumes"] = await self.list_volumes()
        except AuthError:
            raise
        except Exception as exc:
            self._collect_warnings.append(f"RAID 明细读取失败：{_brief(exc)}")

        if not inv["drives"]:
            try:
                cid = await self._chassis_id()
                drives = await self._get(f"{cid}/Drives")
                drive_ids = self._member_ids(drives)
                for oid, dd in zip(drive_ids, await self._get_members(drive_ids)):
                    if dd is None:
                        self._collect_warnings.append(f"硬盘 {oid} 读取失败：请求失败或超时")
                        continue
                    inv["drives"].append({
                        "name": dd.get("Name"),
                        "model": dd.get("Model"),
                        "capacity_gb": round((dd.get("CapacityBytes") or 0) / 1024 ** 3),
                        "media": dd.get("MediaType"),
                        "protocol": dd.get("Protocol"),
                        "manufacturer": dd.get("Manufacturer"),
                        "serial": dd.get("SerialNumber"),
                        "part_number": dd.get("PartNumber"),
                        "firmware": dd.get("Revision") or dd.get("FirmwareVersion"),
                        "health": (dd.get("Status") or {}).get("Health"),
                    })
            except AuthError:
                raise
            except Exception:
                # 回退路径本身就是"试试看"，Chassis/Drives 不存在属正常情况，
                # 此处不写告警，避免给正常机型制造噪音；主路径的失败已在上面记录
                pass

        if not inv["drives"]:
            # 主路径与回退都没读到盘：必须留痕，否则"采集成功但一块盘都没有"
            # 与"设备真没插盘"无法区分，现场会误判成采集功能坏了
            self._collect_warnings.append(
                "未采集到硬盘（Systems/Storage 与 Chassis/Drives 均为空，"
                "设备可能处于下电状态或未插盘）"
            )

        # PCIe 设备（可识别 RAID 卡 / 网卡型号，Storage 为空时尤其有用）
        try:
            cid = await self._chassis_id()
            chassis = await self._get(cid)
            max_num = self._oem(chassis).get("DeviceMaxNum") or {}
            if max_num:
                inv["slots"].update({
                    "cpu": max_num.get("CPUNum"),
                    "memory": max_num.get("MemoryNum"),
                    "disk": max_num.get("DiskNum"),
                    "pcie": max_num.get("PCIeNum"),
                    "psu": max_num.get("PowerSupplyNum"),
                    "fan": max_num.get("FanNum"),
                    "bbu": max_num.get("BackupBatteryUnitNum"),
                })
            pcie = await self._get(f"{cid}/PCIeDevices")
            for oid, dev in zip(self._member_ids(pcie), await self._get_members(self._member_ids(pcie))):
                if dev is None:
                    continue
                oem = self._oem(dev)
                item = {
                    "id": dev.get("Id") or oid.rstrip("/").split("/")[-1],
                    "path": dev.get("@odata.id") or oid,
                    "name": dev.get("Name"),
                    "model": dev.get("Model"),
                    "manufacturer": dev.get("Manufacturer"),
                    "device_type": dev.get("DeviceType"),
                    "description": dev.get("Description"),
                    "serial": dev.get("SerialNumber"),
                    "part_number": dev.get("PartNumber"),
                    "firmware": dev.get("FirmwareVersion"),
                    "card_model": dev.get("CardModel"),
                    "product_name": oem.get("ProductName") or dev.get("Name"),
                    "manufacturer_id": oem.get("ManufacturerID") or oem.get("VendorID") or oem.get("VenderID"),
                    "device_id": oem.get("DeviceID"),
                    "subsystem_vendor_id": oem.get("SubsystemVendorID") or oem.get("SubsystemVenderID"),
                    "subsystem_device_id": oem.get("SubsystemDeviceID"),
                    "chip_manufacturer": oem.get("ChipManufacturer"),
                    "chip_model": oem.get("ChipModel") or dev.get("Model"),
                    "bus": oem.get("RootBDF") or oem.get("BDF"),
                    "slot_number": oem.get("SlotNumber") or dev.get("SlotNumber"),
                    "position": oem.get("DeviceLocator") or oem.get("Position") or dev.get("Location"),
                    "associated_resource": oem.get("AssociatedResource"),
                    "pcb_version": oem.get("PCBVersion"),
                    "bom_number": oem.get("BomNumber"),
                    "link_speed_gtps": oem.get("LinkSpeedGTps"),
                    "lanes_in_use": (dev.get("PCIeInterface") or {}).get("LanesInUse"),
                    "max_lanes": (dev.get("PCIeInterface") or {}).get("Maxlanes"),
                    "state": (dev.get("Status") or {}).get("State"),
                    "health": (dev.get("Status") or {}).get("Health"),
                    "raw": dev,
                }
                inv["pci_devices"].append(item)
                device_text = " ".join(str(item.get(key) or "") for key in (
                    "name", "model", "description", "device_type", "chip_model",
                )).lower()
                if any(word in device_text for word in ("gpu", "nvidia", "amd radeon", "tesla", "a100", "h100")):
                    inv["gpus"].append(item)
                # 从 PCIe 设备补充 RAID 卡信息（名称含 RAID）
                name = (dev.get("Name") or "").upper()
                if "RAID" in name and not any(c.get("name") == dev.get("Name") for c in inv["controllers"]):
                    inv["controllers"].append({
                        "name": dev.get("Name"),
                        "model": dev.get("Model"),
                        "firmware": None,
                            "manufacturer": dev.get("Manufacturer"),
                            "serial": dev.get("SerialNumber"),
                            "part_number": dev.get("PartNumber"),
                            "health": (dev.get("Status") or {}).get("Health"),
                    })
        except Exception as exc:
            self._collect_warnings.append(f"PCIe 设备不可用：{_brief(exc)}")

        # 网卡（MAC / 速率 / 链路状态）：Systems 下不可用时回退 Managers 下的带外网卡
        try:
            path = (sys.get("EthernetInterfaces") or {}).get("@odata.id")
            if not path:
                path = f"{self._system()}/EthernetInterfaces"
            before = len(self._collect_warnings)
            nics = await self._collect_nics(path)
            if not nics:
                mgr = await self.manager_path()
                if mgr:
                    nics = await self._collect_nics(f"{mgr}/EthernetInterfaces")
            # 回退成功时丢弃主路径产生的告警，避免误导
            if nics and len(self._collect_warnings) > before:
                del self._collect_warnings[before:]
            if not nics:
                self._collect_warnings.append("网卡资源不可用（Systems 与 Managers 下均未取到）")
            inv["nics"] = nics
            for device in inv["pci_devices"]:
                adapter_name = str(device.get("card_model") or device.get("model") or "").casefold()
                if not adapter_name:
                    continue
                for nic in nics:
                    nic_text = f"{nic.get('name') or ''} {nic.get('model') or ''}".casefold()
                    if adapter_name not in nic_text:
                        continue
                    for key in ("serial", "part_number", "manufacturer", "firmware"):
                        if not nic.get(key) and device.get(key):
                            nic[key] = device.get(key)
        except AuthError:
            # 认证失败必须向上抛：吞掉会让"密码错误"伪装成"采集成功但网卡为空"，
            # 用户拿到一份残缺数据还以为设备就是没有网卡信息
            raise
        except Exception as exc:
            self._collect_warnings.append(f"网卡资源不可用：{_brief(exc)}")

        await self._collect_boards(inv)
        await self._collect_network_adapters(inv)
        await self._collect_bbus(inv)

        # 电源 / 散热传感器（浪潮老版本主机下电时 Power/Thermal 返回 500，逐项容错）
        try:
            cid = await self._chassis_id()
            if cid:
                try:
                    pw = await self._get(f"{cid}/Power")
                    for ps in pw.get("PowerSupplies", []) or []:
                        psu_oem = self._oem(ps)
                        inv["psus"].append({
                            "slot_number": psu_oem.get("SlotNumber") or ps.get("MemberId"),
                            "name": ps.get("Name"),
                            "model": ps.get("Model"),
                            "manufacturer": ps.get("Manufacturer"),
                            "type": ps.get("PowerSupplyType"),
                            "capacity_w": ps.get("PowerCapacityWatts"),
                            "output_w": ps.get("LastPowerOutputWatts"),
                            "input_v": ps.get("LineInputVoltage"),
                            "input_w": ps.get("PowerInputWatts"),
                            "input_power_w": psu_oem.get("PowerInputWatts") or ps.get("PowerInputWatts"),
                            "output_power_w": psu_oem.get("PowerOutputWatts") or ps.get("PowerOutputWatts"),
                            "output_v": psu_oem.get("OutputVoltage"),
                            "input_current_a": psu_oem.get("InputAmperage"),
                            "output_current_a": psu_oem.get("OutputAmperage"),
                            "input_frequency_hz": psu_oem.get("InputFrequencyHz"),
                            "position": psu_oem.get("Position"),
                            "active_standby": psu_oem.get("ActiveStandby"),
                            "serial": ps.get("SerialNumber"),
                            "part_number": ps.get("PartNumber"),
                            "firmware": ps.get("FirmwareVersion"),
                            "health": (ps.get("Status") or {}).get("Health"),
                            "state": (ps.get("Status") or {}).get("State"),
                            "raw": ps,
                        })
                except AuthError:
                    raise
                except Exception as exc:
                    # 不能静默 pass：psus 为空时用户无从区分"设备没有电源信息"
                    # 与"读取超时/500 被跳过"，这是排查采集不全的关键线索
                    self._collect_warnings.append(f"电源资源不可用：{_brief(exc)}")
                try:
                    th = await self._get(f"{cid}/Thermal")
                    for t in th.get("Temperatures", []) or []:
                        inv["sensors"]["temperatures"].append({
                            "name": t.get("Name"),
                            "celsius": t.get("ReadingCelsius"),
                            "health": (t.get("Status") or {}).get("Health"),
                        })
                    for f in th.get("Fans", []) or []:
                        inv["sensors"]["fans"].append({
                            "name": f.get("Name"),
                            "reading": f.get("Reading"),
                            "unit": f.get("ReadingUnits"),
                            "health": (f.get("Status") or {}).get("Health"),
                        })
                except AuthError:
                    raise
                except Exception as exc:
                    self._collect_warnings.append(f"散热传感器不可用：{_brief(exc)}")
        except AuthError:
            raise
        except Exception as exc:
            self._collect_warnings.append(f"机箱资源不可用：{_brief(exc)}")

        # 固件清单（BMC / BIOS / RAID 卡 / 背板 / 网卡固件版本）
        # 现场核对"这台机器各部件什么版本"就靠它；机型库只给标配，实机以这里为准
        await self._collect_firmware(inv)
        await self._collect_bmc_config(inv)

        # 采集告警：记录哪些分区因设备侧异常而为空，便于前端给出准确提示
        inv["warnings"] = self._collect_warnings

        return inv

    async def _collect_firmware(self, inv: dict[str, Any]) -> None:
        """采集固件版本清单（FirmwareInventory / SoftwareInventory）。

        标准路径在 ``/redfish/v1/UpdateService/FirmwareInventory``；部分机型
        （鲲鹏、老固件）只挂在 Chassis 下或改叫 SoftwareInventory，逐个尝试。
        单项失败只留告警，不影响其他分区。
        """
        cid = ""
        try:
            cid = await self._chassis_id()
        except Exception:
            pass
        candidates = [
            "/redfish/v1/UpdateService/FirmwareInventory",
            "/redfish/v1/UpdateService/SoftwareInventory",
        ]
        if cid:
            candidates += [f"{cid}/FirmwareInventory", f"{cid}/SoftwareInventory"]

        items: list[dict[str, Any]] = []
        for coll in candidates:
            try:
                data = await self._get(coll)
            except AuthError:
                raise
            except Exception:
                continue
            member_ids = self._member_ids(data)
            for oid, fw in zip(member_ids, await self._get_members(member_ids)):
                if fw is None:
                    self._collect_warnings.append(f"固件条目 {oid} 读取失败：请求失败或超时")
                    continue
                if not fw:
                    continue
                version = self._clean(fw.get("Version"))
                items.append({
                    "id": fw.get("Id"),
                    "name": fw.get("Name") or fw.get("SoftwareId") or fw.get("Id"),
                    "version": version,
                    "updateable": fw.get("Updateable"),
                    "health": (fw.get("Status") or {}).get("Health"),
                    "release_date": self._clean(fw.get("ReleaseDate")),
                })
            if items:
                break
        # 固件清单的价值在版本号：老固件会返回一批既无版本又无名称的占位成员，
        # 过滤掉避免前端展示一堆空行
        inv["firmware"] = [i for i in items if i.get("version")]

    async def _collect_nics(self, path: str) -> list[dict[str, Any]]:
        """采集指定集合下的网卡明细；集合不存在或返回异常时返回空列表。"""
        out: list[dict[str, Any]] = []
        try:
            data = await self._get(path)
        except AuthError:
            raise
        except Exception:
            self._collect_warnings.append(f"网卡资源不可用：{path}")
            return out
        for nic in await self._get_members(self._member_ids(data)):
            if nic is None:
                continue
            out.append({
                "name": nic.get("Name") or nic.get("Id"),
                "mac": nic.get("PermanentMACAddress") or nic.get("MACAddress"),
                "speed_mbps": nic.get("SpeedMbps"),
                "link_status": nic.get("LinkStatus"),
                "enabled": nic.get("InterfaceEnabled"),
                "manufacturer": nic.get("Manufacturer"),
                "model": nic.get("Model") or self._oem(nic).get("NetworkAdapterName"),
                "serial": nic.get("SerialNumber"),
                "part_number": nic.get("PartNumber"),
                "firmware": nic.get("FirmwareVersion"),
                "bdf": self._oem(nic).get("BDF"),
                "health": (nic.get("Status") or {}).get("Health"),
            })
        return out

    async def _collect_boards(self, inv: dict[str, Any]) -> None:
        """采集主板、RAID 卡、背板、OCP 卡等板卡级序列号与版本。"""
        try:
            cid = await self._chassis_id()
            chassis = await self._get(cid)
            path = self._oem(chassis).get("Boards", {}).get("@odata.id")
            path = path or f"{cid}/Boards"
            collection = await self._get(path)
            member_ids = self._member_ids(collection)
            for oid, board in zip(member_ids, await self._get_members(member_ids)):
                if board is None:
                    self._collect_warnings.append(f"板卡 {oid} 读取失败：请求失败或超时")
                    continue
                product_name = (
                    _board_product_name(board)
                    or _BOARD_PRODUCT_NAMES_BY_PART.get(str(board.get("PartNumber") or "").strip())
                )
                item = {
                    "id": board.get("Id"),
                    "path": board.get("@odata.id") or oid,
                    "name": board.get("Name") or board.get("DeviceLocator"),
                    "device_type": board.get("DeviceType") or board.get("Description"),
                    "model": product_name or board.get("BoardName"),
                    "product_name": product_name,
                    "description": board.get("Description"),
                    "device_model": board.get("Description"),
                    "board_name": board.get("BoardName"),
                    "board_id": board.get("BoardId"),
                    "card_no": board.get("CardNo"),
                    "slot_number": board.get("SlotNumber") or board.get("CardNo") or board.get("PositionId"),
                    "position_id": board.get("PositionId"),
                    "location": board.get("Location"),
                    "device_locator": board.get("DeviceLocator"),
                    "manufacturer": board.get("Manufacturer"),
                    "serial": self._clean(board.get("SerialNumber")),
                    "part_number": board.get("PartNumber"),
                    "firmware": board.get("CPLDVersion"),
                    "cpld_version": board.get("CPLDVersion"),
                    "pcb_version": board.get("PCBVersion"),
                    "component_unique_id": board.get("ComponentUniqueID"),
                    "link_width": board.get("LinkWidth"),
                    "link_speed": board.get("LinkSpeed"),
                    "power_watts": board.get("PowerWatts"),
                    "m2_device1_presence": board.get("M2Device1Presence"),
                    "m2_device2_presence": board.get("M2Device2Presence"),
                    "retrier_version": board.get("RetimerVersion"),
                    "manufacture_date": board.get("ManufactureDate"),
                    "associated_resource": board.get("AssociatedResource"),
                    "position": board.get("Location") or board.get("DeviceLocator") or board.get("PositionId"),
                    "supported_raid_levels": board.get("SupportedRAIDLevels"),
                    "pch_model": board.get("PchModel"),
                    "health": (board.get("Status") or {}).get("Health"),
                    "raw": board,
                }
                inv["boards"].append(item)
                device_type = str(item.get("device_type") or "").casefold()
                if any(word in device_type for word in ("pcie", "pci", "raid", "nic", "ocp", "riser", "gpu")):
                    duplicate = any(
                        (item.get("serial") and item["serial"] == device.get("serial"))
                        or item.get("path") == device.get("path")
                        for device in inv["pci_devices"]
                    )
                    if not duplicate:
                        inv["pci_devices"].append({
                            **item,
                            "card_model": item.get("device_model"),
                            "bus": item.get("board_id"),
                            "link_speed_gtps": item.get("link_speed"),
                            "lanes_in_use": item.get("link_width"),
                        })
                if str(item.get("device_type") or "").casefold() == "mainboard":
                    inv["motherboards"].append(item)
            for board in inv["boards"]:
                for controller in inv["controllers"]:
                    matched = bool(
                        (controller.get("board_path") and controller["board_path"] == board.get("path"))
                        or (board.get("serial") and board["serial"] == controller.get("serial"))
                    )
                    if matched:
                        for key in ("serial", "part_number", "manufacturer", "firmware", "pcb_version",
                                    "manufacture_date", "associated_resource", "position",
                                    "device_model"):
                            if not controller.get(key) and board.get(key):
                                controller[key] = board.get(key)
                        if not controller.get("model"):
                            controller["model"] = board.get("device_model") or board.get("model")
                        if controller.get("model"):
                            memory_mib = controller.get("memory_size_mib")
                            suffix = f" {memory_mib // 1024}GB" if memory_mib else ""
                            if suffix and not controller["model"].endswith(suffix):
                                controller["name"] = f"{controller['model']}{suffix}"
                            else:
                                controller["name"] = controller["model"]
                            board.update({
                                "controller_name": controller["name"],
                                "controller_model": controller["model"],
                                "product_name": board.get("product_name") or controller.get("product_name"),
                                "model": board.get("model") or controller.get("product_name") or board.get("board_name"),
                                "firmware": controller.get("firmware"),
                                "health": controller.get("health"),
                                "link_width": controller.get("pcie_link_width"),
                                "link_speed": controller.get("speed_gbps"),
                                "root_bdf": controller.get("bdf"),
                            })
                            for device in inv["pci_devices"]:
                                if device.get("path") == board.get("path"):
                                    device.update({
                                        "controller_name": controller["name"],
                                        "controller_model": controller["model"],
                                        "product_name": device.get("product_name") or controller.get("product_name"),
                                        "model": device.get("model") or controller.get("product_name"),
                                        "firmware": controller.get("firmware"),
                                        "health": controller.get("health"),
                                        "link_speed_gtps": controller.get("speed_gbps"),
                                        "lanes_in_use": controller.get("pcie_link_width"),
                                        "root_bdf": controller.get("bdf"),
                                    })
                for nic in inv["nics"]:
                    nic_text = f"{nic.get('name') or ''} {nic.get('model') or ''}".casefold()
                    board_text = f"{board.get('name') or ''} {board.get('model') or ''}".casefold()
                    matched = bool(board.get("serial") and board["serial"] == nic.get("serial"))
                    matched = matched or (board_text and board_text in nic_text)
                    if matched:
                        for key in ("serial", "part_number", "manufacturer", "firmware",
                                    "pcb_version", "manufacture_date", "associated_resource"):
                            if not nic.get(key) and board.get(key):
                                nic[key] = board.get(key)
                for device in inv["pci_devices"]:
                    device_text = f"{device.get('name') or ''} {device.get('model') or ''}".casefold()
                    board_text = f"{board.get('name') or ''} {board.get('model') or ''}".casefold()
                    matched = bool(board.get("serial") and board["serial"] == device.get("serial"))
                    matched = matched or bool(board_text and board_text in device_text)
                    matched = matched or bool(str(device.get("name") or "").casefold() and
                        str(device.get("name") or "").casefold() in board_text)
                    if not matched:
                        continue
                    for key in ("serial", "part_number", "manufacturer", "firmware",
                                "pcb_version", "manufacture_date", "associated_resource", "position"):
                        if not device.get(key) and board.get(key):
                            device[key] = board.get(key)
        except AuthError:
            raise
        except Exception as exc:
            self._collect_warnings.append(f"板卡资源不可用：{_brief(exc)}")

    async def _collect_network_adapters(self, inv: dict[str, Any]) -> None:
        """采集网卡芯片、板卡版本、资源归属和每个物理端口状态。"""
        try:
            cid = await self._chassis_id()
            collection = await self._get(f"{cid}/NetworkAdapters")
            member_ids = self._member_ids(collection)
            for oid, adapter in zip(member_ids, await self._get_members(member_ids)):
                if adapter is None:
                    self._collect_warnings.append(f"网卡适配器 {oid} 读取失败：请求失败或超时")
                    continue
                oem = self._oem(adapter)
                adapter_name = oem.get("Name") or adapter.get("Name") or adapter.get("Id")
                item = {
                    "name": adapter_name,
                    "model": adapter.get("Model"),
                    "card_model": oem.get("CardModel"),
                    "manufacturer": adapter.get("Manufacturer"),
                    "card_manufacturer": oem.get("CardManufacturer"),
                    "serial": self._clean(adapter.get("SerialNumber")),
                    "part_number": self._clean(adapter.get("PartNumber")),
                    "firmware": oem.get("FirmwareVersion") or adapter.get("FirmwareVersion"),
                    "pcb_version": oem.get("PCBVersion"),
                    "root_bdf": oem.get("RootBDF"),
                    "associated_resource": oem.get("AssociatedResource"),
                    "position": oem.get("DeviceLocator") or oem.get("Position"),
                    "health": (adapter.get("Status") or {}).get("Health"),
                }
                for board in inv["boards"]:
                    board_text = f"{board.get('name') or ''} {board.get('model') or ''}".casefold()
                    adapter_text = f"{item.get('name') or ''} {item.get('card_model') or ''}".casefold()
                    matched = bool(board.get("serial") and board["serial"] == item.get("serial"))
                    matched = matched or bool(board_text and board_text in adapter_text)
                    matched = matched or bool(str(item.get("name") or "").casefold() and
                        str(item.get("name") or "").casefold() in board_text)
                    matched = matched or bool(str(item.get("card_model") or "").casefold() and
                        str(item.get("card_model") or "").casefold() in board_text)
                    if not matched:
                        continue
                    for key in ("serial", "part_number", "manufacturer", "firmware",
                                "pcb_version", "manufacture_date", "associated_resource", "position"):
                        if not item.get(key) and board.get(key):
                            item[key] = board.get(key)
                inv["network_adapters"].append(item)
                for nic in inv["nics"]:
                    nic_text = f"{nic.get('name') or ''} {nic.get('model') or ''}".casefold()
                    if str(adapter_name).casefold() not in nic_text and str(item.get("card_model") or "").casefold() not in nic_text:
                        continue
                    for key in ("model", "manufacturer", "serial", "part_number", "firmware",
                                "pcb_version", "associated_resource", "position"):
                        if not nic.get(key) and item.get(key):
                            nic[key] = item.get(key)
                    nic["root_bdf"] = nic.get("root_bdf") or item.get("root_bdf")
                    nic["card_model"] = nic.get("card_model") or item.get("card_model")
                ports_path = (adapter.get("NetworkPorts") or {}).get("@odata.id")
                if not ports_path:
                    continue
                try:
                    ports = await self._get(ports_path)
                except AuthError:
                    raise
                except Exception as exc:
                    self._collect_warnings.append(f"网卡端口 {ports_path} 读取失败：{_brief(exc)}")
                    continue
                for port_oid in self._member_ids(ports):
                    try:
                        port = await self._get(port_oid)
                    except AuthError:
                        raise
                    except Exception as exc:
                        self._collect_warnings.append(f"网卡端口 {port_oid} 读取失败：{_brief(exc)}")
                        continue
                    port_oem = self._oem(port)
                    mac = (port.get("AssociatedNetworkAddresses") or [None])[0]
                    port_item = {
                        "adapter_name": adapter_name,
                        "name": port.get("Name") or port.get("PhysicalPortNumber"),
                        "port_number": port.get("PhysicalPortNumber"),
                        "link_status": port.get("LinkStatus"),
                        "mac": mac,
                        "max_speed": port_oem.get("PortMaxSpeed"),
                        "port_type": port_oem.get("PortType"),
                        "bdf": port_oem.get("BDF"),
                        "firmware": port_oem.get("FirmwarePackageVersion"),
                        "health": (port.get("Status") or {}).get("Health"),
                    }
                    inv["network_ports"].append(port_item)
                    for nic in inv["nics"]:
                        if mac and nic.get("mac") == mac:
                            nic.update({
                                "link_status": port_item["link_status"],
                                "port_number": port_item["port_number"],
                                "max_speed": port_item["max_speed"],
                                "port_type": port_item["port_type"],
                                "port_bdf": port_item["bdf"],
                            })
        except AuthError:
            raise
        except Exception as exc:
            self._collect_warnings.append(f"网卡适配器资源不可用：{_brief(exc)}")

    async def _collect_bbus(self, inv: dict[str, Any]) -> None:
        """采集 RAID 卡 BBU / 备份电池单元。"""
        try:
            cid = await self._chassis_id()
            chassis = await self._get(cid)
            path = self._oem(chassis).get("BackupBatteryUnits", {}).get("@odata.id")
            if path:
                collection = await self._get(path)
                member_ids = self._member_ids(collection)
                for oid, unit in zip(member_ids, await self._get_members(member_ids)):
                    if unit is None:
                        self._collect_warnings.append(f"BBU {oid} 读取失败：请求失败或超时")
                        continue
                    oem = self._oem(unit)
                    status = unit.get("Status") or {}
                    inv["bbus"].append({
                        "id": unit.get("Id") or oid.rstrip("/").split("/")[-1],
                        "path": unit.get("@odata.id") or oid,
                        "name": unit.get("Name") or oem.get("Name") or unit.get("Id"),
                        "model": unit.get("Model") or oem.get("CardModel"),
                        "product_name": unit.get("ProductName") or oem.get("ProductName"),
                        "description": unit.get("Description") or oem.get("BatteryType"),
                        "manufacturer": unit.get("Manufacturer") or oem.get("Manufacturer"),
                        "serial": unit.get("SerialNumber") or oem.get("SerialNumber"),
                        "part_number": unit.get("PartNumber") or oem.get("PartNumber"),
                        "firmware": unit.get("FirmwareVersion") or oem.get("FirmwareVersion") or unit.get("CPLDVersion"),
                        "capacity": unit.get("Capacity") or unit.get("RatedCapacity") or oem.get("RatedCapacity"),
                        "remaining_capacity": oem.get("RemainingCapacity"),
                        "voltage": unit.get("Voltage") or oem.get("Voltage"),
                        "temperature_celsius": oem.get("TemperatureCelsius") or oem.get("Temperature"),
                        "charge_state": oem.get("ChargeState") or oem.get("ChargingState"),
                        "associated_resource": oem.get("AssociatedResource"),
                        "health": status.get("Health") or oem.get("HealthState"),
                        "state": status.get("State") or oem.get("State"),
                        "raw": unit,
                    })
        except AuthError:
            raise
        except Exception as exc:
            self._collect_warnings.append(f"BBU 资源不可用：{_brief(exc)}")
        if not inv.get("bbus"):
            for controller in inv.get("controllers") or []:
                if controller.get("bbu_state") or controller.get("bbu_name"):
                    inv["bbus"].append({
                        "name": controller.get("bbu_name") or "--",
                        "state": controller.get("bbu_state"),
                        "health": controller.get("bbu_health"),
                        "controller": controller.get("name"),
                    })
                    break

    async def _collect_bmc_config(self, inv: dict[str, Any]) -> None:
        """采集 iBMC 管理器、带外网卡和 IP 配置。"""
        try:
            manager_path = await self.manager_path()
            if not manager_path:
                return
            manager = await self._get(manager_path)
            manager_oem = self._oem(manager)
            interfaces: list[dict[str, Any]] = []
            eth_path = (manager.get("EthernetInterfaces") or {}).get("@odata.id")
            eth_path = eth_path or (manager_oem.get("EthernetInterfaces") or {}).get("@odata.id")
            if eth_path:
                collection = await self._get(eth_path)
                member_ids = self._member_ids(collection)
                for oid, nic in zip(member_ids, await self._get_members(member_ids)):
                    if nic is None:
                        continue
                    oem = self._oem(nic)
                    interfaces.append({
                        "id": nic.get("Id") or oid.rstrip("/").split("/")[-1],
                        "name": nic.get("Name"),
                        "mac": nic.get("PermanentMACAddress") or nic.get("MACAddress"),
                        "hostname": nic.get("HostName"),
                        "fqdn": nic.get("FQDN"),
                        "ipv4_addresses": nic.get("IPv4Addresses") or [],
                        "ipv6_addresses": nic.get("IPv6Addresses") or [],
                        "ipv6_static_addresses": nic.get("IPv6StaticAddresses") or [],
                        "ipv6_default_gateway": nic.get("IPv6DefaultGateway"),
                        "name_servers": [item for item in nic.get("NameServers") or [] if item],
                        "vlan_enable": (nic.get("VLAN") or {}).get("VLANEnable"),
                        "vlan_id": (nic.get("VLAN") or {}).get("VLANId"),
                        "ip_version": oem.get("IPVersion"),
                        "network_port_mode": oem.get("NetworkPortMode"),
                        "management_network_port": oem.get("ManagementNetworkPort"),
                        "raw": nic,
                    })
            ipv4 = next((
                address.get("Address") for interface in interfaces
                for address in interface.get("ipv4_addresses", []) if address.get("Address")
            ), "")
            ipv6 = next((
                address.get("Address") for interface in interfaces
                for address in interface.get("ipv6_addresses", [])
                if address.get("AddressOrigin") != "LinkLocal" and address.get("Address")
            ), "")
            inv["bmc_config"] = {
                "host": self.host,
                "port": self.port,
                "username": self.username,
                "password": self.password,
                "manager_type": manager.get("ManagerType"),
                "model": manager.get("Model"),
                "manufacturer": manager.get("Manufacturer"),
                "firmware": manager.get("FirmwareVersion"),
                "datetime": manager.get("DateTime"),
                "health": (manager.get("Status") or {}).get("Health"),
                "hostname": manager_oem.get("HostName") or next((
                    interface.get("hostname") for interface in interfaces if interface.get("hostname")
                ), ""),
                "ipv4_address": manager_oem.get("DeviceIPv4") or ipv4,
                "ipv6_address": manager_oem.get("DeviceIPv6") or ipv6,
                "domain_name": manager_oem.get("DomainName"),
                "ip_mode": (manager_oem.get("DefaultIPv4Info") or {}).get("IPMode"),
                "graphical_console": manager.get("GraphicalConsole"),
                "serial_console": manager.get("SerialConsole"),
                "network_interfaces": interfaces,
                "raw": manager,
            }
        except AuthError:
            raise
        except Exception as exc:
            self._collect_warnings.append(f"iBMC 网络配置不可用：{_brief(exc)}")

    async def _chassis_id(self) -> str:
        """定位首个 Chassis 资源路径（兼容 Members 为字符串数组的老固件）。"""
        if self._chassis_path:
            return self._chassis_path
        try:
            chassis = await self._get("/redfish/v1/Chassis")
            ids = self._member_ids(chassis)
            if ids:
                self._chassis_path = ids[0]
        except Exception:
            pass
        return self._chassis_path or ""

    async def get_power(self) -> str:
        # 电源状态是实时值，不能用缓存（可能在本次会话中被改变）
        sys = await self._get(self._system())
        return sys.get("PowerState", "unknown")

    async def set_power(self, action: str) -> None:
        reset_type = _RESET_MAP.get(action)
        if not reset_type:
            raise NotSupported(C_POWER, f"未知动作 {action}")
        await self._post(f"{self._system()}/Actions/ComputerSystem.Reset", {"ResetType": reset_type})
        # 电源状态已变化，失效缓存避免后续读到旧值
        self._system_cache = None

    async def set_boot(self, device: str, once: bool = True) -> None:
        target = _BOOT_MAP.get(device)
        if not target:
            raise NotSupported(C_BOOT, f"未知启动设备 {device}")
        payload = {
            "Boot": {
                "BootSourceOverrideTarget": target,
                "BootSourceOverrideEnabled": "Once" if once else "Continuous",
            }
        }
        await self._patch(self._system(), payload)
        # Boot 字段已变化，失效缓存
        self._system_cache = None

    async def _virtual_media_path(self) -> str:
        """定位 VirtualMedia 成员路径（Systems 或 Managers 下，兼容字符串 Members）。"""
        candidates: list[str] = []
        try:
            sys = await self._system_doc()
            vm = (sys.get("VirtualMedia") or {}).get("@odata.id")
            if vm:
                candidates.append(vm)
        except Exception:
            pass
        mgr = await self.manager_path()
        if mgr:
            candidates.append(f"{mgr}/VirtualMedia")
        candidates.append("/redfish/v1/Managers/1/VirtualMedia")

        last_err = ""
        for coll in candidates:
            try:
                media = await self._get(coll)
            except Exception as exc:
                last_err = _brief(exc)
                continue
            urls = self._member_ids(media)
            if urls:
                return urls[0]
            last_err = "VirtualMedia 成员为空"
        raise NotSupported(C_MEDIA, f"该机型未暴露可用的 VirtualMedia 资源（{last_err or '未找到集合'}）")

    async def mount_media(
        self,
        iso_url: str,
        transfer_protocol: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        path = await self._virtual_media_path()
        payload = build_insert_media_payload(iso_url, transfer_protocol, username, password)
        resp = await self._post_raw(f"{path}/Actions/VirtualMedia.InsertMedia", payload)
        # 部分固件返回 202 + Task：跟踪任务状态，失败时给出可定位的原因
        if resp.status_code == 202:
            await self._wait_task(self._json_body(resp))

    async def _wait_task(self, task: dict[str, Any], timeout: int = 60,
                         feature: str = C_MEDIA, action_label: str = "虚拟媒体挂载") -> None:
        """轮询 Redfish Task 资源直到结束。

        TaskState 为 Exception/Killed/Interrupted 时抛 NotSupported，
        并把 TaskState 与 Messages 带进 hint，便于真机定位（如固件拒绝 HTTP 协议）。

        feature / action_label 供不同业务复用：虚拟媒体用默认值，
        阵列操作用 C_RAID + "阵列配置"，使错误归类正确（501 而非误报媒体问题）。
        """
        import asyncio

        task_id = task.get("@odata.id")
        if not task_id:
            return  # 没有任务资源可查，交由后续状态检查兜底

        bad_states = {"Exception", "Killed", "Interrupted"}
        done_states = {"Completed", "OK", "Success"} | bad_states
        loop = asyncio.get_event_loop()
        start = loop.time()
        last: dict[str, Any] = task
        while loop.time() - start < timeout:
            state = last.get("TaskState")
            if state in done_states:
                break
            try:
                last = await self._get(task_id)
            except Exception:
                break
            state = last.get("TaskState")
            if state in done_states:
                break
            await asyncio.sleep(1)

        state = last.get("TaskState")
        if state in bad_states:
            detail = _task_messages(last)
            hint = f"{action_label}任务失败（TaskState={state}）{detail}"
            if feature == C_MEDIA:
                hint += "。若为协议不支持，请确认 BMC 是否要求 HTTPS/NFS/CIFS 镜像地址"
            raise NotSupported(feature, hint)

    async def unmount_media(self) -> None:
        path = await self._virtual_media_path()
        try:
            await self._post(f"{path}/Actions/VirtualMedia.EjectMedia", {})
        except Exception:
            await self._post(f"{path}/Actions/VirtualMedia.InsertMedia", {"Image": None})

    async def _storage_path(self) -> str | None:
        """定位存储集合路径；浪潮老版本用复数 Storages，标准用 Storage。"""
        sys = await self._system_doc()
        path = (sys.get("Storage") or {}).get("@odata.id")
        if path:
            return path
        # 浪潮 NF5280M5 等老固件：Systems/1/Storages
        fallback = f"{self._system()}/Storages"
        try:
            await self._get(fallback)
            return fallback
        except Exception:
            return None

    async def list_storage(self) -> list[dict[str, Any]]:
        """枚举 RAID 控制器及其物理盘/卷资源路径。"""
        path = await self._storage_path()
        if not path:
            return []
        data = await self._get(path)
        out: list[dict[str, Any]] = []
        member_ids = self._member_ids(data)
        for oid, ctrl in zip(member_ids, await self._get_members(member_ids)):
            if ctrl is None:
                continue
            if not ctrl:
                continue
            ctrls = ctrl.get("StorageControllers") or [{}]
            drives = []
            for d in ctrl.get("Drives", []) or []:
                d_oid = d if isinstance(d, str) else (d or {}).get("@odata.id")
                if d_oid:
                    drives.append({"id": d_oid.rstrip("/").split("/")[-1], "path": d_oid})
            entry = {
                "id": ctrl.get("Id"),
                "name": ctrl.get("Name"),
                "path": ctrl.get("@odata.id") or oid,
                "drives": drives,
                "volumes_path": (ctrl.get("Volumes") or {}).get("@odata.id"),
            }
            entry.update(self._map_controller(ctrl, ctrls))
            out.append(entry)
        return out

    @staticmethod
    def _map_controller(storage_doc: dict[str, Any],
                        controllers: list[dict[str, Any]]) -> dict[str, Any]:
        """映射 RAID 卡详情。华为/超聚变覆写本方法注入 Oem.Huawei 字段。"""
        first = controllers[0] if controllers else {}
        cache = first.get("CacheSummary") or {}
        oem = _oem_data(storage_doc)
        consistency = oem.get("VolumeConsistencyCheckConfig") or {}
        return {
            "name": first.get("Name") or storage_doc.get("Name"),
            "model": first.get("Model") or oem.get("CardModel"),
            "device_model": first.get("CardModel") or first.get("Model") or oem.get("Type"),
            "manufacturer": first.get("Manufacturer"),
            "serial": first.get("SerialNumber"),
            "part_number": first.get("PartNumber"),
            "firmware_version": first.get("FirmwareVersion"),
            "supported_raid_types": first.get("SupportedRAIDTypes") or [],
            "speed_gbps": first.get("SpeedGbps"),
            "cache_size_mib": cache.get("TotalCacheSizeMiB"),
            "controller_status": (first.get("Status") or {}).get("Health"),
            "health": (first.get("Status") or {}).get("Health"),
            "firmware": first.get("FirmwareVersion"),
            "cache_mib": cache.get("TotalCacheSizeMiB"),
            "work_mode": oem.get("Mode"),
            "sas_address": oem.get("SASAddress"),
            "stripe_min_bytes": oem.get("MinStripeSizeBytes"),
            "stripe_max_bytes": oem.get("MaxStripeSizeBytes"),
            "cache_pinned": oem.get("CachePinnedState"),
            "copyback": oem.get("CopyBackState"),
            "smart_copyback": oem.get("SmarterCopyBackState"),
            "jbod_enabled": oem.get("JBODState"),
            "configuration_version": oem.get("ConfigurationVersion"),
            "maintain_pd_fail_history": oem.get("MaintainPDFailHistory"),
            "boot_devices": oem.get("BootDevices"),
            "memory_size_mib": oem.get("MemorySizeMiB"),
            "pcie_link_width": oem.get("PCIeLinkWidth"),
            "oob_supported": oem.get("OOBSupport"),
            "controller_type": oem.get("Type"),
            "supported_raid_levels": oem.get("SupportedRAIDLevels") or first.get("SupportedRAIDTypes"),
            "consistency_check_enabled": consistency.get("Enabled"),
            "consistency_check_period_hours": consistency.get("PeriodOfHours"),
            # 兼容旧字段名，避免改动既有调用方
            "raid_types": first.get("SupportedRAIDTypes") or [],
        }

    @staticmethod
    def _select_drives(available: list[dict[str, Any]], wanted: list[Any]) -> list[dict[str, Any]]:
        """按位置索引（如 0,1）或 Id/路径片段选择物理盘；未指定则全选。

        指定了盘却一个都没匹配上时**必须报错**，不能静默回退成「全部盘」：
        那会让用户误写盘号（如 drives=["99"]）时把整机物理盘卷进阵列，
        在装机流程里等于误毁数据。这里显式抛出并提示可用盘号。
        """
        if not wanted:
            return available
        tokens = [str(x) for x in wanted]
        valid_idx = f"0~{len(available) - 1}" if available else "无可用盘"
        if all(t.isdigit() for t in tokens):
            picked = [available[int(t)] for t in tokens if 0 <= int(t) < len(available)]
            if not picked:
                raise NotSupported(
                    C_RAID,
                    f"指定的盘号 {tokens} 全部越界（当前有效范围 {valid_idx}），"
                    "请先读取硬盘列表确认盘号",
                )
            missing = [t for t in tokens if not (0 <= int(t) < len(available))]
            if missing:
                raise NotSupported(
                    C_RAID,
                    f"部分盘号越界：{missing}（当前有效范围 {valid_idx}）；"
                    "为避免误把其他盘卷入阵列，本次不做部分选盘",
                )
            return picked
        picked = [
            d for d in available
            if any(t in str(d.get("id") or "") or t in str(d.get("path") or "") for t in tokens)
        ]
        if not picked:
            raise NotSupported(
                C_RAID,
                f"未匹配到物理盘：{tokens}。请按硬盘列表中的 Id 或路径片段指定（有效范围 {valid_idx}）",
            )
        return picked

    async def create_raid(self, spec: Any) -> None:
        """标准 Redfish 建卷：POST 到 RAID 控制器的 Volumes 资源。

        对应文档建议流程：VirtualMedia/Storage → 通过 Storage 资源配置 RAID。
        老卡（如华为 LSI SAS3008）不暴露 Volumes，则抛 NotSupported 走降级路径。

        注意：华为/超聚变的 payload 结构与此不同（见 HuaweiAdapter.create_raid）。
        """
        level = self._normalize_level(getattr(spec, "level", None))
        if not level:
            raise NotSupported(C_RAID, f"不支持的 RAID 级别：{getattr(spec, 'level', None)}")

        target = await self._resolve_controller(getattr(spec, "controller", None))
        volumes = target.get("volumes_path")
        if not volumes:
            raise NoVolumesResource(
                C_RAID,
                "该 RAID 卡未暴露 Volumes 资源（多为老卡/HBA 直通卡），"
                "需 LiveCD 执行 storcli 或开机 Ctrl+R 降级配置",
            )
        drives = self._select_drives(target.get("drives", []), list(getattr(spec, "drives", []) or []))
        if not drives:
            raise NotSupported(C_RAID, "未匹配到可用物理盘")

        payload = await self._build_volume_payload(spec, level, drives, target)
        resp = await self._post_raw(volumes, payload)
        await self._await_task(resp)

    # ------------------------- 存储：字段映射 -------------------------
    @staticmethod
    def _map_drive(doc: dict[str, Any], path: str) -> dict[str, Any]:
        """把 Redfish Drive 文档映射为统一结构。

        厂商差异通过子类覆写本方法注入 OEM 字段（华为/超聚变在 Oem.Huawei 下）。
        """
        status = doc.get("Status") or {}
        oem = _oem_data(doc)
        location = ""
        for loc in doc.get("Location") or []:
            if isinstance(loc, dict) and loc.get("Info"):
                location = str(loc.get("Info"))
                break
        return {
            "path": path,
            "id": path.rstrip("/").split("/")[-1],
            "name": doc.get("Name"),
            "model": doc.get("Model"),
            "manufacturer": doc.get("Manufacturer"),
            "serial": doc.get("SerialNumber"),
            "part_number": doc.get("PartNumber"),
            "firmware": doc.get("Revision") or doc.get("FirmwareVersion"),
            "capacity_gb": round((doc.get("CapacityBytes") or 0) / 1024**3, 3) or None,
            "media_type": doc.get("MediaType"),
            "media": doc.get("MediaType"),
            "protocol": doc.get("Protocol"),
            "health": status.get("Health"),
            "state": status.get("State"),
            "status_indicator": doc.get("StatusIndicator"),
            "hotspare_type": doc.get("HotspareType"),
            "location": location or None,
            "indicator_led": doc.get("IndicatorLED"),
            "rotation_speed_rpm": doc.get("RotationSpeedRPM"),
            "block_size_bytes": doc.get("BlockSizeBytes"),
            "failure_predicted": doc.get("FailurePredicted"),
            "life_left_percent": doc.get("PredictedMediaLifeLeftPercent"),
            "capable_speed_gbs": doc.get("CapableSpeedGbs"),
            "negotiated_speed_gbs": doc.get("NegotiatedSpeedGbs"),
            "bdf": oem.get("BDF"),
            "drive_id": oem.get("DriveID"),
            "firmware_status": oem.get("FirmwareStatus"),
            "temperature_celsius": oem.get("TemperatureCelsius"),
            "slot_number": oem.get("SlotNumber"),
            "position": oem.get("Position"),
            "power_state": oem.get("PowerState"),
            "powered_hours": oem.get("HoursOfPoweredUp"),
            "rebuild_state": oem.get("RebuildState"),
            "rebuild_progress": oem.get("RebuildProgress"),
            "patrol_state": oem.get("PatrolState"),
            "form_factor": oem.get("FormFactor"),
            "associated_resource": oem.get("AssociatedResource"),
            "boot_enable": oem.get("BootEnable"),
            "boot_priority": oem.get("BootPriority"),
            "sas_addresses": oem.get("SASAddress") or None,
            "nvme_media_error_count": (oem.get("NVMeSmartInformation") or {}).get("MediaErrorCount"),
        }

    @staticmethod
    def _map_volume(doc: dict[str, Any], path: str) -> dict[str, Any]:
        """把 Redfish Volume 文档映射为统一结构（子类覆写以注入 OEM 字段）。"""
        status = doc.get("Status") or {}
        oem = _oem_data(doc)
        members = [
            (d.get("@odata.id") if isinstance(d, dict) else d)
            for d in ((doc.get("Links") or {}).get("Drives") or [])
        ]
        members = [m for m in members if m]
        operations = []
        for op in doc.get("Operations") or []:
            if isinstance(op, dict):
                operations.append({
                    "name": op.get("OperationName"),
                    "percent": op.get("PercentageComplete"),
                })
        return {
            "path": path,
            "id": path.rstrip("/").split("/")[-1],
            "name": doc.get("Name"),
            "raid_type": oem.get("VolumeRaidLevel") or oem.get("RAIDType") or doc.get("RAIDType"),
            "volume_type": doc.get("VolumeType"),
            "capacity_gb": round((doc.get("CapacityBytes") or 0) / 1024**3, 3) or None,
            "strip_size_kb": round((doc.get("OptimumIOSizeBytes") or 0) / 1024) or None,
            "read_cache_policy": doc.get("ReadCachePolicy"),
            "write_cache_policy": doc.get("WriteCachePolicy"),
            "health": status.get("Health"),
            "state": status.get("State"),
            "bootable": doc.get("Bootable"),
            "members": members,
            "member_count": len(members),
            "operations": operations,
        }

    # ------------------------- 存储：读取 -------------------------
    async def list_drives(self) -> list[dict[str, Any]]:
        """枚举物理硬盘详情。

        华为/超聚变把 Drive 挂在 Chassis 下，Storage 的 Drives[] 只给 @odata.id 链接，
        因此这里统一「先拿链接、再有界并发 GET 详情」，对三家都成立。
        """
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        drives = [(ctrl, drive) for ctrl in await self.list_storage()
                  for drive in ctrl.get("drives", []) or []]
        cid = await self._chassis_id()
        if cid:
            try:
                chassis = await self._get(cid)
                link_drives = (chassis.get("Links") or {}).get("Drives") or []
                chassis_drives = [
                    {"id": path.rstrip("/").split("/")[-1], "path": path}
                    for path in (
                        drive if isinstance(drive, str) else drive.get("@odata.id")
                        for drive in link_drives
                    )
                    if path
                ]
                collection = await self._get(f"{cid}/Drives")
                known = {drive["path"] for _, drive in drives} | {
                    drive["path"] for drive in chassis_drives
                }
                chassis_drives.extend(
                    {"id": path.rstrip("/").split("/")[-1], "path": path}
                    for path in self._member_ids(collection)
                    if path and path not in known
                )
                drives.extend(({"name": "Chassis", "id": cid}, drive)
                              for drive in chassis_drives)
            except AuthError:
                raise
            except Exception:
                pass
        paths = [drive.get("path") for _, drive in drives]
        for (ctrl, drive), path, doc in zip(drives, paths, await self._get_members(paths)):
            if not path or path in seen:
                continue
            seen.add(path)
            if doc is None:
                out.append({**drive, "error": "请求失败或超时"})
                continue
            item = self._map_drive(doc, path)
            item["controller"] = ctrl.get("name") or ctrl.get("id")
            out.append(item)
        return out

    async def list_volumes(self) -> list[dict[str, Any]]:
        """枚举 RAID 阵列详情。老卡/HBA 不暴露 Volumes 时返回空列表。"""
        out: list[dict[str, Any]] = []
        for ctrl in await self.list_storage():
            v_path = ctrl.get("volumes_path")
            if not v_path:
                continue
            try:
                coll = await self._get(v_path)
            except Exception:  # noqa: BLE001
                continue
            volume_ids = self._member_ids(coll)
            for v_oid, doc in zip(volume_ids, await self._get_members(volume_ids)):
                if doc is None:
                    out.append({"path": v_oid, "error": "请求失败或超时"})
                    continue
                item = self._map_volume(doc, v_oid)
                item["controller"] = ctrl.get("name") or ctrl.get("id")
                item["controller_path"] = ctrl.get("path")
                out.append(item)
        return out

    # ------------------------- 存储：阵列定位 -------------------------
    @staticmethod
    def _normalize_level(level: Any) -> str:
        """把用户输入的 RAID 级别归一到本厂商可接受的写法（子类可覆写放宽取值）。"""
        return normalize_raid_type(level)

    async def _resolve_controller(self, wanted: Any) -> dict[str, Any]:
        """按 id/name/path 定位 RAID 控制器；未指定则取第一个。"""
        controllers = await self.list_storage()
        if not controllers:
            raise NotSupported(C_RAID, "该机型未暴露 Storage 资源，无法带外配置 RAID")
        return next(
            (c for c in controllers if wanted in (c.get("id"), c.get("name"), c.get("path"))),
            controllers[0],
        )

    async def _find_volume(self, volume_path: str) -> dict[str, Any]:
        """按路径精确定位一个阵列，找不到即报错（避免对错误资源下发写操作）。"""
        if not volume_path:
            raise NotSupported(C_RAID, "未指定阵列路径")
        for v in await self.list_volumes():
            if v.get("path") == volume_path:
                return v
        raise NotSupported(C_RAID, f"未找到阵列 {volume_path}；请先读取阵列列表确认路径")

    async def _build_volume_payload(self, spec: Any, level: str, drives: list[dict[str, Any]],
                                    ctrl: dict[str, Any]) -> dict[str, Any]:
        """构造建卷 payload。华为/超聚变覆写本方法改用 Oem.Huawei 结构。"""
        payload: dict[str, Any] = {
            "Name": getattr(spec, "name", "") or level,
            "RAIDType": level,
            "Drives": [{"@odata.id": d["path"]} for d in drives],
        }
        strip = getattr(spec, "strip_size_kb", None)
        if strip:
            payload["OptimumIOSizeBytes"] = int(strip) * 1024
        return payload

    # ------------------------- 存储：异步任务 -------------------------
    async def _await_task(self, resp: "httpx.Response", timeout: int | None = None) -> dict[str, Any]:
        """处理 202 + Task 异步语义，委托 _wait_task 轮询到终态。

        创建/删除阵列、初始化在华为/超聚变上都是异步的：直接返回会让用户
        误以为已完成（实际固件还在跑，此时下发的后续操作会冲突），
        因此必须等任务真正结束，并把失败原因回传给调用方。

        任务地址可能来自 Location 响应头（标准做法）或响应体的 @odata.id。
        """
        info: dict[str, Any] = {"status_code": resp.status_code, "async": False}
        if resp.status_code not in (200, 202, 204):
            return info

        body = self._json_body(resp)
        task_url = resp.headers.get("Location") or (
            body.get("@odata.id") if isinstance(body, dict) else None
        )
        if not task_url:
            return info

        info["async"] = True
        info["task_path"] = task_url
        await self._wait_task(
            {"@odata.id": task_url},
            timeout=timeout or getattr(config, "RAID_TASK_TIMEOUT", 120),
            feature=C_RAID,
            action_label="阵列配置",
        )
        info["task_state"] = "Completed"
        return info

    # ------------------------- 存储：阵列修改 -------------------------
    async def update_volume(self, spec: Any) -> None:
        """修改阵列属性：名称 / 读写缓存策略 / IO 策略 / 在线扩容。

        标准 Redfish 下可写 Name、OptimumIOSizeBytes、CapacityBytes（仅增大）、
        ReadCachePolicy、WriteCachePolicy；华为的策略字段在 Oem.Huawei 下，
        由 HuaweiAdapter 覆写 _build_volume_patch 处理。
        """
        volume_path = getattr(spec, "volume_path", "") or getattr(spec, "path", "")
        vol = await self._find_volume(volume_path)
        patch = self._build_volume_patch(spec, vol)
        if not patch:
            raise NotSupported(C_RAID, "没有需要修改的字段（名称/缓存策略/IO策略/容量至少给一项）")

        doc, etag = await self._get_with_etag(volume_path)
        headers = {"If-Match": etag} if etag else None
        resp = await self._patch_raw(volume_path, patch, headers=headers)
        await self._await_task(resp)

    def _build_volume_patch(self, spec: Any, vol: dict[str, Any]) -> dict[str, Any]:
        """构造阵列修改 payload（子类覆写以放入 OEM 字段）。"""
        patch: dict[str, Any] = {}
        name = getattr(spec, "name", None)
        if name:
            patch["Name"] = name
        strip = getattr(spec, "strip_size_kb", None)
        if strip:
            patch["OptimumIOSizeBytes"] = int(strip) * 1024
        cap_gb = getattr(spec, "capacity_gb", None)
        if cap_gb:
            new_bytes = int(float(cap_gb) * 1024**3)
            old_bytes = int((vol.get("capacity_gb") or 0) * 1024**3)
            if new_bytes <= old_bytes:
                # 官方文档明确 CapacityBytes 只能扩容，收缩会被拒绝或造成损坏
                raise NotSupported(
                    C_RAID,
                    f"容量只能增大：当前 {vol.get('capacity_gb')} GB，请求 {cap_gb} GB。"
                    "收缩容量需删除阵列重建。",
                )
            patch["CapacityBytes"] = new_bytes
        rcp = getattr(spec, "read_cache_policy", None)
        if rcp:
            patch["ReadCachePolicy"] = rcp
        wcp = getattr(spec, "write_cache_policy", None)
        if wcp:
            patch["WriteCachePolicy"] = wcp
        return patch

    async def delete_volume(self, volume_path: str, confirm: str = "") -> None:
        """删除阵列。数据永久丢失，必须由调用方传入 confirm 完成二次确认。

        约定 confirm 必须等于该阵列的名称（前端要求用户手输阵列名），
        比单纯勾选「我已确认」更能避免误删——手输要求用户真的看清删的是哪个。
        """
        vol = await self._find_volume(volume_path)
        expected = str(vol.get("name") or vol.get("id") or "")
        if str(confirm or "").strip() != expected:
            raise ConfirmRequired(
                "删除阵列",
                f"请输入阵列名称「{expected}」以确认（此操作会永久销毁该阵列上的全部数据，不可恢复）",
            )
        resp = await self._delete_raw(volume_path)
        await self._await_task(resp)

    async def initialize_volume(self, volume_path: str, init_type: str, confirm: str = "") -> None:
        """初始化阵列。数据被覆盖，必须二次确认。"""
        vol = await self._find_volume(volume_path)
        expected = str(vol.get("name") or vol.get("id") or "")
        if str(confirm or "").strip() != expected:
            raise ConfirmRequired(
                "初始化阵列",
                f"请输入阵列名称「{expected}」以确认（{init_type} 会覆盖该阵列上的现有数据）",
            )
        action_path = self._volume_action_path(volume_path, "Volume.Initialize")
        resp = await self._post_raw(action_path, {"Type": init_type})
        await self._await_task(resp)

    @staticmethod
    def _volume_action_path(volume_path: str, action: str) -> str:
        return f"{volume_path.rstrip('/')}/Actions/{action}"

    # ------------------------- 存储：物理盘操作 -------------------------
    async def set_drive_hotspare(self, drive_path: str, hotspare_type: str,
                                 volume_paths: list[str] | None = None) -> None:
        """设置/取消热备盘。标准 Redfish 通过 PATCH Drive 的 HotspareType 实现。"""
        kind = (hotspare_type or "").strip().lower()
        mapping = {"none": "None", "global": "Global", "dedicated": "Dedicated"}
        if kind not in mapping:
            raise NotSupported(C_RAID, f"热备类型只能是 none/global/dedicated，收到 {hotspare_type!r}")
        target = mapping[kind]
        if target == "Dedicated" and not volume_paths:
            raise NotSupported(C_RAID, "局部热备（Dedicated）必须指定所属阵列 volume_paths")

        doc, etag = await self._get_with_etag(drive_path)
        payload: dict[str, Any] = {"HotspareType": target}
        headers = {"If-Match": etag} if etag else None
        resp = await self._patch_raw(drive_path, payload, headers=headers)
        await self._await_task(resp)

    async def set_drive_led(self, drive_path: str, blinking: bool) -> None:
        """点亮/熄灭硬盘定位灯（现场找盘用）。"""
        doc, etag = await self._get_with_etag(drive_path)
        payload = {"IndicatorLED": "Blinking" if blinking else "Off"}
        headers = {"If-Match": etag} if etag else None
        resp = await self._patch_raw(drive_path, payload, headers=headers)
        await self._await_task(resp)

    async def update_controller(self, storage_path: str, spec: Any) -> None:
        """修改 RAID 卡属性（JBOD / CopyBack / 一致性检查）。标准层无可写字段。"""
        raise NotSupported(
            C_RAID,
            "RAID 卡属性修改依赖厂商 OEM 字段，当前厂商未实现；华为/超聚变走 Oem.Huawei",
        )

    # ------------------------- 固件升级 -------------------------
    async def update_firmware(self, url: str) -> None:
        """标准 Redfish 固件升级：POST UpdateService.SimpleUpdate。

        对应华为/超聚变/浪潮官方文档：通过 UpdateService 资源的 SimpleUpdate
        动作挂载远程固件镜像并执行升级；执行后由 BMC 自行重启生效。
        """
        try:
            svc = await self._get("/redfish/v1/UpdateService")
        except Exception as exc:
            raise NotSupported(C_FIRMWARE, f"未暴露 UpdateService 资源：{exc}") from exc
        action = (svc.get("Actions") or {}).get("#UpdateService.SimpleUpdate")
        target = None
        if isinstance(action, dict):
            target = action.get("target")
        if not target:
            target = "/redfish/v1/UpdateService/Actions/UpdateService.SimpleUpdate"
        await self._post(target, {"ImageURI": url, "TransferProtocol": "HTTPS"})

    # ------------------------- BIOS 配置 -------------------------
    def _bios_path(self) -> str:
        return f"{self._system()}/Bios"

    async def get_bios(self) -> dict[str, Any]:
        """读取 BIOS 当前属性（返回 Attributes 字典，键为 BIOS 属性名）。

        浪潮 NF5280M5 等老固件的 Bios.Attributes 为空字典（属性通过 Bios/Boot
        或 OEM 注册表暴露），此时返回空属性并附带提示，不视为错误。
        """
        try:
            data = await self._get(self._bios_path())
        except Exception as exc:
            raise NotSupported(C_BIOS, f"读取 BIOS 失败：{_brief(exc)}") from exc
        attrs = data.get("Attributes") or {}
        if not attrs:
            # 回退：老固件把启动项放在 Bios/Boot
            try:
                boot = await self._get(f"{self._bios_path()}/Boot")
                attrs = boot.get("Attributes") or {}
            except Exception:
                pass
        version = data.get("BiosVersion")
        if version in ("NA", "N/A", ""):
            version = None
        return {
            "attributes": attrs,
            "version": version,
            "registry": data.get("AttributeRegistry"),
            "empty_hint": (
                "该固件未通过 Redfish 暴露 BIOS 属性（常见于浪潮老版本 ISBMC），"
                "BIOS 设置需在开机自检阶段进入 Setup 界面调整。"
                if not attrs else None
            ),
        }

    async def set_bios(self, attributes: dict[str, Any]) -> None:
        """批量设置 BIOS 属性：PATCH Bios 资源的 Attributes 字段。

        多数 iBMC 写入后需重启主机才能生效；部分厂商还要求先获取
        Bios.Settings（@Redfish.SettingsApplyTime）再 PATCH。
        """
        if not attributes:
            raise NotSupported(C_BIOS, "未提供任何 BIOS 属性")
        try:
            await self._patch(self._bios_path(), {"Attributes": attributes})
        except Exception:
            # 某些机型要求写到 Bios.Settings 资源
            settings_path = f"{self._bios_path()}/Settings"
            try:
                await self._patch(settings_path, {"Attributes": attributes})
            except Exception as exc:
                raise NotSupported(
                    C_BIOS, f"写入 BIOS 属性失败（{settings_path} 亦失败：{_brief(exc)}）"
                ) from exc

    # ------------------------- 远程控制台（KVM） -------------------------
    async def get_console_url(self) -> str:
        """返回 Web 远程控制台入口 URL。

        Redfish 标准未统一 KVM 路径，这里返回 BMC Web 控制台地址；
        华为/超聚变/浪潮均支持通过浏览器登录 BMC 后打开远程控制台。
        """
        return f"{self.base_url}/"

    # ------------------------- BIOS 引导顺序 -------------------------
    async def get_boot_order(self) -> list[str]:
        """读取 BIOS 引导顺序。

        优先从 ComputerSystem.Boot.BootOrder 读取；
        其次从 Bios.Attributes 解析（BootOrder 可能是列表或逗号分隔字符串）；
        最后回退老固件（如浪潮 NF5280M5）的 Bios/Boot 资源。
        """
        sys = await self._system_doc()
        boot = sys.get("Boot") or {}
        order = boot.get("BootOrder")
        if isinstance(order, list) and order:
            return [str(x) for x in order]
        # 回退 1：从 BIOS Attributes 解析 BootOrder
        try:
            bios = await self._get(self._bios_path())
            attrs = bios.get("Attributes") or {}
            boot_order = attrs.get("BootOrder")
            if isinstance(boot_order, list) and boot_order:
                return [str(x) for x in boot_order]
            if isinstance(boot_order, str) and boot_order:
                return [x.strip() for x in boot_order.split(",") if x.strip()]
        except Exception:
            pass
        # 回退 2：老固件把启动项放在 Bios/Boot（浪潮 5280M5 形态）
        try:
            boot_res = await self._get(f"{self._bios_path()}/Boot")
            attrs = boot_res.get("Attributes") or {}
            option = attrs.get("Boot_Option")
            if isinstance(option, list) and option:
                return [str(x) for x in option]
            if isinstance(option, str) and option:
                return [x.strip() for x in option.split(",") if x.strip()]
            if option is not None:
                # 数值枚举（0=按默认顺序）：转成可读形式，避免上层拿到空列表报错
                return [f"Boot_Option={option}"]
        except Exception:
            pass
        raise NotSupported(
            C_BOOT_ORDER,
            "该机型未通过 Redfish 暴露引导顺序（浪潮老版本需在 BIOS Setup 内查看/调整）",
        )

    async def set_boot_order(self, order: list[str]) -> None:
        """设置 BIOS 引导顺序。

        写入 ComputerSystem.Boot.BootOrder；不支持则尝试写 Bios Attributes。
        """
        if not order:
            raise NotSupported(C_BOOT_ORDER, "引导顺序不能为空")
        try:
            await self._patch(self._system(), {"Boot": {"BootOrder": order}})
            return
        except Exception as exc:
            first_err = _brief(exc)
        # 回退：写 Bios Attributes
        try:
            await self._patch(self._bios_path(), {"Attributes": {"BootOrder": ",".join(order)}})
        except Exception as exc:
            raise NotSupported(
                C_BOOT_ORDER,
                f"写入引导顺序失败（{first_err}；回退 Bios 亦失败：{_brief(exc)}）",
            ) from exc

    # ------------------------- 控制台截图 -------------------------
    async def get_screenshot(self) -> dict[str, Any]:
        """抓取远程控制台截图。

        Redfish 标准无统一截图接口，尝试厂商私有路径；
        均失败时返回 NotSupported 提示通过 KVM URL 人工查看。
        """
        # 华为 iBMC 截图接口（部分机型）
        candidates = [
            "/redfish/v1/Managers/1/Video/0/Screenshot",
            "/redfish/v1/Systems/1/Video/0/Screenshot",
            "/api/settings/screenshot",
        ]
        for path in candidates:
            try:
                resp = await self._client.get(path)  # type: ignore[union-attr]
                if resp.status_code == 200:
                    ctype = resp.headers.get("content-type", "")
                    fmt = "jpeg" if "jpeg" in ctype or "jpg" in ctype else "png"
                    import base64
                    data = base64.b64encode(resp.content).decode("ascii")
                    return {"format": fmt, "data": data}
            except Exception:
                continue
        raise NotSupported(
            C_SCREENSHOT,
            "当前机型未提供带外截图接口，请通过 KVM 控制台地址人工查看画面",
        )
