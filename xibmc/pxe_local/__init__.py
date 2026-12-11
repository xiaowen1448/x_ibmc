"""本机自包含 PXE 服务包。

不依赖远端 Linux 主机，也不依赖 dnsmasq / tftpd-hpa / apache2：
DHCP(ProxyDHCP)、TFTP 均在本进程内用标准库实现，HTTP 文件分发复用
x_ibmc 自身的 FastAPI 端口。

模块划分：
- dhcp      : DHCP / ProxyDHCP 报文处理与租约分配
- tftp      : TFTP 只读文件服务（引导固件传输）
- bootfiles : 引导固件目录、就绪检测与在线获取（官方 iPXE 二进制）
- menu      : iPXE 引导菜单生成（netboot.xyz 风格 / 经典扁平）与 HTTP 路径安全解析
- nbx       : netboot.xyz 引导层（ISO 探测 + 各家族引导行 + $$NBX_*$$ 变量）
- nbx_menu  : netboot.xyz 风格菜单渲染器（层级菜单 + 单机绑定）
- iso_catalog   : ISO 目录管理（注册/导入/引导策略决策）
- menu_template : 菜单模板引擎（JSON 条目 → iPXE 脚本）
- client_registry : 客户端注册表（分组/绑定/批量分配）
- transfer_monitor : HTTP 分发传输监控（活跃传输/带宽统计）
- service   : 三层服务的编排、配置读写与状态汇总
- backend   : 后端抽象（本机自包含 / SSH 远程编排）与选择器
"""

from __future__ import annotations

from .service import (
    IMAGES_ROOT,
    TFTP_ROOT,
    UNATTENDED_ROOT,
    get_config,
    manager,
    resolve_media_base_url,
    resolve_media_base_url_for_client,
    save_config,
)

__all__ = [
    "IMAGES_ROOT",
    "TFTP_ROOT",
    "UNATTENDED_ROOT",
    "get_config",
    "save_config",
    "manager",
    "resolve_media_base_url",
    "resolve_media_base_url_for_client",
]
