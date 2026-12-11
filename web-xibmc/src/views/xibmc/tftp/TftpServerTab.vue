<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import {
  Button,
  Card,
  Checkbox,
  Empty,
  Input,
  InputNumber,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  deleteTftpFileApi,
  getTftpConfigApi,
  getTftpStatusApi,
  listLocalNicsApi,
  listTftpFilesApi,
  listTftpLogsApi,
  listTftpTransfersApi,
  restartTftpApi,
  saveTftpConfigApi,
  startTftpApi,
  stopTftpApi,
  uploadTftpFileApi,
  type TftpConfig,
} from '#/api';
import { usePolling } from '#/composables/usePolling';

import { confirmDialog } from '../shared/confirm';
import ServiceLog from './ServiceLog.vue';
import ServiceToolbar from './ServiceToolbar.vue';

const status = ref<any>(null);
const config = ref<TftpConfig | null>(null);
const nics = ref<any[]>([]);
const files = ref<any[]>([]);
const transfers = ref<any[]>([]);
const logs = ref<any[]>([]);
const loading = ref(false);
const saving = ref(false);

const running = computed(() => Boolean(status.value?.running));
const nicOptions = computed(() =>
  nics.value.map((nic) => ({ label: `${nic.name} · ${nic.ip} · ${nic.cidr}`, value: nic.ip })),
);

const fileColumns = [
  { title: '文件名', dataIndex: 'name' },
  { title: '大小', dataIndex: 'size', width: 110 },
  { title: '操作', dataIndex: 'actions', width: 90 },
];
const transferColumns = [
  { title: '文件', dataIndex: 'file', width: 220 },
  { title: '客户端', dataIndex: 'client', width: 130 },
  { title: '方向', dataIndex: 'direction', width: 90 },
  { title: '字节', dataIndex: 'bytes', width: 100 },
  { title: '结果', dataIndex: 'ok', width: 90 },
];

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

async function loadStatus() {
  const [statusRes, transferRes, logRes] = await Promise.all([
    getTftpStatusApi(),
    listTftpTransfersApi(),
    listTftpLogsApi(200),
  ]);
  status.value = statusRes;
  transfers.value = transferRes;
  logs.value = logRes;
}

async function loadFiles() {
  files.value = await listTftpFilesApi();
}

async function loadAll() {
  loading.value = true;
  try {
    const [configRes] = await Promise.all([getTftpConfigApi(), loadStatus(), loadFiles()]);
    config.value = configRes;
  } finally {
    loading.value = false;
  }
}

async function act(action: () => Promise<any>) {
  loading.value = true;
  try {
    const res = await action();
    message.success(res.message || '操作成功');
    await loadAll();
  } finally {
    loading.value = false;
  }
}

async function save() {
  if (!config.value) return;
  saving.value = true;
  try {
    const res = await saveTftpConfigApi(config.value);
    message.success(res.needs_restart ? '配置已保存，重启后生效' : '配置已保存');
    await loadAll();
  } finally {
    saving.value = false;
  }
}

async function upload(file: File) {
  await uploadTftpFileApi(file);
  message.success('文件已上传');
  await loadFiles();
}

async function remove(path: string) {
  const ok = await confirmDialog({ title: '删除文件', content: `确认删除 ${path}？`, danger: true });
  if (!ok) return;
  await deleteTftpFileApi(path);
  message.success('已删除');
  await loadFiles();
}

usePolling(loadStatus, { interval: 3000, enabled: running });

onMounted(async () => {
  const nicRes = await listLocalNicsApi();
  nics.value = nicRes.nics ?? [];
  await loadAll();
});
</script>

<template>
  <div class="flex flex-col gap-4">
    <Card size="small">
      <ServiceToolbar :loading="loading" :running="running" @refresh="loadAll" @restart="act(restartTftpApi)" @start="act(startTftpApi)" @stop="act(stopTftpApi)">
        <template #summary>
          <span class="text-xs text-gray-500">请求 {{ status?.stats?.requests ?? 0 }} · 成功 {{ status?.stats?.ok ?? 0 }} · 流量 {{ humanSize(status?.stats?.bytes) }}</span>
        </template>
      </ServiceToolbar>
      <div v-if="status?.error" class="mt-2 text-xs text-red-500">{{ status.error }}</div>
    </Card>

    <Card v-if="config" size="small" title="TFTP 服务器配置">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">监听网卡</span>
          <Select v-model:value="config.bind_ip" :options="nicOptions" show-search />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">TFTP 端口</span>
          <InputNumber v-model:value="config.port" :min="1" :max="65535" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">根目录</span>
          <Input v-model:value="config.root" placeholder="D:/tftp" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">超时（秒）</span>
          <InputNumber v-model:value="config.timeout" :min="0.2" :max="60" :step="0.5" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">最大重传次数</span>
          <InputNumber v-model:value="config.max_retries" :min="1" :max="20" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">本地端口池</span>
          <Space>
            <InputNumber v-model:value="config.port_range_start" :min="0" :max="65535" placeholder="起始" size="small" />
            <span>-</span>
            <InputNumber v-model:value="config.port_range_end" :min="0" :max="65535" placeholder="结束" size="small" />
          </Space>
        </div>
      </div>
      <div class="mt-4 flex flex-wrap items-center gap-4">
        <Checkbox v-model:checked="config.allow_write">允许客户端写入</Checkbox>
        <Checkbox v-model:checked="config.allow_overwrite">允许覆盖已有文件</Checkbox>
        <Checkbox v-model:checked="config.option_negotiation">启用选项协商</Checkbox>
      </div>
      <div class="mt-4 flex flex-wrap items-center gap-3">
        <Button :loading="saving" type="primary" @click="save">保存配置</Button>
        <label class="cursor-pointer text-xs text-blue-500">
          上传文件
          <input class="hidden" type="file" @change="(e) => { const file = (e.target as HTMLInputElement).files?.[0]; if (file) upload(file); }" />
        </label>
      </div>
    </Card>

    <Card size="small" title="文件列表">
      <Table :columns="fileColumns" :data-source="files" :loading="loading" :pagination="{ pageSize: 10, showSizeChanger: false }" row-key="name" size="small">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'size'">{{ humanSize(record.size) }}</template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Button danger size="small" type="link" @click="remove(record.name)">删除</Button>
          </template>
        </template>
      </Table>
      <Empty v-if="!files.length" description="暂无文件" />
    </Card>

    <div class="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <Card size="small" title="最近传输">
        <Table :columns="transferColumns" :data-source="transfers" :pagination="false" row-key="file" size="small" :scroll="{ x: 630 }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'bytes'">{{ humanSize(record.bytes) }}</template>
            <template v-else-if="column.dataIndex === 'direction'">{{ record.direction === 'upload' ? '上传' : '下载' }}</template>
            <template v-else-if="column.dataIndex === 'ok'">
              <Tag :color="record.ok ? 'green' : 'red'">{{ record.ok ? '成功' : '失败' }}</Tag>
            </template>
          </template>
        </Table>
      </Card>
      <Card size="small" title="运行日志">
        <ServiceLog :logs="logs" />
      </Card>
    </div>
  </div>
</template>
