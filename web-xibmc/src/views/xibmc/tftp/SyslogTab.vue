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
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  clearSyslogMessagesApi,
  downloadSyslogApi,
  getSyslogConfigApi,
  getSyslogStatusApi,
  listLocalNicsApi,
  listSyslogLogsApi,
  listSyslogMessagesApi,
  restartSyslogApi,
  saveSyslogConfigApi,
  startSyslogApi,
  stopSyslogApi,
  type SyslogConfig,
} from '#/api';
import { usePolling } from '#/composables/usePolling';

import ServiceLog from './ServiceLog.vue';
import ServiceToolbar from './ServiceToolbar.vue';

const status = ref<any>(null);
const config = ref<SyslogConfig | null>(null);
const nics = ref<any[]>([]);
const messages = ref<any[]>([]);
const logs = ref<any[]>([]);
const loading = ref(false);
const saving = ref(false);

const running = computed(() => Boolean(status.value?.running));
const nicOptions = computed(() =>
  nics.value.map((nic) => ({ label: `${nic.name} · ${nic.ip} · ${nic.cidr}`, value: nic.ip })),
);
const columns = [
  { title: '时间', dataIndex: 'time', width: 170 },
  { title: '来源', dataIndex: 'source', width: 140 },
  { title: '级别', dataIndex: 'severity', width: 90 },
  { title: '消息', dataIndex: 'message' },
];

function formatTime(value: number) {
  return new Date(value * 1000).toLocaleString();
}

async function loadStatus() {
  const [statusRes, messageRes, logRes] = await Promise.all([
    getSyslogStatusApi(),
    listSyslogMessagesApi(),
    listSyslogLogsApi(),
  ]);
  status.value = statusRes;
  messages.value = messageRes;
  logs.value = logRes;
}

async function loadAll() {
  loading.value = true;
  try {
    const [configRes] = await Promise.all([getSyslogConfigApi(), loadStatus()]);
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
    const res = await saveSyslogConfigApi(config.value);
    message.success(res.needs_restart ? '配置已保存，重启后生效' : '配置已保存');
    await loadAll();
  } finally {
    saving.value = false;
  }
}

async function clearMessages() {
  await clearSyslogMessagesApi();
  message.success('已清空');
  await loadStatus();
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
      <ServiceToolbar :loading="loading" :running="running" @refresh="loadAll" @restart="act(restartSyslogApi)" @start="act(startSyslogApi)" @stop="act(stopSyslogApi)">
        <template #summary>
          <span class="text-xs text-gray-500">已接收 {{ status?.stats?.messages ?? 0 }} 条 · 当前 {{ messages.length }} 条</span>
        </template>
      </ServiceToolbar>
      <div v-if="status?.error" class="mt-2 text-xs text-red-500">{{ status.error }}</div>
    </Card>

    <Card v-if="config" size="small" title="Syslog 服务器配置">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">监听网卡</span>
          <Select v-model:value="config.bind_ip" :options="nicOptions" show-search />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">Syslog 端口</span>
          <InputNumber v-model:value="config.port" :min="1" :max="65535" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">保留条数</span>
          <InputNumber v-model:value="config.max_messages" :min="10" :max="100000" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1 md:col-span-2">
          <span class="text-xs text-gray-500">保存文件</span>
          <Input v-model:value="config.file" placeholder="D:/logs/syslog.log" />
        </div>
        <div class="flex items-end">
          <Checkbox v-model:checked="config.save_to_file">保存到文件</Checkbox>
        </div>
      </div>
      <div class="mt-4 flex flex-wrap items-center gap-3">
        <Button :loading="saving" type="primary" @click="save">保存配置</Button>
        <Button @click="downloadSyslogApi">下载日志文件</Button>
      </div>
    </Card>

    <Card size="small" title="Syslog 消息">
      <template #extra>
        <Button size="small" @click="clearMessages">清空</Button>
      </template>
      <Table :columns="columns" :data-source="messages" :loading="loading" :pagination="{ pageSize: 10, showSizeChanger: false }" row-key="time" size="small" :scroll="{ x: 900 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'time'">{{ formatTime(record.time) }}</template>
          <template v-else-if="column.dataIndex === 'severity'">
            <Tag :color="record.severity <= 3 ? 'red' : record.severity <= 4 ? 'orange' : 'blue'">{{ record.severity }}</Tag>
          </template>
        </template>
      </Table>
      <Empty v-if="!messages.length" description="暂无 Syslog 消息" />
    </Card>

    <Card size="small" title="运行日志">
      <ServiceLog :logs="logs" />
    </Card>
  </div>
</template>
