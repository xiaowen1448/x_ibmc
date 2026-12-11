"""PXE 客户端注册表：分组、绑定与批量装机分配。

对应架构方案 Phase 3：把 LeaseStore（仅 IP/MAC 观测）升级为受管注册表。

与 LeaseStore 的分工：

- LeaseStore 负责**地址分配**（内存态、节流落盘、停服 flush），每个 DHCP
  报文都会写，强调低开销；
- 本模块负责**装机编排**（SQLite 持久、按 MAC 绑定 ISO/菜单模板、分组、
  装机状态跟踪），由 DHCP 观测与 Web API 双写，强调可查询、可批量操作。

存储层复用 ``storage`` 的 ``pxe_clients`` CRUD，本模块只做归一化、节流、
关联信息拼装（ISO 显示名 / 模板名）与批量语义。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from .. import storage
from . import iso_catalog

log = logging.getLogger("xibmc.pxe_local.client_registry")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

# 同一 MAC 的观测写入最小间隔（秒）。DHCP 交互一个启动周期会产生多个报文
# （DISCOVER/OFFER/REQUEST/ACK），全部落库会放大 SQLite 写入；按间隔合并，
# boot_count 语义相应变为「观测到的启动次数」而非报文数。
_OBSERVE_INTERVAL = 30.0

# 装机状态取值
STATUS_UNKNOWN = "unknown"
STATUS_INSTALLING = "installing"
STATUS_INSTALLED = "installed"
STATUS_FAILED = "failed"

_EDITABLE_FIELDS = (
    "hostname", "ip_address", "group_name", "assigned_iso_id",
    "assigned_template_id", "arch", "boot_count", "last_boot_at",
    "install_status", "notes",
)


def normalize_mac(mac: str) -> str:
    """统一为小写冒号分隔；空 / 全零 / 广播 MAC 视为无效返回 ""。

    分隔符容错：``aa-bb-cc-dd-ee-ff``、``aabb.ccdd.eeff`` 也归一到冒号形式，
    否则 Excel 里抄来的 MAC 与 DHCP 观测到的 MAC 对不上。
    无法解析成 6 组十六进制的文本按原样小写返回（保持既有宽容行为）。
    """
    text = str(mac or "").strip().lower()
    if not text:
        return ""
    if text in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
        return ""
    candidate = re.sub(r"[-.\s]+", ":", text).strip(":")
    parts = candidate.split(":")
    if len(parts) == 3 and all(re.fullmatch(r"[0-9a-f]{4}", p) for p in parts):
        parts = [p[i:i + 2] for p in parts for i in (0, 2)]      # aabb.ccdd.eeff 形式
    if len(parts) == 6 and all(re.fullmatch(r"[0-9a-f]{1,2}", p) for p in parts):
        canonical = ":".join(p.zfill(2) for p in parts)
        if canonical in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
            return ""
        return canonical
    return text


_shared: Optional["ClientRegistry"] = None
_shared_lock = threading.Lock()


def registry() -> ClientRegistry:
    """进程级共享实例：DHCP 观测与 Web API 共用同一套节流状态。"""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = ClientRegistry()
        return _shared


class ClientRegistry:
    """客户端注册表：观测注册 + 分组/绑定/批量分配 + 装机状态。"""

    def __init__(self, observe_interval: float = _OBSERVE_INTERVAL) -> None:
        self._interval = max(0.0, float(observe_interval))
        self._lock = threading.Lock()
        # mac -> 上次写入的 (时间戳, ip, hostname, arch)
        self._seen: dict[str, tuple[float, str, str, str]] = {}

    # ---------- 观测注册 ----------

    def observe(self, mac: str, ip: str, hostname: str = "",
                arch: str = "") -> Optional[dict[str, Any]]:
        """DHCP 观测入口：首次见到的客户端自动入库，重复观测按间隔合并。

        任何异常都被吞掉并记日志——DHCP 报文处理不能因为注册表故障而中断。
        """
        mac = normalize_mac(mac)
        if not mac:
            return None
        ip = str(ip or "").strip()
        hostname = str(hostname or "").strip()
        arch = str(arch or "").strip()
        now = time.time()
        with self._lock:
            prev = self._seen.get(mac)
            if prev is not None:
                last_ts, last_ip, last_host, last_arch = prev
                unchanged = (ip == last_ip and hostname == last_host and arch == last_arch)
                if unchanged and now - last_ts < self._interval:
                    return None          # 节流：内容未变且未到间隔
            self._seen[mac] = (now, ip, hostname, arch)
        try:
            existing = storage.get_pxe_client_by_mac(mac)
            if existing is None:
                row_id = storage.upsert_pxe_client(mac, {
                    "ip_address": ip,
                    "hostname": hostname,
                    "arch": arch,
                    "group_name": "default",
                    "install_status": STATUS_UNKNOWN,
                    "boot_count": 1,
                    "last_boot_at": _now(),
                })
                log.info("新客户端注册：%s ip=%s arch=%s", mac, ip or "-", arch or "-")
                return storage.get_pxe_client_by_mac(mac) or {"id": row_id, "mac": mac}
            data: dict[str, Any] = {
                "boot_count": int(existing.get("boot_count") or 0) + 1,
                "last_boot_at": _now(),
            }
            if ip:
                data["ip_address"] = ip
            if hostname:
                data["hostname"] = hostname
            if arch:
                data["arch"] = arch
            storage.upsert_pxe_client(mac, data)
            return storage.get_pxe_client_by_mac(mac)
        except Exception as exc:                      # noqa: BLE001 - 观测不可影响 DHCP
            log.warning("客户端观测写库失败 %s：%s", mac, exc)
            return None

    # ---------- 查询 ----------

    def get(self, mac: str) -> Optional[dict[str, Any]]:
        mac = normalize_mac(mac)
        if not mac:
            return None
        return self._enrich(storage.get_pxe_client_by_mac(mac))

    def list_clients(self, group: str = "") -> list[dict[str, Any]]:
        """客户端列表，附带绑定 ISO 的显示名与模板名（前端表格直接用）。"""
        return self._enrich_all(storage.list_pxe_clients(group))

    def by_ip(self, ip: str) -> Optional[dict[str, Any]]:
        """按 IP 反查注册表客户端。

        serve_pxe_menu 只能看到客户端 IP（PXE 客户端不带 MAC 头），
        靠 DHCP 观测时记录的 ip_address 回找 MAC，进而取 per-client 绑定。
        """
        ip = str(ip or "").strip()
        if not ip:
            return None
        for row in storage.list_pxe_clients():
            if str(row.get("ip_address") or "") == ip:
                return self._enrich(row)
        return None

    def by_mac(self, mac: str) -> Optional[dict[str, Any]]:
        """按 MAC 反查注册表客户端。

        DHCP 阶段只能看到 MAC（还没有 IP），按 MAC 覆盖 bootfile 时靠它；
        IP 反查见 ``by_ip``。
        """
        mac = normalize_mac(mac)
        if not mac:
            return None
        row = storage.get_pxe_client_by_mac(mac)
        return self._enrich(row) if row else None

    def groups(self) -> list[str]:
        """现有分组名（去重排序），供前端分组下拉。"""
        names = {str(row.get("group_name") or "default")
                 for row in storage.list_pxe_clients()}
        names.add("default")
        return sorted(names)

    # ---------- 分组 / 绑定 ----------

    def set_group(self, mac: str, group: str) -> bool:
        return self._update(mac, {"group_name": str(group or "default").strip()
                                  or "default"})

    def assign_iso(self, mac: str, iso_id: Optional[int]) -> bool:
        """绑定 ISO：该客户端 PXE 引导直达对应安装，同时清除模板绑定。"""
        iso_id = self._int_or_none(iso_id)
        if iso_id is not None and storage.get_pxe_iso(iso_id) is None:
            return False
        return self._update(mac, {"assigned_iso_id": iso_id,
                                  "assigned_template_id": None})

    def assign_template(self, mac: str, template_id: Optional[int]) -> bool:
        """绑定菜单模板：清除单 ISO 直启绑定，避免两者语义冲突。"""
        template_id = self._int_or_none(template_id)
        if template_id is not None and storage.get_pxe_menu_template(template_id) is None:
            return False
        return self._update(mac, {"assigned_template_id": template_id,
                                  "assigned_iso_id": None})

    def clear_assignment(self, mac: str) -> bool:
        return self._update(mac, {"assigned_iso_id": None, "assigned_template_id": None})

    def set_status(self, mac: str, status: str) -> bool:
        status = str(status or "").strip() or STATUS_UNKNOWN
        if status not in (STATUS_UNKNOWN, STATUS_INSTALLING, STATUS_INSTALLED, STATUS_FAILED):
            return False
        return self._update(mac, {"install_status": status})

    def mark_installed(self, mac: str) -> bool:
        return self.set_status(mac, STATUS_INSTALLED)

    def update(self, mac: str, data: dict[str, Any]) -> bool:
        """按白名单字段局部更新（API 层入口，拒绝越界字段）。"""
        mac = normalize_mac(mac)
        if not mac or not isinstance(data, dict):
            return False
        fields = {k: v for k, v in data.items() if k in _EDITABLE_FIELDS}
        if not fields:
            return False
        return self._update(mac, fields)

    # ---------- 批量装机 ----------

    def bulk_assign(self, macs: Iterable[str], iso_id: Optional[int] = None,
                    template_id: Optional[int] = None) -> dict[str, Any]:
        """批量分配：选中多台 → 统一 ISO（或模板）。逐台执行，汇总成败。"""
        targets = [m for m in (normalize_mac(x) for x in macs or []) if m]
        ok: list[str] = []
        failed: list[dict[str, str]] = []
        for mac in targets:
            try:
                if iso_id is not None:
                    done = self.assign_iso(mac, iso_id)
                elif template_id is not None:
                    done = self.assign_template(mac, template_id)
                else:
                    done = self.clear_assignment(mac)
            except Exception as exc:                  # noqa: BLE001 - 批量不因单台中断
                log.warning("批量分配失败 %s：%s", mac, exc)
                done = False
            (ok if done else failed).append(mac if done else {"mac": mac,
                                                              "error": "写库失败"})
        return {"ok": not failed, "assigned": len(ok), "total": len(targets),
                "succeeded": ok, "failed": failed}

    def delete(self, mac: str) -> bool:
        mac = normalize_mac(mac)
        if not mac:
            return False
        with self._lock:
            self._seen.pop(mac, None)
        return storage.delete_pxe_client(mac)

    def purge(self, online_macs: Optional[set[str]] = None,
              older_than_days: int = 0,
              include_all: bool = False) -> dict[str, Any]:
        """清理历史客户端记录（「客户端与监控 → 删除历史记录」）。

        语义：

        - ``include_all``：删光（用户显式清空，需二次确认）；
        - 否则只删**当前离线**的记录——在线判定以 DHCP 租约为准
          （``online_macs`` 由调用方从租约快照取，拿不到时拒绝执行，
          避免把在线机器的绑定与装机状态一起删掉）；
        - ``older_than_days > 0`` 时再要求 ``last_boot_at`` 早于 N 天，
          避免误删刚下线机器的记录。

        返回 ``{ok, deleted, kept, deleted_macs, message}``。
        """
        rows = storage.list_pxe_clients()
        online = {normalize_mac(m) for m in (online_macs or set())}
        online.discard("")
        if not include_all and online_macs is None:
            return {"ok": False, "deleted": 0, "kept": len(rows),
                    "message": "无法获取当前租约，不能判定哪些记录已离线；"
                               "如确需清空请使用 include_all"}
        cutoff = ""
        if older_than_days and older_than_days > 0:
            cutoff = (datetime.now(timezone.utc)
                      - timedelta(days=int(older_than_days))).isoformat(timespec="seconds")
        doomed: list[str] = []
        for row in rows:
            mac = normalize_mac(str(row.get("mac") or ""))
            if not mac:
                continue
            if not include_all:
                if mac in online:
                    continue
                if cutoff:
                    last = str(row.get("last_boot_at") or "")
                    # last_boot_at 为空视为老记录；同格式 ISO 串可直接比较
                    if last and last > cutoff:
                        continue
            doomed.append(mac)
        if not doomed:
            return {"ok": True, "deleted": 0, "kept": len(rows),
                    "message": "没有需要清理的历史记录"}
        deleted = storage.delete_pxe_clients(doomed)
        with self._lock:
            for mac in doomed:
                self._seen.pop(mac, None)
        log.info("清理历史客户端记录：删除 %d 条，保留 %d 条", deleted, len(rows) - deleted)
        return {"ok": True, "deleted": deleted, "kept": len(rows) - deleted,
                "deleted_macs": doomed,
                "message": f"已清理 {deleted} 条历史记录，保留 {len(rows) - deleted} 条"}

    # ---------- 内部 ----------

    def _update(self, mac: str, data: dict[str, Any]) -> bool:
        mac = normalize_mac(mac)
        if not mac:
            return False
        if not storage.get_pxe_client_by_mac(mac):
            return False
        storage.upsert_pxe_client(mac, data)
        return True

    @staticmethod
    def _int_or_none(value: Any) -> Optional[int]:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _enrich_all(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            return []
        iso_names = {rec.id: rec.display_name or rec.filename
                     for rec in iso_catalog.ISOCatalog().list_isos()}
        tpl_names = {t["id"]: t["name"]
                     for t in storage.list_pxe_menu_templates()}
        for row in rows:
            iso_id = row.get("assigned_iso_id")
            tpl_id = row.get("assigned_template_id")
            row["assigned_iso_name"] = iso_names.get(iso_id, "") if iso_id else ""
            row["assigned_template_name"] = tpl_names.get(tpl_id, "") if tpl_id else ""
            row["bound"] = bool(iso_id or tpl_id)
        return rows

    def _enrich(self, row: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return self._enrich_all([row])[0] if row else None
