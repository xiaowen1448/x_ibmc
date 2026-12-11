"""PXE 物理机档案库：批量装机的"花名册"。

对应实施方案 Phase A。设计参照 ``D:\\Installer``（Go）的 machines 表 + Excel 导入，
但避开它的几个坑：

- Installer 的 Excel 列常量定义了 16 列却只读前 9 列，且按下标直取（短行直接 panic）；
  这里按**表头名字**取值，逐行收集错误，坏行跳过不影响其它行。
- Installer 的 SerialNumber 字段长度与文档说法不一致（20/21 位），超长直接导库失败；
  这里只校验非空与上限长度，具体长度交给现场序列号实际值。
- Installer 把任何插入错误都当成"已存在"；这里区分「新增 / 更新 / 跳过」并给出原因。

序列号（``serial_number``）是 anaconda 请求应答文件时的唯一寻址键：
内核参数带上 ``inst.ks.sendmac inst.ks.sendsn`` 后，anaconda 会用
``X-System-Serial-Number`` 头来要 kickstart（见 Installer docs/kickstart.md）。
"""

from __future__ import annotations

import io
import ipaddress
import json
import logging
import re
import threading
from typing import Any, Iterable, Optional

from .. import storage
from .client_registry import normalize_mac

log = logging.getLogger("xibmc.pxe_local.machines")

# 档案字段 → (中文表头, 英文表头, 是否必填)
COLUMNS: list[tuple[str, str, str, bool]] = [
    ("device_label", "设备标签", "DeviceLabel", False),
    ("serial_number", "序列号", "SerialNumber", True),
    ("hostname", "主机名", "Hostname", False),
    ("model", "机型", "Model", False),
    ("ipmi_ip", "带外IP", "IPMIIP", False),
    ("ipmi_mask", "带外掩码", "IPMIMask", False),
    ("ipmi_gw", "带外网关", "IPMIGateWay", False),
    ("mg_ip", "业务IP", "MGIP", False),
    ("mg_mask", "业务掩码", "MGMask", False),
    ("mg_gw", "业务网关", "MGGateWay", False),
    ("dns", "DNS", "DNS", False),
    ("mg_nic_mac", "业务网卡MAC", "NICMac", False),
    ("os_id", "系统(ISO id 或发行版)", "OS", False),
]

# 表头别名 → 字段名（大小写/空格/下划线不敏感）
_ALIASES: dict[str, str] = {}
for _field, _cn, _en, _req in COLUMNS:
    for _name in (_field, _cn, _en):
        _ALIASES[re.sub(r"[\s_\-]+", "", _name).lower()] = _field
# Installer 的表头写法也认
_ALIASES.update({
    "machinetagname": "device_label",
    "serianum": "serial_number",
    "serianumber": "serial_number",
    "sn": "serial_number",
    "序列号": "serial_number",
    "hostname": "hostname",
    "主机名": "hostname",
    "ipmiip": "ipmi_ip",
    "ipmimask": "ipmi_mask",
    "ipmigateway": "ipmi_gw",
    "mgip": "mg_ip",
    "mgmask": "mg_mask",
    "mggateway": "mg_gw",
    "nicmac": "mg_nic_mac",
    "业务网卡mac": "mg_nic_mac",
    # API 侧字段名（与 Excel 表头不同的写法）
    "installstatus": "install_status",
    "装机状态": "install_status",
    "stage": "stage",
    "阶段": "stage",
    "lasterror": "last_error",
    "bmcid": "bmc_id",
    "os": "os_id",
    "raidspec": "raid_spec_json",
    "raidspecjson": "raid_spec_json",
    "network": "network_json",
    "networkjson": "network_json",
    "dns": "dns",
    "dns服务器": "dns",
})

_SERIAL_MAX = 64
_HOSTNAME_RE = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")

_INSTALL_STATUSES = (
    "pending", "raid_ok", "booting", "installing", "installed", "failed",
)


#: 对外暴露的表头别名表（``/pxe-local/machines/column-names`` 用）
HEADER_ALIASES: dict[str, str] = dict(_ALIASES)


def _clean_nics(nics: Any) -> list[dict[str, str]]:
    """规整 anaconda 上报的网卡清单：去重、去空、MAC 归一。

    接受 ``[{"name": ..., "mac": ...}]``、``{"enp1s0": "9c:.."}`` 或
    ``[("enp1s0", "9c:..")]`` 几种写法，输出统一的 ``[{"name","mac"}]``。

    MAC 必须能归成 6 组十六进制，否则整条丢掉——``normalize_mac`` 对无法解析的
    文本按原样返回，直接落库会把 "not-a-mac" 这种脏值写进 CMDB。
    """
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    items: list[tuple[str, str]] = []
    if isinstance(nics, dict):
        items = [(str(k), str(v)) for k, v in nics.items()]
    elif isinstance(nics, (list, tuple)):
        for item in nics:
            if isinstance(item, dict):
                items.append((str(item.get("name") or ""), str(item.get("mac") or "")))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                items.append((str(item[0]), str(item[1])))
    for name, mac in items:
        norm = normalize_mac(mac)
        if not _is_mac(norm) or norm in seen:
            continue
        seen.add(norm)
        out.append({"name": _clean(name), "mac": norm})
    return out


_MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def _is_mac(text: str) -> bool:
    return bool(_MAC_RE.match(str(text or "").strip().lower()))


def _load_nics(value: Any) -> list[dict[str, str]]:
    """把存储里的 ``nics_json``（JSON 字符串或已是 list）规整成网卡清单。"""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            value = json.loads(text)
        except (ValueError, TypeError):
            return []
    return _clean_nics(value)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    # Excel 里 IP/掩码有时会被存成数字
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def _is_netmask(text: str) -> bool:
    if not text:
        return True
    try:
        return ipaddress.ip_network(f"0.0.0.0/{text}", strict=False).prefixlen >= 0
    except ValueError:
        return False


def _header_to_field(header: str) -> Optional[str]:
    key = re.sub(r"[\s_\-]+", "", str(header or "")).lower()
    return _ALIASES.get(key)


class MachineRegistry:
    """机器档案：导入 / 导出 / CRUD / 校验 / 与 BMC 关联。"""

    # ---------- 导入 ----------

    def normalize_row(self, row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """把一行（表头→值）规整成档案字段，返回 (字段, 错误列表)。

        同时认 Excel 表头（中文/英文）和 API 字段名（install_status / raid_spec ...），
        这样前端 PUT 与 Excel 导入走同一套校验。
        """
        data: dict[str, Any] = {}
        unknown: list[str] = []
        for key, value in (row or {}).items():
            field = _header_to_field(key)
            if field is None:
                if _clean(key):
                    unknown.append(str(key))
                continue
            if field in ("raid_spec_json", "network_json"):
                # 这两个字段允许传 dict/list（API 侧直接给结构）
                data[field] = value if isinstance(value, (dict, list)) else _clean(value)
                continue
            text = _clean(value)
            if field == "mg_nic_mac":
                text = normalize_mac(text)
            data[field] = text
        errors: list[str] = []
        if not data.get("serial_number"):
            errors.append("缺少序列号")
        elif len(data["serial_number"]) > _SERIAL_MAX:
            errors.append(f"序列号超过 {_SERIAL_MAX} 字符")
        hostname = data.get("hostname") or ""
        if hostname and not _HOSTNAME_RE.match(hostname):
            errors.append(f"主机名不合法: {hostname}")
        status = data.get("install_status") or ""
        if status and status not in _INSTALL_STATUSES:
            errors.append(f"未知装机状态: {status}（可选 {'/'.join(_INSTALL_STATUSES)}）")
        for field in ("ipmi_ip", "mg_ip", "ipmi_gw", "mg_gw"):
            if data.get(field) and not _is_ip(data[field]):
                errors.append(f"{field} 不是合法 IP: {data[field]}")
        for field in ("ipmi_mask", "mg_mask"):
            if data.get(field) and not _is_netmask(data[field]):
                errors.append(f"{field} 不是合法掩码: {data[field]}")
        dns = data.get("dns") or ""
        if dns:
            bad = [d for d in re.split(r"[,\s;]+", dns) if d and not _is_ip(d)]
            if bad:
                errors.append("DNS 不是合法 IP: " + ", ".join(bad))
        if unknown:
            errors.append("无法识别的列: " + ", ".join(sorted(set(unknown))))
        return data, errors

    def import_rows(self, rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """批量导入（Excel/CSV 解析后的行字典列表）。

        返回 ``{"total", "imported", "updated", "skipped": [{row, serial, errors}]}``。
        单行失败不影响其它行——这是对 Installer「短行 panic + 错误全判为已存在」的修正。
        """
        total = imported = updated = 0
        skipped: list[dict[str, Any]] = []
        seen_serials: set[str] = set()
        for idx, raw in enumerate(rows, start=2):     # 第 1 行是表头
            if not any(_clean(v) for v in (raw or {}).values()):
                continue                                # 整行空白，跳过
            total += 1
            data, errors = self.normalize_row(raw)
            serial = data.get("serial_number", "")
            if errors:
                skipped.append({"row": idx, "serial": serial, "errors": errors})
                continue
            if serial in seen_serials:
                skipped.append({"row": idx, "serial": serial,
                                "errors": ["表格内序列号重复"]})
                continue
            seen_serials.add(serial)
            existed = storage.get_pxe_machine(serial) is not None
            try:
                # device_label 缺省用序列号，保证唯一约束不打架
                if not data.get("device_label"):
                    data["device_label"] = serial
                storage.upsert_pxe_machine(serial, data)
            except Exception as exc:  # noqa: BLE001 - 单行入库失败不拖垮整批
                log.warning("导入机器档案失败 第%s行 %s：%s", idx, serial, exc)
                skipped.append({"row": idx, "serial": serial,
                                "errors": [f"写入失败: {exc}"]})
                continue
            if existed:
                updated += 1
            else:
                imported += 1
        return {"total": total, "imported": imported, "updated": updated,
                "skipped": skipped, "ok": not skipped}

    def import_xlsx(self, data: bytes, sheet: str = "") -> dict[str, Any]:
        """解析 xlsx 并导入。sheet 为空取第一个工作表。"""
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - 依赖缺失
            raise RuntimeError("缺少 openpyxl，无法解析 Excel") from exc
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb[wb.sheetnames[0]]
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header = next(rows_iter)
        except StopIteration:
            return {"total": 0, "imported": 0, "updated": 0, "skipped": [], "ok": True}
        headers = [_clean(h) for h in header]
        rows = [dict(zip(headers, r)) for r in rows_iter]
        result = self.import_rows(rows)
        result["sheet"] = ws.title
        return result

    def import_csv(self, text: str) -> dict[str, Any]:
        """解析 CSV（utf-8-sig 兼容 Excel 导出的 BOM）。"""
        import csv
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        return self.import_rows(list(reader))

    # ---------- 导出 ----------

    def export_template(self) -> bytes:
        """生成带表头和一行示例的空白 Excel，供现场人员填写。"""
        return self._build_xlsx(
            [[cn for _f, cn, _en, _req in COLUMNS]],
            [self._example_row()],
        )

    def export_rows(self) -> bytes:
        """把当前档案导出成 Excel（列与模板一致）。"""
        header = [cn for _f, cn, _en, _req in COLUMNS]
        body = []
        for row in storage.list_pxe_machines():
            body.append([str(row.get(f) or "") for f, _cn, _en, _req in COLUMNS])
        return self._build_xlsx([header], body)

    @staticmethod
    def _example_row() -> list[str]:
        return [
            "HN1-xxx-R4900G3-001", "210200A00QH19700xxx1", "HN1-XX-ComCVK-001",
            "Inspur NF5280M5", "10.101.0.101", "255.255.255.0", "10.101.0.254",
            "10.102.0.1", "255.255.255.0", "10.102.0.254", "114.114.114.114",
            "9C:E8:95:D8:3C:CC", "1",
        ]

    @staticmethod
    def _build_xlsx(header: list[list[str]], body: list[list[str]]) -> bytes:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        for row in header:
            ws.append(row)
        for row in body:
            ws.append(row)
        for idx, (_f, cn, _en, _req) in enumerate(COLUMNS, start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = max(12, len(cn) * 2)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    # ---------- 查询 / 维护 ----------

    def get(self, serial: str) -> Optional[dict[str, Any]]:
        row = storage.get_pxe_machine(serial)
        return self._enrich(row) if row else None

    def list(self, status: str = "") -> list[dict[str, Any]]:
        return [self._enrich(r) for r in storage.list_pxe_machines(status)]

    def counts(self) -> dict[str, int]:
        return storage.count_pxe_machines_by_status()

    def upsert(self, serial: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
        normalized, errors = self.normalize_row({**data, "serial_number": serial})
        if errors:
            raise ValueError("；".join(errors))
        # device_label 缺省用序列号，避免唯一约束把多台空标签机器判成重复
        if not normalized.get("device_label"):
            normalized["device_label"] = normalized["serial_number"]
        storage.upsert_pxe_machine(serial, normalized)
        return self.get(serial)

    def delete(self, serial: str) -> bool:
        return storage.delete_pxe_machine(serial)

    def bind_bmc(self, serial: str, bmc_id: str) -> Optional[dict[str, Any]]:
        """把档案关联到 bmcs 表里的设备（带外操作的依据）。"""
        if storage.get_bmc(bmc_id) is None:
            raise ValueError(f"BMC 不存在: {bmc_id}")
        return self._patch(serial, {"bmc_id": bmc_id})

    def update_from_inventory(self, serial: str, inventory: dict[str, Any]) -> Optional[dict[str, Any]]:
        """用 BMC 采集到的库存回填档案（机型 / 序列号 / 网卡 MAC）。

        inventory 结构见 adapters 的 get_inventory()：{"model", "serial_number",
        "nics": [{"name", "mac"}], ...}。只回填空缺字段，不覆盖人工填写值。
        """
        patch: dict[str, Any] = {}
        row = storage.get_pxe_machine(serial)
        if row is None:
            return None
        if not row.get("model") and inventory.get("model"):
            patch["model"] = str(inventory["model"])
        if not row.get("mg_nic_mac"):
            nics = inventory.get("nics") or []
            if nics and nics[0].get("mac"):
                patch["mg_nic_mac"] = normalize_mac(nics[0]["mac"])
        return self._patch(serial, patch) if patch else self._enrich(row)

    def set_status(self, serial: str, status: str, stage: str = "",
                   error: str = "") -> Optional[dict[str, Any]]:
        """更新装机状态。

        终态（installed / failed）不会被中间态覆盖：``%post`` 回调可能比任务的
        轮询先到，若让 ``raid_ok`` / ``installing`` 把它冲掉，任务就永远等不到
        「装机完成」。要显式重装请先置 ``pending``。
        """
        if status not in _INSTALL_STATUSES:
            raise ValueError(f"未知装机状态: {status}（可选 {'/'.join(_INSTALL_STATUSES)}）")
        row = storage.get_pxe_machine(serial)
        if row is None:
            return None
        current = str(row.get("install_status") or "")
        if (current in ("installed", "failed") and status not in ("installed", "failed", "pending")):
            log.info("机器 %s 已是终态 %s，忽略 %s", serial, current, status)
            return self._enrich(row)
        return self._patch(serial, {"install_status": status, "stage": stage,
                                    "last_error": error})

    def note_ks_request(self, serial: str, arch: str = "", system: str = "",
                        nic_mac: str = "", nics: Optional[list] = None) -> None:
        """anaconda 来要应答文件时记一笔（看板可用来发现"来过了但没装完"）。

        ``nics`` 是 anaconda 经 ``X-Rhn-Provisioning-Mac-N`` 上报的全部网卡
        （``[{"name": "enp61s0f0", "mac": "9c:e8:..."}, ...]``）。上游 Installer
        的 ``FillNicInfo`` 把 NIC1-8 的 name/MAC 全写库，为的是后续 CMDB 对接；
        我们只记第一个 MAC 会丢掉定位网卡顺序的信息，这里整份落库。

        只回填空缺字段，不覆盖人工填写的值。
        """
        row = storage.get_pxe_machine(serial)
        if row is None:
            return
        cleaned = _clean_nics(nics)
        if not cleaned and nic_mac:
            cleaned = [{"name": "", "mac": normalize_mac(nic_mac)}]
        patch: dict[str, Any] = {
            "ks_request_count": int(row.get("ks_request_count") or 0) + 1,
        }
        if not row.get("mg_nic_mac") and cleaned:
            patch["mg_nic_mac"] = cleaned[0]["mac"]
        if not row.get("stage") and (arch or system):
            patch["stage"] = f"{system} {arch}".strip()
        if cleaned and not _load_nics(row.get("nics_json")):
            patch["nics_json"] = json.dumps(cleaned, ensure_ascii=False)
        try:
            storage.upsert_pxe_machine(serial, patch)
        except Exception as exc:  # noqa: BLE001 - 记账失败不能影响应答文件下发
            log.warning("记录 ks 请求失败 %s：%s", serial, exc)

    # ---------- 内部 ----------

    def _patch(self, serial: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        if storage.get_pxe_machine(serial) is None:
            return None
        storage.upsert_pxe_machine(serial, fields)
        return self.get(serial)

    @staticmethod
    def _enrich(row: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if not row:
            return None
        for key in ("raid_spec_json", "network_json", "nics_json"):
            raw = row.get(key) or ""
            parsed: Any = raw
            if raw:
                try:
                    parsed = json.loads(raw)
                except (ValueError, TypeError):
                    parsed = raw
            row[key[:-5]] = parsed
            row.pop(key, None)
        bmc = storage.get_bmc(row.get("bmc_id") or "") if row.get("bmc_id") else None
        row["bmc_name"] = (bmc or {}).get("name", "")
        row["bmc_host"] = (bmc or {}).get("host", "")
        row["has_bmc"] = bool(bmc)
        return row


_shared: Optional[MachineRegistry] = None
_shared_lock = __import__("threading").Lock()


def registry() -> MachineRegistry:
    """进程级共享实例。"""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = MachineRegistry()
        return _shared
