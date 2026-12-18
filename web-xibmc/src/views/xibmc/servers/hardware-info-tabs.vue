<script setup lang="ts">
import { computed } from 'vue';

import {
  Alert,
  Descriptions,
  DescriptionsItem,
  Empty,
  Table,
  TabPane,
  Tabs,
} from 'ant-design-vue';

import OtherHardwareInfo from './other-hardware-info.vue';

defineOptions({ name: 'HardwareInfoTabs' });

const props = defineProps<{
  hardware: Record<string, any> | null;
  loading?: boolean;
  error?: string;
}>();

function text(value: any) {
  return value === null || value === undefined || value === '' ? '—' : String(value);
}

function yesNo(value: any) {
  if (value === true || value === 1 || value === 'true') return '是';
  if (value === false || value === 0 || value === 'false') return '否';
  return '—';
}

function healthText(value: any) {
  return value === 'OK' ? '正常' : text(value);
}

function capacityText(value: any) {
  const size = Number(value);
  if (!Number.isFinite(size) || size <= 0) return '—';
  return size >= 1024 ? `${(size / 1024).toFixed(3)} TB` : `${size} GB`;
}

const displayControllers = computed(() =>
  (props.hardware?.raid_controllers || []).map((item: any) => {
    const levels = (item.supported_raid_levels || []).map((level: string) =>
      String(level).replace(/^RAID/i, ''),
    );
    return {
      ...item,
      display_type: item.controller_type || item.device_model || item.model,
      display_raid_levels: levels.length ? `RAID(${levels.join('/')})` : '—',
      display_interface: item.speed_gbps ? `SAS ${item.speed_gbps}G` : '—',
      display_memory: item.memory_size_mib ? `${item.memory_size_mib} MB` : '—',
      display_stripe: item.stripe_min_bytes && item.stripe_max_bytes
        ? `${item.stripe_min_bytes / 1024} KB - ${item.stripe_max_bytes / 1024 / 1024} MB`
        : '—',
      display_oob: yesNo(item.oob_supported),
      display_cache_pinned: yesNo(item.cache_pinned),
      display_fault_memory: yesNo(item.maintain_pd_fail_history),
      display_copyback: yesNo(item.copyback),
      display_smart_copyback: yesNo(item.smart_copyback),
      display_health: healthText(item.health),
    };
  }),
);

const displayDisks = computed(() =>
  (props.hardware?.disks || []).map((item: any) => {
    const addresses = (item.sas_addresses || []).filter(
      (address: string) => address && !/^0+$/.test(address),
    );
    return {
      ...item,
      display_capacity: capacityText(item.capacity_gb),
      display_health: healthText(item.health),
      display_temperature: item.temperature_celsius == null ? '—' : `${item.temperature_celsius} ℃`,
      display_speed: item.capable_speed_gbs == null ? '—' : `${item.capable_speed_gbs} Gbps`,
      display_negotiated_speed: item.negotiated_speed_gbs == null ? '—' : `${item.negotiated_speed_gbs} Gbps`,
      display_locate: item.indicator_led === 'Off' ? '已禁用' : text(item.indicator_led),
      display_wear: item.life_left_percent == null ? '—' : `${item.life_left_percent}%`,
      display_resource: item.associated_resource,
      display_boot: yesNo(item.boot_enable),
      display_firmware_status: item.firmware_status ? String(item.firmware_status).toUpperCase() : '—',
      display_sas_addresses: addresses.length
        ? addresses.map((address: string, index: number) => `(${index})${address}`).join('；')
        : '—',
      display_hotspare: !item.hotspare_type || item.hotspare_type === 'None' ? '无' : item.hotspare_type,
      display_power_hours: item.powered_hours == null ? '—' : `${Number(item.powered_hours).toFixed(0)} h`,
      display_rebuild: item.rebuild_state === 'DoneOrNotRebuilt' ? '已停止' : text(item.rebuild_state),
      display_patrol: item.patrol_state === 'DoneOrNotPatrolled' ? '已停止' : text(item.patrol_state),
    };
  }),
);

const displayBbus = computed(() =>
  (props.hardware?.bbus || []).map((item: any) => ({
    ...item,
    display_state: item.state === 'Absent' ? '不在位' : text(item.state),
  })),
);

const bmcConfig = computed(() => props.hardware?.bmc_config || {});

const bmcNetworkRows = computed(() =>
  (bmcConfig.value.network_interfaces || []).map((item: any) => {
    const ipv4 = item.ipv4_addresses?.[0] || {};
    return {
      ...item,
      ipv4: ipv4.Address,
      subnet: ipv4.SubnetMask,
      gateway: ipv4.Gateway,
      origin: ipv4.AddressOrigin,
      dns: (item.name_servers || []).join('、'),
      vlan: item.vlan_enable ? item.vlan_id : '关闭',
    };
  }),
);

const dimmColumns = [
  { title: '插槽/名称', dataIndex: 'name', width: 150 },
  { title: '设备定位', dataIndex: 'device_locator', width: 130 },
  { title: '容量(GB)', dataIndex: 'capacity_gb', width: 110 },
  { title: '容量(MB)', dataIndex: 'capacity_mb', width: 110 },
  { title: '类型', dataIndex: 'type', width: 120 },
  { title: '频率(MHz)', dataIndex: 'speed_mhz', width: 120 },
  { title: '配置速度(MT/s)', dataIndex: 'configured_speed_mts', width: 140 },
  { title: '最大频率(MHz)', dataIndex: 'max_speed_mhz', width: 130 },
  { title: '最大速度(MT/s)', dataIndex: 'max_speed_mts', width: 140 },
  { title: 'Rank数', dataIndex: 'rank_count', width: 100 },
  { title: '数据宽度(bit)', dataIndex: 'data_width_bits', width: 120 },
  { title: '制造商', dataIndex: 'manufacturer', width: 130 },
  { title: '型号', dataIndex: 'part_number', width: 170 },
  { title: '序列号', dataIndex: 'serial', width: 180 },
  { title: '固件', dataIndex: 'firmware', width: 120 },
  { title: '电压(mV)', dataIndex: 'voltage_mv', width: 110 },
  { title: '类型详细', dataIndex: 'type_detail', width: 240 },
  { title: 'BOM编码', dataIndex: 'bom_number', width: 160 },
  { title: '制造时间', dataIndex: 'manufacturing_date', width: 150 },
  { title: '位置', dataIndex: 'position', width: 130 },
  { title: 'ECC计数', dataIndex: 'ecc_count', width: 100 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const processorColumns = [
  { title: '插槽/名称', dataIndex: 'name', width: 150 },
  { title: 'Socket', dataIndex: 'socket', width: 90 },
  { title: '型号', dataIndex: 'model', width: 260 },
  { title: '制造商', dataIndex: 'manufacturer', width: 160 },
  { title: '序列号', dataIndex: 'serial', width: 190 },
  { title: '部件号', dataIndex: 'part_number', width: 150 },
  { title: '核心', dataIndex: 'total_cores', width: 90 },
  { title: '线程', dataIndex: 'total_threads', width: 90 },
  { title: '启用核心', dataIndex: 'enabled_cores', width: 100 },
  { title: '启用线程', dataIndex: 'enabled_threads', width: 100 },
  { title: '处理器ID', dataIndex: 'processor_id', width: 220 },
  { title: '当前频率(MHz)', dataIndex: 'current_speed_mhz', width: 130 },
  { title: '最大频率(MHz)', dataIndex: 'max_speed_mhz', width: 130 },
  { title: 'TDP(W)', dataIndex: 'tdp_watts', width: 100 },
  { title: 'L3缓存(KiB)', dataIndex: 'l3_cache_kib', width: 120 },
  { title: 'L1缓存(KiB)', dataIndex: 'l1_cache_kib', width: 120 },
  { title: 'L2缓存(KiB)', dataIndex: 'l2_cache_kib', width: 120 },
  { title: '温度(°C)', dataIndex: 'temperature_celsius', width: 110 },
  { title: '状态', dataIndex: 'state', width: 100 },
  { title: '其他参数', dataIndex: 'other_parameters', width: 360 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const motherboardColumns = [
  { title: '名称', dataIndex: 'name', width: 170 },
  { title: '型号', dataIndex: 'model', width: 190 },
  { title: '制造商', dataIndex: 'manufacturer', width: 150 },
  { title: '序列号', dataIndex: 'serial', width: 200 },
  { title: '部件号', dataIndex: 'part_number', width: 170 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const diskSummaryColumns = [
  { title: '名称', dataIndex: 'name', width: 130 },
  { title: '容量(GB)', dataIndex: 'capacity_gb', width: 110 },
  { title: '介质', dataIndex: 'media', width: 100 },
  { title: '协议', dataIndex: 'protocol', width: 110 },
  { title: '型号', dataIndex: 'model', width: 190 },
  { title: '序列号', dataIndex: 'serial', width: 180 },
  { title: '固件', dataIndex: 'firmware', width: 130 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const raidColumns = [
  { title: '名称', dataIndex: 'name', width: 150 },
  { title: '型号', dataIndex: 'model', width: 220 },
  { title: '设备型号', dataIndex: 'device_model', width: 190 },
  { title: '厂商', dataIndex: 'manufacturer', width: 140 },
  { title: '序列号', dataIndex: 'serial', width: 190 },
  { title: '部件号', dataIndex: 'part_number', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 150 },
  { title: '缓存(MiB)', dataIndex: 'cache_mib', width: 120 },
  { title: '速度(Gbps)', dataIndex: 'speed_gbps', width: 120 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const nicColumns = [
  { title: '名称', dataIndex: 'name', width: 160 },
  { title: 'MAC', dataIndex: 'mac', width: 180 },
  { title: '速率(Mbps)', dataIndex: 'speed_mbps', width: 120 },
  { title: '链路', dataIndex: 'link_status', width: 110 },
  { title: '制造商', dataIndex: 'manufacturer', width: 130 },
  { title: '型号', dataIndex: 'model', width: 160 },
  { title: '序列号', dataIndex: 'serial', width: 190 },
  { title: '部件号', dataIndex: 'part_number', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 150 },
  { title: 'BDF', dataIndex: 'bdf', width: 150 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const psuColumns = [
  { title: '名称', dataIndex: 'name', width: 140 },
  { title: '槽位', dataIndex: 'slot_number', width: 90 },
  { title: '型号', dataIndex: 'model', width: 180 },
  { title: '类型', dataIndex: 'type', width: 110 },
  { title: '厂商', dataIndex: 'manufacturer', width: 130 },
  { title: '额定功率(W)', dataIndex: 'capacity_w', width: 120 },
  { title: '输入功率(W)', dataIndex: 'input_power_w', width: 120 },
  { title: '输出功率(W)', dataIndex: 'output_power_w', width: 120 },
  { title: '输入电压(V)', dataIndex: 'input_v', width: 120 },
  { title: '输出电压(V)', dataIndex: 'output_v', width: 120 },
  { title: '输入电流(A)', dataIndex: 'input_current_a', width: 120 },
  { title: '输出电流(A)', dataIndex: 'output_current_a', width: 120 },
  { title: '输入频率(Hz)', dataIndex: 'input_frequency_hz', width: 120 },
  { title: '位置', dataIndex: 'position', width: 120 },
  { title: '主备状态', dataIndex: 'active_standby', width: 110 },
  { title: '序列号', dataIndex: 'serial', width: 200 },
  { title: '部件号', dataIndex: 'part_number', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 160 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const gpuColumns = [
  { title: '名称', dataIndex: 'name', width: 160 },
  { title: '描述', dataIndex: 'description', width: 220 },
  { title: '厂商', dataIndex: 'manufacturer', width: 130 },
  { title: '型号', dataIndex: 'model', width: 190 },
  { title: '芯片型号', dataIndex: 'chip_model', width: 170 },
  { title: '序列号', dataIndex: 'serial', width: 190 },
  { title: '槽位', dataIndex: 'slot_number', width: 90 },
  { title: '位置', dataIndex: 'position', width: 140 },
  { title: 'BDF', dataIndex: 'bus', width: 150 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const bmcNetworkColumns = [
  { title: '网卡', dataIndex: 'name', width: 190 },
  { title: 'MAC地址', dataIndex: 'mac', width: 170 },
  { title: '主机名', dataIndex: 'hostname', width: 190 },
  { title: 'IPv4地址', dataIndex: 'ipv4', width: 140 },
  { title: '子网掩码', dataIndex: 'subnet', width: 140 },
  { title: '网关', dataIndex: 'gateway', width: 140 },
  { title: 'IPv4来源', dataIndex: 'origin', width: 110 },
  { title: 'DNS', dataIndex: 'dns', width: 180 },
  { title: 'VLAN', dataIndex: 'vlan', width: 100 },
  { title: 'IP版本', dataIndex: 'ip_version', width: 120 },
  { title: '端口模式', dataIndex: 'network_port_mode', width: 130 },
];

const fanColumns = [
  { title: '名称', dataIndex: 'name', width: 180 },
  { title: '转速', dataIndex: 'reading', width: 110 },
  { title: '单位', dataIndex: 'unit', width: 90 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const temperatureColumns = [
  { title: '名称', dataIndex: 'name', width: 220 },
  { title: '温度(°C)', dataIndex: 'celsius', width: 120 },
  { title: '健康', dataIndex: 'health', width: 120 },
];

const firmwareColumns = [
  { title: '名称', dataIndex: 'name', width: 220 },
  { title: 'ID', dataIndex: 'id', width: 170 },
  { title: '版本', dataIndex: 'version', width: 170 },
  { title: '健康', dataIndex: 'health', width: 120 },
];

const networkAdapterColumns = [
  { title: '名称', dataIndex: 'name', width: 190 },
  { title: '芯片型号', dataIndex: 'model', width: 140 },
  { title: '板卡型号', dataIndex: 'card_model', width: 140 },
  { title: '芯片厂商', dataIndex: 'manufacturer', width: 130 },
  { title: '板卡厂商', dataIndex: 'card_manufacturer', width: 130 },
  { title: '序列号', dataIndex: 'serial', width: 200 },
  { title: '部件号', dataIndex: 'part_number', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 150 },
  { title: 'PCB版本', dataIndex: 'pcb_version', width: 100 },
  { title: 'Root BDF', dataIndex: 'root_bdf', width: 160 },
  { title: '资源归属', dataIndex: 'associated_resource', width: 120 },
  { title: '位置', dataIndex: 'position', width: 180 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const networkPortColumns = [
  { title: '网卡', dataIndex: 'adapter_name', width: 170 },
  { title: '端口', dataIndex: 'name', width: 100 },
  { title: '端口号', dataIndex: 'port_number', width: 100 },
  { title: '状态', dataIndex: 'link_status', width: 100 },
  { title: 'MAC', dataIndex: 'mac', width: 190 },
  { title: '最大速率', dataIndex: 'max_speed', width: 110 },
  { title: '端口类型', dataIndex: 'port_type', width: 130 },
  { title: 'BDF', dataIndex: 'bdf', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 150 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const boardColumns = [
  { title: '名称', dataIndex: 'name', width: 190 },
  { title: '类型', dataIndex: 'device_type', width: 150 },
  { title: '型号', dataIndex: 'model', width: 170 },
  { title: '板名', dataIndex: 'board_name', width: 150 },
  { title: '制造商', dataIndex: 'manufacturer', width: 130 },
  { title: '序列号', dataIndex: 'serial', width: 200 },
  { title: '部件号', dataIndex: 'part_number', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 140 },
  { title: 'PCB版本', dataIndex: 'pcb_version', width: 100 },
  { title: '制造时间', dataIndex: 'manufacture_date', width: 190 },
  { title: '资源归属', dataIndex: 'associated_resource', width: 120 },
  { title: '位置', dataIndex: 'position', width: 160 },
  { title: '支持RAID', dataIndex: 'supported_raid_levels', width: 180 },
  { title: 'PCH', dataIndex: 'pch_model', width: 220 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const bbuColumns = [
  { title: '名称', dataIndex: 'name', width: 160 },
  { title: '型号', dataIndex: 'model', width: 160 },
  { title: '制造商', dataIndex: 'manufacturer', width: 130 },
  { title: '序列号', dataIndex: 'serial', width: 190 },
  { title: '部件号', dataIndex: 'part_number', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 150 },
  { title: '容量', dataIndex: 'capacity', width: 120 },
  { title: '状态', dataIndex: 'display_state', width: 100 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const volumeColumns = [
  { title: '阵列名称', dataIndex: 'name', width: 180 },
  { title: '控制器', dataIndex: 'controller', width: 170 },
  { title: 'RAID级别', dataIndex: 'raid_type', width: 120 },
  { title: '卷类型', dataIndex: 'volume_type', width: 120 },
  { title: '容量(GB)', dataIndex: 'capacity_gb', width: 120 },
  { title: '条带(KB)', dataIndex: 'strip_size_kb', width: 110 },
  { title: '读缓存', dataIndex: 'read_cache_policy', width: 130 },
  { title: '写缓存', dataIndex: 'write_cache_policy', width: 130 },
  { title: '缓存策略', dataIndex: 'cache_policy', width: 130 },
  { title: '访问策略', dataIndex: 'access_policy', width: 120 },
  { title: '启动', dataIndex: 'boot_enable', width: 90 },
  { title: '初始化模式', dataIndex: 'initialization_mode', width: 130 },
  { title: '重建状态', dataIndex: 'rebuild_state', width: 120 },
  { title: 'BGI', dataIndex: 'bgi_enable', width: 90 },
  { title: '成员盘数', dataIndex: 'member_count', width: 110 },
  { title: '成员盘', dataIndex: 'members', width: 320 },
  { title: '状态', dataIndex: 'state', width: 110 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

function rowKey(record: Record<string, any>) {
  return record.name || record.id || record.mac || JSON.stringify(record);
}

const controllerDetailColumns = [
  { title: '名称', dataIndex: 'name', width: 180 },
  { title: '类型', dataIndex: 'display_type', width: 140 },
  { title: '固件版本', dataIndex: 'firmware', width: 160 },
  { title: '支持带外管理', dataIndex: 'display_oob', width: 130 },
  { title: '健康状态', dataIndex: 'display_health', width: 110 },
  { title: '支持的RAID级别', dataIndex: 'display_raid_levels', width: 240 },
  { title: '工作模式', dataIndex: 'work_mode', width: 100 },
  { title: '内存大小', dataIndex: 'display_memory', width: 110 },
  { title: '设备接口', dataIndex: 'display_interface', width: 110 },
  { title: 'SAS地址', dataIndex: 'sas_address', width: 180 },
  { title: '支持的条带大小范围', dataIndex: 'display_stripe', width: 180 },
  { title: 'Cache Pinned状态', dataIndex: 'display_cache_pinned', width: 150 },
  { title: '物理盘故障记忆', dataIndex: 'display_fault_memory', width: 150 },
  { title: '配置版本', dataIndex: 'configuration_version', width: 170 },
  { title: '回拷', dataIndex: 'display_copyback', width: 90 },
  { title: 'SMART错误时回拷', dataIndex: 'display_smart_copyback', width: 150 },
];

const diskDetailColumns = [
  { title: '名称', dataIndex: 'name', width: 110 },
  { title: '接口类型', dataIndex: 'protocol', width: 100 },
  { title: '健康状态', dataIndex: 'display_health', width: 100 },
  { title: '厂商', dataIndex: 'manufacturer', width: 110 },
  { title: '型号', dataIndex: 'model', width: 180 },
  { title: '序列号', dataIndex: 'serial', width: 180 },
  { title: '固件版本', dataIndex: 'firmware', width: 120 },
  { title: '介质类型', dataIndex: 'media', width: 100 },
  { title: '温度', dataIndex: 'display_temperature', width: 90 },
  { title: '固件状态', dataIndex: 'display_firmware_status', width: 110 },
  { title: 'SAS地址', dataIndex: 'display_sas_addresses', width: 340 },
  { title: '容量', dataIndex: 'display_capacity', width: 120 },
  { title: '支持的速率', dataIndex: 'display_speed', width: 120 },
  { title: '协商速率', dataIndex: 'display_negotiated_speed', width: 120 },
  { title: '电源状态', dataIndex: 'power_state', width: 110 },
  { title: '热备状态', dataIndex: 'display_hotspare', width: 100 },
  { title: '定位状态', dataIndex: 'display_locate', width: 100 },
  { title: '累计通电时间', dataIndex: 'display_power_hours', width: 130 },
  { title: '剩余磨损率', dataIndex: 'display_wear', width: 120 },
  { title: '重构状态', dataIndex: 'display_rebuild', width: 110 },
  { title: '巡检状态', dataIndex: 'display_patrol', width: 110 },
  { title: '资源归属', dataIndex: 'display_resource', width: 130 },
  { title: '启动设备', dataIndex: 'display_boot', width: 100 },
  { title: 'BDF', dataIndex: 'bdf', width: 140 },
];
</script>

<template>
  <div v-if="loading" class="py-10 text-center text-gray-500">正在采集完整硬件信息…</div>
  <Alert v-else-if="error" type="error" :message="error" show-icon />
  <Empty v-else-if="!hardware" description="暂无硬件信息" />
  <Tabs v-else :key="JSON.stringify(hardware)">
    <TabPane key="overview" tab="整机概览">
      <Descriptions bordered :column="3" size="small">
        <DescriptionsItem label="型号">{{ hardware.product_name || hardware.model || '—' }}</DescriptionsItem>
        <DescriptionsItem label="序列号">{{ hardware.serial || '—' }}</DescriptionsItem>
        <DescriptionsItem label="厂商">{{ hardware.manufacturer || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主机名">{{ hardware.hostname || '—' }}</DescriptionsItem>
        <DescriptionsItem label="UUID">{{ hardware.uuid || '—' }}</DescriptionsItem>
        <DescriptionsItem label="部件号">{{ hardware.part_number || '—' }}</DescriptionsItem>
        <DescriptionsItem label="电源状态">{{ hardware.power_state || '—' }}</DescriptionsItem>
        <DescriptionsItem label="BMC 版本">{{ hardware.bmc_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="BIOS 版本">{{ hardware.bios_version || '—' }}</DescriptionsItem>
        <DescriptionsItem v-if="hardware.motherboards?.length" label="主板型号">
          {{ hardware.motherboards[0].model || '—' }}
        </DescriptionsItem>
        <DescriptionsItem v-if="hardware.motherboards?.length" label="主板序列号">
          {{ hardware.motherboards[0].serial || '—' }}
        </DescriptionsItem>
      </Descriptions>
    </TabPane>

    <TabPane key="product" tab="产品 / 主板">
      <Descriptions bordered :column="3" size="small">
        <DescriptionsItem label="产品名称">{{ hardware.product_name || hardware.model || '—' }}</DescriptionsItem>
        <DescriptionsItem label="生产厂商">{{ hardware.manufacturer || '—' }}</DescriptionsItem>
        <DescriptionsItem label="产品序列号">{{ hardware.serial || '—' }}</DescriptionsItem>
        <DescriptionsItem label="产品部件编码">{{ hardware.part_number || '—' }}</DescriptionsItem>
        <DescriptionsItem label="资产标签">{{ hardware.asset_tag || '—' }}</DescriptionsItem>
        <DescriptionsItem label="产品位置">{{ hardware.product_location || '—' }}</DescriptionsItem>
        <DescriptionsItem label="iBMC 固件">{{ hardware.bmc_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="BIOS 版本">{{ hardware.bios_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="单板 ID">{{ hardware.board_id || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板厂商">{{ hardware.mainboard_vendor || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板型号">{{ hardware.mainboard_model || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板名称">{{ hardware.mainboard_name || '—' }}</DescriptionsItem>
        <DescriptionsItem label="CPLD 版本">{{ hardware.cpld_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板序列号">{{ hardware.mainboard_serial || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板部件编码">{{ hardware.mainboard_part_number || '—' }}</DescriptionsItem>
        <DescriptionsItem label="PCB 版本">{{ hardware.pcb_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板生产日期">{{ hardware.mainboard_manufacture_date || '—' }}</DescriptionsItem>
        <DescriptionsItem label="iBMC 主 UBoot">{{ hardware.ibmc_main_uboot || '—' }}</DescriptionsItem>
        <DescriptionsItem label="iBMC 备 UBoot">{{ hardware.ibmc_backup_uboot || '—' }}</DescriptionsItem>
      </Descriptions>
    </TabPane>

    <TabPane key="cpu-memory" tab="CPU / 内存">
      <Descriptions bordered :column="3" size="small" class="mb-3">
        <DescriptionsItem label="CPU 颗数">{{ hardware.cpu?.count ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="CPU 型号">{{ hardware.cpu?.model || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主频(MHz)">{{ hardware.cpu?.max_speed_mhz ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="总核心">{{ hardware.cpu?.total_cores ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="总线程">{{ hardware.cpu?.total_threads ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="内存总量(GB)">{{ hardware.memory?.total_gb ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="内存条数">{{ hardware.memory?.dimm_count ?? hardware.dimms?.length ?? 0 }}</DescriptionsItem>
        <DescriptionsItem label="内存健康">{{ hardware.memory?.health || '—' }}</DescriptionsItem>
      </Descriptions>
      <div class="mb-2 font-medium">CPU 明细（{{ hardware.processors?.length ?? 0 }} 颗）</div>
      <Table :columns="processorColumns" :data-source="hardware.processors || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1500 }" />
      <div class="mb-2 mt-4 font-medium">GPU 明细（{{ hardware.gpus?.length ?? 0 }} 块）</div>
      <Table :columns="gpuColumns" :data-source="hardware.gpus || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1400 }" />
      <div class="mb-2 mt-4 font-medium">内存条明细（{{ hardware.dimms?.length ?? 0 }} 条）</div>
      <Table :columns="dimmColumns" :data-source="hardware.dimms || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1700 }" />
    </TabPane>

    <TabPane key="storage" tab="硬盘 / RAID">
      <div class="mb-2 font-medium">硬盘（{{ hardware.disks?.length ?? 0 }} 块）</div>
      <Table :columns="diskSummaryColumns" :data-source="hardware.disks || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1050 }" />
      <div class="mb-2 mt-4 font-medium">硬盘详细参数</div>
      <Table :columns="diskDetailColumns" :data-source="displayDisks" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 3100 }" />
      <div class="mb-2 mt-4 font-medium">RAID 控制器（{{ hardware.raid_controllers?.length ?? 0 }} 张）</div>
      <Table :columns="raidColumns" :data-source="hardware.raid_controllers || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1250 }" />
      <div class="mb-2 mt-4 font-medium">RAID 控制器详细参数</div>
      <Table :columns="controllerDetailColumns" :data-source="displayControllers" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 2200 }" />
      <div class="mb-2 mt-4 font-medium">BBU（{{ hardware.bbus?.length ?? 0 }} 个）</div>
      <Table :columns="bbuColumns" :data-source="displayBbus" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1200 }" />
      <div class="mb-2 mt-4 font-medium">RAID 阵列（{{ hardware.volumes?.length ?? 0 }} 个）</div>
      <Table :columns="volumeColumns" :data-source="hardware.volumes || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 2200 }" />
    </TabPane>

    <TabPane key="network" tab="网卡 / PCIe">
      <div class="mb-2 font-medium">网卡（{{ hardware.nics?.length ?? 0 }} 张）</div>
      <Table :columns="nicColumns" :data-source="hardware.nics || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1350 }" />
      <div class="mb-2 mt-4 font-medium">网卡适配器（{{ hardware.network_adapters?.length ?? 0 }} 个）</div>
      <Table :columns="networkAdapterColumns" :data-source="hardware.network_adapters || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1650 }" />
      <div class="mb-2 mt-4 font-medium">网卡端口（{{ hardware.network_ports?.length ?? 0 }} 个）</div>
      <Table :columns="networkPortColumns" :data-source="hardware.network_ports || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1250 }" />
    </TabPane>

    <TabPane key="bmc" tab="iBMC / 网络">
      <Descriptions bordered :column="3" size="small">
        <DescriptionsItem label="iBMC 地址">{{ bmcConfig.host || '—' }}</DescriptionsItem>
        <DescriptionsItem label="IPv4 地址">{{ bmcConfig.ipv4_address || '—' }}</DescriptionsItem>
        <DescriptionsItem label="IPv6 地址">{{ bmcConfig.ipv6_address || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主机名">{{ bmcConfig.hostname || '—' }}</DescriptionsItem>
        <DescriptionsItem label="域名">{{ bmcConfig.domain_name || '—' }}</DescriptionsItem>
        <DescriptionsItem label="IP 模式">{{ bmcConfig.ip_mode || '—' }}</DescriptionsItem>
        <DescriptionsItem label="iBMC 型号">{{ bmcConfig.model || '—' }}</DescriptionsItem>
        <DescriptionsItem label="iBMC 固件">{{ bmcConfig.firmware || '—' }}</DescriptionsItem>
        <DescriptionsItem label="健康状态">{{ bmcConfig.health || '—' }}</DescriptionsItem>
        <DescriptionsItem label="管理账户">{{ bmcConfig.username || '—' }}</DescriptionsItem>
        <DescriptionsItem label="管理密码">{{ bmcConfig.password || '—' }}</DescriptionsItem>
        <DescriptionsItem label="设备时间">{{ bmcConfig.datetime || '—' }}</DescriptionsItem>
      </Descriptions>
      <div class="mb-2 mt-4 font-medium">iBMC 网络配置</div>
      <Table :columns="bmcNetworkColumns" :data-source="bmcNetworkRows" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1600 }" />
    </TabPane>

    <TabPane key="other" tab="其他">
      <OtherHardwareInfo :hardware="hardware" />
    </TabPane>

    <TabPane key="power-thermal" tab="电源 / 散热">
      <div class="mb-2 font-medium">电源（{{ hardware.power_supplies?.length ?? 0 }} 个）</div>
      <Table :columns="psuColumns" :data-source="hardware.power_supplies || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1350 }" />
      <div class="mb-2 mt-4 font-medium">风扇（{{ hardware.fans?.length ?? 0 }} 个）</div>
      <Table :columns="fanColumns" :data-source="hardware.fans || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 580 }" />
      <div class="mb-2 mt-4 font-medium">温度传感器（{{ hardware.temperatures?.length ?? 0 }} 个）</div>
      <Table :columns="temperatureColumns" :data-source="hardware.temperatures || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 560 }" />
      <div class="mb-2 mt-4 font-medium">主板（{{ hardware.motherboards?.length ?? 0 }} 块）</div>
      <Table :columns="motherboardColumns" :data-source="hardware.motherboards || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 940 }" />
      <div class="mb-2 mt-4 font-medium">板卡明细（{{ hardware.boards?.length ?? 0 }} 块）</div>
      <Table :columns="boardColumns" :data-source="hardware.boards || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1900 }" />
      <div class="mb-2 mt-4 font-medium">BBU / 备份电池（{{ hardware.bbus?.length ?? 0 }} 个）</div>
      <Table :columns="bbuColumns" :data-source="hardware.bbus || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1250 }" />
    </TabPane>

    <TabPane key="firmware" tab="固件 / 告警">
      <Table :columns="firmwareColumns" :data-source="hardware.firmware || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 780 }" />
      <Alert
        v-if="hardware.warnings?.length"
        class="mt-3"
        type="warning"
        message="采集告警"
        :description="hardware.warnings.join('；')"
        show-icon
      />
    </TabPane>
  </Tabs>
</template>
