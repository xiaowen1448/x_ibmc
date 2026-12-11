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

import ServiceLog from './ServiceLog.vue';
import ServiceToolbar from './ServiceToolbar.vue';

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
  nics.value.map((nic) => ({ label: `${nic.name} · ${nic.ip} · ${nic.cidr}`, value: nic.ip })),
);
const bindingRows = computed(() =>
  Object.entries(config.value?.static_bindings ?? {}).map(([mac, ip]) => ({ mac, ip })),
);

const leaseColumns = [
  { title: 'IP', dataIndex: 'ip', width: 130 },
  { title: 'MAC', dataIndex: 'mac', width: 180 },
  { title: '主机名', dataIndex: 'hostname', width: 130 },
  { title: '类型', dataIndex: 'static', width: 90 },
  { title: '状态', dataIndex: 'expired', width: 90 },
];
const bindingColumns = [
  { title: 'MAC', dataIndex: 'mac' },
  { title: '绑定 IP', dataIndex: 'ip' },
  { title: '操作', dataIndex: 'actions', width: 80 },
];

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

async function loadAll() {
  loading.value = true;
  try {
    const [configRes] = await Promise.all([getDhcpConfigApi(), loadStatus()]);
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
    const res = await saveDhcpConfigApi(config.value);
    message.success(res.needs_restart ? '配置已保存，重启后生效' : '配置已保存');
    await loadAll();
  } finally {
    saving.value = false;
  }
}

async function addBinding() {
  if (!bindingMac.value || !bindingIp.value) {
    message.warning('请填写 MAC 和绑定 IP');
    return;
  }
  await saveDhcpBindingsApi({
    ...(config.value?.static_bindings ?? {}),
    [bindingMac.value]: bindingIp.value,
  });
  bindingMac.value = '';
  bindingIp.value = '';
  message.success('静态绑定已保存');
  await loadAll();
}

async function removeBinding(mac: string) {
  const bindings = { ...(config.value?.static_bindings ?? {}) };
  delete bindings[mac];
  await saveDhcpBindingsApi(bindings);
  message.success('已删除绑定');
  await loadAll();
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
      <ServiceToolbar :loading="loading" :running="running" @refresh="loadAll" @restart="act(restartDhcpApi)" @start="act(startDhcpApi)" @stop="act(stopDhcpApi)">
        <template #summary>
          <span class="text-xs text-gray-500">租约 {{ leases.length }} · 接收 {{ status?.stats?.received ?? 0 }} · 应答 {{ status?.stats?.replied ?? 0 }}</span>
        </template>
      </ServiceToolbar>
      <div v-if="status?.error" class="mt-2 text-xs text-red-500">{{ status.error }}</div>
    </Card>

    <Card v-if="config" size="small" title="DHCP 服务器配置">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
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
          <Input v-model:value="config.pool_start" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">地址池结束</span>
          <Input v-model:value="config.pool_end" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">子网掩码</span>
          <Input v-model:value="config.subnet_mask" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">网关</span>
          <Input v-model:value="config.router" />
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
          <span class="text-xs text-gray-500">域名</span>
          <Input v-model:value="config.domain_name" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">引导文件（支持 $MAC$ / $IP$）</span>
          <Input v-model:value="config.boot_file" placeholder="ipxe.efi" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">下一服务器地址</span>
          <Input v-model:value="config.next_server" placeholder="留空使用监听网卡" />
        </div>
      </div>
      <div class="mt-4 flex flex-wrap items-center gap-4">
        <Checkbox v-model:checked="config.pxe_only">仅应答 PXE 客户端</Checkbox>
        <label class="flex items-center gap-2 text-xs text-gray-500">
          Option 43
          <Select v-model:value="config.opt43" :options="['off', 'mtftp', 'discovery'].map((value) => ({ label: value, value }))" size="small" class="!w-28" />
        </label>
        <label class="flex items-center gap-2 text-xs text-gray-500">
          PXE 选项
          <Select v-model:value="config.pxe_opts" :options="['off', 'on'].map((value) => ({ label: value, value }))" size="small" class="!w-24" />
        </label>
      </div>
      <div class="mt-4">
        <Button :loading="saving" type="primary" @click="save">保存配置</Button>
      </div>
    </Card>

    <div class="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <Card size="small" title="静态绑定">
        <div class="mb-3 flex flex-wrap items-center gap-2">
          <Input v-model:value="bindingMac" class="!w-44" placeholder="00:11:22:33:44:55" size="small" />
          <Input v-model:value="bindingIp" class="!w-36" placeholder="192.168.50.10" size="small" />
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
        <Table :columns="leaseColumns" :data-source="leases" :pagination="{ pageSize: 10, showSizeChanger: false }" row-key="mac" size="small" :scroll="{ x: 620 }">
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

    <Card size="small" title="运行日志">
      <ServiceLog :logs="logs" />
    </Card>
  </div>
</template>
