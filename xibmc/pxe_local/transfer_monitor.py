"""PXE 传输监控：HTTP 文件分发的活跃传输与带宽统计。

对应架构方案 Phase 4.2 / 4.3：TFTP 侧已有 tftp.TFTPService 的统计与
最近传输记录，但 iPXE 二阶段走 HTTP（serve_pxe_file）拉取内核 / initrd /
ISO，这一路此前没有任何可见性——装机卡住时无法区分"没来取"还是"取得慢"。

本模块只做**进程内观测**，不落库：

- ``begin()`` 在响应发出前登记一条进行中的传输；
- ``finish()`` 由 Starlette 的 BackgroundTask 在响应发送完成后调用，
  因此 duration 是真实耗时（含 Range 续传的多次请求，各自成一条）；
- 带宽按滑动窗口（默认 5 秒）的字节数 / 窗口宽度计算，避免用累计均值
  把早已结束的流量算进"当前速率"。

存储层不介入：监控数据是瞬时运维信息，重启丢失可接受。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Optional

log = logging.getLogger("xibmc.pxe_local.transfer_monitor")

# 带宽计算用的滑动窗口（秒）。取 5s：足够平滑，又不至于让速率看起来滞后。
_BANDWIDTH_WINDOW = 5.0
# 最近传输记录保留条数（与 tftp.py 的环形缓冲保持一致）
_KEEP_RECORDS = 200
# 超过这个时长仍未 finish 的视为残留（客户端断链时 BackgroundTask 仍会执行，
# 这里只是兜底，防止 active 列表无限增长）
_STALE_ACTIVE = 3600.0


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_shared: Optional["TransferMonitor"] = None
_shared_lock = threading.Lock()


def monitor() -> "TransferMonitor":
    """进程级共享实例：serve_pxe_file 与 Web API 共用同一份观测数据。"""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = TransferMonitor()
        return _shared


class TransferMonitor:
    """HTTP 传输监控：进行中登记 + 完成记录 + 带宽统计。"""

    def __init__(self, keep: int = _KEEP_RECORDS,
                 window: float = _BANDWIDTH_WINDOW) -> None:
        self._keep = max(1, int(keep))
        self._window = max(0.5, float(window))
        self._lock = threading.Lock()
        self._records: deque[dict[str, Any]] = deque(maxlen=self._keep)
        self._active: dict[int, dict[str, Any]] = {}
        # 流式读取的心跳条目（NFS READ 没有 begin/finish 配对）：
        # (client, role, path) -> {size, started}
        self._heartbeats: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._seq = 0
        self._total_requests = 0
        self._total_bytes = 0
        self._total_errors = 0
        self._started_at = time.monotonic()

    # ---------- 记录 ----------

    def begin(self, client_ip: str, role: str, path: str,
              size: int) -> int:
        """登记一条进行中的传输，返回 handle 供 finish() 使用。"""
        with self._lock:
            self._seq += 1
            handle = self._seq
            self._total_requests += 1
            self._active[handle] = {
                "client": str(client_ip or "-"),
                "role": str(role or ""),
                "path": str(path or ""),
                "size": int(size or 0),
                "started": time.monotonic(),
                "started_at": _iso_now(),
            }
        return handle

    def finish(self, handle: int, ok: bool = True, error: str = "") -> None:
        """结束一条传输（由响应 BackgroundTask 调用，异常不影响主流程）。"""
        with self._lock:
            item = self._active.pop(handle, None)
            if item is None:
                return
            duration = max(0.0, time.monotonic() - item["started"])
            size = int(item["size"])
            if ok:
                self._total_bytes += size
            else:
                self._total_errors += 1
            self._records.append({
                "client": item["client"],
                "role": item["role"],
                "path": item["path"],
                "size": size,
                "duration": round(duration, 3),
                "rate": round(size / duration, 1) if duration > 0 and ok else 0.0,
                "ok": bool(ok),
                "error": str(error or ""),
                "finished_at": _iso_now(),
                "at": time.monotonic(),
            })

    def record(self, client_ip: str, role: str, path: str, size: int,
               duration: float, ok: bool = True, error: str = "") -> None:
        """一次性记录（无 begin/finish 配对的场景，例如失败回包）。"""
        handle = self.begin(client_ip, role, path, size)
        # 直接改写 started 让 duration 精确等于传入值
        with self._lock:
            item = self._active.get(handle)
            if item is not None:
                item["started"] = time.monotonic() - max(0.0, float(duration))
        self.finish(handle, ok=ok, error=error)

    def heartbeat(self, client_ip: str, role: str, path: str,
                  size: int) -> None:
        """流式读取心跳：登记/刷新一个“进行中”条目。

        NFS READ 是逐个小 RPC，没有 begin/finish 配对；用心跳表达
        “这个客户端还在持续取这个文件”。同一个 (客户端, 文件) 的心跳
        会合并累计字节，停止读取超过 ``_STALE_ACTIVE`` 后自动消失。
        """
        key = (str(client_ip or "-"), str(role or ""), str(path or ""))
        now = time.monotonic()
        with self._lock:
            prev = self._heartbeats.get(key)
            self._heartbeats[key] = {
                "client": key[0],
                "role": key[1],
                "path": key[2],
                "size": int(size or 0) + int(prev["size"]) if prev else int(size or 0),
                "started": prev["started"] if prev else now,
            }

    # ---------- 查询 ----------

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        """最近的 HTTP 传输记录（最新在前，去掉内部用的单调时钟）。"""
        with self._lock:
            items = list(self._records)[:max(1, min(int(limit), self._keep))]
        return [{k: v for k, v in r.items() if k != "at"} for r in items]

    def active_transfers(self) -> list[dict[str, Any]]:
        """进行中的传输（含已耗时），供前端"正在下载"提示。"""
        now = time.monotonic()
        with self._lock:
            items = []
            for handle, item in self._active.items():
                if now - item["started"] > _STALE_ACTIVE:
                    continue
                items.append({
                    "handle": handle,
                    "client": item["client"],
                    "role": item["role"],
                    "path": item["path"],
                    "size": item["size"],
                    "elapsed": round(now - item["started"], 1),
                    "started_at": item["started_at"],
                })
            # 流式读取心跳（NFS）：同样算“进行中”
            for (client, role, path), item in self._heartbeats.items():
                if now - item["started"] > _STALE_ACTIVE:
                    continue
                items.append({
                    "handle": -1,
                    "client": client,
                    "role": role,
                    "path": path,
                    "size": item["size"],
                    "elapsed": round(now - item["started"], 1),
                    "started_at": _iso_now(),
                })
        items.sort(key=lambda x: x["elapsed"], reverse=True)
        return items

    def total_bandwidth(self, window: float = 0.0) -> dict[str, Any]:
        """总带宽：滑动窗口内的字节数 / 窗口宽度，外加累计与会话均值。"""
        win = self._window if not window else max(0.5, float(window))
        now = time.monotonic()
        with self._lock:
            win_bytes = sum(r["size"] for r in self._records
                            if r["ok"] and now - r["at"] <= win)
            active = len(self._active)
            elapsed = max(0.001, now - self._started_at)
            return {
                "window": win,
                "bytes": win_bytes,
                "rate": round(win_bytes / win, 1),
                "active": active,
                "total_requests": self._total_requests,
                "total_bytes": self._total_bytes,
                "total_errors": self._total_errors,
                "avg_rate": round(self._total_bytes / elapsed, 1),
            }

    def bandwidth_by_client(self, window: float = 0.0) -> list[dict[str, Any]]:
        """每客户端带宽（窗口内），按速率降序；无窗口流量的客户端不出现。"""
        win = self._window if not window else max(0.5, float(window))
        now = time.monotonic()
        agg: dict[str, dict[str, Any]] = {}
        with self._lock:
            for r in self._records:
                if not r["ok"] or now - r["at"] > win:
                    continue
                row = agg.setdefault(r["client"], {"client": r["client"],
                                                   "bytes": 0, "requests": 0})
                row["bytes"] += int(r["size"])
                row["requests"] += 1
            active_by_client: dict[str, int] = {}
            for item in self._active.values():
                active_by_client[item["client"]] = active_by_client.get(item["client"], 0) + 1
            for (client, _role, _path) in self._heartbeats:
                active_by_client[client] = active_by_client.get(client, 0) + 1
        for row in agg.values():
            row["rate"] = round(row["bytes"] / win, 1)
            row["active"] = active_by_client.pop(row["client"], 0)
        # 只有进行中传输、窗口内没有完成记录的客户端也要能看到
        for client, count in active_by_client.items():
            agg[client] = {"client": client, "bytes": 0, "requests": 0,
                           "rate": 0.0, "active": count}
        return sorted(agg.values(), key=lambda x: (x["rate"], x["bytes"]), reverse=True)

    def stats(self) -> dict[str, Any]:
        """汇总（API 直接透出）。"""
        return self.total_bandwidth()
