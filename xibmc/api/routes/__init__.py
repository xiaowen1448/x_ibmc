"""REST 路由聚合：按资源域拆分的子路由在此合并。

  system.py    健康检查 / 厂商矩阵 / 机型库 / 系统镜像库
  discovery.py 本机网卡 / iBMC 扫描
  bmcs.py      BMC 资产 / 状态 / 识别 / 电源 / 启动项 / 虚拟媒体
  tasks.py     RAID / 装机 / 采集任务 + 任务查询与启停
  assets.py    镜像 / 驱动 / 工具资产库
  reports.py   硬件配置 / SN 报表导出（.xlsx）
  install_plans.py 装机方案、默认参数与安装脚本预览
  media.py     ISO 文件服务（挂到根路径）
  imagelib.py  镜像库：本地目录 / 可用镜像 / 联网与手动下载
  log_pull.py  远端 Linux/Windows 日志拉取与推送上传
  support.py   售后技术支持案例查询与录入（日志/机型/系统版本/故障原因/解决）
  stress.py    压力测试：CPU / 内存 / GPU，客户端（本机）与远程（SSH / WinRM）两种方式
  opengauss.py  openGauss 数据库安装：SSH 探测、参数化安装、实时日志与任务记录
"""

from __future__ import annotations

from fastapi import APIRouter

from . import (assets, auth, bmcs, discovery, dism_client, gpu, imagelib, implementation, ipmi_client, os_config,
               install_plans, log_pull, media, opengauss, reports,
               stress, support, system, tasks, test, tftp, tftpd64, users)

router = APIRouter()
for _sub in (system, auth, discovery, bmcs, tasks, assets, test, gpu, reports, install_plans,
             imagelib, log_pull, stress, support,
             opengauss, implementation, ipmi_client, dism_client, os_config, tftp, tftpd64, users):
    router.include_router(_sub.router)

# 需要挂在根路径（无 /api 前缀）的服务：
# - system.index : SPA 入口（服务端替换品牌标题），必须早于 StaticFiles 挂载
# - media        : BMC 拉取 ISO（虚拟媒体）
media_router = APIRouter()
media_router.include_router(system.index_router)
media_router.include_router(media.router)

__all__ = ["router", "media_router"]
