"""本机自包含 PXE 服务的 REST 接口。

本文件包含两个 router：

- router（挂 /api 前缀）：供控制台页面使用的管理接口，
  读写配置、启停服务、查看状态/租约/日志、管理引导文件与菜单。
- serve_router（挂根路径）：供 PXE 客户端直接拉取的文件服务，
  复用 x_ibmc 自身的 FastAPI 端口，不再单独起 apache2。
  包含 iPXE 菜单脚本与 images / unattended / tftp 目录下的文件。

与「SSH 远程编排 dnsmasq/tftpd-hpa/apache2」的旧方案互不影响：
本模块的路由挂在 /api/pxe-local/*。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any, Optional
from email.utils import formatdate

import httpx
from fastapi import APIRouter, HTTPException, Request
from starlette.background import BackgroundTask
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse

from ... import pxe_local, storage
from ...pxe_local import backend, bootfiles, client_registry, iso_catalog
from ...pxe_local import machines, menu as menu_mod
from ...pxe_local import eiso, image_versions, nbx
from ...pxe_local import menu_template, transfer_monitor
from ...pxe_local.service import manager

router = APIRouter()
serve_router = APIRouter()

log = logging.getLogger("xibmc.api.routes.local_pxe")


def _standalone_network_conflict() -> str:
    from ... import dhcp_server, tftp_server

    cfg = pxe_local.get_config()
    nic_ip = str(cfg.get("nic_ip") or "")
    if dhcp_server.manager().running and dhcp_server.manager().config().get("bind_ip") == nic_ip:
        return f"独立 DHCP 正在 {nic_ip} 上运行，PXE 不能使用同一网卡"
    tftp_cfg = tftp_server.manager().config()
    if (tftp_server.manager().running
            and tftp_cfg.get("bind_ip") == nic_ip
            and int(tftp_cfg.get("port") or 69) == int(cfg.get("tftp_port") or 69)):
        return f"独立 TFTP 正在 {nic_ip}:{tftp_cfg.get('port')} 运行，与 PXE TFTP 冲突"
    return ""

# 客户端可见的角色目录 → 根路径。只有这里列出的目录能经 HTTP 访问，
# 避免把项目其它目录暴露给同网段的任意设备。
# soft 放 RAID CLI 工具包等装机辅助文件（kickstart %pre 会来下载）。
_SERVE_ROOTS = {
    "tftp": lambda: pxe_local.TFTP_ROOT,
    "images": lambda: pxe_local.IMAGES_ROOT,
    "unattended": lambda: pxe_local.UNATTENDED_ROOT,
    "soft": lambda: pxe_local.IMAGES_ROOT / "soft",
    # netboot.xyz 产物（tools_pxe/fetch_netbootxyz.py 落地）：上游菜单集与
    # netboot.xyz 自家引导固件。菜单走 /pxe/netbootxyz/menu.ipxe，
    # 供内网没有外网出口的机器 chain 到"本地版上游菜单"。
    "netbootxyz": lambda: _netbootxyz_root(),
}


def _netbootxyz_root() -> Path:
    """netboot.xyz 产物目录（config.NETBOOTXYZ_DIR，默认 data/pxe/netbootxyz）。"""
    from ... import config as _config
    root = Path(_config.NETBOOTXYZ_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


# ============================ 管理接口 ============================

@router.get("/pxe-local/status")
async def local_pxe_status() -> dict[str, Any]:
    """本机 PXE 服务运行状态：DHCP/TFTP 是否在线、引导文件就绪情况、统计。"""
    return {"ok": True, **manager().status()}


@router.get("/pxe-local/config")
async def read_local_pxe_config() -> dict[str, Any]:
    """读取本机 PXE 服务配置。"""
    cfg = pxe_local.get_config()
    return {"ok": True, **cfg, "menu_custom": storage.get_setting("pxe_local.menu_custom", ""),
            "backend": backend.active_kind(), "backends": backend.available_backends()}


@router.put("/pxe-local/config")
async def write_local_pxe_config(payload: dict[str, Any]) -> dict[str, Any]:
    """保存本机 PXE 服务配置。

    修改监听网卡、模式或端口后需重启服务才生效，响应里会给出提示。
    ``backend`` 字段切换 PXE 后端（local / remote，见 pxe_local/backend.py），
    不影响其余配置字段。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    data = dict(payload)
    if "backend" in data:
        try:
            backend.set_backend(str(data.pop("backend") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    mode = str(data.get("mode") or "").strip().lower()
    if mode and mode not in ("proxy", "dhcp"):
        raise HTTPException(status_code=400, detail="mode 只能是 proxy 或 dhcp")

    # 端口合法性预检：避免保存了非法值导致下次启动才报错
    for field, default in (("tftp_port", 69), ("dhcp_port", 67)):
        if field in data and data[field] not in (None, ""):
            try:
                port = int(data[field])
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"{field} 必须是整数端口") from None
            if not 1 <= port <= 65535:
                raise HTTPException(status_code=400, detail=f"{field} 超出端口范围 1-65535")

    saved = pxe_local.save_config(data)
    running = manager().running
    message = "配置已保存"
    if "menu_versions" in data:
        # 镜像版本选择不需要重启：菜单每次请求都实时渲染，保存即对
        # 下一次 PXE 引导生效。这里直接把渲染结果回传，前端可立即对照。
        message += "；镜像版本选择已生效（客户端下次引导即使用新菜单）"
    if running and "menu_versions" not in data:
        message += "，服务正在运行，需重启后生效"
    return {
        "ok": True,
        "saved": saved,
        "needs_restart": running and "menu_versions" not in data,
        "message": message,
    }


@router.get("/pxe-local/images")
async def list_pxe_images() -> dict[str, Any]:
    """列出已解压的 PXE 镜像版本（前端「镜像版本选择」的数据源）。

    返回按 os_type 分组的版本清单：``ubuntu`` 家族下可能有
    ``ubuntu``（旧布局）/ ``ubuntu-24.04`` 等多个可选项，
    另附当前生效的选择（settings ``pxe_local.menu_versions``）。
    """
    images = image_versions.list_images()
    cfg = pxe_local.get_config()
    return {
        "ok": True,
        "images": images,
        "by_os_type": image_versions.versions_by_os_type(),
        "selected": cfg.get("menu_versions") or {},
        "images_root": str(image_versions.IMAGES_ROOT),
    }


@router.post("/pxe-local/start")
async def start_local_pxe() -> dict[str, Any]:
    """启动本机 DHCP/ProxyDHCP + TFTP 服务。

    会真实绑定网卡端口并对外提供引导服务。ProxyDHCP 模式不分配 IP，
    不影响网络中已有的 DHCP；完整 DHCP 模式会同网段分配地址，请确认独占网段。
    """
    conflict = _standalone_network_conflict()
    if conflict:
        raise HTTPException(status_code=409, detail=conflict)
    result = manager().start()
    return {"ok": result["ok"], "message": result["message"], **result}


@router.post("/pxe-local/stop")
async def stop_local_pxe() -> dict[str, Any]:
    """停止本机 PXE 服务，释放端口。正在引导中的客户端会失败。"""
    result = manager().stop()
    return {"ok": result["ok"], "message": result["message"], **result}


@router.post("/pxe-local/restart")
async def restart_local_pxe() -> dict[str, Any]:
    """按当前配置重启本机 PXE 服务。"""
    conflict = _standalone_network_conflict()
    if conflict:
        raise HTTPException(status_code=409, detail=conflict)
    mgr = manager()
    result = mgr.restart()
    return {"ok": result["ok"], "message": result["message"], **result}


# ============================ 后端切换 / Go 引擎透传 ============================


@router.get("/pxe-local/backends")
async def list_pxe_backends() -> dict[str, Any]:
    """可选 PXE 后端清单（local / remote / go）及当前生效项。"""
    return {
        "ok": True,
        "active": backend.active_kind(),
        "backends": backend.available_backends(),
    }


@router.post("/pxe-local/backend")
async def switch_pxe_backend(payload: dict[str, Any]) -> dict[str, Any]:
    """切换 PXE 后端。

    切换时会停掉旧后端、拉起新后端（端口不能共存）。Go 引擎二进制缺失时返回
    400 并提示构建命令，避免使用者以为「点了没反应」。
    """
    kind = str((payload or {}).get("kind") or "").strip().lower()
    if not kind:
        raise HTTPException(status_code=400, detail="缺少 kind 字段")
    if kind not in backend.BACKEND_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"未知后端：{kind}（可选：{', '.join(backend.BACKEND_KINDS)}）",
        )
    if kind == backend.BACKEND_GO:
        from ...pxe_local.go_backend import go_binary_path

        if not go_binary_path().exists():
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Go PXE 引擎二进制不存在：{go_binary_path()}；"
                    "请先执行 python tools_pxe/build_netboot.py 构建"
                ),
            )
    try:
        active = backend.set_backend(kind)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    current = backend.select_backend(active)
    return {
        "ok": True,
        "active": active,
        "message": f"已切换到 {active} 后端",
        "status": current.status(),
    }


@router.get("/pxe-local/go/status")
async def go_pxe_status() -> dict[str, Any]:
    """Go 引擎状态（含 Go 侧原始 status / config）。"""
    if backend.active_kind() != backend.BACKEND_GO:
        raise HTTPException(status_code=409, detail="当前 PXE 后端不是 go")
    return {"ok": True, **backend.select_backend().status()}


@router.get("/pxe-local/go/config")
async def go_pxe_config() -> dict[str, Any]:
    """读取 Go 侧 ServiceSettings。"""
    if backend.active_kind() != backend.BACKEND_GO:
        raise HTTPException(status_code=409, detail="当前 PXE 后端不是 go")
    from ...pxe_local.go_backend import go_backend

    engine = go_backend()
    if not engine.running:
        raise HTTPException(status_code=409, detail="Go PXE 引擎未运行")
    return {"ok": True, "config": engine._client.get_config()}


@router.put("/pxe-local/go/config")
async def go_pxe_save_config(payload: dict[str, Any]) -> dict[str, Any]:
    """直接改写 Go 侧配置（高级用法；常规字段请用 /pxe-local/config）。"""
    if backend.active_kind() != backend.BACKEND_GO:
        raise HTTPException(status_code=409, detail="当前 PXE 后端不是 go")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    from ...pxe_local.go_backend import go_backend

    engine = go_backend()
    if not engine.running:
        raise HTTPException(status_code=409, detail="Go PXE 引擎未运行")
    return {"ok": True, "config": engine._client.save_config(payload)}


@router.get("/pxe-local/go/logs")
async def go_pxe_logs(limit: int = 100) -> dict[str, Any]:
    """Go 引擎运行日志。"""
    if backend.active_kind() != backend.BACKEND_GO:
        raise HTTPException(status_code=409, detail="当前 PXE 后端不是 go")
    logs = backend.select_backend().logs(limit=max(1, min(int(limit or 100), 500)))
    return {"ok": True, "logs": logs}


@router.get("/pxe-local/go/clients")
async def go_pxe_clients() -> dict[str, Any]:
    """Go 引擎的客户端注册表。"""
    if backend.active_kind() != backend.BACKEND_GO:
        raise HTTPException(status_code=409, detail="当前 PXE 后端不是 go")
    return {"ok": True, "leases": backend.select_backend().leases()}


@router.get("/pxe-local/go/files")
async def go_pxe_files(path: str = "") -> dict[str, Any]:
    """Go 引擎文件工作台目录列举。"""
    if backend.active_kind() != backend.BACKEND_GO:
        raise HTTPException(status_code=409, detail="当前 PXE 后端不是 go")
    from ...pxe_local.go_backend import go_backend

    engine = go_backend()
    if not engine.running:
        raise HTTPException(status_code=409, detail="Go PXE 引擎未运行")
    return {"ok": True, **engine._client.list_files(path)}


@router.get("/pxe-local/go/firmware")
async def go_pxe_firmware() -> dict[str, Any]:
    """Go 引擎的引导固件目录。"""
    if backend.active_kind() != backend.BACKEND_GO:
        raise HTTPException(status_code=409, detail="当前 PXE 后端不是 go")
    from ...pxe_local.go_backend import go_backend

    engine = go_backend()
    if not engine.running:
        raise HTTPException(status_code=409, detail="Go PXE 引擎未运行")
    return {"ok": True, **engine._client.firmware_catalog()}


@router.get("/pxe-local/boot-files")
async def list_local_boot_files() -> dict[str, Any]:
    """列出各架构引导固件的就绪情况与候选文件名。"""
    items = bootfiles.boot_file_status(pxe_local.TFTP_ROOT)
    return {
        "ok": True,
        "tftp_root": str(pxe_local.TFTP_ROOT),
        "count": len(items),
        "items": items,
        "missing_required": bootfiles.missing_required(pxe_local.TFTP_ROOT),
    }


@router.get("/pxe-local/netbootxyz")
async def netbootxyz_status() -> dict[str, Any]:
    """netboot.xyz 产物就绪状态 + 当前上游菜单配置。

    产物由 ``tools_pxe/fetch_netbootxyz.py`` 落地到 ``data/pxe/netbootxyz/``：
    上游菜单集（``menus/``）与 netboot.xyz 自家引导固件。菜单集就绪后，把
    ``pxe_local.upstream_menu_url`` 设成
    ``http://<控制台>:8787/pxe/netbootxyz/menu.ipxe`` 即可让内网机器
    chain 到"本地版上游菜单"（live 镜像 / 工具盘 / Windows / ESXi）。
    """
    root = _netbootxyz_root()
    files = []
    for name, desc in (
        ("netboot.xyz.efi", "UEFI x64 引导固件"),
        ("netboot.xyz-snponly.efi", "UEFI x64 SNP only"),
        ("netboot.xyz-undionly.kpxe", "BIOS UNDI"),
        ("netboot.xyz-arm64.efi", "UEFI arm64"),
    ):
        path = root / name
        files.append({"name": name, "desc": desc,
                      "ready": path.is_file() and path.stat().st_size > 0,
                      "size": path.stat().st_size if path.is_file() else 0})
    menus_dir = root / "menus"
    menu_files = sorted(p.name for p in menus_dir.glob("*.ipxe")) \
        if menus_dir.is_dir() else []
    cfg = pxe_local.get_config()
    base = (cfg.get("media_base_url") or "").rstrip("/")
    local_menu = f"{base}/pxe/netbootxyz/menu.ipxe"
    return {
        "ok": True,
        "root": str(root),
        "files": files,
        "menus_ready": bool(menu_files),
        "menu_count": len(menu_files),
        "local_menu_url": local_menu,
        "upstream_menu_url": cfg.get("upstream_menu_url", ""),
        "menu_style": cfg.get("menu_style", "netbootxyz"),
    }


@router.get("/pxe-local/soft-files")
async def list_pxe_soft_files() -> dict[str, Any]:
    """分发角色（soft）下的引导辅助文件就绪情况。

    wimboot 之类不在 TFTP 根目录，但一样是"缺了就导不动"的文件，
    页面要能看见它的状态，不能只在菜单里留一个看不懂的 404。
    """
    return {
        "ok": True,
        "role": "soft",
        "items": bootfiles.soft_file_status("soft"),
        "missing": bootfiles.missing_soft_files("soft"),
    }


@router.post("/pxe-local/soft-files/download")
async def download_pxe_soft_file(payload: dict[str, Any]) -> dict[str, Any]:
    """下载分发角色下的引导辅助文件（如 wimboot）。"""
    key = str((payload or {}).get("key") or "").strip()
    if key not in bootfiles.SOFT_BOOT_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"未知的引导辅助文件：{key}（可选："
                   f"{', '.join(bootfiles.SOFT_BOOT_FILES)}）")
    ok, message = bootfiles.download_soft_file(key, log=manager()._log)
    if ok:
        manager().reload_boot_files()
    return {
        "ok": ok,
        "message": message,
        "key": key,
        "items": bootfiles.soft_file_status("soft"),
        "download_state": bootfiles.download_state(),
    }


@router.post("/pxe-local/boot-files/download")
async def download_local_boot_file(payload: dict[str, Any]) -> dict[str, Any]:
    """从官方地址下载指定架构的引导固件（需联网）。

    Request Body:
        arch: 架构键（efi64 / bios / ...）
        name: 可选，只下载某一个文件（如 snponly.efi）；缺省下载第一个缺失的

    下载完成后做 SHA256 校验并原子替换，失败时保留原有文件。
    """
    arch = str((payload or {}).get("arch") or "").strip()
    if arch not in bootfiles.ARCH_BOOT_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"未知架构：{arch}（可选：{', '.join(bootfiles.ARCH_BOOT_FILES)}）",
        )
    name = str((payload or {}).get("name") or "").strip()

    ok, message = bootfiles.download_boot_file(pxe_local.TFTP_ROOT, arch,
                                               log=manager()._log, name=name)
    if ok:
        manager().reload_boot_files()      # 运行中则刷新下发表，无需重启
    return {
        "ok": ok,
        "message": message,
        "arch": arch,
        "items": bootfiles.boot_file_status(pxe_local.TFTP_ROOT),
        "download_state": bootfiles.download_state(),
    }


@router.get("/pxe-local/menu")
async def read_local_menu() -> dict[str, Any]:
    """读取当前生效的 iPXE 菜单脚本（自定义优先，否则按配置生成）。"""
    try:
        content, source = manager().render_menu()
    except RuntimeError as exc:
        # 远程后端未配置/连不上时给出可读错误，而不是笼统的 500
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    cfg = pxe_local.get_config()
    return {
        "ok": True,
        "menu": content,
        "source": source,
        "url": f"{cfg['media_base_url'].rstrip('/')}/pxe/menu.ipxe",
        "custom": storage.get_setting("pxe_local.menu_custom", ""),
        "menu_versions": cfg.get("menu_versions") or {},
    }


@router.put("/pxe-local/menu")
async def write_local_menu(payload: dict[str, Any]) -> dict[str, Any]:
    """保存自定义 iPXE 菜单脚本；传空内容表示恢复为程序生成。"""
    content = str((payload or {}).get("menu") or "")
    if content.strip() and not content.lstrip().startswith("#!ipxe"):
        raise HTTPException(
            status_code=400,
            detail="iPXE 脚本首行必须是 #!ipxe，否则固件不会执行它",
        )
    # iPXE 控制台是 CP437，menu/item/echo 里的中文在客户端屏幕上会变成乱码。
    # 这里提前拦住并指出具体行，避免保存后要到虚拟机屏幕前才发现。
    # allow_non_ascii=true 可强制保存（自建 iPXE 且确认控制台支持 UTF-8 时用）。
    if content.strip() and not (payload or {}).get("allow_non_ascii"):
        offenders = menu_mod.find_non_ascii_display_lines(content)
        if offenders:
            detail = "；".join(
                f"第{ln}行「{line.strip()}」含非 ASCII 字符（{chars}）"
                for ln, line, chars in offenders[:5]
            )
            more = f"（另有 {len(offenders) - 5} 行）" if len(offenders) > 5 else ""
            raise HTTPException(
                status_code=400,
                detail=(
                    "菜单中的显示文案只能用 ASCII：iPXE 控制台使用 CP437 字符集，"
                    f"中文会显示为乱码{more}。{detail}。"
                    "以 # 开头的注释行不显示，可以保留中文。"
                ),
            )
    storage.set_setting("pxe_local.menu_custom", content)
    try:
        rendered, source = manager().render_menu()
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "ok": True,
        "message": "已保存自定义菜单" if content.strip() else "已恢复为程序生成的默认菜单",
        "menu": rendered,
        "source": source,
    }


@router.post("/pxe-local/menu/preview")
async def preview_local_menu() -> dict[str, Any]:
    """预览程序生成的默认菜单（忽略自定义内容），便于对照后再决定是否覆盖。

    直接复用服务层的渲染逻辑，只在取内容时忽略已保存的自定义脚本，
    这样预览结果与客户端真正拿到的默认菜单始终一致
    （含 ISO 清单、无人值守文件等动态来源）。
    """
    try:
        content, _source = manager().render_menu_with(custom="")
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "menu": content}


@router.get("/pxe-local/leases")
async def list_local_leases() -> dict[str, Any]:
    """列出本机 PXE 服务记录的客户端租约与 MAC 静态绑定。"""
    leases = storage.list_pxe_leases()
    running = manager().lease.snapshot() if manager().lease is not None else []
    return {"ok": True, "count": len(leases), "leases": leases, "runtime": running}


@router.put("/pxe-local/static-binding")
async def set_local_static_binding(payload: dict[str, Any]) -> dict[str, Any]:
    """新增/更新 MAC 静态绑定；ip 传空表示删除该绑定。

    仅在完整 DHCP 模式下影响地址分配；ProxyDHCP 模式不分配地址，
    绑定记录仍会保存并在页面展示。
    """
    mac = str((payload or {}).get("mac") or "").strip().lower()
    ip = str((payload or {}).get("ip") or "").strip()
    hostname = str((payload or {}).get("hostname") or "").strip()
    if not mac:
        raise HTTPException(status_code=400, detail="必须提供 MAC 地址")

    parts = mac.replace("-", ":").split(":")
    if len(parts) != 6 or not all(len(p) == 2 for p in parts):
        raise HTTPException(status_code=400, detail=f"MAC 格式不正确：{mac}")
    mac = ":".join(parts)

    if ip:
        import ipaddress
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"IP 格式不正确：{ip}") from None
        cfg = pxe_local.get_config()
        if not _in_range(ip, cfg["pool_start"], cfg["pool_end"]):
            raise HTTPException(
                status_code=400,
                detail=f"绑定地址 {ip} 不在地址池 {cfg['pool_start']}-{cfg['pool_end']} 内，"
                       f"会与动态分配冲突",
            )

    storage.upsert_pxe_static_binding(mac, ip, hostname)
    # 同步到运行中的租约存储，使绑定立即生效而无需重启
    if manager().lease is not None and ip:
        manager().lease.set_static(mac, ip, hostname)
    return {
        "ok": True,
        "message": f"已绑定 {mac} → {ip}" if ip else f"已解除 {mac} 的静态绑定",
        "leases": storage.list_pxe_leases(),
    }


def _in_range(ip: str, start: str, end: str) -> bool:
    import ipaddress
    try:
        addr = int(ipaddress.ip_address(ip))
        return int(ipaddress.ip_address(start)) <= addr <= int(ipaddress.ip_address(end))
    except ValueError:
        return False


@router.get("/pxe-local/logs")
async def local_pxe_logs(limit: int = 100) -> dict[str, Any]:
    """读取本机 PXE 服务运行日志（DHCP 交互、TFTP 传输、错误）。"""
    return {"ok": True, "logs": manager().logs(limit=min(max(int(limit or 100), 1), 500))}


# 主动扫描：并发探测这些端口就能认出绝大多数服务器 / PC / 带外管理口
_SCAN_PORTS = (22, 80, 443, 445, 623, 3389)
# 并发线程。扫描是纯 IO 等待（connect 超时 + 读超时），线程数直接决定总耗时：
# 一个 /24 有 254×6 = 1524 次探测，32 线程实测一分多钟，前端等不住。
_SCAN_THREADS = 64
_SCAN_TIMEOUT = 0.4
# 连上之后还要等应用层回应的时长。
#
# 为什么不能只判 connect：当本机自己就是这个子网的 NAT/网关时，虚拟网卡
# （VMware VMnet8、VirtualBox host-only 等）会**代收整个子网的 TCP 连接**，
# 不存在的主机也会 connect 成功。现场表现就是扫一遍地址池几乎每个 IP 都
# 「在网」，而且 22/80/443/445/623/3389 六个端口全开。
# 真实主机一定会给回应（数据，或真实协议栈的 RST）；代收连接的 NAT 引擎
# 只会静默接受、永不回包——以此区分。
_SCAN_READ_TIMEOUT = 0.4
# 单次扫描的总 deadline。到了就停手、把已扫到的结果带回去（partial=true），
# 绝不让请求无限期挂着——前端等超时只看到一句"请求超时"，什么都拿不到。
_SCAN_MAX_SECONDS = 90

# ICMP 探测的等待时长（秒）。ICMP 是“在线”最通用的判据：initramfs 阶段的
# PXE 客户端（casper/nfsmount）不监听任何 TCP 端口，纯 TCP 探测永远扫不到，
# 而 Linux 内核在任何阶段都回 echo reply。实测 VMware NAT 不会代答 ping
# （不存在的主机无回应），没有 TCP connect 那种全网段误报问题。
_SCAN_ICMP_TIMEOUT = 0.8
_ICMP_ECHO = 8
_ICMP_ECHO_REPLY = 0
# 原始 ICMP 套接字是否可用（首次探测时懒检测；非管理员运行时为 False，
# 自动退回纯 TCP 探测）。
_icmp_available: Optional[bool] = None
_icmp_lock = threading.Lock()

# 各端口连上之后发的「敲门」请求，目的是拿到任意回应来证明对面是真实主机。
# 22 留空：SSH 服务端连上就主动发 banner。
_SCAN_NUDGE: dict[int, bytes] = {
    80: b"GET / HTTP/1.0\r\nHost: probe\r\n\r\n",
    # 最小 TLS ClientHello：真实 TLS 服务端回 ServerHello 或 alert
    443: bytes.fromhex("160301002f0100002b0303" + "00" * 32 + "00"
                       + "0002002f" + "0100" + "0000"),
    # NetBIOS Session Request：真实 SMB 回 \x82/\x83，或直接 RST
    445: bytes.fromhex("81000046") + b"\x20" + b"A" * 32 + b"\x20" + b"A" * 32,
    # RMCP ASF Presence Ping：真实 BMC 回 pong
    623: bytes.fromhex("0600ff06000011be80000000"),
    # RDP X.224 Connection Request：真实 RDP 服务端回 Connection Confirm
    3389: bytes.fromhex("030000130ee000000000000001000803000000"),
}


def _icmp_supported() -> bool:
    """原始 ICMP 套接字是否可用（创建需要管理员权限）。

    扫描前判定一次即可，不必每个地址反复试建套接字。
    """
    global _icmp_available
    with _icmp_lock:
        if _icmp_available is None:
            try:
                probe = socket.socket(socket.AF_INET, socket.SOCK_RAW,
                                      socket.IPPROTO_ICMP)
                probe.close()
                _icmp_available = True
            except OSError:
                _icmp_available = False
        return _icmp_available


def _icmp_ping(ip: str) -> bool:
    """原始 ICMP echo 探测；套接字不可用（非管理员）时返回 False。

    每次调用新建套接字：探测在 64 个线程里并发跑，共享带超时的套接字会
    互相抢 recv。ICMP 无连接语义，新建成本可忽略。
    """
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
    except OSError:
        return False
    try:
        sock.settimeout(_SCAN_ICMP_TIMEOUT)
        ident = 0x7849                      # "xI"
        header = struct.pack(">BBHHH", _ICMP_ECHO, 0, 0, ident, 1)
        payload = b"xibmc-probe"
        msg = header + payload
        checksum = 0
        for i in range(0, len(msg), 2):
            checksum += (msg[i] << 8) + (msg[i + 1] if i + 1 < len(msg) else 0)
        checksum = (checksum >> 16) + (checksum & 0xFFFF)
        checksum = (~checksum) & 0xFFFF
        header = struct.pack(">BBHHH", _ICMP_ECHO, 0, checksum, ident, 1)
        sock.sendto(header + payload, (ip, 0))
        deadline = time.time() + _SCAN_ICMP_TIMEOUT
        while time.time() < deadline:
            try:
                pkt, addr = sock.recvfrom(2048)
            except socket.timeout:
                return False
            if addr[0] != ip:
                continue
            if len(pkt) >= 21 and pkt[20] == _ICMP_ECHO_REPLY:
                return True
        return False
    except OSError:
        return False
    finally:
        sock.close()


def _port_serves_app(ip: str, port: int) -> bool:
    """``ip:port`` 上是否真有应用层服务。

    连上之后必须再拿到回应：真实主机会给数据，或由真实协议栈回 RST；
    代收连接的 NAT 引擎只会静默接受、永不回包。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(_SCAN_TIMEOUT)
        if sock.connect_ex((ip, port)) != 0:
            return False
        sock.settimeout(_SCAN_READ_TIMEOUT)
        # 1) 有些服务端连上就说话（SSH banner 等）
        try:
            if sock.recv(1):
                return True
        except OSError:
            pass
        # 2) 其余按协议敲一下门，任何回应（含 RST）都证明是真实主机
        nudge = _SCAN_NUDGE.get(port, b"")
        if nudge:
            try:
                sock.sendall(nudge)
                sock.recv(1)
                return True
            except ConnectionResetError:
                return True
            except OSError:
                pass
        return False
    except OSError:
        return False
    finally:
        sock.close()


def _arp_lookup(ip: str) -> str:
    """尽力从 ARP 表反查 MAC（Windows / Linux 的 arp 输出格式不同，取不到就空）。"""
    import re
    import subprocess

    for args in (["arp", "-a", ip], ["ip", "neigh", "show", ip]):
        try:
            out = subprocess.run(args, capture_output=True, text=True,
                                 timeout=3).stdout or ""
        except (OSError, subprocess.SubprocessError):
            continue
        m = re.search(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", out)
        if m:
            return m.group(0).replace("-", ":").lower()
    return ""


def _subnet_range(nic_ip: str) -> tuple[str, str]:
    """监听网卡所在 /24 的可扫描范围（.1 - .254）。

    为什么默认扫整个 /24 而不是配置的 DHCP 地址池：ProxyDHCP 模式下
    地址由网络中原有的 DHCP 发放（VMware NAT 发 .128-.254），客户端 IP
    不在我方地址池内——只扫池子永远扫不到已经引导的机器。
    """
    import ipaddress
    try:
        net = ipaddress.ip_network(f"{nic_ip}/24", strict=False)
        hosts = [str(h) for h in net.hosts()]
    except ValueError:
        return "", ""
    if not hosts:
        return "", ""
    return hosts[0], hosts[-1]


@router.post("/pxe-local/clients/scan")
def scan_clients(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """主动扫描网段，找出当前在网的主机。

    DHCP 租约只能看到"来过"的机器；扫描能发现还没引导过、但已经在线的机器
    （比如要先确认机器起来了再下发引导）。

    探测顺序：**ICMP 优先，TCP 端口兜底**。ICMP 是"在线"最通用的判据——
    initramfs 阶段的 PXE 客户端（casper/nfsmount）不监听任何 TCP 端口，
    纯 TCP 探测永远扫不到它；Linux 内核在任何阶段都回 echo reply。
    实测 VMware NAT 不代答 ping（不存在的主机无回应），没有 TCP connect
    那种全网段误报。原始 ICMP 需要管理员权限，拿不到时自动退回纯 TCP。

    只判 TCP connect 成功是不够不够的：当本机自己就是这个子网的 NAT/网关
    时，虚拟网卡会代收整个子网的 TCP 连接，不存在的主机也会连上。所以连上
    之后还要拿到应用层回应才算存活，详见 ``_port_serves_app``。

    **必须是同步（def）端点**：扫描要跑几秒到几十秒，async def 会把阻塞的
    线程池等待放在事件循环里，期间整个服务（含页面 4 秒一次的自动刷新）
    全部挂起，表现为"刷新页面请求超时"。def 让 FastAPI 丢进线程池执行。
    """
    import ipaddress
    from concurrent.futures import ThreadPoolExecutor

    cfg = pxe_local.get_config()
    body = payload or {}
    start = str(body.get("start") or "").strip()
    end = str(body.get("end") or "").strip()
    if not start or not end:
        # 未显式指定范围：扫监听网卡所在 /24（覆盖网络中其它 DHCP 发的地址）
        start, end = _subnet_range(str(cfg.get("nic_ip") or ""))
    if not start or not end:
        raise HTTPException(status_code=400,
                            detail="未配置监听网卡或 DHCP 地址池，请在 PXE 服务配置里设置")
    try:
        first, last = ipaddress.ip_address(start), ipaddress.ip_address(end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"地址池不合法：{exc}") from exc
    if first.version != 4 or last < first or int(last) - int(first) > 1024:
        raise HTTPException(status_code=400,
                            detail="仅支持 IPv4 且地址池不超过 1024 个地址")

    targets = [str(ipaddress.ip_address(int(first) + i))
               for i in range(int(last) - int(first) + 1)]

    def probe(ip: str) -> dict[str, Any] | None:
        if time.time() > deadline:
            return None          # 总 deadline 到点：不再发起新探测
        # 1) ICMP：任何在线主机（含 initramfs 阶段的 PXE 客户端）都回
        if icmp_ok and _icmp_ping(ip):
            return {"ip": ip, "ports": [], "mac": _arp_lookup(ip),
                    "via": "icmp"}
        # 2) ICMP 套接字不可用（非管理员）时才退回 TCP：一个 /24 有 254 个
        #    地址，多数是空地址，每个再试 6 个端口会把扫描拖到几十秒
        if icmp_ok:
            return None
        hits: list[int] = []
        for port in _SCAN_PORTS:
            if time.time() > deadline:
                break
            if _port_serves_app(ip, port):
                hits.append(port)
        if not hits:
            return None
        return {"ip": ip, "ports": hits, "mac": _arp_lookup(ip),
                "via": "tcp"}

    started = time.time()
    deadline = started + _SCAN_MAX_SECONDS
    icmp_ok = _icmp_supported()
    alive: list[dict[str, Any]] = []
    scanned = 0
    with ThreadPoolExecutor(max_workers=_SCAN_THREADS) as pool:
        for result in pool.map(probe, targets):
            scanned += 1
            if result:
                alive.append(result)
    alive.sort(key=lambda r: tuple(int(x) for x in r["ip"].split(".")))
    partial = time.time() >= deadline

    # 与租约比对：扫到但租约里没有的，是"在线但没来引导过"的机器
    known_ips = {str(row.get("ip")) for row in storage.list_pxe_leases()}

    # 扫描结果回写租约表：ProxyDHCP 模式下客户端首包 ciaddr 是 0.0.0.0，
    # 租约行里的 IP 一直是空的——监控面显示 0.0.0.0、按 IP 的反查也匹配
    # 不上。扫描按 ARP 拿到了真实 IP，回写后数据源里就是对的。
    # 只写租约（registry=False）：扫描命中的是网段里所有在线主机，
    # 不能把非 PXE 设备也塞进客户端注册表。
    lease = getattr(manager(), "lease", None)
    if lease is not None:
        for item in alive:
            mac = str(item.get("mac") or "").strip().lower()
            if not mac:
                continue
            try:
                lease.note_client(mac, str(item.get("ip") or ""), "", "",
                                  registry=False)
            except Exception as exc:  # noqa: BLE001 - 回写失败不影响扫描结果
                log.debug("扫描结果回写租约失败 %s：%s", mac, exc)
    return {
        "ok": True,
        "scanned": scanned,
        "range": f"{start} - {end}",
        "duration": round(time.time() - started, 2),
        "alive": alive,
        "unknown": [a["ip"] for a in alive if a["ip"] not in known_ips],
        "partial": partial,
    }


@router.get("/pxe-local/transfers")
async def local_pxe_transfers(limit: int = 50) -> dict[str, Any]:
    """读取最近的传输记录（TFTP + HTTP 两路）与实时带宽。"""
    tftp = manager().tftp
    items = tftp.recent_transfers(min(max(int(limit or 50), 1), 200)) if tftp else []
    http_items = transfer_monitor.monitor().recent(limit)
    return {
        "ok": True,
        "count": len(items) + len(http_items),
        "transfers": items + http_items,
        "stats": (tftp.stats if tftp else {}),
        "http": transfer_monitor.monitor().stats(),
        "bandwidth": transfer_monitor.monitor().total_bandwidth(),
        "by_client": transfer_monitor.monitor().bandwidth_by_client(),
        "active": transfer_monitor.monitor().active_transfers(),
    }


@router.get("/pxe-local/dirs/{role}")
async def list_local_dir(role: str) -> dict[str, Any]:
    """列出 tftp / images / unattended 目录内容。"""
    if role not in _SERVE_ROOTS:
        raise HTTPException(status_code=400, detail=f"未知目录：{role}")
    root = _SERVE_ROOTS[role]()
    root.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for entry in sorted(root.rglob("*")):
        if entry.name.startswith(".") or not entry.is_file():
            continue
        try:
            stat = entry.stat()
            rel = entry.relative_to(root).as_posix()
        except (OSError, ValueError):
            continue
        items.append({"name": rel, "size": stat.st_size, "modified": int(stat.st_mtime)})
    return {"ok": True, "root": str(root), "count": len(items), "items": items}


# ------------------------------ 无人值守脚本（构建器配合编辑） ------------------------------

def _unattended_target(name: str) -> Path:
    """把应答文件名解析到无人值守目录内；越界/非文件一律 404。

    根目录取 ``_SERVE_ROOTS['unattended']``：与 PXE 客户端实际拉文件的
    ``/pxe/unattended/<name>`` 同一个根，构建器里编辑的就是会下发的那个文件。
    """
    root = _SERVE_ROOTS["unattended"]()
    target = menu_mod.safe_subpath(root, name)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail="无人值守脚本不存在")
    return target


@router.get("/pxe-local/unattended/{name:path}")
async def read_unattended_file(name: str) -> dict[str, Any]:
    """读一个无人值守脚本的内容（菜单构建器「编辑脚本」用）。"""
    target = _unattended_target(name)
    stat = target.stat()
    return {
        "ok": True,
        "name": target.name,
        "size": stat.st_size,
        "modified": int(stat.st_mtime),
        "content": target.read_text(encoding="utf-8", errors="replace"),
    }


@router.put("/pxe-local/unattended/{name:path}")
async def write_unattended_file(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """写入 / 新建一个无人值守脚本（内容由构建器里编辑）。"""
    raw = str(name or "").strip().strip("/")
    if not raw or raw.startswith("."):
        raise HTTPException(status_code=400, detail="文件名不合法")
    root = _SERVE_ROOTS["unattended"]()
    # 只允许在无人值守目录根下建文件，不建子目录（菜单按文件名引用）
    if "/" in raw or "\\" in raw:
        raise HTTPException(status_code=400, detail="文件名不能带路径")
    target = menu_mod.safe_subpath(root, raw)
    if target is None:
        raise HTTPException(status_code=400, detail="文件名不合法")
    content = str((payload or {}).get("content") or "")
    root.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {
        "ok": True,
        "name": target.name,
        "size": target.stat().st_size,
        "message": f"已保存 {target.name}",
    }


# ============================ ISO 镜像管理 ============================

# ============================ ISO 目录（catalog） ============================

def _iso_dist(rec: Any) -> dict[str, Any]:
    """一个 ISO 的「分发三件套」：kernel/initrd 地址、安装源地址、就绪检查。

    直启架构（对应"抛弃解包"重构）下三件套全部走 eiso 按需读：

    - kernel / initrd：``nbx.probe_iso`` 现场探测 ISO 内部路径，
      不再有"提取到 pxe/images"这一步；
    - 安装源：anaconda 系指向 ``/pxe/eiso/id/<n>/``（ISO 根即 repo），
      Ubuntu 给整块 ISO 的 ``/pxe/riso/`` 地址；
    - 就绪检查 = ISO 文件在磁盘上 + 探测得到内核，不再是"解包完成"。
    """
    from ...pxe_local import eiso, nbx

    base_dist = {
        "kernel": "", "initrd": "", "repo": "", "strategy": "",
        "dir": "",
        "required_files": [], "missing_files": [], "files_ready": False,
    }
    filename = getattr(rec, "filename", "") or ""
    ref = eiso.index().by_rel(filename)
    if ref is None:
        base_dist["missing_files"] = ["iso"]
        return base_dist
    strategy = iso_catalog.detect_boot_strategy(rec.os_family or "") or (
        rec.boot_strategy or iso_catalog.STRATEGY_FULL_ISO)
    try:
        handle = eiso.index().open(str(ref.iso_id))
        probe = nbx.probe_iso(handle, filename)
    except Exception as exc:  # noqa: BLE001 - 探测失败按未就绪，页面显示缺文件
        log.warning("探测 %s 失败：%s", filename, exc)
        base_dist["missing_files"] = ["probe"]
        return base_dist
    root = f"/pxe/eiso/id/{ref.iso_id}"
    riso = f"/pxe/riso/id/{ref.iso_id}.iso"
    if strategy == iso_catalog.STRATEGY_ESXI:
        kernel = f"{root}{probe.esxi.get('bootx64.efi', '/efi/boot/bootx64.efi')}"
        initrd = f"{root}{probe.esxi.get('boot.cfg', '/boot.cfg')}"
        repo = initrd
        required = ["boot.cfg", "mboot.c32"]
        missing = [n for n, ok in (("boot.cfg", bool(probe.esxi.get("boot.cfg"))),
                                   ("mboot.c32", bool(probe.esxi.get("mboot.c32"))))
                   if not ok]
    elif strategy == iso_catalog.STRATEGY_WIMBOOT:
        win = probe.windows
        kernel = f"{root}{win.get('bootmgr', '/bootmgr')}"
        initrd = f"{root}{win.get('boot.wim', '/sources/boot.wim')}"
        repo = initrd
        required = ["bootmgr", "bootmgr.efi", "bcd", "boot.sdi", "boot.wim"]
        missing = [n for n in required if not win.get(n)]
    else:
        kernel = f"{root}{probe.kernel}" if probe.kernel else ""
        initrd = f"{root}{probe.initrd}" if probe.initrd else ""
        repo = f"{root}/" if probe.repo_ready else riso
        required = ["vmlinuz", "initrd"]
        missing = ([ "kernel" ] if not probe.kernel else []) + \
                  ([ "initrd" ] if not probe.initrd else [])
    return {
        "kernel": kernel,
        "initrd": initrd,
        "repo": repo,
        "strategy": strategy,
        "dir": str(eiso.iso_dir() / filename),
        "required_files": required,
        "missing_files": missing,
        "files_ready": not missing,
        "eiso_id": ref.iso_id,
        "eiso_pmd5": ref.pmd5,
        "eiso_url": root,
        "riso_url": riso,
    }


@router.get("/pxe-local/isos")
async def list_iso_catalog() -> dict[str, Any]:
    catalog = iso_catalog.ISOCatalog()
    default_iso = pxe_local.get_config().get("default_iso_id")
    items = []
    for rec in catalog.list_isos():
        data = rec.to_dict()
        data["dist"] = _iso_dist(rec)
        data["is_default"] = bool(default_iso) and str(default_iso) == str(rec.id)
        items.append(data)
    return {
        "ok": True,
        "count": len(items),
        "items": items,
        "strategy_summary": catalog.strategy_summary(),
        "default_iso_id": default_iso,
    }


@router.get("/pxe-local/eiso")
async def list_eiso_index() -> dict[str, Any]:
    """eiso 虚拟寻址表：每个 ISO 的数字 ID 与 PMD5（netboot.xyz 式寻址）。

    客户端与应答文件用这两种键寻址 ISO 内部文件：::

        /pxe/eiso/id/<n>/casper/vmlinuz
        /pxe/eiso/pmd5/<md5>/images/pxeboot/vmlinuz

    ID 按文件名字典序分配，**重新扫描后会变**，因此别把它烤进应答文件；
    要稳定地址用 ``pmd5``（= ISO 相对路径的 MD5，路径不变就不变）。
    """
    refs = eiso.index().entries()
    return {
        "ok": True,
        "count": len(refs),
        "iso_dir": str(eiso.iso_dir()),
        "items": [ref.to_dict() for ref in refs],
    }


@router.post("/pxe-local/eiso/refresh")
async def refresh_eiso_index() -> dict[str, Any]:
    """重新扫描 ISO 目录并丢弃句柄池（新增/删除 ISO 后调用）。"""
    eiso.reset_index()
    return await list_eiso_index()


@router.post("/pxe-local/isos/scan")
async def scan_iso_catalog() -> dict[str, Any]:
    """扫描 ISO 服务目录，把尚未登记的文件补录为目录条目。"""
    catalog = iso_catalog.ISOCatalog()
    added = catalog.scan_directory()
    eiso.reset_index()
    return {"ok": True, "added": len(added), "items": [r.to_dict() for r in added]}


@router.post("/pxe-local/isos/import")
async def import_iso_catalog(payload: dict[str, Any]) -> dict[str, Any]:
    """登记并导入 ISO。

    Request Body:
        filename: ISO 服务目录内的文件名（必填）
        source:   upload / copy-local / import（可选）
    返回目录条目；导入结果看 status 字段（ready / error）。
    直启架构下导入 = 登记 + 核对文件就绪，不解包。
    """
    filename = str((payload or {}).get("filename") or "").strip()
    if not filename:
        raise HTTPException(status_code=400, detail="必须提供 filename 参数")
    catalog = iso_catalog.ISOCatalog()
    try:
        rec = catalog.get_by_filename(filename) or catalog.register_iso(
            filename, source=str((payload or {}).get("source") or "import")
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rec = catalog.import_iso(rec.id)
    return {"ok": rec.status == "ready", **rec.to_dict()}


@router.post("/pxe-local/isos/{iso_id}/import")
async def reimport_iso_catalog(iso_id: int) -> dict[str, Any]:
    """对已登记的 ISO 重新执行导入（直启架构：核对文件在磁盘上并标就绪）。"""
    catalog = iso_catalog.ISOCatalog()
    if catalog.get(iso_id) is None:
        raise HTTPException(status_code=404, detail="ISO 目录条目不存在")
    rec = catalog.import_iso(iso_id)
    return {"ok": rec.status == "ready", **rec.to_dict()}


@router.post("/pxe-local/isos/import-all")
async def import_all_pending_isos() -> dict[str, Any]:
    """导入全部 pending / error 状态的 ISO（批量装机前的准备步骤）。"""
    catalog = iso_catalog.ISOCatalog()
    results = catalog.import_all_pending()
    return {
        "ok": True,
        "count": len(results),
        "ready": sum(1 for r in results if r.status == "ready"),
        "items": [r.to_dict() for r in results],
    }


@router.get("/pxe-local/isos/{iso_id}")
async def get_iso_catalog_item(iso_id: int) -> dict[str, Any]:
    """单个 ISO 目录条目详情。"""
    catalog = iso_catalog.ISOCatalog()
    rec = catalog.get(iso_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="ISO 目录条目不存在")
    return {"ok": True, **rec.to_dict()}


@router.delete("/pxe-local/isos/{iso_id}")
async def delete_iso_catalog_item(iso_id: int, cleanup: bool = True) -> dict[str, Any]:
    """删除 ISO 目录条目；cleanup=true 时同时删除提取出的镜像目录。"""
    catalog = iso_catalog.ISOCatalog()
    if catalog.get(iso_id) is None:
        raise HTTPException(status_code=404, detail="ISO 目录条目不存在")
    ok = catalog.delete_iso(iso_id, cleanup_files=cleanup)
    return {"ok": ok, "deleted": iso_id, "cleanup": cleanup}


# ============================ 菜单模板 ============================
@router.get("/pxe-local/templates")
async def list_menu_templates() -> dict[str, Any]:
    """菜单模板列表。"""
    engine = menu_template.MenuTemplateEngine()
    items = engine.list_templates()
    return {"ok": True, "count": len(items), "items": items}


@router.post("/pxe-local/templates")
async def create_menu_template(payload: dict[str, Any]) -> dict[str, Any]:
    """新建菜单模板。

    Request Body:
        name:               模板名（必填）
        description:        描述（可选）
        is_default:         是否设为默认（可选）
        entries:            条目数组 [{label, group, iso_id, builtin, kernel_args, enabled, order}]
        global_settings:    {menu-timeout, default, title}
    """
    engine = menu_template.MenuTemplateEngine()
    try:
        tpl = engine.create(payload or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"创建模板失败: {exc}") from exc
    return {"ok": True, **tpl}


@router.get("/pxe-local/templates/{tpl_id}")
async def get_menu_template(tpl_id: int) -> dict[str, Any]:
    """单个菜单模板详情。"""
    engine = menu_template.MenuTemplateEngine()
    tpl = engine.get(tpl_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="菜单模板不存在")
    return {"ok": True, **tpl}


@router.put("/pxe-local/templates/{tpl_id}")
async def update_menu_template(tpl_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """更新菜单模板（局部更新，只传需要改的字段）。"""
    engine = menu_template.MenuTemplateEngine()
    tpl = engine.update(tpl_id, payload or {})
    if tpl is None:
        raise HTTPException(status_code=404, detail="菜单模板不存在")
    return {"ok": True, **tpl}


@router.post("/pxe-local/templates/{tpl_id}/sync-isos")
async def sync_menu_template_isos(tpl_id: int) -> dict[str, Any]:
    """按当前 ISO 目录重建模板条目（"为所有 ISO 建立引导菜单"的入口）。

    模板条目是存在库里的快照，新导入的 ISO 不会自己冒出来。这里按 ready 的
    ISO 全量重建，并保留使用者在构建器里调过的内核参数 / 应答文件 / 启用状态。
    """
    engine = menu_template.MenuTemplateEngine()
    tpl = engine.sync_entries_from_catalog(tpl_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="菜单模板不存在")
    return {"ok": True, "message": f"已按 ISO 目录重建 {len(tpl.get('entries') or [])} 个条目",
            **tpl}


@router.delete("/pxe-local/templates/{tpl_id}")
async def delete_menu_template(tpl_id: int) -> dict[str, Any]:
    """删除菜单模板。"""
    engine = menu_template.MenuTemplateEngine()
    if not engine.delete(tpl_id):
        raise HTTPException(status_code=404, detail="菜单模板不存在")
    return {"ok": True, "deleted": tpl_id}


@router.post("/pxe-local/templates/validate")
async def validate_menu_template(payload: dict[str, Any]) -> dict[str, Any]:
    """校验模板条目（不落库），返回错误列表。"""
    engine = menu_template.MenuTemplateEngine()
    errors = engine.validate((payload or {}).get("entries") or [])
    return {"ok": not errors, "errors": errors}


@router.get("/pxe-local/templates/{tpl_id}/preview")
async def preview_menu_template(tpl_id: int) -> dict[str, Any]:
    """渲染模板为 iPXE 脚本（不落库，供前端实时预览）。"""
    engine = menu_template.MenuTemplateEngine()
    cfg = pxe_local.get_config()
    base, _warn = pxe_local.resolve_media_base_url(cfg.get("nic_ip", ""))
    try:
        content = engine.render(tpl_id, base)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    bad = menu_mod.find_non_ascii_display_lines(content)
    return {"ok": True, "menu": content, "non_ascii_lines": bad}


@router.post("/pxe-local/templates/preview")
async def preview_menu_entries(payload: dict[str, Any]) -> dict[str, Any]:
    """把内存中的条目渲染成 iPXE 脚本（不落库，构建器实时预览用）。"""
    engine = menu_template.MenuTemplateEngine()
    cfg = pxe_local.get_config()
    base, _warn = pxe_local.resolve_media_base_url(cfg.get("nic_ip", ""))
    entries = (payload or {}).get("entries") or []
    settings = (payload or {}).get("global_settings") or {}
    content = engine.render_entries(entries, settings, base)
    bad = menu_mod.find_non_ascii_display_lines(content)
    return {"ok": True, "menu": content, "non_ascii_lines": bad}


@router.post("/pxe-local/templates/auto-build")
async def auto_build_menu_template(payload: dict[str, Any]) -> dict[str, Any]:
    """按当前 ready 的 ISO 目录自动生成一份默认模板。"""
    engine = menu_template.MenuTemplateEngine()
    name = str((payload or {}).get("name") or "默认多系统菜单")
    tpl = engine.build_default_template(name)
    return {"ok": True, **tpl}


# ============================ 客户端注册表（Phase 3） ============================
# DHCP 观测自动入库（dhcp.note_client → ClientRegistry.observe），Web 端负责
# 分组 / 绑定 ISO 或菜单模板 / 批量装机；per-client 绑定在 serve_pxe_menu 生效。

_CLIENT_STATUSES = (
    client_registry.STATUS_UNKNOWN,
    client_registry.STATUS_INSTALLING,
    client_registry.STATUS_INSTALLED,
    client_registry.STATUS_FAILED,
)


def _client_registry() -> client_registry.ClientRegistry:
    """进程级共享实例：与 DHCP 观测共用同一套节流状态。"""
    return client_registry.registry()


def _client_ip(request: Request) -> str:
    """取客户端真实 IP：直连取 socket 对端，反向代理取 X-Forwarded-For 首段。"""
    ip = request.client.host if request.client else ""
    if not ip:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            ip = forwarded.split(",")[0].strip()
    return ip


# ------------------------- 客户端网络参数上报 -------------------------
#
# 应答文件里写静态 IP 时最常踩的两个值是掩码和网关。官方 iPXE 从 DHCP
# 拿到这两个值后放在自己的运行期变量里（``${netmask}`` / ``${gateway}`` /
# ``${dns}`` / ``${net0/mac}``），因此不需要任何改版 ROM：DHCP 先把 iPXE
# 客户端指向 ``/pxe/boot.ipxe``（reporter），该脚本把上述变量拼成查询串
# 再 chain 真正的菜单 ``/pxe/menu.ipxe?nbx=1&cmac=...&cmask=...``。
#
# 服务端按客户端 IP 记住一份（带 TTL），供应答文件渲染时展开
# ``$$NBX_NET_MASK$$`` / ``$$NBX_GATEWAY$$`` / ``$$NBX_DNS$$`` 用。
_NET_TTL = 3600.0
_net_lock = threading.Lock()
_client_net: dict[str, dict[str, Any]] = {}

# 标准形态用查询串（cmac/cmask/cgw/cdns）；下面两条正则保留给旧形态：
# iVentoy ROM 会把参数编进 URL 路径段（mask:xxx / gw:xxx / dns:xxx），
# 以及把自己的 MAC 放在 `01-aa-bb-cc-dd-ee-ff` 这一段里。
_URL_PARAM = re.compile(r"(?:^|/)(mask|gw|dns|mac):([^/]+)", re.I)
_URL_MAC = re.compile(r"(?:^|/)01-([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})(?:/|$)")


def _note_client_net(client_ip: str, params: dict[str, str]) -> None:
    """记住某客户端 IP 上报的网络参数（reporter 脚本的查询串）。"""
    ip = str(client_ip or "").strip()
    if not ip or ip in ("0.0.0.0", "127.0.0.1", "::1"):
        return
    with _net_lock:
        _client_net[ip] = {"mask": params.get("mask", ""),
                           "gw": params.get("gw", ""),
                           "dns": params.get("dns", ""),
                           "mac": params.get("mac", ""),
                           "at": time.time()}


def _client_net_for(client_ip: str) -> dict[str, str]:
    """取某客户端 IP 上次上报的网络参数（过期按空处理）。"""
    ip = str(client_ip or "").strip()
    with _net_lock:
        row = _client_net.get(ip)
        if not row:
            return {}
        if time.time() - row.get("at", 0) > _NET_TTL:
            _client_net.pop(ip, None)
            return {}
        return {k: v for k, v in row.items() if k != "at"}


def _parse_client_net_params(request: Request) -> dict[str, str]:
    """从查询串（标准形态）或 URL 路径段（旧 iVentoy 形态）解析网络参数。

    标准形态由 ``/pxe/boot.ipxe`` reporter 生成：
    ``/pxe/menu.ipxe?nbx=1&cmac=aa:bb:cc:dd:ee:ff&cmask=255.255.255.0&cgw=10.0.0.1&cdns=8.8.8.8``
    """
    out: dict[str, str] = {}
    params = getattr(request, "query_params", None) or {}
    mapping = {"cmac": "mac", "cmask": "mask", "cgw": "gw", "cdns": "dns"}
    for key, name in mapping.items():
        value = str(params.get(key) or "").strip()
        if value:
            out[name] = value
    if not out.get("mac"):
        mac = str(params.get("mac") or "").strip()
        if mac:
            out["mac"] = mac
    if not out:
        # 旧形态：参数编在 URL 路径段里（历史 ROM/配置可能仍这么发）
        path = str(getattr(request, "url", None).path if getattr(request, "url", None) else "") or ""
        for key, value in _URL_PARAM.findall(path):
            v = (value or "").strip()
            if v:
                out[key.lower()] = v
        if "mac" not in out:
            m = _URL_MAC.search(path)
            if m:
                out["mac"] = m.group(1)
    return out


def _expand_nbx(text: str, request: Request, base: str = "",
                img: Any = None) -> str:
    """把应答文件里的 ``$$NBX_XXX$$`` 展开成这台客户端的真实值。

    存量脚本里的 ``$$VT_XXX$$`` 先按 ``nbx.migrate_vt_variables`` 做名字
    迁移再展开——老脚本不用改也能继续用。

    为什么在渲染出口统一做：``nbx.expand_variables`` 实现了展开，但没有
    调用方的话，静态家族脚本里的变量会原样发给客户端，安装器把它当字面量，
    脚本等于没配。
    """
    if not text or ("$$NBX_" not in text and "$$VT_" not in text):
        return text
    from ...pxe_local import nbx
    client_ip = _client_ip(request)
    net = _client_net_for(client_ip)
    mac = (net.get("mac") or "").replace("-", ":").lower()
    if not mac:
        mac = _mac_by_client_ip(client_ip)
    server_ip = ""
    port = ""
    try:
        from urllib.parse import urlsplit
        parts = urlsplit(base or "")
        server_ip = parts.hostname or ""
        port = str(parts.port or "")
    except ValueError:
        pass
    if not port:
        try:
            from ... import config
            port = str(config.PORT)
        except Exception:  # noqa: BLE001
            port = ""
    ctx = nbx.NbxContext(
        mac=mac, client_ip=client_ip, server_ip=server_ip,
        net_mask=net.get("mask", ""), gateway=net.get("gw", ""),
        dns=net.get("dns", ""),
        http_port=port, img=img)
    try:
        return nbx.expand_variables(nbx.migrate_vt_variables(text), ctx)
    except Exception as exc:  # noqa: BLE001 - 展开失败不能阻断装机
        logging.getLogger("xibmc.api.local_pxe").warning(
            "$$NBX_*$$ expand failed (%s), sending as-is", exc)
        return text


def _learn_client_ip(client_ip: str) -> None:
    """把 HTTP 请求看到的客户端真实 IP 回写到租约 / 注册表。

    ProxyDHCP 模式下 DHCP 首包的 ciaddr 是 0.0.0.0，租约行里的 IP 一直
    是空的——监控面显示 0.0.0.0、按 IP 的绑定查找也匹配不上。客户端拿到
    地址后**第一件事就是来取菜单**（iPXE 链式加载），此时 HTTP 的源地址
    就是真实 IP，按 ARP 反查 MAC 回写即可，不需要等手动扫描。
    """
    ip = str(client_ip or "").strip()
    if not ip or ip in ("0.0.0.0", "127.0.0.1", "::1"):
        return
    try:
        # 本机自己的地址（页面/ curl 直连 menu.ipxe）不学，免得把主机
        # 写成一条客户端租约混进监控面
        if ip == str(pxe_local.get_config().get("nic_ip") or ""):
            return
    except Exception:  # noqa: BLE001 - 配置读取失败不阻断学习
        pass
    from ...pxe_local.client_registry import normalize_mac
    mac = normalize_mac(_arp_lookup(ip))
    if not mac:
        return
    try:
        lease = getattr(manager(), "lease", None)
        if lease is not None:
            # 只写租约：网段里任何取菜单的主机都会走到这里，不能把非 PXE
            # 设备顺带注册进客户端注册表
            lease.note_client(mac, ip, "", "", registry=False)
        # 注册表里已有这台机器（DHCP 观测过）时同步 IP——serve_pxe_menu 的
        # by_ip 绑定查找才能命中，装机编排页显示的也是真实地址
        reg = _client_registry()
        row = reg.by_mac(mac)
        if row is not None and str(row.get("ip_address") or "") != ip:
            reg.update(mac, {"ip_address": ip})
    except Exception as exc:  # noqa: BLE001 - 学习失败不能阻断菜单下发
        log.debug("客户端 IP 学习失败 %s：%s", ip, exc)


@router.get("/pxe-local/clients")
async def list_clients(group: str = "") -> dict[str, Any]:
    """客户端注册表列表（含绑定 ISO / 模板的显示名）。"""
    reg = _client_registry()
    items = reg.list_clients(group)
    return {"ok": True, "count": len(items), "items": items, "groups": reg.groups()}


@router.get("/pxe-local/clients/groups")
async def list_client_groups() -> dict[str, Any]:
    """现有分组名（前端分组下拉用）。"""
    return {"ok": True, "groups": _client_registry().groups()}


@router.post("/pxe-local/clients/bulk-assign")
async def bulk_assign_clients(payload: dict[str, Any]) -> dict[str, Any]:
    """批量装机入口：选中多台客户端统一绑定 ISO（或菜单模板）。

    Request Body:
        macs:        MAC 数组（必填）
        iso_id:      ISO 目录条目 id（与 template_id 二选一）
        template_id: 菜单模板 id
        两者都缺省时视为清除全部绑定。
    """
    data = payload or {}
    macs = data.get("macs")
    if not isinstance(macs, list) or not macs:
        raise HTTPException(status_code=400, detail="必须提供 macs 数组")
    iso_id = data.get("iso_id")
    template_id = data.get("template_id")
    if iso_id is not None and iso_catalog.ISOCatalog().get(int(iso_id)) is None:
        raise HTTPException(status_code=400, detail=f"ISO 不存在: {iso_id}")
    if template_id is not None and storage.get_pxe_menu_template(int(template_id)) is None:
        raise HTTPException(status_code=400, detail=f"菜单模板不存在: {template_id}")
    result = _client_registry().bulk_assign(macs, iso_id=iso_id, template_id=template_id)
    return {"ok": result["ok"], **result}


@router.get("/pxe-local/clients/{mac}")
async def get_client(mac: str) -> dict[str, Any]:
    """单个客户端详情。"""
    row = _client_registry().get(mac)
    if row is None:
        raise HTTPException(status_code=404, detail="客户端不存在")
    return {"ok": True, **row}


@router.put("/pxe-local/clients/{mac}")
async def update_client(mac: str, payload: dict[str, Any]) -> dict[str, Any]:
    """局部更新客户端：分组 / 绑定 ISO / 绑定模板 / 装机状态 / 备注。

    Request Body（都可选）:
        group:          分组名
        iso_id:         绑定 ISO（null 表示清除）
        template_id:    绑定菜单模板（null 表示清除）
        install_status: unknown / installing / installed / failed
        hostname / notes: 文本字段
    """
    reg = _client_registry()
    if reg.get(mac) is None:
        raise HTTPException(status_code=404, detail="客户端不存在")
    data = payload or {}
    fields: dict[str, Any] = {}
    if "group" in data:
        fields["group_name"] = str(data.get("group") or "default").strip() or "default"
    if "hostname" in data:
        fields["hostname"] = str(data.get("hostname") or "")
    if "notes" in data:
        fields["notes"] = str(data.get("notes") or "")
    if "install_status" in data:
        status = str(data.get("install_status") or "")
        if status not in _CLIENT_STATUSES:
            raise HTTPException(status_code=400,
                                detail=f"未知装机状态: {status}（可选 {('/').join(_CLIENT_STATUSES)}）")
        fields["install_status"] = status
    if "iso_id" in data and not reg.assign_iso(mac, data.get("iso_id")):
        raise HTTPException(status_code=400, detail=f"ISO 不存在: {data.get('iso_id')}")
    if "template_id" in data and not reg.assign_template(mac, data.get("template_id")):
        raise HTTPException(status_code=400, detail=f"菜单模板不存在: {data.get('template_id')}")
    if fields and not reg.update(mac, fields):
        raise HTTPException(status_code=400, detail="更新失败")
    return {"ok": True, **(reg.get(mac) or {"mac": mac})}


@router.delete("/pxe-local/clients/{mac}")
async def delete_client(mac: str) -> dict[str, Any]:
    """从注册表删除客户端（DHCP 再次观测到会重新入库）。"""
    if not _client_registry().delete(mac):
        raise HTTPException(status_code=404, detail="客户端不存在")
    return {"ok": True, "deleted": mac}


@router.post("/pxe-local/clients/purge")
async def purge_clients(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """清理历史客户端记录：「客户端与监控 → 删除历史记录」。

    ``mode``：

    - ``offline``（默认）：只删**当前离线**的注册记录。在线判定以 DHCP
      租约为准（租约未过期即在线）；租约存储不可用时返回 409，避免误删
      在线机器的绑定与装机状态；
    - ``all``：清空全部注册记录（用户显式要求，前端会二次确认）。

    ``older_than_days``（可选，仅 offline 模式）：再要求 ``last_boot_at``
    早于 N 天，避免误删刚下线机器的记录。
    """
    body = payload or {}
    mode = str(body.get("mode") or "offline").strip().lower()
    if mode not in ("offline", "all"):
        raise HTTPException(status_code=400, detail="mode 只能是 offline 或 all")
    try:
        days = max(0, int(body.get("older_than_days") or 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400,
                            detail="older_than_days 必须是整数天数") from None

    include_all = mode == "all"
    online_macs: Optional[set[str]] = None
    if not include_all:
        lease = getattr(manager(), "lease", None)
        if lease is None:
            raise HTTPException(
                status_code=409,
                detail="当前后端不提供租约信息，无法判定哪些记录已离线；请使用 mode=all")
        online_macs = {str(row.get("mac") or "").lower()
                       for row in lease.snapshot() if not row.get("expired")}
    reg = _client_registry()
    result = reg.purge(online_macs=online_macs, older_than_days=days,
                       include_all=include_all)
    return {"ok": bool(result.get("ok")), **result,
            "items": reg.list_clients(), "groups": reg.groups()}


# ============================ 客户端文件服务 ============================

def _mac_registered_in_archive(mac: str) -> bool:
    """机器档案里是否按 mg_nic_mac 登记过这台机器。"""
    from ...pxe_local.client_registry import normalize_mac
    key = normalize_mac(mac)
    if not key:
        return False
    return any(str(r.get("mg_nic_mac") or "").lower() == key
               for r in storage.list_pxe_machines())


def _archive_client_stub(mac: str) -> dict[str, Any]:
    """档案登记过但注册表里没有的机器：造一个"无绑定"的客户端视图。

    返回空绑定意味着 ``serve_pxe_menu`` 会继续走默认菜单链路——
    档案只用来证明"这台机器归我们管"，不改变它的引导目标。
    """
    return {"mac": mac, "ip_address": "", "group_name": "default",
            "assigned_iso_id": None, "assigned_template_id": None,
            "install_status": client_registry.STATUS_UNKNOWN,
            "from_archive": True}


def _local_boot_script(reason: str) -> str:
    """已装机机器的 iPXE 脚本：立即交还固件，从本地磁盘引导。

    不显示菜单、不进安装——否则机器每次重启都会再走一遍 30 秒超时，
    更麻烦的是默认项是安装条目时会**把装好的系统再覆盖一遍**。
    """
    return "\n".join([
        "#!ipxe",
        f"# x_ibmc：{reason}",
        "echo Booting from local disk...",
        "exit 1",
        "",
    ])


@serve_router.get("/pxe/boot.ipxe")
async def serve_pxe_reporter(request: Request) -> PlainTextResponse:
    """iPXE 第一阶段 reporter：把客户端网络参数拼进菜单 URL 再 chain。

    DHCP 对 iPXE 客户端下发的 bootfile 指向这里（而不是菜单本身），
    这样**官方 iPXE** 也能上报 ``${netmask}`` / ``${gateway}`` / ``${dns}`` /
    ``${net0/mac}``，应答文件里的 ``$$NBX_NET_MASK$$`` 等变量才有真值可用
    （旧实现靠 iVentoy 改版 ROM 的 URL 后缀，已移除）。

    ``?mac=`` 由 DHCP 的按 MAC 覆盖链路带上（绑定了模板/ISO 的机器），
    reporter 原样转发，绑定行为不变。
    """
    client_ip = _client_ip(request)
    cfg = pxe_local.get_config()
    base, _warn = pxe_local.resolve_media_base_url_for_client(
        client_ip, cfg.get("nic_ip", ""))
    params = getattr(request, "query_params", None) or {}
    mac = str(params.get("mac") or "").strip()
    target = f"{base.rstrip('/')}/pxe/menu.ipxe"
    sep = "?"
    if mac:
        target += f"?mac={mac}"
        sep = "&"
    target += (f"{sep}nbx=1&cmac=${{net0/mac}}&cmask=${{netmask}}"
               f"&cgw=${{gateway}}&cdns=${{dns}}")
    script = "\n".join([
        "#!ipxe",
        "# x_ibmc iPXE reporter: attach client network params, then chain the menu",
        f"chain --autofree {target} || goto failed",
        "",
        ":failed",
        "echo Failed to load the boot menu, retrying in 5 seconds",
        "sleep 5",
        f"chain --autofree {target} ||",
        "echo Giving up, handing control back to the firmware",
        "exit 1",
        "",
    ])
    return PlainTextResponse(script, media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store, max-age=0"})


@serve_router.get("/pxe/menu.ipxe")
@serve_router.get("/pxe/menu.ipxe/{rest:path}")
@serve_router.get("/pxe/01-menu.ipxe/{rest:path}")
@serve_router.get("/pxe/01-menu.ipxe")
async def serve_pxe_menu(request: Request, rest: str = "") -> PlainTextResponse:
    """iPXE 菜单脚本。第二阶段引导的核心，必须是 text/plain。

    查询串里的 ``nbx=1&cmac=..&cmask=..&cgw=..&cdns=..`` 由
    ``/pxe/boot.ipxe`` reporter 用 iPXE 运行期变量拼出来，收下来供
    ``$$NBX_NET_MASK$$`` / ``$$NBX_GATEWAY$$`` / ``$$NBX_DNS$$`` /
    ``$$NBX_CLIENT_MAC_*$$`` 展开。

    ``01-menu.ipxe`` 与 ``{rest:path}`` 两条是历史兼容路径：老配置/旧 ROM
    可能仍用带 ``01-`` 前缀和路径段参数的地址，渲染结果与裸路径相同。

    根据请求来源 IP 动态选择菜单内嵌的 HTTP 地址，确保多网卡环境下
    每个网段的客户端都能访问到正确的服务地址。
    """
    # 从请求中获取客户端真实 IP（考虑反向代理场景）
    client_ip = _client_ip(request)
    # 客户端拿到地址后第一次来取菜单：用 HTTP 源地址 + ARP 反查 MAC，
    # 把真实 IP 回写进租约/注册表（否则监控面一直显示 0.0.0.0）
    _learn_client_ip(client_ip)
    # reporter 用 iPXE 运行期变量上报客户端掩码/网关/DNS/MAC，收下来供
    # $$NBX_NET_MASK$$ / $$NBX_GATEWAY$$ / $$NBX_DNS$$ 展开
    _note_client_net(client_ip, _parse_client_net_params(request))

    # 优先级：自定义脚本 > per-client 绑定 > 默认菜单模板 > 内置生成器。
    # per-client 绑定（Phase 3）是批量装机的落地点：绑模板 → 渲染该模板；
    # 绑 ISO → 单 ISO 直启，跳过菜单选择。绑定目标被删时回落到默认链路。
    custom = storage.get_setting("pxe_local.menu_custom", "")
    if custom.strip():
        content, _source = manager().render_menu_with(custom=custom, client_ip=client_ip)
        return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                                 headers={"Cache-Control": "no-store, max-age=0"})

    cfg = pxe_local.get_config()
    base, _warn = pxe_local.resolve_media_base_url_for_client(client_ip, cfg.get("nic_ip", ""))
    engine = menu_template.MenuTemplateEngine()
    # per-client 绑定寻址：DHCP 阶段只有 MAC（按 MAC 覆盖 bootfile 时带
    # ``?mac=``），HTTP 阶段只有 IP。两者都要支持，否则"第一次引导就装对
    # 系统"差一步。
    # getattr 兜底：测试里用的桩请求没有 query_params
    params = getattr(request, "query_params", None) or {}
    mac_hint = str(params.get("mac") or "").strip()
    client = None
    if mac_hint:
        client = _client_registry().by_mac(mac_hint)
        if client is None and _mac_registered_in_archive(mac_hint):
            client = _archive_client_stub(mac_hint)
    if client is None:
        client = _client_registry().by_ip(client_ip)
    if client is not None:
        tpl_id = client.get("assigned_template_id")
        iso_id = client.get("assigned_iso_id")
        # 已装机且没有显式绑定 → 直接放行本地磁盘引导。
        # 装机完成的回调会清掉绑定，所以这里命中说明"这台机器装完了"；
        # 若不拦这一下，机器重启后会再进菜单（默认项是安装条目时会把系统重装）。
        if not tpl_id and not iso_id and \
                client.get("install_status") == client_registry.STATUS_INSTALLED:
            return PlainTextResponse(
                _local_boot_script("该机器已标记为装机完成，交还固件从本地磁盘引导"),
                media_type="text/plain; charset=utf-8",
                headers={"Cache-Control": "no-store, max-age=0"})
        try:
            if tpl_id:
                content = engine.render(int(tpl_id), base)
            elif iso_id:
                # 绑 ISO 且档案里登记了该机器 → 无人值守装机直启（带 inst.ks）；
                # 只是临时绑定（无档案）→ 普通直启。
                ks_url = _install_ks_url(base, client.get("mac"))
                content = (engine.render_client_install(int(iso_id), base, ks_url)
                           if ks_url else engine.render_client_iso(int(iso_id), base))
            else:
                content = ""
        except KeyError as exc:
            log.warning("客户端 %s 绑定目标失效（%s），回落到默认菜单",
                        client.get("mac"), exc)
            content = ""
        if content:
            return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                                     headers={"Cache-Control": "no-store, max-age=0"})

    default_tpl = engine.get_default()
    if default_tpl is not None:
        content = engine.render_data(default_tpl, base)
        return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                                 headers={"Cache-Control": "no-store, max-age=0"})

    content, _source = manager().render_menu(client_ip=client_ip)
    return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store, max-age=0"})


# ============================ 无人值守应答文件（按机器渲染） ============================
# anaconda 带上 inst.ks.sendmac / inst.ks.sendsn 后，会用这些头来要应答文件：
#   X-System-Serial-Number   机器序列号（DMI product_serial）
#   X-Rhn-Provisioning-Mac-N 网卡名 + MAC（N 从 0 开始）
# 未登记的序列号一律返回 404 + 说明：anaconda 只有拿到非 200 才会中止，
# 返回 200 的空文件会让它按默认值装下去，反而更难排查。

_KS_SERIAL_HEADER = "x-system-serial-number"


def _machine_by_request(request: Request, serial: str = "") -> Optional[dict[str, Any]]:
    """按 序列号 > ?sn= > ?mac= > X-Rhn-Provisioning-Mac-0 的顺序找机器档案。"""
    reg = machines.registry()
    sn = (serial or request.headers.get(_KS_SERIAL_HEADER) or "").strip()
    if not sn:
        sn = (request.query_params.get("sn") or "").strip()
    if sn:
        row = storage.get_pxe_machine(sn)
        if row is not None:
            return row
    mac = (request.query_params.get("mac") or "").strip()
    if not mac:
        # anaconda 的头格式是 "网卡名 MAC"，如 "enp61s0f0 9c:e8:95:d8:3c:cc"
        raw = request.headers.get("x-rhn-provisioning-mac-0") or ""
        parts = raw.split()
        if len(parts) >= 2:
            mac = parts[1]
    if mac:
        from ...pxe_local.client_registry import normalize_mac
        mac = normalize_mac(mac)
        for row in storage.list_pxe_machines():
            if (row.get("mg_nic_mac") or "") == mac:
                return row
    return None


def _anaconda_nics(request: Request) -> list[dict[str, str]]:
    """收集 anaconda 经 ``X-Rhn-Provisioning-Mac-N`` 上报的全部网卡。

    头格式是 ``"网卡名 MAC"``（如 ``enp61s0f0 9c:e8:95:d8:3c:cc``），N 从 0 开始。
    解析不了的头直接跳过——上游 Installer 在这里 ``strings.Split(ProMac1," ")[1]``
    不判长度，用户按 README 打开 NIC2-8 注释后缺头就 panic。
    """
    out: list[dict[str, str]] = []
    headers = getattr(request, "headers", None) or {}
    getter = getattr(headers, "getlist", None)
    index = 0
    while index < 32:
        key = f"x-rhn-provisioning-mac-{index}"
        raw = getter(key) if getter else headers.get(key)
        if raw is None:
            # 没有 getlist 时只能拿单个值；拿不到就认为后面也没有了
            if index > 0:
                break
            index += 1
            continue
        values = raw if isinstance(raw, (list, tuple)) else [raw]
        for item in values:
            parts = str(item or "").split()
            if len(parts) >= 2:
                out.append({"name": parts[0], "mac": parts[1]})
        index += 1
    return out


def _mac_by_client_ip(client_ip: str) -> str:
    """按来源 IP 从 DHCP 观测里反查 MAC（引导网卡）。

    autoinstall 的 user-data 是 **cloud-init** 去取的，不带 anaconda 的
    ``X-Rhn-Provisioning-Mac-N`` 头，也没有 ``?mac=`` 参数——不反查就不知道该
    把静态地址配到哪块网卡上。取不到就返回空串，由渲染层退回名字通配。
    """
    ip = (client_ip or "").strip()
    if not ip or ip in ("0.0.0.0", "127.0.0.1"):
        return ""
    try:
        for row in storage.list_pxe_leases():
            if str(row.get("ip") or "") == ip and row.get("mac"):
                return str(row["mac"]).lower()
    except Exception:  # noqa: BLE001 - 反查失败不该阻断装机
        pass
    return ""


# 未登记机器索取 autoinstall 时下发的占位配置。
#
# 为什么不能返回 404：Ubuntu 用 ``ds=nocloud-net;s=<url>/`` 时，**cloud-init**
# 会去取 ``<url>/user-data``。拿到 404 + JSON 错误体时 cloud-init 解析失败，
# subiquity 直接崩成 "An error occurred. Press enter to start a shell" 并往
# /var/crash 写 install_fail.crash——现场根本看不出是"机器没登记"。
# 返回一份合法的空 cloud-config（没有 autoinstall 段）则 subiquity 正常进入
# 交互式安装，运维可以接着手工装，同时文件注释与服务日志都写明了原因。
_UNREGISTERED_USER_DATA = """#cloud-config
# ---------------------------------------------------------------
# x_ibmc：未在「PXE → 装机工作台 → 机器档案」中找到这台设备，
#         因此没有下发无人值守配置（本文件不含 autoinstall 段，
#         subiquity 将进入交互式安装，不会崩溃）。
#
# 要做无人值守装机，请在机器档案里登记：
#   1. 序列号（必须与 DMI 的 product_serial 一致）
#   2. hostname、业务 IP / 掩码 / 网关
#   3. 引导网卡 MAC（mg_nic_mac）与 os_id（如 ubuntu-24.04）
# 然后重新引导这台机器。
# ---------------------------------------------------------------
"""


def _static_answer_for_os(request: Request) -> tuple[str, str] | None:
    """按请求里的 ``os``（镜像目录 key）找一份静态应答文件。

    菜单渲染时把镜像版本写进 ``?os=ubuntu-24.04``，机器未登记时由这里顶上，
    让「无人值守条目」对临时/未登记的机器也能真的无人值守——而不是 404 后
    退化成交互安装。返回 ``(文件名, 内容)``；找不到返回 None。
    """
    params = getattr(request, "query_params", None) or {}
    os_key = str(params.get("os") or "").strip().strip("/")
    if not os_key:
        return None
    from ...pxe_local import image_versions
    from ...pxe_local import menu as menu_mod
    from ...pxe_local import service as pxe_service

    names = _unattended_files()
    if not names:
        return None
    # 镜像目录 key → 家族：ubuntu-24.04 → ubuntu，centos-7 → centos
    family = image_versions.os_type_of(os_key)
    filename = (menu_mod._guess_unattended(os_key, names)
                or menu_mod._guess_unattended(family, names))
    if not filename:
        return None
    root = pxe_service.UNATTENDED_ROOT
    target = menu_mod.safe_subpath(root, filename)
    if target is None or not target.is_file():
        return None
    try:
        body = _rewrite_console_urls(target.read_bytes(), _client_ip(request))
    except OSError:
        return None
    return filename, body.decode("utf-8", errors="replace")


def _render_answer(request: Request, serial: str = "",
                   force_method: str = "") -> tuple[str, dict[str, Any]]:
    """渲染某台机器的应答文件，返回 (内容, 附加信息)。"""
    row = _machine_by_request(request, serial)
    if row is None:
        sn = (serial or request.headers.get(_KS_SERIAL_HEADER) or "").strip()
        # 机器没登记时不能只回 404 / 空 cloud-config：菜单里这条条目是照发的，
        # 客户端拿到 404 就退化成交互安装——现场表现正是"能进自己的安装页面，
        # 但无人值守不生效"。这里按菜单传来的 os（镜像目录 key）找一份**静态
        # 家族应答文件**顶上：多版本镜像各挂各的（ubuntu-24.04-user-data），
        # 找不到才退回家族默认（centos.ks / user-data）。
        fallback = _static_answer_for_os(request)
        if fallback:
            filename, content = fallback
            content = _expand_nbx(content, request)
            logging.getLogger("xibmc.api.local_pxe").info(
                "应答文件请求未命中机器档案（序列号 %s，来源 %s），"
                "已下发静态应答文件 %s", sn or "未知", _client_ip(request), filename)
            return content, {
                "serial_number": sn,
                "config_type": force_method or "",
                "os_id": "",
                "os_name": "",
                "answer_filename": filename,
                "boot_parameter": "",
                "unregistered": True,
                "static_fallback": True,
            }
        detail = ("未在机器档案中找到该设备（序列号 "
                  f"{sn or '未知'}）。请先在「PXE → 装机工作台 → 机器档案」"
                  "中登记序列号、hostname 与网络配置，再重新引导。")
        if force_method == "autoinstall":
            # 见 _UNREGISTERED_USER_DATA 的说明：这里绝不能回错误体
            logging.getLogger("xibmc.api.local_pxe").warning(
                "autoinstall 请求未命中机器档案（序列号 %s，来源 %s），"
                "已下发空 cloud-config，subiquity 将进入交互式安装",
                sn or "未知", _client_ip(request))
            return _UNREGISTERED_USER_DATA, {
                "serial_number": sn,
                "config_type": "autoinstall",
                "os_id": "",
                "os_name": "",
                "answer_filename": "user-data",
                "boot_parameter": "",
                "unregistered": True,
            }
        raise HTTPException(status_code=404, detail=detail)
    from ...pxe_local import profiles
    profile = profiles.profile_for(row["serial_number"])
    if profile is None:  # pragma: no cover - 理论上不会发生
        raise HTTPException(status_code=404, detail="机器档案读取失败")
    if force_method and profile.install_method != force_method:
        # 例如档案里是 preseed，但菜单按 autoinstall 引导：按菜单期望的格式渲染
        from ...catalog.os_images import OS_CATALOG
        remapped = ""
        for entry in OS_CATALOG:
            if entry.get("install_method") == force_method and entry.get("family") == (
                    profile.os_info or {}).get("family"):
                remapped = entry["id"]
                break
        if not remapped:
            # 找不到同家族的同格式条目时必须明确报错。原来这里是静默不改，
            # 于是拿 CentOS 的档案去要 Ubuntu 的 user-data 时，会把一份
            # **kickstart** 当成 cloud-config 发下去，cloud-init 解析不了，
            # subiquity 同样崩成 "An error occurred" + install_fail.crash。
            raise HTTPException(
                status_code=400,
                detail=(f"机器 {row['serial_number']} 的 os_id"
                        f"（{row.get('os_id') or '空'} → "
                        f"{profile.os_info.get('name') or '未知'}）是 "
                        f"{profile.install_method or '未知'} 系安装，"
                        f"不能按 {force_method} 渲染。请把档案里的 os_id "
                        f"改成 {force_method} 系操作系统，或换用对应的引导条目。"),
            )
        profile.os_id = remapped
    if not profile.install_method:
        raise HTTPException(status_code=400,
                            detail=f"机器 {row['serial_number']} 的 os_id "
                                   f"（{row.get('os_id') or '空'}）无法识别")

    machines.registry().note_ks_request(
        row["serial_number"],
        arch=request.headers.get("x-anaconda-architecture", ""),
        system=request.headers.get("x-anaconda-system-release", ""),
        nics=_anaconda_nics(request),
    )
    base, _warn = pxe_local.resolve_media_base_url_for_client(
        _client_ip(request), pxe_local.get_config().get("nic_ip", ""))
    # 引导网卡 MAC：档案里优先用登记值，否则按来源 IP 从 DHCP 观测反查
    boot_mac = str(row.get("mg_nic_mac") or "").strip().lower()
    if not boot_mac:
        boot_mac = _mac_by_client_ip(_client_ip(request))
    profile.boot_mac = boot_mac
    result = profile.render(
        base_url=base,
        target_ip=_client_ip(request),
        post_script=_install_done_post(profile, base),
    )
    content = _expand_nbx(result.get("config_content") or "", request, base=base)
    return content, {
        "serial_number": row["serial_number"],
        "config_type": result.get("config_type"),
        "os_id": profile.os_id,
        "os_name": profile.os_info.get("name", ""),
        "answer_filename": profile.answer_filename,
        "boot_parameter": profile.boot_parameter(f"{base}/pxe/ks"),
    }


def _install_ks_url(base: str, mac: str) -> str:
    """装机条目的应答文件地址。

    只在档案里登记了这台机器（按 MAC 反查）时才返回地址——
    否则说明是临时绑定，走普通直启，不该强行下发应答文件。
    """
    from ...pxe_local.client_registry import normalize_mac
    mac = normalize_mac(mac or "")
    if not mac:
        return ""
    for row in storage.list_pxe_machines():
        if (row.get("mg_nic_mac") or "") == mac and row.get("os_id"):
            return f"{base.rstrip('/')}/pxe/ks?mac={mac}"
    return ""


def _install_done_post(profile: Any, base: str) -> str:
    """kickstart %post 里的装机完成回调。

    单纯"请求过 ks"不代表装完（Installer 文档特别强调过这点），
    所以在 %post 里带序列号回呼一次，才能把档案状态置成 installed。
    """
    base = (base or "").rstrip("/")
    return (
        'echo "[x_ibmc] reporting install status"\n'
        'SN="$(cat /sys/class/dmi/id/product_serial 2>/dev/null || true)"\n'
        'if [ -n "$SN" ]; then\n'
        f'  curl -s -m 10 -X POST -H "X-System-Serial-Number: $SN" '
        f'-H "Content-Type: application/json" '
        f'-d \'{{"status":"installed","hostname":"{profile.hostname}"}}\' '
        f'"{base}/pxe/install-done" || true\n'
        'fi'
    )


@serve_router.get("/pxe/ks")
async def serve_pxe_kickstart(request: Request) -> PlainTextResponse:
    """RHEL/CentOS/Rocky/openEuler 等 kickstart 应答文件（按序列号渲染）。"""
    content, info = _render_answer(request, force_method="kickstart")
    return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store, max-age=0",
                                      "X-Xibmc-Serial": info.get("serial_number", "")})


def _unattended_files() -> list[str]:
    """无人值守目录下的文件名清单（菜单猜应答文件名用）。"""
    root = pxe_local.UNATTENDED_ROOT
    if not root.is_dir():
        return []
    return [p.name for p in root.iterdir() if p.is_file()]


@serve_router.get("/pxe/esxi-boot.cfg")
async def serve_pxe_esxi_boot_cfg(request: Request,
                                  iso_id: str = "") -> PlainTextResponse:
    """按客户端可达地址生成 ESXi 的 boot.cfg。

    ESXi 引导器按 boot.cfg 里的路径取内核与一百多个驱动模块，原文件写的是
    ``/b.b00`` 这种相对根的形式。直启架构下 boot.cfg 本身也在 ISO 里，
    这里在读出来之后把每条 ``prefix=`` 与内核/模块路径按请求来源换成
    ``http://<本机同网段地址>:<端口>/pxe/eiso/id/<n>/...``——多网卡环境下
    每个客户端拿到的是它自己可达的那个地址。

    ``iso_id`` 是 eiso 的数字 ID 或 PMD5（菜单渲染时写进 ``-c`` 参数）。
    """
    from ...pxe_local import eiso

    key = str(iso_id or "").strip()
    if not key or "/" in key or "\\" in key or ".." in key:
        raise HTTPException(status_code=400, detail="镜像寻址不合法")
    ref = eiso.index().resolve(key)
    if ref is None:
        raise HTTPException(status_code=404, detail=f"镜像不存在：{key}")
    try:
        handle = eiso.index().open(key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="ISO 打不开") from exc
    raw = handle.read_all("/boot.cfg")
    if raw is None:
        raise HTTPException(status_code=404,
                            detail=f"{ref.filename} 不是 ESXi 镜像（缺少 boot.cfg）")

    base, _warn = pxe_local.resolve_media_base_url_for_client(
        _client_ip(request), pxe_local.get_config().get("nic_ip", ""))
    base = base.rstrip("/")
    eiso_root = f"{base}/pxe/eiso/id/{ref.iso_id}"
    # 无人值守：把该镜像的 kickstart 写进 kernelopt（weasel 认 ks=）
    ks_file = menu_mod._guess_unattended(ref.filename, _unattended_files())
    ks_url = f"{base}/pxe/unattended/{ks_file}" if ks_file else ""
    content = _render_esxi_boot_cfg(raw.decode("utf-8", "replace"),
                                    eiso_root, ks_url=ks_url)
    return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store, max-age=0"})


def _render_esxi_boot_cfg(text: str, eiso_root: str,
                          ks_url: str = "") -> str:
    """把 ESXi boot.cfg 里的相对路径绝对化成 eiso 地址，并注入 kickstart。

    boot.cfg 的形状::

        kernel=/b.b00
        modules=--- jumbe.v00 --- urld.v00 ...
        kernelopt=runweasel cdromBoot

    ``prefix=`` 行给所有相对路径一个基目录；官方 ISO 通常不写（即根）。
    这里把 ``kernel=`` / ``modules=`` 里的每一项都拼成完整 URL，
    找不到对应文件的条目原样保留——ESXi 官方 ISO 也会引用介质上不存在的
    驱动（实测 7.0U3m 有 3 个 ``.v01`` 缺失），404 由引导器自己跳过。
    """
    out: list[str] = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        head, sep, value = stripped.partition("=")
        if not sep:
            out.append(line)
            continue
        key = head.strip().lower()
        if key == "kernelopt":
            opt = value.strip()
            if ks_url:
                opt = f"{opt} ks={ks_url}".strip()
            out.append(f"kernelopt={opt}")
            continue
        if key in ("kernel", "modules"):
            parts = [p for p in value.split() if p and p != "---"]
            fixed = " --- ".join(f"{eiso_root}/{p.lstrip('/')}" for p in parts)
            out.append(f"{key}={fixed}")
            continue
        out.append(line)
    return "\n".join(out) + "\n"


@serve_router.get("/pxe/user-data")
async def serve_pxe_user_data(request: Request) -> PlainTextResponse:
    """Ubuntu autoinstall 的 user-data（NoCloud，按序列号渲染）。"""
    content, info = _render_answer(request, force_method="autoinstall")
    return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store, max-age=0",
                                      "X-Xibmc-Serial": info.get("serial_number", "")})


@serve_router.get("/pxe/preseed.cfg")
async def serve_pxe_preseed(request: Request) -> PlainTextResponse:
    """Debian/Ubuntu preseed 应答文件（按序列号渲染）。"""
    content, info = _render_answer(request, force_method="preseed")
    return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store, max-age=0",
                                      "X-Xibmc-Serial": info.get("serial_number", "")})


@serve_router.post("/pxe/install-done")
async def report_install_done(request: Request) -> dict[str, Any]:
    """装机完成回调（kickstart %post / autoinstall late-commands 里调用）。

    带 ``X-System-Serial-Number`` 头或 JSON body 的 ``serial``；
    body 里可带 ``status``（installed / failed）与 ``message``。
    请求体自己解析：本文件开了 ``from __future__ import annotations``，
    ``Optional[dict]`` 会被 FastAPI 当成查询参数而不是请求体。
    """
    body: dict[str, Any] = {}
    try:
        parsed = await request.json()
        if isinstance(parsed, dict):
            body = parsed
    except Exception:  # noqa: BLE001 - 客户端可能不发 body，用默认值即可
        body = {}
    serial = (request.headers.get(_KS_SERIAL_HEADER)
              or str(body.get("serial") or "")).strip()
    if not serial:
        raise HTTPException(status_code=400, detail="缺少序列号（X-System-Serial-Number 头）")
    status = str(body.get("status") or "installed").strip()
    if status not in ("installed", "failed"):
        status = "installed"
    row = storage.get_pxe_machine(serial)
    if row is None:
        # 未知序列号：可能是手工装的机器，记日志但不报错（客户端 %post 不能失败）
        log.warning("装机回调来自未登记序列号：%s", serial)
        return {"ok": False, "message": "序列号未登记", "serial": serial}
    machines.registry().set_status(serial, status,
                                   stage="install-done",
                                   error=str(body.get("message") or ""))
    # 同步客户端注册表，让「客户端与监控」页也能看到
    mac = row.get("mg_nic_mac") or ""
    if mac:
        try:
            _client_registry().set_status(mac, "installed" if status == "installed" else "failed")
            # 装机完成即消耗掉本次绑定：否则机器重启后会按旧绑定再次进安装，
            # 把刚装好的系统覆盖掉（要重装请在页面上重新绑定）
            if status == "installed":
                _client_registry().clear_assignment(mac)
        except Exception as exc:  # noqa: BLE001 - 同步失败不影响回调结果
            log.warning("同步客户端装机状态失败 %s：%s", mac, exc)
    log.info("装机回调：%s → %s", serial, status)
    return {"ok": True, "serial": serial, "status": status}
# NoCloud（ds=nocloud-net）的 seed 目录约定文件：user-data / meta-data /
# vendor-data / network-config。除 user-data 外都允许不存在，cloud-init 对缺失的
# 可选文件按"无内容"处理。但客户端每次取不到都会打一条 404 到访问日志，
# 一个节点装机时会重复好几轮，把真正的错误淹掉，所以这里直接回空内容 200。
# 前提是同目录已有 user-data：连 user-data 都没有说明无人值守文件没放，
# 那是真配置问题，仍按 404 暴露出来。
_NOCLOUD_OPTIONAL_FILES = ("vendor-data", "meta-data", "network-config")


def _nocloud_optional_stub(target: Path) -> bool:
    """target 是否是 NoCloud 允许缺失的可选文件（同目录已有 user-data）。"""
    if target.name.lower() not in _NOCLOUD_OPTIONAL_FILES:
        return False
    parent = target.parent
    if (parent / "user-data").is_file():
        return True
    # NoCloud 虚拟种子目录：parent 本身是应答文件（见 _nocloud_seed_target）
    return parent.is_file()


def _nocloud_seed_target(root: Path, path: str) -> Optional[Path]:
    """NoCloud 虚拟种子目录：把 ``<seed>/user-data`` 映射回文件 ``<seed>``。

    ``ds=nocloud-net;s=<url>`` 只认**目录**：cloud-init 会在种子地址后面拼
    ``/user-data`` 与 ``/meta-data`` 取文件。而无人值守目录是扁平文件布局
    （``user-data`` / ``ubuntu-24.04-user-data`` / ``meta-data``），菜单里按
    「一个镜像版本一份应答文件」拼出的 ``s=.../pxe/unattended/<seed文件>/``
    会让客户端来取 ``<seed文件>/meta-data``，全部 404；autoinstall 拿不到种子，
    subiquity 就退回交互式安装——现场表现就是「PXE 引导后没有自动安装」。

    这里把 ``<seed>/user-data`` 解析成文件 ``<seed>``、``<seed>/meta-data``
    解析到共享的 ``meta-data``，让扁平文件名可以当 NoCloud 种子目录用。
    ``<seed>`` 是真实子目录时返回 None，按普通文件路径处理。
    """
    parts = [p for p in str(path or "").split("/") if p not in ("", ".")]
    if len(parts) != 2:
        return None
    seed, leaf = parts
    seed_file = root / seed
    if not seed_file.is_file():
        return None
    leaf = leaf.lower()
    if leaf == "user-data":
        return seed_file
    if leaf == "meta-data":
        shared = root / "meta-data"
        return shared if shared.is_file() else None
    return None


# 应答文件里烤死的控制台地址（``http://<ip>:8787``）。PXE 换网段 / 换监听
# 网卡后，落盘的种子不会跟着变——客户端按旧地址去取 apt 代理与回呼，
# 表现就是 ``apt-get update`` 连不上、system-install 退 100。
# 下发时按客户端网段重写成当前基址（和菜单、index.html 同一套逻辑）。
_CONSOLE_URL_RE = re.compile(rb"http://\d{1,3}(?:\.\d{1,3}){3}:8787")


def _rewrite_console_urls(data: bytes, client_ip: str) -> bytes:
    """把应答文件里的控制台地址重写成该客户端可见的基址。"""
    cfg = pxe_local.get_config()
    base, _warn = pxe_local.resolve_media_base_url_for_client(
        client_ip, cfg.get("nic_ip", ""))
    want = base.rstrip("/").encode("utf-8")
    return _CONSOLE_URL_RE.sub(want, data)


@serve_router.get("/pxe/{role}/{path:path}")
async def serve_pxe_file(role: str, path: str, request: Request) -> Any:
    """按角色目录分发文件（tftp / images / unattended）。

    路径经 safe_subpath 校验必须落在对应目录内，拒绝任何越界访问。

    带宽与缓存策略（对应架构方案 Phase 4.1）：
    - 显式声明 ``Accept-Ranges: bytes`` 并带 ``ETag``，让客户端（iPXE/wget）
      可以断点续传；Starlette 的 FileResponse 会据此处理 Range 请求。
    - kernel / initrd / boot.wim 属于不变内容，长缓存（1 天）；
      ISO / squashfs 短缓存（1 小时），便于更新后及时生效。
    - 菜单脚本由 serve_pxe_menu 单独处理，保持 no-store。

    传输监控（Phase 4.2/4.3）：回包前向 TransferMonitor 登记一条进行中的
    传输，响应发送完成后由 BackgroundTask 结束它，因此耗时是真实值。
    """
    if role not in _SERVE_ROOTS:
        raise HTTPException(status_code=404, detail="未知资源目录")
    root = _SERVE_ROOTS[role]()
    target = menu_mod.safe_subpath(root, path)
    if target is not None and role == "unattended" and not target.is_file():
        # NoCloud 虚拟种子目录：扁平应答文件名（user-data / ubuntu-24.04-user-data）
        # 当目录用，映射不到时保留原路径，按 404 / 可选文件桩处理
        target = _nocloud_seed_target(root, path) or target
    if target is None:
        # 不透露目录是否存在，统一按 404 处理
        raise HTTPException(status_code=404, detail="资源不存在")
    if not target.is_file():
        if role == "unattended" and _nocloud_optional_stub(target):
            # NoCloud 可选文件缺失：回空内容，避免客户端反复取 404 刷访问日志
            return PlainTextResponse(
                "", media_type="text/plain; charset=utf-8",
                headers={"Cache-Control": "no-store, max-age=0"})
        raise HTTPException(status_code=404, detail="资源不存在")

    if role == "unattended":
        # 应答文件按客户端网段重写控制台地址后再发（见 _rewrite_console_urls）
        try:
            raw = target.read_bytes()
        except OSError as exc:
            raise HTTPException(status_code=404, detail="资源不存在") from exc
        body = _rewrite_console_urls(raw, _client_ip(request))
        text = body.decode("utf-8", errors="replace")
        # $$NBX_*$$（含迁移后的 $$VT_*$$）展开：静态应答文件正是"文件 +
        # 变量占位"的形态，不展开客户端拿到的就是字面量
        text = _expand_nbx(text, request)
        return PlainTextResponse(
            text,
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store, max-age=0"})

    stat = target.stat()
    name = target.name.lower()
    # 引导内核与 Windows PE 属于不变内容，可长缓存；其余（ISO/squashfs）短缓存
    long_cache = (
        name in ("vmlinuz", "initrd", "initrd.img", "initrd.lz")
        or name.endswith((".wim", ".efi", ".kpxe"))
    )
    headers = {
        "Accept-Ranges": "bytes",
        "ETag": f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"',
        "Cache-Control": "public, max-age=86400" if long_cache else "public, max-age=3600",
        "Last-Modified": formatdate(stat.st_mtime, usegmt=True),
    }
    handle = transfer_monitor.monitor().begin(
        _client_ip(request), role, path, stat.st_size
    )
    return FileResponse(
        target, media_type="application/octet-stream", headers=headers,
        background=BackgroundTask(transfer_monitor.monitor().finish, handle),
    )


# ============================ apt 归档反向代理 ============================
#
# PXE 客户端常在一个没有外网出口的网段里：网关就是控制台自己，而 Windows 默认
# 不在网卡间做转发（Get-NetIPInterface 全是 Forwarding=Disabled）。这种环境下
# 基础系统能靠 ``fallback: offline-install`` 用 ISO 装完，但 autoinstall 的
# ``packages:`` 必须 apt 联网下载——桌面版的 ``ubuntu-desktop`` 不在 live-server
# ISO 里，客户端出不去网时那一步必然失败：
#
#     curtin system-install -t /target --download-only -- ubuntu-desktop
#     ... returned non-zero exit status 100
#     finish: subiquity/Install/install
#
# 控制台自己通常有外网。这里把它变成一个 apt 镜像：客户端把 mirror-selection
# 指向 ``<控制台基址>/apt/``，由控制台代取。见 unattended.py 的
# ``_internal_apt_mirror``——它被渲染成 primary 的第一候选，公网镜像排在后面
# 兜底（控制台连不上外网时探测失败，subiquity 自动换下一个）。
#
# 安全面：只能代取**固定上游**的 dists/ pool/ indices/ 三类路径，上游地址来自
# 配置而不是请求参数，所以它不是一个开放代理；同网段设备仍可经它下载任意
# ubuntu 包，与「控制台零鉴权、本来就能下 ISO」的风险等级一致。

_APT_UPSTREAM_DEFAULT = "http://mirrors.aliyun.com/ubuntu"
_APT_ALLOWED_ROOTS = ("dists", "pool", "indices")


def _apt_upstream() -> str:
    """apt 代理的上游镜像基址（设置项优先，其次环境变量，最后默认值）。"""
    raw = str(storage.get_setting("pxe_local.apt_upstream", "") or "").strip()
    raw = raw or str(os.environ.get("XIBMC_APT_UPSTREAM", "") or "").strip()
    raw = raw or _APT_UPSTREAM_DEFAULT
    return raw.rstrip("/")


def _apt_proxy_path(path: str) -> str:
    """校验并规范化要代取的路径；不合法时抛 404。

    只放行 dists/ pool/ indices/ 开头、且不含 `.` / `..` 段的相对路径，
    避免被当成任意 URL 抓取器或目录穿越用。
    """
    parts = [p for p in str(path or "").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise HTTPException(status_code=404, detail="资源不存在")
    if parts[0] not in _APT_ALLOWED_ROOTS:
        raise HTTPException(status_code=404, detail="资源不存在")
    return "/".join(parts)


class _AptCachedStreamingResponse(StreamingResponse):
    """流式转发 + 完整落盘后原子替换进缓存。

    客户端中途断开时 ``_body()`` 的 finally 只关临时文件，**不会** rename，
    于是半个 deb 永远不会被当成完整包发出去。
    """

    def __init__(self, body, cache_file: Path, **kw) -> None:
        super().__init__(body, **kw)
        self._cache_file = cache_file

    async def stream_response(self, send) -> None:
        try:
            await super().stream_response(send)
        finally:
            _apt_cache_commit(self._cache_file)


# apt 缓存：只缓存 pool/ 下的 deb（不可变）。索引（dists/）会变，
# 每次都回上游重新验证，避免把旧 Packages 发给客户端。
_APT_CACHEABLE_PREFIX = "pool/"
_APT_CACHE_DEFAULT_MAX = 16 * 1024 ** 3      # 16 GiB
_APT_CACHE_CHUNK = 1024 * 1024


def _apt_cache_root() -> Path:
    from ... import config
    return config.DATA_DIR / "pxe" / "apt-cache"


def _apt_cacheable(rel: str) -> bool:
    return rel.startswith(_APT_CACHEABLE_PREFIX)


def _apt_cache_file(rel: str) -> Path:
    """缓存文件路径：保留 pool/ 下的目录结构，便于人工查看与清理。"""
    return _apt_cache_root() / rel


def _apt_cache_open(cache_file: Path):
    """打开（并建好父目录）临时文件；失败返回 None（缓存是优化，不是必需）。"""
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        return open(cache_file.with_name(cache_file.name + ".part"), "wb")
    except OSError as exc:
        log.warning("apt 缓存临时文件打开失败 %s：%s", cache_file, exc)
        return None


def _apt_cache_commit(cache_file: Path) -> None:
    """把 .part 原子替换为正式缓存文件，然后按容量上限淘汰最旧的。"""
    part = cache_file.with_name(cache_file.name + ".part")
    try:
        if not part.is_file():
            return
        os.replace(part, cache_file)
    except OSError as exc:
        log.warning("apt 缓存入库失败 %s：%s", cache_file, exc)
        try:
            part.unlink()
        except OSError:
            pass
        return
    _apt_cache_evict()


def _apt_cache_max_bytes() -> int:
    raw = str(storage.get_setting("pxe_local.apt_cache_max", "") or "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return _APT_CACHE_DEFAULT_MAX


def _apt_cache_evict() -> None:
    """超出容量上限时按修改时间从旧到新删，直到降到上限的 90%。"""
    root = _apt_cache_root()
    limit = _apt_cache_max_bytes()
    try:
        files = [p for p in root.rglob("*.deb") if p.is_file()]
        total = sum(p.stat().st_size for p in files)
        if total <= limit:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        target = int(limit * 0.9)
        for p in files:
            if total <= target:
                break
            try:
                size = p.stat().st_size
                p.unlink()
                total -= size
            except OSError:
                continue
        log.info("apt 缓存淘汰完成：剩余 %.1f GiB", total / 2 ** 30)
    except OSError as exc:
        log.warning("apt 缓存淘汰失败：%s", exc)


@serve_router.api_route("/apt/{path:path}", methods=["GET", "HEAD"])
async def serve_apt_mirror(path: str, request: Request) -> Any:
    """Ubuntu apt 归档反向代理：控制台代 PXE 客户端从外网镜像取包。

    支持 GET/HEAD，流式转发不落盘（deb 动辄上百 MB，不能读进内存）。
    上游 5xx / 连接失败会重试 3 次；仍失败时本地有缓存就直接发缓存
    （pool/ 下的 deb 不可变），都没有才回 502——apt 会记为 fetch 失败，
    subiquity 随即换 mirror-selection 里的下一个候选。
    """
    rel = _apt_proxy_path(path)
    url = f"{_apt_upstream()}/{rel}"
    if request.url.query:
        url = f"{url}?{request.url.query}"

    # 缓存命中：本地直接发。控制台重启、连接被掐断之后，subiquity 的重试
    # 或下一次装机都走这里——不再打上游，也不会再被停机窗口打断。
    cache_file = _apt_cache_file(rel) if _apt_cacheable(rel) else None
    if cache_file is not None and cache_file.is_file():
        try:
            size = cache_file.stat().st_size
        except OSError:
            size = 0
        if size > 0:
            return FileResponse(
                cache_file, media_type="application/vnd.debian.binary-package",
                headers={"Cache-Control": "public, max-age=86400",
                         "Accept-Ranges": "bytes",
                         "ETag": f'"{size:x}-{int(cache_file.stat().st_mtime_ns):x}"'})

    forward = {}
    if request.headers.get("user-agent"):
        forward["User-Agent"] = request.headers["user-agent"]
    # apt 的 by-hash / 条件请求要靠这两个头，缺失时上游可能回整个索引
    for key in ("Accept-Encoding", "If-Modified-Since", "If-None-Match", "Range"):
        value = request.headers.get(key)
        if value:
            forward[key] = value

    timeout = httpx.Timeout(10.0, read=180.0, write=30.0, pool=10.0)
    client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
    # 上游 5xx / 连接错误要重试：现场实录——阿里云对**单个** deb 回过一次
    # 502，subiquity 的 ``system-install --download-only`` 整条事务就退 100，
    # 桌面装机连炸三次后 fallback 成离线安装（ubuntu-desktop 全丢）。
    # pool/ 下的 deb 是不可变内容：重试仍失败且本地有缓存，直接发缓存，
    # 不让单包抖动毁掉整个装机。
    resp = None
    last_err = ""
    for attempt in range(3):
        try:
            upstream_req = client.build_request(request.method, url, headers=forward)
            resp = await client.send(upstream_req, stream=True)
        except httpx.HTTPError as exc:
            resp = None
            last_err = f"{exc.__class__.__name__}: {exc}"
        else:
            if resp.status_code < 500:
                break                       # 2xx/3xx/4xx 按原逻辑处理
            try:
                await resp.aread()
            finally:
                await client.aclose()
                client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
            last_err = f"upstream {resp.status_code}"
            resp = None
        if attempt < 2:
            await asyncio.sleep(0.5 * (attempt + 1))
    if resp is None:
        # 上游持续失败：有缓存就发缓存，没有才回 502 让 apt 换下一个候选
        cached = False
        if cache_file is not None and cache_file.is_file():
            try:
                cached = cache_file.stat().st_size > 0
            except OSError:
                cached = False
        if cached:
            return FileResponse(
                cache_file, media_type="application/vnd.debian.binary-package",
                headers={"Cache-Control": "public, max-age=86400",
                         "Accept-Ranges": "bytes"})
        log.warning("apt 代理上游失败 %s：%s", url, last_err)
        raise HTTPException(status_code=502,
                            detail=f"apt 上游不可达：{_apt_upstream()}")

    if resp.status_code >= 400:
        await resp.aread()
        await client.aclose()
        # 上游的 404/410 原样透传：apt 需要看到真实状态码才能正确跳过
        return PlainTextResponse(
            f"upstream {resp.status_code}", status_code=resp.status_code,
            media_type="text/plain; charset=utf-8")

    headers = {"Cache-Control": "public, max-age=3600"}
    for key in ("Content-Type", "Content-Length", "Last-Modified", "ETag",
                "Content-Range", "Accept-Ranges"):
        value = resp.headers.get(key)
        if value:
            headers[key] = value

    # pool/ 下的 deb 是不可变内容：边下边落盘。控制台重启 / 连接被掐断后，
    # subiquity 的重试或下一次装机直接从本地发——不再依赖上游，也不再怕
    # 停机窗口比重试窗口长（现场就是这样连炸两次桌面装机）。
    cache_file = _apt_cache_file(rel) if _apt_cacheable(rel) else None

    async def _body():
        tmp = None
        try:
            async for chunk in resp.aiter_bytes(262144):
                if cache_file is not None and tmp is None:
                    tmp = _apt_cache_open(cache_file)
                if tmp is not None:
                    tmp.write(chunk)
                yield chunk
        finally:
            if tmp is not None:
                tmp.close()
            await resp.aclose()
            await client.aclose()

    if cache_file is not None and resp.status_code == 200:
        # 完整拿到 200 才入库：206/304 是部分或未变更响应，写进去会污染缓存
        return _AptCachedStreamingResponse(
            _body(), cache_file, headers=headers,
            media_type=resp.headers.get("content-type"))

    return StreamingResponse(
        _body(), status_code=resp.status_code, headers=headers,
        media_type=resp.headers.get("content-type"),
    )
