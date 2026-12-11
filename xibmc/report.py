"""硬件配置 / SN 报表导出（.xlsx）。

对应需求「硬件配置获取，sn获取导出报表清单」：把多台服务器的带外采集结果
汇总成一份可直接交给资产/运维台账的 Excel。

设计要点：
- 本模块**只做纯数据 → 表格**的转换，不连接设备、不依赖 API 层，
  采集由调用方（api/routes/reports.py）完成后传入，便于单测。
- 采集失败的机器**不丢行**：仍占一行并写明失败原因，
  报表要能反映"哪些机器没采到"，这对台账核对很重要。
- 明细类部件（内存条/硬盘/网卡/PCIe/电源）各自一张 sheet，
  用「主机」列关联回总表，避免把列表硬塞进一个单元格。
"""

from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .hardware import normalize_hardware

# 表头样式：深色底 + 白字 + 冻结首行，方便长表滚动查看
_HEADER_FILL = PatternFill("solid", fgColor="1F2937")
_HEADER_FONT = Font(color="FFFFFF", bold=True)
_TITLE_FONT = Font(bold=True, size=13)

# 总表列定义：(列标题, 取值函数)
_SUMMARY_COLUMNS: list[tuple[str, Any]] = [
    ("序号", None),                       # 运行时按顺序填充
    ("名称", lambda r: r.get("name") or ""),
    ("iBMC 地址", lambda r: r.get("host") or ""),
    ("厂商", lambda r: r.get("vendor") or ""),
    ("序列号 SN", lambda r: (r.get("info") or {}).get("serial") or ""),
    ("制造商", lambda r: (r.get("info") or {}).get("manufacturer") or ""),
    ("机型", lambda r: (r.get("info") or {}).get("model") or ""),
    ("产品名称", lambda r: (r.get("info") or {}).get("product_name") or ""),
    ("资产标签", lambda r: (r.get("info") or {}).get("asset_tag") or ""),
    ("产品位置", lambda r: (r.get("info") or {}).get("product_location") or ""),
    ("主板ID", lambda r: (r.get("info") or {}).get("board_id") or ""),
    ("主板厂商", lambda r: (r.get("info") or {}).get("mainboard_vendor") or ""),
    ("主板型号", lambda r: (r.get("info") or {}).get("mainboard_model") or ""),
    ("CPLD版本", lambda r: (r.get("info") or {}).get("cpld_version") or ""),
    ("主板序列号", lambda r: (r.get("info") or {}).get("mainboard_serial") or ""),
    ("主板部件号", lambda r: (r.get("info") or {}).get("mainboard_part_number") or ""),
    ("PCB版本", lambda r: (r.get("info") or {}).get("pcb_version") or ""),
    ("iBMC主UBoot", lambda r: (r.get("info") or {}).get("ibmc_main_uboot") or ""),
    ("iBMC备UBoot", lambda r: (r.get("info") or {}).get("ibmc_backup_uboot") or ""),
    ("电源状态", lambda r: (r.get("info") or {}).get("power_state") or ""),
    ("BIOS 版本", lambda r: (r.get("info") or {}).get("bios_version") or ""),
    ("BMC 版本", lambda r: (r.get("info") or {}).get("bmc_version") or ""),
    ("CPU 型号", lambda r: (r.get("inventory") or {}).get("cpu", {}).get("model") or ""),
    ("CPU 数量", lambda r: (r.get("inventory") or {}).get("cpu", {}).get("count")),
    ("总核心数", lambda r: (r.get("inventory") or {}).get("cpu", {}).get("total_cores")),
    ("内存容量(GB)", lambda r: (r.get("inventory") or {}).get("memory", {}).get("total_gb")),
    ("内存条数", lambda r: len((r.get("inventory") or {}).get("dimms") or [])),
    ("硬盘数", lambda r: len((r.get("inventory") or {}).get("drives") or [])),
    ("硬盘总容量(GB)", lambda r: _sum_capacity(r, "drives")),
    ("RAID 卡", lambda r: _join_models(r, "controllers")),
    ("网卡数", lambda r: len((r.get("inventory") or {}).get("nics") or [])),
    ("PCIe 设备数", lambda r: len((r.get("inventory") or {}).get("pci_devices") or [])),
    ("GPU 数", lambda r: len((r.get("inventory") or {}).get("gpus") or [])),
    ("电源数", lambda r: len((r.get("inventory") or {}).get("psus") or [])),
    ("iBMC IPv4", lambda r: (r.get("inventory") or {}).get("bmc_config", {}).get("ipv4_address") or ""),
    ("iBMC MAC", lambda r: _join_values([
        item.get("mac") for item in (r.get("inventory") or {}).get("bmc_config", {}).get("network_interfaces", [])
    ])),
    ("iBMC 账户", lambda r: (r.get("inventory") or {}).get("bmc_config", {}).get("username") or ""),
    ("内存健康", lambda r: (r.get("inventory") or {}).get("memory", {}).get("health") or ""),
    ("采集结果", lambda r: "成功" if r.get("ok") else "失败"),
]

# 明细 sheet 定义：sheet 名 → (列标题, 从部件字典取值)
_DETAIL_SHEETS: dict[str, list[tuple[str, Any]]] = {
    "CPU明细": [
        ("插槽/名称", lambda d: d.get("name") or ""),
        ("Socket", lambda d: d.get("socket")),
        ("型号", lambda d: d.get("model") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("核心数", lambda d: d.get("total_cores")),
        ("线程数", lambda d: d.get("total_threads")),
        ("启用核心", lambda d: d.get("enabled_cores")),
        ("启用线程", lambda d: d.get("enabled_threads")),
        ("处理器ID", lambda d: d.get("processor_id") or ""),
        ("主频(MHz)", lambda d: d.get("current_speed_mhz")),
        ("最大频率(MHz)", lambda d: d.get("max_speed_mhz")),
        ("TDP(W)", lambda d: d.get("tdp_watts")),
        ("L3缓存(KiB)", lambda d: d.get("l3_cache_kib")),
        ("L1缓存(KiB)", lambda d: d.get("l1_cache_kib")),
        ("L2缓存(KiB)", lambda d: d.get("l2_cache_kib")),
        ("温度(°C)", lambda d: d.get("temperature_celsius")),
        ("状态", lambda d: d.get("state") or ""),
        ("其他参数", lambda d: d.get("other_parameters") or ""),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "内存条明细": [
        ("插槽/名称", lambda d: d.get("name") or ""),
        ("设备定位", lambda d: d.get("device_locator") or ""),
        ("容量(GB)", lambda d: d.get("capacity_gb")),
        ("容量(MB)", lambda d: d.get("capacity_mb")),
        ("类型", lambda d: d.get("type") or ""),
        ("频率(MHz)", lambda d: d.get("speed_mhz")),
        ("配置速度(MT/s)", lambda d: d.get("configured_speed_mts")),
        ("最大频率(MHz)", lambda d: d.get("max_speed_mhz")),
        ("最大速度(MT/s)", lambda d: d.get("max_speed_mts")),
        ("Rank数", lambda d: d.get("rank_count")),
        ("数据宽度(bit)", lambda d: d.get("data_width_bits")),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("型号", lambda d: d.get("part_number") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("电压(mV)", lambda d: d.get("voltage_mv")),
        ("类型详细", lambda d: d.get("type_detail") or ""),
        ("BOM编码", lambda d: d.get("bom_number") or ""),
        ("制造时间", lambda d: d.get("manufacturing_date") or ""),
        ("位置", lambda d: d.get("position") or ""),
        ("ECC计数", lambda d: d.get("ecc_count")),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "GPU明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("描述", lambda d: d.get("description") or ""),
        ("厂商", lambda d: d.get("manufacturer") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("芯片型号", lambda d: d.get("chip_model") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("槽位", lambda d: d.get("slot_number")),
        ("位置", lambda d: d.get("position") or ""),
        ("资源归属", lambda d: d.get("associated_resource") or ""),
        ("BDF", lambda d: d.get("bus") or d.get("root_bdf") or ""),
        ("链路宽度", lambda d: d.get("lanes_in_use")),
        ("最大链路", lambda d: d.get("max_lanes")),
        ("状态", lambda d: d.get("state") or ""),
        ("健康", lambda d: d.get("health") or ""),
        ("原始参数", lambda d: _json_value(d.get("raw"))),
    ],
    "硬盘明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("容量(GB)", lambda d: d.get("capacity_gb")),
        ("介质", lambda d: d.get("media") or ""),
        ("协议", lambda d: d.get("protocol") or ""),
        ("支持速率(Gbps)", lambda d: d.get("capable_speed_gbs")),
        ("协商速率(Gbps)", lambda d: d.get("negotiated_speed_gbs")),
        ("NVMe介质错误", lambda d: d.get("nvme_media_error_count")),
        ("BDF", lambda d: d.get("bdf") or ""),
        ("资源归属", lambda d: d.get("associated_resource") or ""),
        ("启动设备", lambda d: d.get("boot_enable")),
        ("SAS地址", lambda d: _join_values(d.get("sas_addresses"))),
        ("块大小(B)", lambda d: d.get("block_size_bytes")),
        ("转速(RPM)", lambda d: d.get("rotation_speed_rpm")),
        ("故障预测", lambda d: d.get("failure_predicted")),
        ("寿命剩余(%)", lambda d: d.get("life_left_percent")),
        ("形态", lambda d: d.get("form_factor") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("状态", lambda d: d.get("state") or ""),
        ("状态指示", lambda d: d.get("status_indicator") or ""),
        ("热备类型", lambda d: d.get("hotspare_type") or ""),
        ("位置", lambda d: d.get("location") or d.get("position") or ""),
        ("固件状态", lambda d: d.get("firmware_status") or ""),
        ("温度(°C)", lambda d: d.get("temperature_celsius")),
        ("槽位", lambda d: d.get("slot_number")),
        ("电源状态", lambda d: d.get("power_state") or ""),
        ("通电小时", lambda d: d.get("powered_hours")),
        ("重建状态", lambda d: d.get("rebuild_state") or ""),
        ("重建进度", lambda d: d.get("rebuild_progress")),
        ("巡检状态", lambda d: d.get("patrol_state") or ""),
        ("所属阵列", lambda d: _join_values(d.get("member_of_volume"))),
        ("剩余空间(MiB)", lambda d: d.get("free_space_mib")),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "RAID卡明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("设备型号", lambda d: d.get("device_model") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("缓存(MiB)", lambda d: d.get("cache_mib")),
        ("速度(Gbps)", lambda d: d.get("speed_gbps")),
        ("支持RAID级别", lambda d: _join_values(d.get("supported_raid_levels"))),
        ("工作模式", lambda d: d.get("work_mode") or ""),
        ("SAS地址", lambda d: d.get("sas_address") or ""),
        ("最小条带(B)", lambda d: d.get("stripe_min_bytes")),
        ("最大条带(B)", lambda d: d.get("stripe_max_bytes")),
        ("Cache Pinned", lambda d: d.get("cache_pinned")),
        ("回拷", lambda d: d.get("copyback")),
        ("SMART错误回拷", lambda d: d.get("smart_copyback")),
        ("JBOD", lambda d: d.get("jbod_enabled")),
        ("配置版本", lambda d: d.get("configuration_version") or ""),
        ("物理盘故障记忆", lambda d: d.get("maintain_pd_fail_history")),
        ("启动设备", lambda d: _join_values(d.get("boot_devices"))),
        ("控制器内存(MiB)", lambda d: d.get("memory_size_mib")),
        ("PCIe链路宽度", lambda d: d.get("pcie_link_width")),
        ("支持带外管理", lambda d: d.get("oob_supported")),
        ("控制器类型", lambda d: d.get("controller_type") or ""),
        ("BDF", lambda d: d.get("bdf") or ""),
        ("BBU名称", lambda d: d.get("bbu_name") or ""),
        ("BBU状态", lambda d: d.get("bbu_state") or ""),
        ("一致性检查", lambda d: d.get("consistency_check_enabled")),
        ("检查周期(小时)", lambda d: d.get("consistency_check_period_hours")),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "主板明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "RAID阵列明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("控制器", lambda d: d.get("controller") or ""),
        ("RAID级别", lambda d: d.get("raid_type") or ""),
        ("卷类型", lambda d: d.get("volume_type") or ""),
        ("容量(GB)", lambda d: d.get("capacity_gb")),
        ("条带(KB)", lambda d: d.get("strip_size_kb")),
        ("读缓存", lambda d: d.get("read_cache_policy") or ""),
        ("写缓存", lambda d: d.get("write_cache_policy") or ""),
        ("缓存策略", lambda d: d.get("cache_policy") or ""),
        ("访问策略", lambda d: d.get("access_policy") or ""),
        ("启动", lambda d: d.get("boot_enable")),
        ("初始化模式", lambda d: d.get("initialization_mode") or ""),
        ("重建状态", lambda d: d.get("rebuild_state") or ""),
        ("BGI", lambda d: d.get("bgi_enable")),
        ("成员盘数", lambda d: d.get("member_count")),
        ("成员盘", lambda d: _join_values(d.get("members"))),
        ("状态", lambda d: d.get("state") or ""),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "网卡明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("MAC", lambda d: d.get("mac") or ""),
        ("速率(Mbps)", lambda d: d.get("speed_mbps")),
        ("链路状态", lambda d: d.get("link_status") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("BDF", lambda d: d.get("bdf") or ""),
        ("板卡型号", lambda d: d.get("card_model") or ""),
        ("Root BDF", lambda d: d.get("root_bdf") or ""),
        ("端口号", lambda d: d.get("port_number")),
        ("最大速率", lambda d: d.get("max_speed") or ""),
        ("端口类型", lambda d: d.get("port_type") or ""),
        ("端口BDF", lambda d: d.get("port_bdf") or ""),
        ("PCB版本", lambda d: d.get("pcb_version") or ""),
        ("资源归属", lambda d: d.get("associated_resource") or ""),
        ("位置", lambda d: d.get("position") or ""),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "PCIe设备明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("设备型号", lambda d: d.get("card_model") or ""),
        ("产品名称", lambda d: d.get("product_name") or ""),
        ("描述", lambda d: d.get("description") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("芯片厂商", lambda d: d.get("chip_manufacturer") or ""),
        ("芯片型号", lambda d: d.get("chip_model") or ""),
        ("类型", lambda d: d.get("device_type") or ""),
        ("总线/BDF", lambda d: d.get("bus") or ""),
        ("槽位", lambda d: d.get("slot_number")),
        ("位置", lambda d: d.get("position") or ""),
        ("资源归属", lambda d: d.get("associated_resource") or ""),
        ("PCB版本", lambda d: d.get("pcb_version") or ""),
        ("BOM编码", lambda d: d.get("bom_number") or ""),
        ("链路宽度", lambda d: d.get("lanes_in_use")),
        ("最大链路", lambda d: d.get("max_lanes")),
        ("状态", lambda d: d.get("state") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("设备定位", lambda d: d.get("device_locator") or ""),
        ("物理位置", lambda d: d.get("location") or ""),
        ("编号", lambda d: d.get("card_no")),
        ("单板ID", lambda d: d.get("board_id") or ""),
        ("组件UID", lambda d: d.get("component_unique_id") or ""),
        ("CPLD版本", lambda d: d.get("cpld_version") or ""),
        ("功率(W)", lambda d: d.get("power_watts")),
        ("链路宽度", lambda d: d.get("link_width") or d.get("lanes_in_use")),
        ("链路速率", lambda d: d.get("link_speed") or d.get("link_speed_gtps")),
        ("Root BDF", lambda d: d.get("root_bdf") or ""),
        ("M.2设备1", lambda d: d.get("m2_device1_presence")),
        ("M.2设备2", lambda d: d.get("m2_device2_presence")),
        ("Retimer版本", lambda d: d.get("retrier_version") or ""),
        ("控制器名称", lambda d: d.get("controller_name") or ""),
        ("控制器型号", lambda d: d.get("controller_model") or ""),
        ("原始参数", lambda d: _json_value(d.get("raw"))),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "电源明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("槽位", lambda d: d.get("slot_number")),
        ("型号", lambda d: d.get("model") or ""),
        ("类型", lambda d: d.get("type") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("额定功率(W)", lambda d: d.get("capacity_w")),
        ("输出功率(W)", lambda d: d.get("output_power_w") or d.get("output_w")),
        ("输入功率(W)", lambda d: d.get("input_power_w") or d.get("input_w")),
        ("输入功率采集(W)", lambda d: d.get("input_power_w")),
        ("输出功率采集(W)", lambda d: d.get("output_power_w")),
        ("输入电压(V)", lambda d: d.get("input_v")),
        ("输出电压(V)", lambda d: d.get("output_v")),
        ("输入电流(A)", lambda d: d.get("input_current_a")),
        ("输出电流(A)", lambda d: d.get("output_current_a")),
        ("输入频率(Hz)", lambda d: d.get("input_frequency_hz")),
        ("位置", lambda d: d.get("position") or ""),
        ("主备状态", lambda d: d.get("active_standby") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("状态", lambda d: d.get("state") or ""),
        ("健康", lambda d: d.get("health") or ""),
        ("原始参数", lambda d: _json_value(d.get("raw"))),
    ],
    "固件明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("ID", lambda d: d.get("id") or ""),
        ("版本", lambda d: d.get("version") or ""),
        ("发布日期", lambda d: d.get("release_date") or ""),
        ("可更新", lambda d: d.get("updateable")),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "板卡明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("产品名称", lambda d: d.get("product_name") or ""),
        ("描述", lambda d: d.get("description") or ""),
        ("类型", lambda d: d.get("device_type") or ""),
        ("设备型号", lambda d: d.get("device_model") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("板名", lambda d: d.get("board_name") or ""),
        ("编号", lambda d: d.get("card_no")),
        ("槽位", lambda d: d.get("slot_number")),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("单板ID", lambda d: d.get("board_id") or ""),
        ("组件UID", lambda d: d.get("component_unique_id") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("CPLD版本", lambda d: d.get("cpld_version") or ""),
        ("PCB版本", lambda d: d.get("pcb_version") or ""),
        ("功率(W)", lambda d: d.get("power_watts")),
        ("链路宽度", lambda d: d.get("link_width")),
        ("链路速率", lambda d: d.get("link_speed")),
        ("M.2设备1", lambda d: d.get("m2_device1_presence")),
        ("M.2设备2", lambda d: d.get("m2_device2_presence")),
        ("Retimer版本", lambda d: d.get("retrier_version") or ""),
        ("制造时间", lambda d: d.get("manufacture_date") or ""),
        ("资源归属", lambda d: d.get("associated_resource") or ""),
        ("位置", lambda d: d.get("position") or ""),
        ("支持RAID", lambda d: d.get("supported_raid_levels") or ""),
        ("PCH", lambda d: d.get("pch_model") or ""),
        ("原始参数", lambda d: _json_value(d.get("raw"))),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "网卡适配器明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("芯片型号", lambda d: d.get("model") or ""),
        ("板卡型号", lambda d: d.get("card_model") or ""),
        ("芯片厂商", lambda d: d.get("manufacturer") or ""),
        ("板卡厂商", lambda d: d.get("card_manufacturer") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("PCB版本", lambda d: d.get("pcb_version") or ""),
        ("Root BDF", lambda d: d.get("root_bdf") or ""),
        ("资源归属", lambda d: d.get("associated_resource") or ""),
        ("位置", lambda d: d.get("position") or ""),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "网卡端口明细": [
        ("网卡", lambda d: d.get("adapter_name") or ""),
        ("端口", lambda d: d.get("name") or ""),
        ("端口号", lambda d: d.get("port_number")),
        ("状态", lambda d: d.get("link_status") or ""),
        ("MAC", lambda d: d.get("mac") or ""),
        ("最大速率", lambda d: d.get("max_speed") or ""),
        ("端口类型", lambda d: d.get("port_type") or ""),
        ("BDF", lambda d: d.get("bdf") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("健康", lambda d: d.get("health") or ""),
    ],
    "BBU明细": [
        ("名称", lambda d: d.get("name") or ""),
        ("型号", lambda d: d.get("model") or ""),
        ("制造商", lambda d: d.get("manufacturer") or ""),
        ("序列号", lambda d: d.get("serial") or ""),
        ("部件号", lambda d: d.get("part_number") or ""),
        ("固件", lambda d: d.get("firmware") or ""),
        ("容量", lambda d: d.get("capacity")),
        ("状态", lambda d: d.get("state") or ""),
        ("健康", lambda d: d.get("health") or ""),
    ],
}

# 明细 sheet 名 → inventory 中对应的列表字段
_DETAIL_SOURCE: dict[str, str] = {
    "CPU明细": "processors",
    "GPU明细": "gpus",
    "内存条明细": "dimms",
    "硬盘明细": "drives",
    "RAID卡明细": "controllers",
    "主板明细": "motherboards",
    "网卡明细": "nics",
    "PCIe设备明细": "pci_devices",
    "电源明细": "psus",
    "固件明细": "firmware",
    "板卡明细": "boards",
    "网卡适配器明细": "network_adapters",
    "网卡端口明细": "network_ports",
    "BBU明细": "bbus",
    "RAID阵列明细": "volumes",
}


def _join_values(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


def _json_value(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str) if value else ""


def _is_gpu_item(item: dict[str, Any]) -> bool:
    text = " ".join(str(item.get(key) or "") for key in (
        "name", "model", "description", "device_type", "chip_model",
    )).lower()
    return any(word in text for word in ("gpu", "nvidia", "amd radeon", "tesla", "a100", "h100"))


def _sum_capacity(record: dict[str, Any], key: str) -> int | None:
    """汇总某类部件的容量（GB）；全为空时返回 None 而非 0，避免误读为"0GB"。"""
    items = (record.get("inventory") or {}).get(key) or []
    vals = [i.get("capacity_gb") for i in items if isinstance(i, dict)]
    nums = [v for v in vals if isinstance(v, (int, float))]
    return int(sum(nums)) if nums else None


def _join_models(record: dict[str, Any], key: str) -> str:
    """把部件的型号/名称拼成一行；去重保序，避免同款 RAID 卡重复刷屏。"""
    items = (record.get("inventory") or {}).get(key) or []
    out: list[str] = []
    for i in items:
        if not isinstance(i, dict):
            continue
        text = i.get("model") or i.get("name") or ""
        if text and text not in out:
            out.append(str(text))
    return ", ".join(out)


def _remark(record: dict[str, Any]) -> str:
    """备注列：失败原因优先，其次合并采集告警（如设备下电导致部分资源不可读）。"""
    parts: list[str] = []
    if not record.get("ok") and record.get("error"):
        parts.append(str(record["error"]))
    warns = (record.get("inventory") or {}).get("warnings") or []
    parts.extend(str(w) for w in warns)
    hint = (record.get("inventory") or {}).get("empty_hint")
    if hint:
        parts.append(str(hint))
    return " | ".join(parts)


def _host_label(record: dict[str, Any]) -> str:
    """明细表里标识来源主机的短标签：名称 + 地址，便于人工比对。"""
    name = record.get("name") or ""
    host = record.get("host") or ""
    if name and name != host:
        return f"{name} ({host})"
    return host or name or str(record.get("bmc_id") or "")


def _write_header(ws: Any, headers: list[str], row: int = 1) -> None:
    """在指定行写表头并套用样式，冻结其下一行。

    按单元格显式写入而非 ws.append：append 只能追加到末尾，
    无法在已有标题行之后精确落到第 2 行。
    """
    for col, title in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=col, value=title)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = ws.cell(row=row + 1, column=1).coordinate


def _autofit(ws: Any, headers: list[str], rows: list[list[Any]], cap: int = 52) -> None:
    """按内容估算列宽（中文按 2 个字符宽计），并限制上下限避免过窄/过宽。"""
    for idx, title in enumerate(headers, start=1):
        longest = _display_width(str(title))
        for row in rows:
            if idx - 1 < len(row):
                longest = max(longest, _display_width(row[idx - 1]))
        ws.column_dimensions[get_column_letter(idx)].width = min(max(longest + 2, 8), cap)


def _display_width(text: Any) -> int:
    """估算显示宽度：CJK 字符按 2 计，其余按 1 计。

    单元格可能是数字或 None（采集不到的项），统一按字符串处理；
    None 视作空串，否则会被当成字面量 "None" 撑宽列。
    """
    if text is None:
        return 0
    width = 0
    for ch in str(text):
        width += 2 if ord(ch) > 0x2E7F else 1
    return width


def _write_rows(ws: Any, rows: list[list[Any]], start_row: int) -> None:
    """从指定行开始逐格写入数据。

    不用 ws.append：append 追加到 max_row+1，当表中存在标题行或空行时
    起始位置不可控，容易与表头行错位。
    """
    for offset, row in enumerate(rows):
        for col, value in enumerate(row, start=1):
            ws.cell(row=start_row + offset, column=col, value=value)


def _build_summary_sheet(ws: Any, records: list[dict[str, Any]], header_row: int = 1) -> None:
    """总表：每台机器一行，含 SN、机型、关键容量与采集结果。"""
    headers = [title for title, _ in _SUMMARY_COLUMNS]
    _write_header(ws, headers, row=header_row)

    rows: list[list[Any]] = []
    for idx, rec in enumerate(records, start=1):
        row: list[Any] = []
        for title, getter in _SUMMARY_COLUMNS:
            if title == "序号":
                row.append(idx)
                continue
            try:
                row.append(getter(rec))
            except Exception:  # noqa: BLE001
                # 某台设备返回结构异常时，该格留空即可，不能让整份报表生成失败
                row.append("")
        rows.append(row)

    _write_rows(ws, rows, header_row + 1)
    _autofit(ws, headers, rows)


def _build_detail_sheets(wb: Workbook, records: list[dict[str, Any]]) -> dict[str, int]:
    """各部件明细 sheet；返回每个 sheet 的行数（用于给调用方做统计）。"""
    counts: dict[str, int] = {}
    for sheet_name, columns in _DETAIL_SHEETS.items():
        source_key = _DETAIL_SOURCE[sheet_name]
        headers = ["主机", "SN"] + [title for title, _ in columns]
        ws = wb.create_sheet(sheet_name)
        _write_header(ws, headers)

        rows: list[list[Any]] = []
        for rec in records:
            sn = (rec.get("info") or {}).get("serial") or ""
            items = (rec.get("inventory") or {}).get(source_key) or []
            for item in items:
                if not isinstance(item, dict):
                    continue
                if sheet_name == "CPU明细" and _is_gpu_item(item):
                    continue
                row: list[Any] = [_host_label(rec), sn]
                for _, getter in columns:
                    try:
                        row.append(getter(item))
                    except Exception:  # noqa: BLE001
                        row.append("")
                rows.append(row)

        _write_rows(ws, rows, 2)
        _autofit(ws, headers, rows)
        counts[sheet_name] = len(rows)
    return counts


def build_workbook(records: Iterable[dict[str, Any]]) -> Workbook:
    """由采集记录构建工作簿（内存对象，不落盘）。

    records 中每项形如：
        {
          "bmc_id": "...", "name": "...", "host": "...", "vendor": "...",
          "ok": True/False,
          "info": {...get_info()...},        # ok 为 False 时可缺省
          "inventory": {...get_inventory()...},
          "error": "失败原因",                # 仅 ok 为 False 时
        }
    """
    recs = list(records)
    wb = Workbook()
    ws = wb.active
    ws.title = "硬件配置总表"

    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ok_count = sum(1 for r in recs if r.get("ok"))
    # 标题固定占第 1 行，表头写第 2 行（_write_header 按显式行号写，不用 insert_rows：
    # 插入行不会同步单元格样式，且会让 _autofit 与冻结行的基准错位）
    ws["A1"] = f"服务器硬件配置与 SN 报表　（共 {len(recs)} 台，采集成功 {ok_count} 台，" \
               f"失败 {len(recs) - ok_count} 台；生成时间 {generated}）"
    ws["A1"].font = _TITLE_FONT

    _build_summary_sheet(ws, recs, header_row=2)
    detail_counts = _build_detail_sheets(wb, recs)

    # 采集说明 sheet：把各明细表的行数与口径写清楚，避免读表的人误解空表
    info_ws = wb.create_sheet("说明")
    info_ws.append(["项目", "内容"])
    for cell in info_ws[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
    info_rows = [
        ("生成时间", generated),
        ("服务器总数", len(recs)),
        ("采集成功", ok_count),
        ("采集失败", len(recs) - ok_count),
        ("数据来源", "各服务器带外管理口（Redfish / 厂商私有接口）"),
        ("CPU明细行数", detail_counts.get("CPU明细", 0)),
        ("GPU明细行数", detail_counts.get("GPU明细", 0)),
        ("内存条明细行数", detail_counts.get("内存条明细", 0)),
        ("硬盘明细行数", detail_counts.get("硬盘明细", 0)),
        ("RAID卡明细行数", detail_counts.get("RAID卡明细", 0)),
        ("主板明细行数", detail_counts.get("主板明细", 0)),
        ("网卡明细行数", detail_counts.get("网卡明细", 0)),
        ("PCIe设备明细行数", detail_counts.get("PCIe设备明细", 0)),
        ("电源明细行数", detail_counts.get("电源明细", 0)),
        ("固件明细行数", detail_counts.get("固件明细", 0)),
        ("板卡明细行数", detail_counts.get("板卡明细", 0)),
        ("网卡适配器明细行数", detail_counts.get("网卡适配器明细", 0)),
        ("网卡端口明细行数", detail_counts.get("网卡端口明细", 0)),
        ("BBU明细行数", detail_counts.get("BBU明细", 0)),
        ("RAID阵列明细行数", detail_counts.get("RAID阵列明细", 0)),
        ("备注", "采集失败的机器仍保留在总表中，原因见「失败原因 / 备注」列；"
                "设备下电时部分部件明细可能不可读，会记录在备注列。"),
    ]
    for row in info_rows:
        info_ws.append(list(row))
    _autofit(info_ws, ["项目", "内容"], [list(r) for r in info_rows], cap=90)

    return wb


def report_filename(prefix: str = "硬件配置报表") -> str:
    """生成带时间戳的文件名，避免多次导出互相覆盖。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}.xlsx"


def serial_report_filename(record: dict[str, Any], prefix: str = "硬件配置") -> str:
    """单台设备导出时优先使用机器序列号命名。"""
    info = record.get("info") or {}
    token = str(info.get("serial") or record.get("host") or "unknown").strip()
    safe = "".join(c if c.isalnum() or c in ".-_" else "_" for c in token)
    return f"{prefix}_{safe or 'unknown'}.xlsx"


def hardware_detail_filename(record: dict[str, Any]) -> str:
    """硬件详情按「机型_序列号」命名，缺失时回退地址。"""
    info = record.get("info") or {}
    model = str(info.get("model") or info.get("product_name") or record.get("name") or record.get("host") or "unknown")
    serial = str(info.get("serial") or record.get("host") or "unknown")
    safe_model = "".join(c if c.isalnum() or c in ".-_" else "_" for c in model).strip("_")
    safe_serial = "".join(c if c.isalnum() or c in ".-_" else "_" for c in serial).strip("_")
    return f"{safe_model or 'unknown'}_{safe_serial or 'unknown'}.xlsx"


# .xlsx 的标准 MIME 类型，供下载响应使用
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def hardware_detail_workbook_bytes(record: dict[str, Any]) -> bytes:
    """单台硬件详情：总表、全部部件明细、传感器与槽位信息。"""
    inventory = dict(record.get("inventory") or {})
    normalized = normalize_hardware(record.get("info") or {}, inventory)
    inventory["controllers"] = normalized["raid_controllers"]
    inventory["gpus"] = normalized["gpus"]
    record = {**record, "inventory": inventory}
    wb = build_workbook([record])
    summary = wb["硬件配置总表"]
    summary.title = "硬件详情"
    info = record.get("info") or {}
    summary["A1"] = (
        f"服务器硬件详细配置　（机型 {info.get('model') or '—'}，"
        f"序列号 {info.get('serial') or '—'}；生成时间 "
        f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}）"
    )

    sensors = (record.get("inventory") or {}).get("sensors") or {}
    sensor_rows: list[list[Any]] = []
    for kind, key in (("温度", "temperatures"), ("风扇", "fans")):
        for item in sensors.get(key) or []:
            if not isinstance(item, dict):
                continue
            reading = item.get("celsius") if kind == "温度" else item.get("reading")
            unit = "°C" if kind == "温度" else item.get("unit")
            sensor_rows.append([kind, item.get("name"), reading, unit, item.get("health")])
    sensor_ws = wb.create_sheet("传感器明细")
    sensor_headers = ["类型", "名称", "读数", "单位", "健康"]
    _write_header(sensor_ws, sensor_headers)
    _write_rows(sensor_ws, sensor_rows, 2)
    _autofit(sensor_ws, sensor_headers, sensor_rows)

    slots = (record.get("inventory") or {}).get("slots") or {}
    slot_rows = [[key, value] for key, value in slots.items()]
    slot_ws = wb.create_sheet("槽位信息")
    slot_headers = ["部件", "槽位数"]
    _write_header(slot_ws, slot_headers)
    _write_rows(slot_ws, slot_rows, 2)
    _autofit(slot_ws, slot_headers, slot_rows)

    bmc = (record.get("inventory") or {}).get("bmc_config") or {}
    bmc_rows = [[key, _json_value(value) if isinstance(value, (dict, list)) else value]
                for key, value in bmc.items() if key not in ("network_interfaces", "raw")]
    bmc_ws = wb.create_sheet("iBMC配置")
    bmc_headers = ["配置项", "值"]
    _write_header(bmc_ws, bmc_headers)
    _write_rows(bmc_ws, bmc_rows, 2)
    _autofit(bmc_ws, bmc_headers, bmc_rows, cap=90)

    network_rows: list[list[Any]] = []
    for interface in bmc.get("network_interfaces") or []:
        ipv4 = interface.get("ipv4_addresses") or [{}]
        ipv6 = interface.get("ipv6_addresses") or [{}]
        network_rows.append([
            interface.get("name"), interface.get("mac"), interface.get("hostname"),
            ipv4[0].get("Address"), ipv4[0].get("SubnetMask"),
            ipv4[0].get("Gateway"), ipv4[0].get("AddressOrigin"),
            _join_values(interface.get("name_servers")), interface.get("vlan_enable"),
            interface.get("vlan_id"), _json_value(ipv6),
            interface.get("ip_version"), interface.get("network_port_mode"),
            _json_value(interface.get("management_network_port")),
        ])
    network_ws = wb.create_sheet("iBMC网络")
    network_headers = [
        "网卡", "MAC地址", "主机名", "IPv4地址", "子网掩码", "网关", "IPv4来源",
        "DNS", "VLAN启用", "VLAN ID", "IPv6地址", "IP版本", "网络端口模式", "管理网口",
    ]
    _write_header(network_ws, network_headers)
    _write_rows(network_ws, network_rows, 2)
    _autofit(network_ws, network_headers, network_rows, cap=90)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def workbook_bytes(records: Iterable[dict[str, Any]]) -> bytes:
    """构建工作簿并输出为内存字节流（不落盘）。

    路由层用它同时满足两种需求：直接流式返回给浏览器下载，
    以及 archive=True 时把同一份字节写入报表目录——避免重复构建工作簿。
    """
    wb = build_workbook(records)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
