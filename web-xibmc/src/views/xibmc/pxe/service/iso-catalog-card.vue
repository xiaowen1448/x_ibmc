<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Button, Card, Empty, Space, Table } from 'ant-design-vue';

import { getPxeLocalConfigApi, listIsosApi, type PxeIsoItem } from '#/api';

import CopyText from '../../shared/CopyText.vue';
import StatusTag from '../../shared/StatusTag.vue';

defineOptions({ name: 'XibmcIsoCatalogCard' });

const items = ref<PxeIsoItem[]>([]);
const mediaBase = ref('');
const loading = ref(false);

const columns = [
  { title: 'ISO 文件名', dataIndex: 'filename', width: 360 },
  { title: '系统', dataIndex: 'os_family', width: 120 },
  { title: '版本', dataIndex: 'version', width: 100 },
  { title: '架构', dataIndex: 'arch', width: 100 },
  { title: '体积', dataIndex: 'size_bytes', width: 100 },
  { title: '状态', dataIndex: 'status', width: 100 },
  { title: '完整 ISO 挂载地址', dataIndex: 'url', width: 420, ellipsis: true },
];

function isoUrl(filename: string) {
  return `${mediaBase.value.replace(/\/$/, '')}/media/iso/${encodeURIComponent(filename)}`;
}

function humanSize(bytes?: number) {
  if (!bytes) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}

async function load() {
  loading.value = true;
  try {
    const [res, config] = await Promise.all([listIsosApi(), getPxeLocalConfigApi()]);
    items.value = res.items ?? res.isos ?? [];
    mediaBase.value = config.media_base_url ?? '';
  } finally {
    loading.value = false;
  }
}

onMounted(load);
</script>

<template>
  <Card size="small" title="ISO 网络挂载清单">
    <template #extra>
      <Space wrap>
        <span class="text-xs text-gray-400">不解包，直接通过 HTTP 挂载完整 ISO</span>
        <Button :loading="loading" size="small" @click="load">刷新</Button>
      </Space>
    </template>
    <Table
      :columns="columns"
      :data-source="items"
      :loading="loading"
      :pagination="{ pageSize: 10, showSizeChanger: true }"
      row-key="id"
      size="small"
      :scroll="{ x: 1300 }"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'size_bytes'">
          {{ humanSize(record.size_bytes) }}
        </template>
        <template v-else-if="column.dataIndex === 'status'">
          <StatusTag :status="record.status" />
        </template>
        <template v-else-if="column.dataIndex === 'url'">
          <CopyText :text="isoUrl(record.filename)" />
        </template>
      </template>
    </Table>
    <Empty v-if="!items.length" description="暂无 ISO，请先在镜像库导入" />
  </Card>
</template>
