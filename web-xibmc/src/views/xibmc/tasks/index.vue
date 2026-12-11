<script setup lang="ts">
import { computed, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { usePolling } from '#/composables/usePolling';

import {
  Button,
  Card,
  Descriptions,
  DescriptionsItem,
  Drawer,
  Empty,
  Popconfirm,
  Select,
  Space,
  Tag,
  message,
} from 'ant-design-vue';

import { useVbenVxeGrid, type VxeGridProps } from '#/adapter/vxe-table';

import {
  deleteTaskApi,
  deleteTasksApi,
  getTaskApi,
  listBmcsApi,
  listTasksApi,
  startTaskApi,
  stopTaskApi,
  type BmcItem,
  type TaskItem,
} from '#/api';

import { confirmDialog } from '../shared/confirm';
import JsonPreview from '../shared/JsonPreview.vue';
import StatusTag from '../shared/StatusTag.vue';
import TaskCreateModal from './task-create-modal.vue';

defineOptions({ name: 'XibmcTasks' });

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
  opengauss_install: 'openGauss 安装',
};

const filters = [
  { label: '全部', value: '' },
  { label: '装机', value: 'provision' },
  { label: '配置 RAID', value: 'raid' },
  { label: '获取机器配置', value: 'collect' },
  { label: 'openGauss 安装', value: 'opengauss_install' },
  { label: 'PXE安装', value: 'pxe_install' },
];

const rows = ref<TaskItem[]>([]);
const loading = ref(false);
const kind = ref('');
const selected = ref<TaskItem[]>([]);
const detail = ref<TaskItem | null>(null);
const detailOpen = ref(false);
const createOpen = ref(false);
const bmcs = ref<BmcItem[]>([]);

const gridOptions: VxeGridProps<TaskItem> = {
  columns: [
    { type: 'checkbox', width: 44 },
    { field: 'created_at', title: '时间', minWidth: 170 },
    { field: 'kind', title: '类型', minWidth: 120, slots: { default: 'kind' } },
    { field: 'status', title: '状态', minWidth: 100, slots: { default: 'status' } },
    { field: 'progress', title: '进度', minWidth: 90, slots: { default: 'progress' } },
    {
      title: '操作',
      minWidth: 220,
      fixed: 'right' as const,
      slots: { default: 'action' },
    },
  ],
  keepSource: true,
  pagerConfig: { enabled: false },
  height: 'auto',
  checkboxConfig: { reserve: true },
};

const [Grid, gridApi] = useVbenVxeGrid<TaskItem>({ gridOptions });

const selectedIds = computed(() => selected.value.map((row) => row.id));

async function loadTasks() {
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

async function loadBmcs() {
  try {
    bmcs.value = await listBmcsApi();
  } catch {
    /* 忽略 */
  }
}

function onSelectionChange() {
  selected.value = (gridApi.grid?.getCheckboxRecords() ?? []) as TaskItem[];
}

async function doStart(task: TaskItem) {
  await startTaskApi(task.id);
  message.success('已启动');
  await loadTasks();
}

async function doStop(task: TaskItem) {
  await stopTaskApi(task.id);
  message.success('已停止');
  await loadTasks();
}

async function doDelete(task: TaskItem) {
  const ok = await confirmDialog({
    title: '删除任务',
    content: `确认删除任务 ${task.id}？`,
    danger: true,
  });
  if (!ok) return;
  await deleteTaskApi(task.id);
  message.success('已删除');
  await loadTasks();
}

async function doBatchDelete() {
  if (!selectedIds.value.length) {
    message.warning('请先勾选任务');
    return;
  }
  const ok = await confirmDialog({
    title: '批量删除',
    content: `确认删除已勾选的 ${selectedIds.value.length} 个任务？`,
    danger: true,
  });
  if (!ok) return;
  await deleteTasksApi(selectedIds.value);
  message.success('已删除');
  await loadTasks();
}

async function showDetail(task: TaskItem) {
  detailOpen.value = true;
  detail.value = null;
  try {
    detail.value = await getTaskApi(task.id);
  } catch {
    /* 拦截器已提示 */
  }
}

// 旧版 main.js：任务页 3s 轮询；打开详情抽屉时暂停，避免覆盖正在看的内容
usePolling(loadTasks, { interval: 3000, enabled: computed(() => !detailOpen.value) });

loadTasks();
loadBmcs();
</script>

<template>
  <Page
    description="任务执行状态跟踪：可启动 / 停止 / 删除任务，点击行或「详细」查看执行日志与逐台结果。"
    title="任务"
  >
    <template #extra>
      <Space wrap>
        <Button type="primary" @click="createOpen = true">新建任务</Button>
        <Popconfirm
          :disabled="!selectedIds.length"
          title="确认删除勾选的任务？"
          @confirm="doBatchDelete"
        >
          <Button :disabled="!selectedIds.length" danger>批量删除</Button>
        </Popconfirm>
        <Button :loading="loading" @click="loadTasks">刷新</Button>
      </Space>
    </template>

    <Card size="small" title="任务列表">
      <template #extra>
        <Select
          v-model:value="kind"
          class="!w-40"
          :options="filters"
          size="small"
          @change="loadTasks"
        />
      </template>
      <Grid
        @checkbox-change="onSelectionChange"
        @checkbox-all="onSelectionChange"
        @cell-click="({ row }: { row: TaskItem }) => showDetail(row)"
      >
        <template #kind="{ row }">
          <Tag>{{ KIND_LABELS[row.kind] ?? row.kind }}</Tag>
        </template>
        <template #status="{ row }">
          <StatusTag :status="row.status" />
        </template>
        <template #progress="{ row }">
          {{ row.progress ?? 0 }}%
        </template>
        <template #action="{ row }">
          <Space :size="4">
            <Button
              size="small"
              type="link"
              :disabled="row.status === 'running' || row.status === 'pending'"
              @click="doStart(row)"
            >
              启动
            </Button>
            <Button
              size="small"
              type="link"
              danger
              :disabled="row.status !== 'running'"
              @click="doStop(row)"
            >
              停止
            </Button>
            <Button size="small" type="link" danger @click="doDelete(row)">删除</Button>
            <Button size="small" type="link" @click="showDetail(row)">详细</Button>
          </Space>
        </template>
      </Grid>
    </Card>

    <Drawer
      v-model:open="detailOpen"
      :title="detail ? `任务 ${detail.id}` : '任务详情'"
      placement="right"
      width="680px"
    >
      <div v-if="!detail" class="py-10">
        <Empty description="加载中…" />
      </div>
      <div v-else class="flex flex-col gap-4">
        <Descriptions bordered :column="2" size="small">
          <DescriptionsItem label="ID">{{ detail.id }}</DescriptionsItem>
          <DescriptionsItem label="类型">{{ KIND_LABELS[detail.kind] ?? detail.kind }}</DescriptionsItem>
          <DescriptionsItem label="状态">
            <StatusTag :status="detail.status" />
          </DescriptionsItem>
          <DescriptionsItem label="进度">{{ detail.progress ?? 0 }}%</DescriptionsItem>
          <DescriptionsItem label="目标">{{ (detail.targets ?? []).join('、') || '—' }}</DescriptionsItem>
          <DescriptionsItem label="消息">{{ detail.message || '—' }}</DescriptionsItem>
          <DescriptionsItem label="创建时间">{{ detail.created_at }}</DescriptionsItem>
          <DescriptionsItem label="更新时间">{{ detail.updated_at }}</DescriptionsItem>
        </Descriptions>

        <JsonPreview :data="detail.params" title="任务参数" />
        <JsonPreview :data="detail.result" title="执行结果" />

        <Card
          v-if="detail.result?.pxe"
          size="small"
          title="PXE 引导配置"
        >
          <Descriptions bordered :column="1" size="small">
            <DescriptionsItem label="ISO">{{ detail.result.pxe.iso || '—' }}</DescriptionsItem>
            <DescriptionsItem label="ISO URL">{{ detail.result.pxe.iso_url || '—' }}</DescriptionsItem>
            <DescriptionsItem label="配置文件">{{ detail.result.pxe.config_path || '—' }}</DescriptionsItem>
            <DescriptionsItem label="媒体基址">{{ detail.result.pxe.media_base_url || '—' }}</DescriptionsItem>
          </Descriptions>
          <JsonPreview :data="detail.result.pxe.pxe_content" title="引导配置内容" />
        </Card>

        <JsonPreview
          v-if="detail.result?.per_bmc"
          :data="detail.result.per_bmc"
          title="逐台结果"
        />
      </div>
    </Drawer>

    <TaskCreateModal v-model:open="createOpen" :bmcs="bmcs" @created="loadTasks" />
  </Page>
</template>
