"""REST 路由聚合：按资源域拆分的子路由在此合并。

  system.py    健康检查 / 厂商矩阵 / 机型库 / 系统镜像库
  discovery.py 本机网卡 / iBMC 扫描
  bmcs.py      BMC 资产 / 状态 / 识别 / 电源 / 启动项 / 虚拟媒体
  tasks.py     RAID / 装机 / 采集任务 + 任务查询与启停
  assets.py    镜像 / 驱动 / 工具资产库
  reports.py   硬件配置 / SN 报表导出（.xlsx）
  local_pxe.py 本机自包含 PXE 服务（DHCP/TFTP/iPXE 菜单）
  auto_install.py 操作系统自动安装：按 OS 家族配无人值守脚本 + 菜单↔ISO 对应核查
  media.py     ISO 文件服务（挂到根路径）
  imagelib.py  镜像库：本地目录 / 可用镜像 / 联网与手动下载
  log_pull.py  远端 Linux/Windows 日志拉取与推送上传
  support.py   售后技术支持案例查询与录入（日志/机型/系统版本/故障原因/解决）
  stress.py    压力测试：CPU / 内存 / GPU，客户端（本机）与远程（SSH / WinRM）两种方式
  opengauss.py  openGauss 数据库安装：SSH 探测、参数化安装、实时日志与任务记录
"""

from __future__ import annotations

from fastapi import APIRouter

from . import (assets, auto_install, bmcs, dhcp, discovery, eiso, gpu, imagelib, implementation,
               local_pxe, log_pull, media, opengauss, pxe_provision, reports,
               stress, support, system, tasks, test, tftp, tftpd64)

router = APIRouter()
for _sub in (system, discovery, bmcs, tasks, assets, test, gpu, reports, local_pxe,
             auto_install, pxe_provision, imagelib, log_pull, stress, support,
             opengauss, implementation, dhcp, tftp, tftpd64):
    router.include_router(_sub.router)

# 需要挂在根路径（无 /api 前缀）的服务：
# - system.index : SPA 入口（服务端替换品牌标题），必须早于 StaticFiles 挂载
# - media        : BMC 拉取 ISO（虚拟媒体）
# - local_pxe    : PXE 客户端拉取 iPXE 菜单脚本与引导相关文件
# - eiso         : ISO 内部文件按需分发（替代整盘解包，虚拟寻址）
media_router = APIRouter()
media_router.include_router(system.index_router)
media_router.include_router(media.router)
# eiso 必须早于 local_pxe.serve_router：后者有 /pxe/{role}/{path:path}
# 通配路由，会把 /pxe/eiso/... 吞掉（role=eiso → 未知资源目录 404）
media_router.include_router(eiso.serve_router)
media_router.include_router(local_pxe.serve_router)

__all__ = ["router", "media_router"]
