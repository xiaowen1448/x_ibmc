<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Button, Card, Input, InputNumber, Select, message } from 'ant-design-vue';

import {
  getSntpConfigApi,
  getSntpStatusApi,
  listLocalNicsApi,
  listSntpLogsApi,
  restartSntpApi,
  saveSntpConfigApi,
  startSntpApi,
  stopSntpApi,
  type SntpConfig,
} from '#/api';
import { usePolling } from '#/composables/usePolling';

import ServiceLog from './ServiceLog.vue';
import ServiceToolbar from './ServiceToolbar.vue';

const status = ref<any>(null);
const config = ref<SntpConfig | null>(null);
const nics = ref<any[]>([]);
const logs = ref<any[]>([]);
const loading = ref(false);
const saving = ref(false);

const running = computed(() => Boolean(status.value?.running));
const nicOptions = computed(() =>
  nics.value.map((nic) => ({ label: `${nic.name} · ${nic.ip} · ${nic.cidr}`, value: nic.ip })),
);

async function loadStatus() {
  const [statusRes, logRes] = await Promise.all([getSntpStatusApi(), listSntpLogsApi()]);
  status.value = statusRes;
  logs.value = logRes;
}

async function loadAll() {
  loading.value = true;
  try {
    const [configRes] = await Promise.all([getSntpConfigApi(), loadStatus()]);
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
    const res = await saveSntpConfigApi(config.value);
    message.success(res.needs_restart ? '配置已保存，重启后生效' : '配置已保存');
    await loadAll();
  } finally {
    saving.value = false;
  }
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
      <ServiceToolbar :loading="loading" :running="running" @refresh="loadAll" @restart="act(restartSntpApi)" @start="act(startSntpApi)" @stop="act(stopSntpApi)">
        <template #summary>
          <span class="text-xs text-gray-500">请求 {{ status?.stats?.requests ?? 0 }} · 应答 {{ status?.stats?.replied ?? 0 }}</span>
        </template>
      </ServiceToolbar>
      <div v-if="status?.error" class="mt-2 text-xs text-red-500">{{ status.error }}</div>
    </Card>

    <Card v-if="config" size="small" title="SNTP 服务器配置">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">监听网卡</span>
          <Select v-model:value="config.bind_ip" :options="nicOptions" show-search />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">SNTP 端口</span>
          <InputNumber v-model:value="config.port" :min="1" :max="65535" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">Stratum</span>
          <InputNumber v-model:value="config.stratum" :min="0" :max="15" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">Reference ID</span>
          <Input v-model:value="config.refid" :maxlength="4" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">时间偏移（秒）</span>
          <InputNumber v-model:value="config.offset_seconds" :min="-86400" :max="86400" class="!w-full" />
        </div>
      </div>
      <div class="mt-4">
        <Button :loading="saving" type="primary" @click="save">保存配置</Button>
      </div>
    </Card>

    <Card size="small" title="运行日志">
      <ServiceLog :logs="logs" />
    </Card>
  </div>
</template>
