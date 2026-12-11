<script setup lang="ts">
import { computed, ref } from 'vue';
import { Empty, Table } from 'ant-design-vue';

defineOptions({ name: 'OtherHardwareInfo' });

const props = defineProps<{
  hardware: Record<string, any> | null;
}>();

const categories = [
  { key: 'bbu', label: 'BBU模块', words: ['bbu', 'battery'] },
  { key: 'cpu', label: '处理器板', words: ['cpuboard', 'processorboard', 'cpu'] },
  { key: 'disk', label: '硬盘背板', words: ['diskbackplane', 'diskbp', 'hddbackplane'] },
  { key: 'expansion', label: '扩展板', words: ['expandboard', 'expansionboard', 'expboard'] },
  { key: 'fan', label: '风扇背板', words: ['fanbackplane', 'fanboard'] },
  { key: 'io', label: 'IO板', words: ['ioboard'] },
  { key: 'm2', label: 'M.2转接卡', words: ['m2', 'm.2'] },
  { key: 'ocp', label: 'OCP卡', words: ['ocp'] },
  { key: 'pcie', label: 'PCIe卡', words: ['pcie', 'pci'] },
  { key: 'riser', label: 'Riser卡', words: ['riser'] },
  { key: 'raid', label: 'RAID卡', words: ['raid', 'sas3908', 'megaraid'] },
  { key: 'security', label: '安全模块', words: ['security', 'tpm'] },
  { key: 'nic', label: '网卡', words: ['niccard', 'networkadapter', 'nic'] },
  { key: 'mainboard', label: '主板', words: ['mainboard'] },
];

function categoryKeys(record: Record<string, any>) {
  if (String(record.device_type || '').toLowerCase() === 'bbu') return ['bbu'];
  const text = [
    record.device_type,
    record.description,
    record.device_model,
    record.name,
    record.model,
  ].join(' ').toLowerCase();
  const matched = categories
    .filter((category) => category.words.some((word) => text.includes(word)))
    .map((category) => category.key);
  return matched.length ? matched : ['other'];
}

const devices = computed(() => {
  const result: Record<string, any>[] = [];
  const seen = new Set<string>();
  const boardModels = new Set<string>();
  const boardSerials = new Set<string>();
  const sources = [
    props.hardware?.boards || [],
    props.hardware?.network_adapters || [],
    props.hardware?.pci_devices || [],
    (props.hardware?.bbus || []).map((item: Record<string, any>) => ({
      ...item,
      device_type: item.device_type || 'BBU',
    })),
  ];
  for (const [sourceIndex, source] of sources.entries()) {
    for (const record of source) {
      const identities = [record.path, record.id, record.serial].filter(Boolean);
      const duplicate = identities.length
        ? identities.some((identity) => seen.has(identity))
        : seen.has(record.name);
      const duplicateBoard = sourceIndex > 0 && (
        (record.model && boardModels.has(record.model))
        || (record.serial && boardSerials.has(record.serial))
      );
      const duplicateCpuBoard = sourceIndex === 0
        && String(record.device_type || '').toLowerCase() === 'cpuboard'
        && record.model && boardModels.has(record.model);
      if (duplicate || duplicateBoard || duplicateCpuBoard) continue;
      for (const identity of identities.length ? identities : [record.name]) seen.add(identity);
      if (sourceIndex === 0) {
        if (record.model) boardModels.add(record.model);
        if (record.serial) boardSerials.add(record.serial);
      }
      result.push({
        ...record,
        display_name: record.product_name || record.model || record.board_name || record.controller_name || record.name,
        display_state: record.state === 'Absent' ? '不在位' : record.state,
        categoryKeys: categoryKeys(record),
      });
    }
  }
  return result;
});

const selected = ref('all');
const slotKeys: Record<string, string> = {
  bbu: 'bbu', cpu: 'cpu', disk: 'disk', fan: 'fan',
  pcie: 'pcie', riser: 'riser', mainboard: 'mainboard',
};

function countLabel(key: string, count: number) {
  const slotKey = slotKeys[key];
  const total = slotKey ? props.hardware?.slots?.[slotKey] : undefined;
  return total ? `${count}/${total}` : `${count}`;
}

const menu = computed(() => [
  { key: 'all', label: '全部', count: `${devices.value.length}` },
  ...categories.map(({ key, label }) => ({
    key,
    label,
    count: countLabel(
      key,
      devices.value.filter((device) => device.categoryKeys.includes(key)).length,
    ),
  })),
  {
    key: 'other',
    label: '其他',
    count: `${devices.value.filter((device) => device.categoryKeys.includes('other')).length}`,
  },
]);

const filtered = computed(() =>
  selected.value === 'all'
    ? devices.value
    : devices.value.filter((device) => device.categoryKeys.includes(selected.value)),
);

const column = (title: string, dataIndex: string, width = 130) => ({
  title,
  dataIndex,
  width,
  fixed: dataIndex === 'display_name' ? ('left' as const) : undefined,
});

const extraColumns = [
  column('型号', 'model', 200),
  column('板名', 'board_name', 160),
  column('描述', 'description', 220),
  column('产品名称', 'product_name', 180),
  column('板卡型号', 'card_model', 170),
  column('芯片厂商', 'chip_manufacturer', 140),
  column('芯片型号', 'chip_model', 170),
  column('固件版本', 'firmware', 150),
  column('制造时间', 'manufacture_date', 190),
  column('资源归属', 'associated_resource'),
  column('槽位', 'slot_number', 100),
  column('物理槽位', 'position_id', 120),
  column('设备定位', 'device_locator'),
  column('物理位置', 'location'),
  column('总线', 'bus', 150),
  column('当前链路', 'lanes_in_use', 110),
  column('最大链路', 'max_lanes', 110),
  column('链路宽度', 'link_width', 110),
  column('链路速率', 'link_speed', 110),
  column('BDF', 'root_bdf', 150),
  column('BOM编码', 'bom_number', 150),
  column('资产标签', 'asset_tag', 130),
  column('控制器名称', 'controller_name', 180),
  column('控制器型号', 'controller_model', 160),
  column('M.2设备1', 'm2_device1_presence', 120),
  column('M.2设备2', 'm2_device2_presence', 120),
  column('Retimer版本', 'retrier_version', 130),
  column('支持RAID', 'supported_raid_levels', 180),
  column('PCH', 'pch_model', 160),
  column('状态', 'state', 110),
  column('健康', 'health', 100),
];

const commonColumns = [
  column('名称', 'display_name', 190),
  column('位置', 'position', 150),
  column('厂商', 'manufacturer'),
  column('编号', 'card_no', 90),
  column('类型', 'device_model', 170),
  column('PCB版本', 'pcb_version', 100),
  column('CPLD版本', 'cpld_version', 120),
  column('部件编码', 'part_number', 150),
  column('序列号', 'serial', 190),
  column('单板ID', 'board_id', 120),
  column('组件UID', 'component_unique_id', 170),
  column('资源归属', 'associated_resource'),
];

const columnSets: Record<string, ReturnType<typeof column>[]> = {
  bbu: [
    column('名称', 'display_name', 190), column('状态', 'display_state'),
    column('型号', 'model'), column('厂商', 'manufacturer'),
    column('序列号', 'serial', 180), column('部件编码', 'part_number', 150),
    column('固件版本', 'firmware', 150), column('容量', 'capacity'),
    column('健康', 'health', 100),
    column('产品名称', 'product_name', 180),
    column('描述/类型', 'description', 180),
    column('剩余容量', 'remaining_capacity', 130),
    column('电压', 'voltage', 110),
    column('温度(°C)', 'temperature_celsius', 120),
    column('充电状态', 'charge_state', 120),
    column('资源归属', 'associated_resource', 130),
  ],
  cpu: [
    column('名称', 'display_name', 190), column('厂商', 'manufacturer'),
    column('槽位', 'slot_number', 100), column('类型', 'device_model', 170),
    column('PCB版本', 'pcb_version', 100), column('CPLD版本', 'cpld_version', 120),
    column('单板ID', 'board_id', 120), column('组件UID', 'component_unique_id', 170),
    column('功率(W)', 'power_watts', 110), ...extraColumns,
  ],
  disk: [
    column('名称', 'display_name', 190), column('位置', 'position', 150),
    column('厂商', 'manufacturer'), column('编号', 'card_no', 90),
    column('类型', 'device_model', 240), column('PCB版本', 'pcb_version', 100),
    column('CPLD版本', 'cpld_version', 120), column('单板ID', 'board_id', 120),
    column('组件UID', 'component_unique_id', 170), column('部件编码', 'part_number', 150),
    column('序列号', 'serial', 190), ...extraColumns,
  ],
  expansion: [
    column('名称', 'display_name', 190), column('单板ID', 'board_id', 120),
    column('组件UID', 'component_unique_id', 170), column('CPLD版本', 'cpld_version', 120),
    column('编号', 'card_no', 90), column('描述', 'description', 200),
    column('位置', 'position', 150), column('厂商', 'manufacturer'),
    column('PCB版本', 'pcb_version', 100), column('部件编码', 'part_number', 150),
    column('序列号', 'serial', 190), ...extraColumns,
  ],
  io: [
    column('名称', 'display_name', 190), column('位置', 'position', 150),
    column('厂商', 'manufacturer'), column('类型', 'device_model', 170),
    column('固件版本', 'firmware', 150), column('PCB版本', 'pcb_version', 100),
    column('CPLD版本', 'cpld_version', 120), column('单板ID', 'board_id', 120),
    column('功率(W)', 'power_watts', 110), column('部件编码', 'part_number', 150),
    column('序列号', 'serial', 190), ...extraColumns,
  ],
};

for (const key of ['fan', 'm2', 'ocp', 'pcie', 'riser', 'raid', 'security', 'nic', 'mainboard', 'other']) {
  columnSets[key] = [...commonColumns, ...extraColumns];
}

columnSets.pcie = [
  column('描述', 'description', 180),
  column('位置', 'position', 140),
  column('厂商', 'manufacturer', 150),
  column('槽位', 'slot_number', 90),
  column('制造商ID', 'manufacturer_id', 130),
  column('设备ID', 'device_id', 110),
  column('部件编码', 'part_number', 140),
  column('子厂商ID', 'subsystem_vendor_id', 120),
  column('子设备ID', 'subsystem_device_id', 120),
  column('资源归属', 'associated_resource', 130),
  column('序列号', 'serial', 190),
  column('固件版本', 'firmware', 140),
  column('芯片型号', 'chip_model', 170),
  ...extraColumns,
];

function uniqueColumns(items: ReturnType<typeof column>[]) {
  return items.filter(
    (item, index) => items.findIndex((candidate) => candidate.dataIndex === item.dataIndex) === index,
  );
}

for (const key of Object.keys(columnSets)) columnSets[key] = uniqueColumns(columnSets[key] || []);

const allColumns = uniqueColumns([...commonColumns, ...extraColumns]);

const columns = computed(() => (
  selected.value === 'all' ? allColumns : columnSets[selected.value] || allColumns
));

function rowKey(record: Record<string, any>) {
  return record.path || record.serial || record.id || record.name;
}
</script>

<template>
  <div class="flex min-h-80 gap-4">
    <div class="w-40 shrink-0 border-r pr-3">
      <button
        v-for="item in menu"
        :key="item.key"
        type="button"
        class="mb-1 w-full rounded px-3 py-2 text-left text-sm"
        :class="selected === item.key ? 'bg-blue-50 text-blue-600' : 'hover:bg-gray-50'"
        @click="selected = item.key"
      >
        {{ item.label }} ({{ item.count }})
      </button>
    </div>
    <div class="min-w-0 flex-1">
      <Table
        v-if="filtered.length"
        :columns="columns"
        :data-source="filtered"
        :row-key="rowKey"
        :pagination="false"
        size="small"
        :scroll="{ x: 2450 }"
      >
        <template #expandedRowRender="{ record }">
          <pre class="max-w-3xl overflow-auto rounded bg-gray-50 p-3 text-xs">{{ JSON.stringify(record.raw || record, null, 2) }}</pre>
        </template>
      </Table>
      <Empty v-else description="该分类暂无设备信息" />
    </div>
  </div>
</template>
