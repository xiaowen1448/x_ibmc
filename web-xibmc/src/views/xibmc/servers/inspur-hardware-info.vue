<script setup lang="ts">
import OtherHardwareInfo from './other-hardware-info.vue';
import { computed } from 'vue';
import {
  Alert,
  Descriptions,
  DescriptionsItem,
  Empty,
  Table,
  TabPane,
  Tabs,
  Tag,
} from 'ant-design-vue';

const props = defineProps<{
  hardware: Record<string, any> | null;
  loading?: boolean;
}>();

const slots = computed(() => props.hardware?.slots ?? {});
const installedDimms = computed(
  () => props.hardware?.dimms?.filter((item: Record<string, any>) => item.capacity_gb) ?? [],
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

const bmcNetworkColumns = [
  { title: '网卡', dataIndex: 'name', width: 180 },
  { title: 'MAC地址', dataIndex: 'mac', width: 170 },
  { title: 'IPv4地址', dataIndex: 'ipv4', width: 140 },
  { title: '子网掩码', dataIndex: 'subnet', width: 130 },
  { title: '网关', dataIndex: 'gateway', width: 130 },
  { title: 'DNS', dataIndex: 'dns', width: 170 },
  { title: 'VLAN', dataIndex: 'vlan', width: 100 },
];

const psuColumns = [
  { title: '槽位', dataIndex: 'slot_number', width: 90 },
  { title: '厂商', dataIndex: 'manufacturer', width: 120 },
  { title: '类型', dataIndex: 'type', width: 140 },
  { title: '序列号', dataIndex: 'serial', width: 190 },
  { title: '固件', dataIndex: 'firmware', width: 160 },
  { title: '部件编码', dataIndex: 'part_number', width: 140 },
  { title: '额定功率(W)', dataIndex: 'capacity_w', width: 120 },
  { title: '输入模式', dataIndex: 'type', width: 100 },
  { title: '输入电压(V)', dataIndex: 'input_v', width: 120 },
  { title: '输出电压(V)', dataIndex: 'output_v', width: 120 },
  { title: '输入功率(W)', dataIndex: 'input_power_w', width: 120 },
  { title: '输出功率(W)', dataIndex: 'output_power_w', width: 120 },
];

const gpuColumns = [
  { title: '名称', dataIndex: 'name', width: 160 },
  { title: '厂商', dataIndex: 'manufacturer', width: 120 },
  { title: '型号', dataIndex: 'model', width: 190 },
  { title: '序列号', dataIndex: 'serial', width: 180 },
  { title: '槽位', dataIndex: 'slot_number', width: 90 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const memoryColumns = [
  { title: 'DIMM 槽位', dataIndex: 'name', width: 170 },
  { title: '安装状态', dataIndex: 'installed', width: 110 },
  { title: '容量', dataIndex: 'capacity_gb', width: 100 },
  { title: '类型', dataIndex: 'type', width: 100 },
  { title: 'Rank', dataIndex: 'rank', width: 100 },
  { title: '速率(MHz)', dataIndex: 'speed_mhz', width: 120 },
  { title: '制造商', dataIndex: 'manufacturer', width: 150 },
  { title: '部件号', dataIndex: 'part_number', width: 190 },
  { title: '序列号', dataIndex: 'serial', width: 170 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const cpuColumns = [
  { title: '处理器', dataIndex: 'name', width: 120 },
  { title: '型号', dataIndex: 'model', width: 280 },
  { title: '制造商', dataIndex: 'manufacturer', width: 120 },
  { title: '核心数', dataIndex: 'total_cores', width: 100 },
  { title: '线程数', dataIndex: 'total_threads', width: 100 },
  { title: '当前频率(MHz)', dataIndex: 'current_speed_mhz', width: 140 },
  { title: 'L1(KiB)', dataIndex: 'l1_cache_kib', width: 110 },
  { title: 'L2(KiB)', dataIndex: 'l2_cache_kib', width: 110 },
  { title: 'L3(KiB)', dataIndex: 'l3_cache_kib', width: 120 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const diskColumns = [
  { title: '硬盘', dataIndex: 'name', width: 160 },
  { title: '容量(GB)', dataIndex: 'capacity_gb', width: 120 },
  { title: '介质', dataIndex: 'media', width: 120 },
  { title: '协议', dataIndex: 'protocol', width: 120 },
  { title: '链路速率(Gb/s)', dataIndex: 'capable_speed_gbs', width: 130 },
  { title: '协商速率(Gb/s)', dataIndex: 'negotiated_speed_gbs', width: 130 },
  { title: 'NVMe介质错误', dataIndex: 'nvme_media_error_count', width: 130 },
  { title: '型号', dataIndex: 'model', width: 200 },
  { title: '序列号', dataIndex: 'serial', width: 190 },
  { title: '固件', dataIndex: 'firmware', width: 160 },
  { title: '健康', dataIndex: 'health', width: 100 },
  { title: '部件号', dataIndex: 'part_number', width: 150 },
  { title: '温度(°C)', dataIndex: 'temperature_celsius', width: 110 },
  { title: '寿命剩余(%)', dataIndex: 'life_left_percent', width: 130 },
  { title: '槽位', dataIndex: 'slot_number', width: 90 },
  { title: 'BDF', dataIndex: 'bdf', width: 150 },
];

const raidColumns = [
  { title: '名称', dataIndex: 'name', width: 190 },
  { title: '型号', dataIndex: 'model', width: 190 },
  { title: '设备型号', dataIndex: 'device_model', width: 160 },
  { title: '固件', dataIndex: 'firmware', width: 160 },
  { title: '序列号', dataIndex: 'serial', width: 180 },
  { title: '缓存(MiB)', dataIndex: 'cache_mib', width: 120 },
  { title: '支持RAID', dataIndex: 'supported_raid_levels', width: 220 },
  { title: 'SAS地址', dataIndex: 'sas_address', width: 180 },
  { title: '健康', dataIndex: 'health', width: 100 },
];

const pcieColumns = [
  { title: 'PCIe 设备', dataIndex: 'name', width: 210 },
  { title: '设备型号', dataIndex: 'model', width: 260 },
  { title: '制造商', dataIndex: 'manufacturer', width: 160 },
  { title: '链路速率(GT/s)', dataIndex: 'link_speed_gtps', width: 150 },
  { title: '链路宽度', dataIndex: 'lanes_in_use', width: 110 },
  { title: '状态', dataIndex: 'state', width: 110 },
];

const firmwareColumns = [
  { title: '固件名称', dataIndex: 'name', width: 260 },
  { title: '版本', dataIndex: 'version', width: 240 },
  { title: '健康', dataIndex: 'health', width: 110 },
];

function rowKey(record: Record<string, any>) {
  return record.name || record.id || JSON.stringify(record);
}

function text(value: any) {
  if (value === null || value === undefined || value === '') return '—';
  if (Array.isArray(value)) return value.join('、');
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}
</script>

<template>
  <div v-if="loading" class="py-16 text-center text-gray-500">正在读取浪潮 ISBMC 硬件信息…</div>
  <Empty v-else-if="!hardware" description="浪潮 ISBMC 未返回硬件信息" />
  <Tabs v-else>
    <TabPane key="overview" tab="浪潮整机信息">
      <Descriptions bordered :column="3" size="small">
        <DescriptionsItem label="产品型号">{{ hardware.model || '—' }}</DescriptionsItem>
        <DescriptionsItem label="产品序列号">{{ hardware.serial || '—' }}</DescriptionsItem>
        <DescriptionsItem label="资产标签">{{ hardware.asset_tag || '—' }}</DescriptionsItem>
        <DescriptionsItem label="制造商">{{ hardware.manufacturer || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主机名">{{ hardware.hostname || '—' }}</DescriptionsItem>
        <DescriptionsItem label="电源状态">{{ hardware.power_state || '—' }}</DescriptionsItem>
        <DescriptionsItem label="BMC 版本">{{ hardware.bmc_oem_version || hardware.bmc_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="BIOS 版本">{{ hardware.bios_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="CPLD 版本">{{ hardware.cpld_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="电源版本">{{ hardware.psu_version || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板型号">{{ hardware.mainboard_model || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板序列号">{{ hardware.mainboard_serial || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主板部件号">{{ hardware.mainboard_part_number || '—' }}</DescriptionsItem>
        <DescriptionsItem label="CPU 槽位">{{ slots.cpu ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="内存槽位">{{ slots.memory ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="硬盘槽位">{{ slots.disk ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="PCIe 槽位">{{ slots.pcie ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="电源槽位">{{ slots.psu ?? '—' }}</DescriptionsItem>
        <DescriptionsItem label="风扇槽位">{{ slots.fan ?? '—' }}</DescriptionsItem>
      </Descriptions>
    </TabPane>

    <TabPane key="memory" tab="内存">
      <div class="mb-3">
        <Tag color="blue">总容量 {{ hardware.memory?.total_gb ?? '—' }} GB</Tag>
        <Tag>已安装 {{ installedDimms.length }} 条</Tag>
        <Tag>空槽 {{ hardware.dimms?.length - installedDimms.length || 0 }} 条</Tag>
      </div>
      <Table :columns="memoryColumns" :data-source="hardware.dimms || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1300 }" />
    </TabPane>

    <TabPane key="cpu" tab="处理器">
      <Table :columns="cpuColumns" :data-source="hardware.processors || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1250 }" />
      <div class="mb-2 mt-4 font-medium">GPU（{{ hardware.gpus?.length ?? 0 }} 块）</div>
      <Table :columns="gpuColumns" :data-source="hardware.gpus || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 900 }" />
    </TabPane>

    <TabPane key="storage" tab="存储">
      <Alert
        v-if="!hardware.disks?.length"
        class="mb-3"
        type="warning"
        show-icon
        :message="`ISBMC 报告 ${slots.disk ?? '?'} 个硬盘槽位，但未返回 Redfish 硬盘成员`"
        description="可确认槽位数量，但无法仅凭槽位数判断每个槽位的硬盘型号、序列号或 NVMe/SAS 类型。"
      />
      <Table :columns="diskColumns" :data-source="hardware.disks || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1100 }" />
      <div class="mb-2 mt-4 font-medium">RAID 控制器（{{ hardware.raid_controllers?.length ?? 0 }} 张）</div>
      <Table :columns="raidColumns" :data-source="hardware.raid_controllers || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1500 }" />
      <div v-if="hardware.warnings?.length" class="mt-3 text-xs text-gray-500">
        <div v-for="warning in hardware.warnings" :key="warning">{{ text(warning) }}</div>
      </div>
    </TabPane>

    <TabPane key="pcie" tab="PCIe 设备">
      <Table :columns="pcieColumns" :data-source="hardware.pci_devices || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 950 }" />
    </TabPane>

    <TabPane key="power" tab="电源">
      <Table :columns="psuColumns" :data-source="hardware.power_supplies || []" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1500 }" />
    </TabPane>

    <TabPane key="bmc" tab="iBMC / 网络">
      <Descriptions bordered :column="3" size="small">
        <DescriptionsItem label="iBMC 地址">{{ bmcConfig.host || '—' }}</DescriptionsItem>
        <DescriptionsItem label="IPv4 地址">{{ bmcConfig.ipv4_address || '—' }}</DescriptionsItem>
        <DescriptionsItem label="IPv6 地址">{{ bmcConfig.ipv6_address || '—' }}</DescriptionsItem>
        <DescriptionsItem label="主机名">{{ bmcConfig.hostname || '—' }}</DescriptionsItem>
        <DescriptionsItem label="iBMC 固件">{{ bmcConfig.firmware || '—' }}</DescriptionsItem>
        <DescriptionsItem label="管理账户">{{ bmcConfig.username || '—' }}</DescriptionsItem>
        <DescriptionsItem label="管理密码">{{ bmcConfig.password || '—' }}</DescriptionsItem>
      </Descriptions>
      <div class="mb-2 mt-4 font-medium">iBMC 网络配置</div>
      <Table :columns="bmcNetworkColumns" :data-source="bmcNetworkRows" :row-key="rowKey" :pagination="false" size="small" :scroll="{ x: 1200 }" />
    </TabPane>

    <TabPane key="other" tab="其他">
      <OtherHardwareInfo :hardware="hardware" />
    </TabPane>

    <TabPane key="firmware" tab="固件">
      <Table :columns="firmwareColumns" :data-source="hardware.firmware || []" :row-key="rowKey" :pagination="false" size="small" />
    </TabPane>
  </Tabs>
</template>
