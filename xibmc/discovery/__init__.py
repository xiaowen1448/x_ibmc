"""iBMC 网段发现子系统（树状结构）。

  ports.py        厂商默认端口表
  nics.py         本机网卡枚举（物理 / 虚拟判定）
  fingerprint.py  Redfish 指纹：是否真实 BMC + 厂商识别
  scanner.py      目标展开 + 并发探测 + 结果组装
  deep.py         深度探测：默认凭据自动登录 + 状态/配置摘要抓取

上层（api/routes/discovery.py）只通过本包导出的符号调用，子模块可独立演进。
"""

from .deep import deep_probe
from .fingerprint import identify_vendor_with_creds, match_vendor, probe_redfish
from .nics import is_virtual_nic, local_nics
from .ports import VENDOR_PORTS, vendor_ports
from .scanner import expand_batch, expand_targets, probe_hosts, scan, scan_batch

__all__ = [
    "VENDOR_PORTS",
    "vendor_ports",
    "is_virtual_nic",
    "local_nics",
    "probe_redfish",
    "identify_vendor_with_creds",
    "match_vendor",
    "expand_targets",
    "expand_batch",
    "probe_hosts",
    "scan",
    "scan_batch",
    "deep_probe",
]
