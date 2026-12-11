<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import {
  Button,
  Card,
  Empty,
  Input,
  InputNumber,
  Select,
  Table,
  message,
} from 'ant-design-vue';

import {
  getDnsConfigApi,
  getDnsStatusApi,
  listDnsLogsApi,
  listLocalNicsApi,
  restartDnsApi,
  saveDnsConfigApi,
  startDnsApi,
  stopDnsApi,
  type DnsConfig,
  type DnsRecord,
} from '#/api';
import { usePolling } from '#/composables/usePolling';

import ServiceLog from './ServiceLog.vue';
import ServiceToolbar from './ServiceToolbar.vue';

const status = ref<any>(null);
const config = ref<DnsConfig | null>(null);
const nics = ref<any[]>([]);
const logs = ref<any[]>([]);
const loading = ref(false);
const saving = ref(false);
const recordForm = ref<DnsRecord>({ name: '', type: 'A', value: '', ttl: 300 });

const running = computed(() => Boolean(status.value?.running));
const nicOptions = computed(() =>
  nics.value.map((nic) => ({ label: `${nic.name} · ${nic.ip} · ${nic.cidr}`, value: nic.ip })),
);
const columns = [
  { title: '名称', dataIndex: 'name' },
  { title: '类型', dataIndex: 'type', width: 90 },
  { title: '值', dataIndex: 'value' },
  { title: 'TTL', dataIndex: 'ttl', width: 80 },
  { title: '操作', dataIndex: 'actions', width: 80 },
];

async function loadStatus() {
  const [statusRes, logRes] = await Promise.all([getDnsStatusApi(), listDnsLogsApi()]);
  status.value = statusRes;
  logs.value = logRes;
}

async function loadAll() {
  loading.value = true;
  try {
    const [configRes] = await Promise.all([getDnsConfigApi(), loadStatus()]);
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
    const res = await saveDnsConfigApi(config.value);
    message.success(res.needs_restart ? '配置已保存，重启后生效' : '配置已保存');
    await loadAll();
  } finally {
    saving.value = false;
  }
}

async function addRecord() {
  if (!config.value || !recordForm.value.name || !recordForm.value.value) {
    message.warning('请填写完整的 DNS 记录');
    return;
  }
  config.value.records = [...config.value.records, { ...recordForm.value }];
  await save();
  recordForm.value = { name: '', type: 'A', value: '', ttl: 300 };
}

async function removeRecord(index: number) {
  if (!config.value) return;
  config.value.records = config.value.records.filter((_item, itemIndex) => itemIndex !== index);
  await save();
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
      <ServiceToolbar :loading="loading" :running="running" @refresh="loadAll" @restart="act(restartDnsApi)" @start="act(startDnsApi)" @stop="act(stopDnsApi)">
        <template #summary>
          <span class="text-xs text-gray-500">查询 {{ status?.stats?.queries ?? 0 }} · 本地应答 {{ status?.stats?.answered ?? 0 }} · 转发 {{ status?.stats?.forwarded ?? 0 }}</span>
        </template>
      </ServiceToolbar>
      <div v-if="status?.error" class="mt-2 text-xs text-red-500">{{ status.error }}</div>
    </Card>

    <Card v-if="config" size="small" title="DNS 服务器配置">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">监听网卡</span>
          <Select v-model:value="config.bind_ip" :options="nicOptions" show-search />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">DNS 端口</span>
          <InputNumber v-model:value="config.port" :min="1" :max="65535" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">上游 DNS（逗号分隔，可带端口）</span>
          <Input :value="config.forwarders.join(',')" placeholder="8.8.8.8,1.1.1.1" @update:value="(value: string) => config && (config.forwarders = value.split(',').map((item) => item.trim()).filter(Boolean))" />
        </div>
      </div>
      <div class="mt-4">
        <Button :loading="saving" type="primary" @click="save">保存配置</Button>
      </div>
    </Card>

    <Card v-if="config" size="small" title="本地 DNS 记录">
      <div class="mb-4 grid grid-cols-1 gap-2 md:grid-cols-[1.4fr_0.6fr_1.4fr_0.5fr_auto]">
        <Input v-model:value="recordForm.name" placeholder="host.lan.local" size="small" />
        <Select v-model:value="recordForm.type" :options="['A', 'AAAA', 'CNAME', 'PTR'].map((value) => ({ label: value, value }))" size="small" />
        <Input v-model:value="recordForm.value" placeholder="192.168.50.10" size="small" />
        <InputNumber v-model:value="recordForm.ttl" :min="0" :max="86400" size="small" />
        <Button size="small" type="primary" @click="addRecord">添加</Button>
      </div>
      <Table :columns="columns" :data-source="config.records" :pagination="false" row-key="name" size="small">
        <template #bodyCell="{ column, index }">
          <template v-if="column.dataIndex === 'actions'">
            <Button danger size="small" type="link" @click="removeRecord(index)">删除</Button>
          </template>
        </template>
      </Table>
      <Empty v-if="!config.records.length" description="暂无本地记录，未命中时将转发到上游 DNS" />
    </Card>

    <Card size="small" title="运行日志">
      <ServiceLog :logs="logs" />
    </Card>
  </div>
</template>
