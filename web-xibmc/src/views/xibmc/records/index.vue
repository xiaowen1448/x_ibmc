<script setup lang="ts">
import { computed, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Button, Card, Descriptions, DescriptionsItem, Drawer, Empty, Select, Space, Tag, message } from 'ant-design-vue';

import { usePolling } from '#/composables/usePolling';

import { useVbenVxeGrid, type VxeGridProps } from '#/adapter/vxe-table';

import { getTaskApi, listTasksApi, type TaskItem } from '#/api';

import JsonPreview from '../shared/JsonPreview.vue';
import StatusTag from '../shared/StatusTag.vue';

defineOptions({ name: 'XibmcRecords' });

const KIND_LABELS: Record<string, string> = {
  provision: '装机',
  raid: '配置 RAID',
  collect: '获取机器配置',
  pxe_install: 'PXE安装',
  power: '电源',
  boot: '启动项',
  media: '虚拟媒体',
  bios: 'BIOS',
  firmware: '固件',
  three_stage_install: '三阶段安装',
  pxe_provision: 'PXE 装机',
};

const kindOptions = [
  { label: '全部类型', value: '' },
  ...Object.entries(KIND_LABELS).map(([value, label]) => ({ label, value })),
];

const rows = ref<TaskItem[]>([]);
const loading = ref(false);
const kind = ref('');
const detail = ref<TaskItem | null>(null);
const detailOpen = ref(false);

const gridOptions: VxeGridProps<TaskItem> = {
  columns: [
    { field: 'created_at', title: '时间', minWidth: 170 },
    { field: 'kind', title: '类型', minWidth: 120, slots: { default: 'kind' } },
    { field: 'status', title: '状态', minWidth: 100, slots: { default: 'status' } },
    { field: 'progress', title: '进度', minWidth: 90, slots: { default: 'progress' } },
  ],
  keepSource: true,
  pagerConfig: { enabled: false },
  height: 'auto',
};

const [Grid, gridApi] = useVbenVxeGrid<TaskItem>({ gridOptions });

async function loadRecords() {
  loading.value = true;
  try {
    const list = await listTasksApi({ limit: 100, kind: kind.value || undefined });
    rows.value = list;
    gridApi.grid?.loadData(list);
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

async function showDetail(row: TaskItem) {
  detailOpen.value = true;
  detail.value = null;
  try {
    detail.value = await getTaskApi(row.id);
  } catch {
    message.error('读取任务详情失败');
  }
}

// 旧版 main.js：记录页 3s 轮询
usePolling(loadRecords, {
  interval: 3000,
  enabled: computed(() => !detailOpen.value),
});

loadRecords();
</script>

<template>
  <Page
    description="历史任务记录，按类型筛选；点击行查看执行日志与逐台结果。"
    title="记录"
  >
    <template #extra>
      <Space wrap>
        <Button :loading="loading" @click="loadRecords">刷新</Button>
      </Space>
    </template>

    <Card size="small" title="任务记录">
      <template #extra>
        <Select
          v-model:value="kind"
          class="!w-44"
          :options="kindOptions"
          size="small"
          @change="loadRecords"
        />
      </template>
      <Grid @cell-click="({ row }: { row: TaskItem }) => showDetail(row)">
        <template #kind="{ row }">
          <Tag>{{ KIND_LABELS[row.kind] ?? row.kind }}</Tag>
        </template>
        <template #status="{ row }">
          <StatusTag :status="row.status" />
        </template>
        <template #progress="{ row }">{{ row.progress ?? 0 }}%</template>
      </Grid>
    </Card>

    <Drawer
      v-model:open="detailOpen"
      :title="detail ? `记录 ${detail.id}` : '记录详情'"
      placement="right"
      width="680px"
    >
      <div v-if="!detail" class="py-10">
        <Empty description="加载中…" />
      </div>
      <div v-else class="flex flex-col gap-4">
        <Descriptions bordered :column="2" size="small">
          <DescriptionsItem label="ID">{{ detail.id }}</DescriptionsItem>
          <DescriptionsItem label="类型">
            {{ KIND_LABELS[detail.kind] ?? detail.kind }}
          </DescriptionsItem>
          <DescriptionsItem label="状态">
            <StatusTag :status="detail.status" />
          </DescriptionsItem>
          <DescriptionsItem label="进度">{{ detail.progress ?? 0 }}%</DescriptionsItem>
          <DescriptionsItem label="目标">
            {{ (detail.targets ?? []).join('、') || '—' }}
          </DescriptionsItem>
          <DescriptionsItem label="消息">{{ detail.message || '—' }}</DescriptionsItem>
          <DescriptionsItem label="创建时间">{{ detail.created_at }}</DescriptionsItem>
          <DescriptionsItem label="更新时间">{{ detail.updated_at }}</DescriptionsItem>
        </Descriptions>
        <JsonPreview :data="detail.params" title="参数" />
        <JsonPreview :data="detail.result" title="执行结果" />
      </div>
    </Drawer>
  </Page>
</template>
