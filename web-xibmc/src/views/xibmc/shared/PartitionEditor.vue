<script setup lang="ts">
import { ref } from 'vue';

import { Button, Checkbox, Input, InputNumber, Select, Table, message } from 'ant-design-vue';

/**
 * 分区定义编辑器（装机方案用）。
 * 与旧版「PXE 服务 → 安装镜像方案」里的分区定义等价，抽出来供配置页复用。
 */

export interface PartitionRow {
  key: number;
  mount: string;
  size_mb: number;
  fstype: string;
  kind: 'part' | 'logvol' | 'raid' | 'btrfs';
  extra: string;
}

export interface PartitionModel {
  auto: boolean;
  disk: string;
  wipe: boolean;
  partitions: PartitionRow[];
}

const model = defineModel<PartitionModel>({ required: true });

const FS_OPTIONS = ['xfs', 'ext4', 'ext3', 'swap', 'btrfs', 'vfat', 'efi'];
const KIND_OPTIONS = [
  { label: '标准分区', value: 'part' },
  { label: 'LVM 逻辑卷', value: 'logvol' },
  { label: 'RAID 成员', value: 'raid' },
  { label: 'btrfs 子卷', value: 'btrfs' },
];

const partColumns = [
  { dataIndex: 'mount', title: '挂载点', width: 150 },
  { dataIndex: 'size_mb', title: '容量(MB)', width: 130 },
  { dataIndex: 'fstype', title: '文件系统', width: 130 },
  { dataIndex: 'kind', title: '类型', width: 150 },
  { dataIndex: 'extra', title: '卷组 / RAID 级别', width: 170 },
  { dataIndex: 'actions', title: '', width: 70, fixed: 'right' as const },
];

const seq = ref(0);

function nextKey(): number {
  seq.value += 1;
  return seq.value;
}

function addPart() {
  model.value.partitions.push({
    key: nextKey(),
    mount: '',
    size_mb: 0,
    fstype: 'xfs',
    kind: 'part',
    extra: '',
  });
}

function removePart(key: number) {
  model.value.partitions = model.value.partitions.filter((r) => r.key !== key);
}

/** 默认分区：/boot + swap + 根分区占满剩余 */
function applyDefault() {
  model.value.partitions = [
    { key: nextKey(), mount: '/boot', size_mb: 1024, fstype: 'xfs', kind: 'part', extra: '' },
    { key: nextKey(), mount: 'swap', size_mb: 4096, fstype: 'swap', kind: 'part', extra: '' },
    { key: nextKey(), mount: '/', size_mb: 0, fstype: 'xfs', kind: 'part', extra: '' },
  ];
  message.info('已填入默认分区，可按需修改');
}

/** 收集成后端 partition.validate 认的结构化分区表 */
function collect(): Record<string, any> {
  if (model.value.auto) return { method: 'automatic' };
  return {
    method: 'structured',
    disks: [(model.value.disk || 'sda').trim()],
    wipe: model.value.wipe,
    partitions: model.value.partitions
      .filter((r) => r.mount.trim())
      .map((r) => {
        const out: Record<string, any> = {
          mount: r.mount.trim(),
          size_mb: Number(r.size_mb) || 0,
          fstype: r.fstype,
          kind: r.kind,
        };
        if (r.kind === 'logvol') out.vg = r.extra || 'vg0';
        if (r.kind === 'raid') out.raid_level = r.extra || 'raid1';
        return out;
      }),
  };
}

/** 把后端存的结构化分区表灌回编辑器 */
function load(plan: Record<string, any> | null) {
  const structured = Boolean(plan?.partitions?.length);
  model.value.auto = !structured;
  model.value.disk = plan?.disks?.[0] ?? 'sda';
  model.value.wipe = plan?.wipe !== false;
  model.value.partitions = structured
    ? (plan?.partitions ?? []).map((p: any) => ({
        key: nextKey(),
        mount: p.mount ?? '',
        size_mb: p.size_mb ?? 0,
        fstype: p.fstype ?? 'xfs',
        kind: (p.kind ?? 'part') as PartitionRow['kind'],
        extra: p.vg ?? p.raid_level ?? '',
      }))
    : [];
}

defineExpose({ collect, load });
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-4">
      <Checkbox v-model:checked="model.auto">自动分区</Checkbox>
      <span v-if="!model.auto" class="flex items-center gap-1 text-xs text-gray-500">
        磁盘
        <Input v-model:value="model.disk" class="!w-24" size="small" />
      </span>
      <Checkbox v-if="!model.auto" v-model:checked="model.wipe">清空旧分区表</Checkbox>
      <Button v-if="!model.auto" size="small" @click="addPart">新增分区</Button>
      <Button v-if="!model.auto" size="small" type="link" @click="applyDefault">填入默认分区</Button>
    </div>

    <Table
      v-if="!model.auto"
      :columns="partColumns"
      :data-source="model.partitions"
      :pagination="{ pageSize: 10, size: 'small', hideOnSinglePage: true }"
      row-key="key"
      size="small"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'mount'">
          <Input v-model:value="record.mount" size="small" />
        </template>
        <template v-else-if="column.dataIndex === 'size_mb'">
          <InputNumber
            v-model:value="record.size_mb"
            :min="0"
            class="!w-full"
            size="small"
          />
        </template>
        <template v-else-if="column.dataIndex === 'fstype'">
          <Select
            v-model:value="record.fstype"
            :options="FS_OPTIONS.map((v) => ({ label: v, value: v }))"
            class="!w-full"
            size="small"
          />
        </template>
        <template v-else-if="column.dataIndex === 'kind'">
          <Select
            v-model:value="record.kind"
            :options="KIND_OPTIONS"
            class="!w-full"
            size="small"
          />
        </template>
        <template v-else-if="column.dataIndex === 'extra'">
          <Input
            v-model:value="record.extra"
            :disabled="record.kind === 'part' || record.kind === 'btrfs'"
            :placeholder="record.kind === 'logvol' ? 'vg0' : record.kind === 'raid' ? 'raid1' : '—'"
            size="small"
          />
        </template>
        <template v-else-if="column.dataIndex === 'actions'">
          <Button danger size="small" type="link" @click="removePart(record.key)">删除</Button>
        </template>
      </template>
    </Table>
  </div>
</template>
