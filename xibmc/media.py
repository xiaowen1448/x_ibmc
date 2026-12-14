"""ISO 媒体目录、本机文件导入与虚拟媒体地址。"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

from . import config, storage

# 设置项 key
SET_ISO_DIR = "media.iso_dir"
SET_MEDIA_BASE_URL = "media.base_url"


def iso_dir() -> Path:
    """返回当前生效的 ISO 目录（settings 优先，回退 config.ISO_DIR）。"""
    custom = storage.get_setting(SET_ISO_DIR, "")
    if custom:
        p = Path(custom)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return config.ISO_DIR


def media_base_url() -> str:
    """返回 BMC 可访问的本机 HTTP 基础 URL（settings 优先）。"""
    custom = storage.get_setting(SET_MEDIA_BASE_URL, "")
    if custom:
        return custom.rstrip("/")
    if config.MEDIA_BASE_URL:
        return config.MEDIA_BASE_URL.rstrip("/")
    return f"http://{_local_ip()}:{config.PORT}"


def _local_ip() -> str:
    """获取本机在带外网中的可达 IP（优先取非 127.0.0.1 的地址）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def iso_url(name: str) -> str:
    """给定 ISO 文件名，返回 BMC 可访问的完整 HTTP URL。"""
    return f"{media_base_url()}/media/iso/{name}"


def list_isos() -> list[dict[str, Any]]:
    """列出 ISO 目录下所有可用镜像。"""
    out: list[dict[str, Any]] = []
    d = iso_dir()
    if not d.is_dir():
        return out
    for f in sorted(d.iterdir()):
        if f.is_file() and f.suffix.lower() in (".iso", ".img"):
            out.append({
                "name": f.name,
                "size": f.stat().st_size,
                "size_gb": round(f.stat().st_size / 1024 ** 3, 2),
                "url": iso_url(f.name),
                "path": str(f),
            })
    return out


def list_local_isos(search_paths: list[str] = None) -> list[dict[str, Any]]:
    """列出本地文件系统中的 ISO 镜像。
    
    Args:
        search_paths: 搜索路径列表，默认为常见位置
    
    Returns:
        ISO 文件列表
    """
    if search_paths is None:
        # 默认搜索路径
        search_paths = [
            str(Path.home() / "Downloads"),
            str(Path.home() / "Documents"),
            "/tmp",
            "/var/lib/libvirt/images",
        ]
    
    out: list[dict[str, Any]] = []
    for search_path in search_paths:
        p = Path(search_path)
        if not p.exists() or not p.is_dir():
            continue
        try:
            for f in sorted(p.rglob("*.iso")) + sorted(p.rglob("*.img")):
                if f.is_file():
                    out.append({
                        "name": f.name,
                        "size": f.stat().st_size,
                        "size_gb": round(f.stat().st_size / 1024 ** 3, 2),
                        "path": str(f),
                        "directory": str(f.parent),
                    })
        except PermissionError:
            continue
    
    return out


def validate_local_iso_source(local_path: str) -> Path:
    """校验"本机路径"通道的 ISO 源，返回 resolve() 后的安全路径。

    拒绝：空路径、目录穿越、非 .iso/.img、不存在的文件、位于 ISO_DIR 自身内、
    命中系统敏感目录前缀、以及（配置了白名单时）白名单外的路径。
    任何拒绝均抛 ValueError，由调用方转成 HTTP 400。
    """
    raw = (local_path or "").strip()
    if not raw:
        raise ValueError("ISO 本机路径不能为空")

    # 显式拒绝目录穿越片段（resolve 前先拦一道，避免被规范化后绕过意图）
    if ".." in raw.replace("\\", "/").split("/"):
        raise ValueError(f"ISO 路径含非法的上跳片段：{raw}")

    src = Path(raw)
    try:
        src = src.resolve(strict=True)   # strict=True：不存在直接抛错，顺带解析符号链接
    except OSError as exc:
        raise ValueError(f"ISO 文件不存在或不可访问：{raw}") from exc

    if not src.is_file():
        raise ValueError(f"路径不是文件：{raw}")

    # 符号链接逃逸防护：解析后的真实路径若不在原始路径的父目录内，视为可疑
    if Path(raw).is_symlink() and src.parent != Path(raw).parent.resolve():
        raise ValueError(f"拒绝符号链接指向目录外的文件：{raw}")

    if src.suffix.lower() not in (".iso", ".img"):
        raise ValueError(f"仅支持 .iso / .img 文件，当前：{src.suffix or '无后缀'}")

    # 不允许把 ISO 服务目录自身的文件当"本地源"再复制一遍（无意义且可致循环）
    iso_root = iso_dir().resolve()
    if src.is_relative_to(iso_root):
        raise ValueError(f"路径已在 ISO 服务目录内，请直接按名称挂载：{src.name}")

    # 系统敏感目录防护
    low = str(src).lower()
    for deny in config.ISO_SOURCE_DENY_PREFIXES:
        if low.startswith(deny.lower()):
            raise ValueError(f"拒绝读取系统敏感目录下的文件：{src}")

    # 白名单（若配置）
    if config.ISO_SOURCE_ROOTS:
        if not any(src.is_relative_to(Path(root).resolve()) for root in config.ISO_SOURCE_ROOTS):
            raise ValueError(f"路径不在允许的源目录白名单内：{src}")

    return src


def copy_local_iso_to_service(local_path: str) -> dict[str, Any]:
    """将本地 ISO 文件复制到 ISO 服务目录。
    
    Args:
        local_path: 本地 ISO 文件路径
    
    Returns:
        复制结果信息
    """
    import shutil

    # 统一走安全校验：拒绝穿越/非镜像/系统敏感目录/符号链接逃逸
    src = validate_local_iso_source(local_path)

    dst = iso_dir() / src.name
    
    # 如果文件已存在，检查是否是同一个文件
    if dst.exists():
        if dst.stat().st_size == src.stat().st_size:
            return {
                "name": dst.name,
                "path": str(dst),
                "url": iso_url(dst.name),
                "status": "already_exists",
                "message": f"ISO 文件已存在：{dst.name}",
            }
        # 文件名冲突，添加后缀
        counter = 1
        while dst.exists():
            dst = iso_dir() / f"{src.stem}_{counter}{src.suffix}"
            counter += 1
    
    # 复制文件
    shutil.copy2(src, dst)
    
    return {
        "name": dst.name,
        "path": str(dst),
        "url": iso_url(dst.name),
        "size": dst.stat().st_size,
        "size_gb": round(dst.stat().st_size / 1024 ** 3, 2),
        "status": "copied",
        "message": f"ISO 文件已复制：{dst.name}",
    }


