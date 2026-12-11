"""PXE 后端抽象：本机自包含服务 与 SSH 远程编排 的统一入口。

两种 PXE 实现共用一套运维语义：

- ``LocalPXEBackend``：进程内自包含 DHCP/ProxyDHCP + TFTP + HTTP 分发
  （``pxe_local/service.py``，默认）；
- ``GoPXEBackend``：Go 引擎 netboot 二进制（``go_backend.py``）。

``select_backend()`` 按 settings 的 ``pxe_local.backend`` 选择实现，
``service.manager()`` 转发到选择器。文件分发、TFTP 传输监控、ISO 目录、
菜单模板等本机专属能力由 ``LocalPXEBackend`` 直接透出。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional, Protocol, runtime_checkable

from .. import storage

log = logging.getLogger("xibmc.pxe_local.backend")

# settings key：当前生效的后端（local | go）
SET_BACKEND = "pxe_local.backend"

BACKEND_LOCAL = "local"
BACKEND_GO = "go"
BACKEND_KINDS = (BACKEND_LOCAL, BACKEND_GO)

_BACKEND_LABELS = {
    BACKEND_LOCAL: "本机自包含服务（DHCP/TFTP/HTTP 全在 x_ibmc 进程内）",
    BACKEND_GO: "Go 引擎 netboot（DHCP/ProxyDHCP + TFTP + HTTP Boot + SMB，独立二进制）",
}


@runtime_checkable
class PXEBackend(Protocol):
    """PXE 后端的共同运维语义。

    两个实现都必须能回答：现在什么状态、能不能启停、日志是什么、
    菜单内容是什么、有哪些客户端。本地专属能力（见模块 docstring）不在此列。
    """

    kind: str

    def config(self) -> dict[str, Any]:
        """后端自身配置（本地：网卡/端口/地址池；远程：SSH 连接与目录）。"""

    def status(self) -> dict[str, Any]:
        """运行状态，必须包含 ``running`` 布尔字段。"""

    def start(self) -> dict[str, Any]:
        """启动服务，返回 ``{"ok": bool, "message": str, ...}``。"""

    def stop(self) -> dict[str, Any]:
        """停止服务。"""

    def restart(self) -> dict[str, Any]:
        """重启服务。"""

    def logs(self, limit: int = 100) -> list[dict[str, Any]]:
        """运行日志，元素形如 ``{"time": float, "level": str, "message": str}``。"""

    def menu_get(self) -> dict[str, Any]:
        """读取当前菜单：``{"ok", "menu", "source", "path"}``。"""

    def menu_set(self, content: str) -> dict[str, Any]:
        """写入自定义菜单；空内容表示恢复程序生成。"""

    def leases(self) -> list[dict[str, Any]]:
        """客户端租约 / 静态绑定（远程后端来自远端 dnsmasq 租约文件）。"""

    def transfers(self) -> list[dict[str, Any]]:
        """最近的引导文件传输记录（远程后端无进程内统计，返回空列表）。"""

    def describe(self) -> dict[str, Any]:
        """供 API/前端展示的后端标识。"""


# ------------------------- 本地后端 -------------------------

class LocalPXEBackend:
    """本机自包含 PXE 服务的后端适配。

    只做两件事：把 Protocol 的语义映射到 ``LocalPXEManager``，
    以及把本机专属能力（``tftp`` / ``lease`` / ``_log`` / 菜单渲染等）
    原样透出，让 ``local_pxe.py`` 的既有调用点继续可用。
    """

    kind = BACKEND_LOCAL

    def __init__(self, engine: Any) -> None:
        self._engine = engine

    # ---- 本机专属能力透出 ----
    # 不用逐个转发：本地实现就是这套 API 的原始定义者，
    # 任何未在此列出的属性都直接落到 engine 上，避免适配层漏项。

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    @property
    def engine(self) -> Any:
        return self._engine

    # ---- Protocol 实现 ----

    def config(self) -> dict[str, Any]:
        from . import service
        cfg = service.get_config()
        cfg["menu_custom"] = storage.get_setting(service.SET_MENU_CUSTOM, "")
        return cfg

    def status(self) -> dict[str, Any]:
        return {"kind": self.kind, **self._engine.status()}

    def start(self) -> dict[str, Any]:
        return self._engine.start()

    def stop(self) -> dict[str, Any]:
        return self._engine.stop()

    def restart(self) -> dict[str, Any]:
        return self._engine.restart()

    def logs(self, limit: int = 100) -> list[dict[str, Any]]:
        return self._engine.logs(limit=limit)

    def menu_get(self) -> dict[str, Any]:
        content, source = self._engine.render_menu()
        return {"ok": True, "menu": content, "source": source, "path": ""}

    def menu_set(self, content: str) -> dict[str, Any]:
        from . import service
        storage.set_setting(service.SET_MENU_CUSTOM, content or "")
        if not (content or "").strip():
            return {"ok": True, "message": "已恢复程序生成的默认菜单"}
        return {"ok": True, "message": "自定义菜单已保存"}

    def leases(self) -> list[dict[str, Any]]:
        lease = getattr(self._engine, "lease", None)
        if lease is None:
            return []
        try:
            return lease.snapshot()
        except Exception as exc:  # noqa: BLE001 - 快照失败不应让接口 500
            log.warning("读取本机租约快照失败：%s", exc)
            return []

    def transfers(self) -> list[dict[str, Any]]:
        tftp = getattr(self._engine, "tftp", None)
        if tftp is None:
            return []
        try:
            return tftp.recent_transfers(50)
        except Exception as exc:  # noqa: BLE001
            log.warning("读取 TFTP 传输记录失败：%s", exc)
            return []

    def describe(self) -> dict[str, Any]:
        return {"kind": self.kind, "label": _BACKEND_LABELS[self.kind],
                "running": bool(getattr(self._engine, "running", False))}


# ------------------------- 选择器 -------------------------

_lock = threading.Lock()
_local: Optional[LocalPXEBackend] = None
_go: Optional[Any] = None


def _go_backend() -> Any:
    global _go
    from .go_backend import GoPXEBackend   # 延迟导入：依赖 config.GO_PXE_*
    with _lock:
        if _go is None:
            _go = GoPXEBackend()
        return _go


def active_kind() -> str:
    """当前生效的后端类型；未设置或非法值一律回退 local（安全默认）。"""
    kind = (storage.get_setting(SET_BACKEND, "") or BACKEND_LOCAL).strip().lower()
    return kind if kind in BACKEND_KINDS else BACKEND_LOCAL

def set_backend(kind: str, restart: bool = True) -> str:
    """切换后端；返回生效的类型。非法值抛 ValueError。

    ``restart=True`` 时会把旧后端停掉、把新后端拉起来，避免两套 PXE 同时占用
    67/69/4011 端口。停机失败不阻断切换（使用者仍可在页面手动启停）。
    """
    k = str(kind or "").strip().lower()
    if k not in BACKEND_KINDS:
        raise ValueError(f"未知后端：{kind}（可选 {'/'.join(BACKEND_KINDS)}）")
    previous = active_kind()
    storage.set_setting(SET_BACKEND, k)
    log.info("PXE 后端切换为 %s", k)
    if not restart or previous == k:
        return k
    try:
        select_backend(previous).stop()
    except Exception as exc:  # noqa: BLE001 - 停机失败不应阻断切换
        log.warning("切换后端时停止旧后端失败：%s", exc)
    try:
        select_backend(k).start()
    except Exception as exc:  # noqa: BLE001 - 启动失败留给页面提示
        log.warning("切换后端时启动新后端失败：%s", exc)
    return k


def _local_backend() -> LocalPXEBackend:
    global _local
    from . import service          # 延迟导入：service 反向依赖本模块的选择器
    with _lock:
        if _local is None:
            _local = LocalPXEBackend(service.local_manager())
        return _local


def select_backend(kind: str = "") -> PXEBackend:
    """按类型（或当前设置）取后端实例。"""
    k = (kind or "").strip().lower() or active_kind()
    if k not in BACKEND_KINDS:
        k = BACKEND_LOCAL
    if k == BACKEND_GO:
        return _go_backend()
    return _local_backend()


def available_backends() -> list[dict[str, Any]]:
    """可选后端清单（供配置接口暴露）。"""
    current = active_kind()
    return [{"kind": k, "label": _BACKEND_LABELS[k], "active": k == current}
            for k in BACKEND_KINDS]
