<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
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
  getDhcpConfigApi,
  getDhcpStatusApi,
  listDhcpLeasesApi,
  listDhcpLogsApi,
  listLocalNicsApi,
  restartDhcpApi,
  saveDhcpBindingsApi,
  saveDhcpConfigApi,
  startDhcpApi,
  stopDhcpApi,
  type DhcpConfig,
  type DhcpLease,
} from '#/api';
import { usePolling } from '#/composables/usePolling';

defineOptions({ name: 'XibmcDhcp' });

const status = ref<any>(null);
const config = ref<DhcpConfig | null>(null);
const nics = ref<any[]>([]);
const leases = ref<DhcpLease[]>([]);
const logs = ref<any[]>([]);
const loading = ref(false);
const saving = ref(false);
const bindingMac = ref('');
const bindingIp = ref('');

const running = computed(() => Boolean(status.value?.running));
const nicOptions = computed(() =>
  nics.value.map((nic) => ({
    label: `${nic.name} · ${nic.ip} · ${nic.cidr}`,
    value: nic.ip,
  })),
);

const leaseColumns = [
  { title: 'IP 地址', dataIndex: 'ip', width: 150 },
  { title: 'MAC', dataIndex: 'mac', width: 190 },
  { title: '主机名', dataIndex: 'hostname', width: 160 },
  { title: '类型', dataIndex: 'static', width: 100 },
  { title: '状态', dataIndex: 'expired', width: 100 },
];

const bindingColumns = [
  { title: 'MAC', dataIndex: 'mac', width: 220 },
  { title: '绑定 IP', dataIndex: 'ip', width: 160 },
  { title: '操作', dataIndex: 'actions', width: 90 },
];

const bindingRows = computed(() =>
  Object.entries(config.value?.static_bindings ?? {}).map(([mac, ip]) => ({ mac, ip })),
);

async function loadStatus() {
  const [statusRes, leaseRes, logRes] = await Promise.all([
    getDhcpStatusApi(),
    listDhcpLeasesApi(),
    listDhcpLogsApi(200),
  ]);
  status.value = statusRes;
  leases.value = leaseRes;
  logs.value = logRes;
}

async function loadConfig() {
  config.value = await getDhcpConfigApi();
}

async function loadAll() {
  loading.value = true;
  try {
    await Promise.all([loadStatus(), loadConfig()]);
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
    const res = await saveDhcpConfigApi({
      ...config.value,
      dns_servers: config.value.dns_servers,
      ntp_servers: config.value.ntp_servers,
    });
    message.success(res.needs_restart ? '配置已保存，重启后生效' : '配置已保存');
    await loadConfig();
  } finally {
    saving.value = false;
  }
}

async function addBinding() {
  if (!bindingMac.value || !bindingIp.value) {
    message.warning('请填写 MAC 和绑定 IP');
    return;
  }
  const bindings = {
    ...(config.value?.static_bindings ?? {}),
    [bindingMac.value]: bindingIp.value,
  };
  await saveDhcpBindingsApi(bindings);
  bindingMac.value = '';
  bindingIp.value = '';
  message.success('静态绑定已保存');
  await loadConfig();
}

async function removeBinding(mac: string) {
  const bindings = { ...(config.value?.static_bindings ?? {}) };
  delete bindings[mac];
  await saveDhcpBindingsApi(bindings);
  message.success('已删除绑定');
  await loadConfig();
}

usePolling(loadStatus, { interval: 3000, enabled: running });

onMounted(async () => {
  const nicRes = await listLocalNicsApi();
  nics.value = nicRes.nics ?? [];
  await loadAll();
});
</script>

<template>
  <Page
    description="独立 DHCP 服务，为客户端网卡分配 IP。与 PXE 服务配置、租约和生命周期分离，同一网卡会进行冲突拦截。"
    title="DHCP 服务"
  >
    <template #extra>
      <Space wrap>
        <Button :loading="loading" @click="loadAll">刷新</Button>
        <Button :disabled="running" :loading="loading" type="primary" @click="act(startDhcpApi)">启动</Button>
        <Button :disabled="!running" :loading="loading" @click="act(restartDhcpApi)">重启</Button>
        <Button :disabled="!running" :loading="loading" danger @click="act(stopDhcpApi)">停止</Button>
      </Space>
    </template>

    <Alert
      class="mb-4"
      message="同一广播域只应有一个地址发放 DHCP。若 PXE 已在同一网卡运行，本服务会拒绝启动；可更换网卡或先停止 PXE。"
      type="warning"
      show-icon
    />

    <Card class="mb-4" size="small" title="运行状态">
      <div class="flex flex-wrap items-center gap-3">
        <Tag :color="running ? 'green' : 'default'">{{ running ? '运行中' : '已停止' }}</Tag>
        <span class="text-xs text-gray-500">租约数：{{ leases.length }}</span>
        <span class="text-xs text-gray-500">接收：{{ status?.stats?.received ?? 0 }}</span>
        <span class="text-xs text-gray-500">应答：{{ status?.stats?.replied ?? 0 }}</span>
        <span class="text-xs text-gray-500">错误：{{ status?.stats?.errors ?? 0 }}</span>
      </div>
      <div v-if="status?.error" class="mt-2 text-xs text-red-500">{{ status.error }}</div>
    </Card>

    <Card v-if="config" class="mb-4" size="small" title="基础配置">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">监听网卡</span>
          <Select v-model:value="config.bind_ip" :options="nicOptions" show-search />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">DHCP 端口</span>
          <InputNumber v-model:value="config.port" :min="1" :max="65535" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">租约时间（秒）</span>
          <InputNumber v-model:value="config.lease_seconds" :min="60" :max="604800" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">地址池起始</span>
          <Input v-model:value="config.pool_start" placeholder="192.168.10.200" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">地址池结束</span>
          <Input v-model:value="config.pool_end" placeholder="192.168.10.250" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">子网掩码</span>
          <Input v-model:value="config.subnet_mask" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">网关</span>
          <Input v-model:value="config.router" placeholder="192.168.10.1" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">DNS（逗号分隔）</span>
          <Input :value="config.dns_servers.join(',')" @update:value="(value: string) => config && (config.dns_servers = value.split(',').map((item) => item.trim()).filter(Boolean))" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">NTP（逗号分隔）</span>
          <Input :value="config.ntp_servers.join(',')" @update:value="(value: string) => config && (config.ntp_servers = value.split(',').map((item) => item.trim()).filter(Boolean))" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">域名后缀</span>
          <Input v-model:value="config.domain_name" placeholder="lan.local" />
        </div>
      </div>
      <div class="mt-4">
        <Button :loading="saving" type="primary" @click="save">保存配置</Button>
      </div>
    </Card>

    <div class="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <Card size="small" title="静态绑定">
        <div class="mb-3 flex flex-wrap items-end gap-2">
          <Input v-model:value="bindingMac" class="!w-48" placeholder="00:11:22:33:44:55" size="small" />
          <Input v-model:value="bindingIp" class="!w-40" placeholder="192.168.10.10" size="small" />
          <Button size="small" type="primary" @click="addBinding">添加 / 更新</Button>
        </div>
        <Table :columns="bindingColumns" :data-source="bindingRows" :pagination="false" row-key="mac" size="small">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'actions'">
              <Button danger size="small" type="link" @click="removeBinding(record.mac)">删除</Button>
            </template>
          </template>
        </Table>
        <Empty v-if="!bindingRows.length" description="暂无静态绑定" />
      </Card>

      <Card size="small" title="当前租约">
        <Table :columns="leaseColumns" :data-source="leases" :pagination="{ pageSize: 10, showSizeChanger: false }" row-key="mac" size="small" :scroll="{ x: 700 }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'static'">
              <Tag :color="record.static ? 'blue' : 'default'">{{ record.static ? '静态' : '动态' }}</Tag>
            </template>
            <template v-else-if="column.dataIndex === 'expired'">
              <Tag :color="record.expired ? 'default' : 'green'">{{ record.expired ? '已过期' : '有效' }}</Tag>
            </template>
          </template>
        </Table>
        <Empty v-if="!leases.length" description="暂无租约" />
      </Card>
    </div>

    <Card class="mt-4" size="small" title="运行日志">
      <div class="h-72 overflow-auto rounded-md bg-[#18181b] p-3 font-mono text-xs leading-5 text-[#d4d4d4]">
        <div v-for="(item, index) in logs" :key="index">
          <span class="text-[#6a9955]">{{ new Date(item.time * 1000).toLocaleTimeString() }}</span>
          <span :class="item.level === 'error' ? 'text-[#f48771]' : item.level === 'warn' ? 'text-[#dcdcaa]' : ''"> [{{ item.level }}] {{ item.message }}</span>
        </div>
        <div v-if="!logs.length" class="text-gray-500">暂无日志</div>
      </div>
    </Card>
  </Page>
</template>
