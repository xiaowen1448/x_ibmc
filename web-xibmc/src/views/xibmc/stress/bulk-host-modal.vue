<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  listLocalNicsApi,
  listStressHostsApi,
  resolveAccountApi,
  checkStressHostToolsApi,
  saveStressHostApi,
  scanStressHostsApi,
  updateStressHostApi,
  type AccountItem,
  type StressToolPreset,
} from '#/api';

defineOptions({ name: 'XibmcStressBulkHostModal' });
const open = defineModel<boolean>('open', { default: false });
const props = defineProps<{ parameters: StressToolPreset[]; accounts: AccountItem[] }>();
const emit = defineEmits<{ saved: [count: number] }>();

interface Target {
  key: number;
  mode: 'cidr' | 'range';
  cidr: string;
  start: string;
  end: string;
}

interface HostRow {
  key: string;
  host: string;
  openPorts: number[];
  systemType: 'linux' | 'windows' | 'adaptive';
  transport: 'ssh' | 'winrm';
  port: number;
  accountId: string;
  username: string;
  password: string;
  parameterId: string;
}

const targets = ref<Target[]>([]);
const nics = ref<{ name: string; ip: string; cidr: string; virtual: boolean }[]>([]);
const portsText = ref('22,5985');
const timeout = ref(1);
const scanning = ref(false);
const saving = ref(false);
const rows = ref<HostRow[]>([]);
const selectedRowKeys = ref<string[]>([]);
const parameterId = ref('');
const fillAccountId = ref('');
let sequence = 0;

const parameterOptions = computed(() => props.parameters.map((item) => ({ label: item.name, value: item.id })));
const accountOptions = computed(() => [
  { label: '手动输入账户密码', value: '' },
  ...props.accounts.filter((item) => item.scope === 'os').map((item) => ({
    label: `${item.username} · ${item.system_type === 'windows' ? 'Windows' : 'Linux'} · ${item.distro || '通用'}`,
    value: item.id,
  })),
]);
const columns = [
  { title: 'IP 地址', dataIndex: 'host', key: 'host', width: 150 },
  { title: '压力测试配置', dataIndex: 'parameterId', key: 'parameterId', width: 200 },
  { title: '开放端口', dataIndex: 'openPorts', key: 'openPorts', width: 120 },
  { title: '系统类别', dataIndex: 'systemType', key: 'systemType', width: 110 },
  { title: '连接类型', dataIndex: 'transport', key: 'transport', width: 110 },
  { title: '端口', dataIndex: 'port', key: 'port', width: 90 },
  { title: '密码配置', dataIndex: 'accountId', key: 'accountId', width: 200 },
  { title: '用户名', dataIndex: 'username', key: 'username', width: 140 },
  { title: '密码', dataIndex: 'password', key: 'password', width: 160 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 80 },
];

const selectedRows = computed(() => rows.value.filter((row) => selectedRowKeys.value.includes(row.key)));

function onSelectionChange(keys: (string | number)[]) {
  selectedRowKeys.value = keys.map(String);
}

function addTarget() {
  sequence += 1;
  targets.value.push({ key: sequence, mode: 'cidr', cidr: '', start: '', end: '' });
}

function applyNic(name: string) {
  const nic = nics.value.find((item) => item.name === name);
  if (!nic) return;
  const blank = targets.value.find((item) => !item.cidr && !item.start);
  if (blank) blank.cidr = nic.cidr;
  else addTarget(), targets.value.at(-1)!.cidr = nic.cidr;
}

async function scan() {
  const payload = targets.value
    .filter((item) => item.mode === 'cidr' ? item.cidr.trim() : item.start.trim() && item.end.trim())
    .map((item) => item.mode === 'cidr'
      ? { mode: 'cidr' as const, cidr: item.cidr.trim() }
      : { mode: 'range' as const, start: item.start.trim(), end: item.end.trim() });
  const ports = portsText.value.split(/[,，\s]+/).filter(Boolean).map(Number);
  if (!payload.length) return message.warning('请至少填写一个网段或 IP 范围');
  if (!ports.length || ports.some((port) => !Number.isInteger(port) || port < 1 || port > 65535)) {
    return message.warning('扫描端口格式不正确');
  }
  scanning.value = true;
  try {
    const result = await scanStressHostsApi({ targets: payload, ports, timeout: timeout.value });
    rows.value = result.hosts.map((item) => ({
      key: item.host,
      host: item.host,
      openPorts: item.open_ports,
      systemType: 'adaptive',
      transport: item.transport,
      port: item.port,
      accountId: '',
      username: '',
      password: '',
      parameterId: parameterId.value,
    }));
    if (fillAccountId.value) {
      for (const row of rows.value) await fillAccount(row, fillAccountId.value);
    }
    selectedRowKeys.value = [];
    message.success(`扫描完成，发现 ${result.count} 台可连接主机`);
  } catch (error: any) {
    message.error(error?.message ?? '扫描失败');
  } finally {
    scanning.value = false;
  }
}

async function fillAccount(row: HostRow, accountId: string) {
  row.accountId = accountId;
  if (!accountId) return;
  const credential = await resolveAccountApi(accountId);
  row.username = credential.username;
  row.password = credential.password;
}

async function fillAll() {
  if (!fillAccountId.value) return message.warning('请选择要填充的账户');
  for (const row of rows.value) await fillAccount(row, fillAccountId.value);
  message.success('已填充全部主机账户密码');
}

function changeSystemType(row: HostRow, value: 'linux' | 'windows' | 'adaptive') {
  row.systemType = value;
  if (value === 'adaptive') return;
  row.transport = value === 'windows' ? 'winrm' : 'ssh';
  row.port = value === 'windows' ? 5985 : 22;
}

async function saveRows(replaceExisting: boolean) {
  if (!selectedRows.value.length) return message.warning('请先扫描并勾选要添加的主机');
  if (selectedRows.value.some((row) => !props.parameters.some((item) => item.id === row.parameterId))) {
    return message.warning('请为每台主机选择压力测试配置');
  }
  if (selectedRows.value.some((row) => !row.username.trim() || !row.password)) {
    return message.warning('请填写所有主机的用户名和密码');
  }
  saving.value = true;
  let count = 0;
  let detectionFailed = 0;
  try {
    const existingHosts = replaceExisting ? (await listStressHostsApi()).hosts : [];
    for (const row of selectedRows.value) {
      const parameter = props.parameters.find((item) => item.id === row.parameterId)!;
      const payload = {
        name: row.host,
        host: row.host,
        port: row.port,
        username: row.username,
        password: row.password,
        transport: row.transport,
        os: row.transport === 'winrm' ? 'windows' as const : 'linux' as const,
        system_type: row.systemType,
        distro: 'adaptive',
        kinds: parameter.kinds,
        duration_min: parameter.duration_min,
        percent: parameter.percent,
        workers: parameter.workers ?? 0,
        cpu_method: parameter.cpu_method ?? 'all',
        gpu_index: parameter.gpu_index ?? 0,
        tool: parameter.tool,
        parameter_id: parameter.id,
      };
      const existing = replaceExisting
        ? existingHosts.find((item) => item.host === row.host)
        : undefined;
      const result = existing
        ? await updateStressHostApi(existing.id, payload)
        : await saveStressHostApi(payload);
      count += 1;
      try {
        await checkStressHostToolsApi(result.host.id);
      } catch {
        detectionFailed += 1;
      }
    }
    message.success(`已添加 ${count} 台测试主机，${count - detectionFailed} 台已完成登录检测${detectionFailed ? `，${detectionFailed} 台检测失败` : ''}`);
    open.value = false;
    emit('saved', count);
  } catch (error: any) {
    message.error(`已添加 ${count} 台，失败：${error?.message ?? '未知错误'}`);
  } finally {
    saving.value = false;
  }
}

async function saveAll() {
  if (!selectedRows.value.length) return message.warning('请先勾选要添加的主机');
  const existingHosts = (await listStressHostsApi()).hosts;
  const duplicates = selectedRows.value.filter((row) => existingHosts.some((item) => item.host === row.host));
  if (!duplicates.length) {
    await saveRows(false);
    return;
  }
  Modal.confirm({
    title: '列表存在相同的测试主机',
    content: `以下 IP 已存在：${duplicates.map((item) => item.host).join('、')}。是否替换原有主机配置？`,
    okText: '替换原有主机',
    cancelText: '取消',
    onOk: () => saveRows(true),
  });
}

watch(open, async (value) => {
  if (!value) return;
  parameterId.value ||= props.parameters[0]?.id ?? '';
  fillAccountId.value = props.accounts.find((item) => item.scope === 'os')?.id ?? '';
  targets.value = [];
  rows.value = [];
  selectedRowKeys.value = [];
  addTarget();
  try {
    nics.value = (await listLocalNicsApi()).nics ?? [];
  } catch {
    nics.value = [];
  }
});
</script>

<template>
  <Modal v-model:open="open" title="批量添加压力测试主机" width="1180px" :footer="null" destroy-on-close>
    <Alert class="mb-3" type="info" show-icon message="默认只扫描 SSH 22 和 WinRM 5985 端口，可自定义修改；扫描后自动填充默认账户密码，添加后自动登录识别系统并检测已配置的压力测试工具，不会重复安装。" />
    <div class="mb-3">
      <div class="mb-2 text-sm font-medium">扫描目标</div>
      <div v-for="target in targets" :key="target.key" class="mb-2">
        <Space wrap align="start">
          <Form.Item label="方式" class="!mb-0"><Select v-model:value="target.mode" class="!w-28" :options="[{ label: 'CIDR 网段', value: 'cidr' }, { label: 'IP 范围', value: 'range' }]" /></Form.Item>
          <Form.Item v-if="target.mode === 'cidr'" label="网段 / 单个 IP" class="!mb-0"><Input v-model:value="target.cidr" class="!w-64" placeholder="192.168.10.0/24 或 192.168.10.24" /></Form.Item>
          <template v-else>
            <Form.Item label="起始 IP" class="!mb-0"><Input v-model:value="target.start" class="!w-40" /></Form.Item>
            <Form.Item label="结束 IP" class="!mb-0"><Input v-model:value="target.end" class="!w-40" /></Form.Item>
          </template>
          <Button :disabled="targets.length === 1" danger size="small" type="link" @click="targets = targets.filter((item) => item.key !== target.key)">删除</Button>
        </Space>
      </div>
      <Button size="small" @click="addTarget">＋ 添加目标</Button>
    </div>
    <div class="mb-4 flex flex-wrap items-end gap-4">
      <Form.Item label="本机网卡" class="!mb-0"><Select :options="nics.map((item) => ({ label: `${item.name} · ${item.ip} · ${item.cidr}${item.virtual ? '（虚拟网卡）' : ''}`, value: item.name }))" class="!w-80" placeholder="选择网卡自动填网段" @change="(value: any) => applyNic(String(value))" /></Form.Item>
      <Form.Item label="扫描端口" class="!mb-0"><Input v-model:value="portsText" class="!w-48" placeholder="22,5985" /></Form.Item>
      <Form.Item label="超时（秒）" class="!mb-0"><InputNumber v-model:value="timeout" :min="0.2" :max="10" :step="0.5" class="!w-28" /></Form.Item>
      <Button :loading="scanning" type="primary" @click="scan">开始扫描</Button>
    </div>
    <Card v-if="rows.length" size="small" title="扫描结果">
      <template #extra>
        <Space>
          <Select v-model:value="fillAccountId" :options="accountOptions" class="!w-64" placeholder="选择账户" size="small" />
          <Button size="small" @click="fillAll">全部自动填充</Button>
        </Space>
      </template>
      <Table :columns="columns" :data-source="rows" :pagination="false" row-key="key" size="small" :scroll="{ x: 1360 }" :row-selection="{ selectedRowKeys, onChange: onSelectionChange }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'openPorts'"><Tag v-for="port in record.openPorts" :key="port" color="green">{{ port }}</Tag></template>
          <template v-else-if="column.dataIndex === 'parameterId'"><Select v-model:value="record.parameterId" :options="parameterOptions" /></template>
          <template v-else-if="column.dataIndex === 'systemType'"><Select v-model:value="record.systemType" :options="[{ label: '自适应', value: 'adaptive' }, { label: 'Linux', value: 'linux' }, { label: 'Windows', value: 'windows' }]" @change="(value: any) => changeSystemType(record as HostRow, value)" /></template>
          <template v-else-if="column.dataIndex === 'transport'"><Select v-model:value="record.transport" :options="[{ label: 'SSH', value: 'ssh' }, { label: 'WinRM', value: 'winrm' }]" @change="record.port = record.transport === 'winrm' ? 5985 : 22" /></template>
          <template v-else-if="column.dataIndex === 'port'"><InputNumber v-model:value="record.port" :min="1" :max="65535" /></template>
          <template v-else-if="column.dataIndex === 'accountId'"><Select v-model:value="record.accountId" :options="accountOptions" @change="(value: any) => fillAccount(record as HostRow, String(value))" /></template>
          <template v-else-if="column.dataIndex === 'username'"><Input v-model:value="record.username" /></template>
          <template v-else-if="column.dataIndex === 'password'"><Input.Password v-model:value="record.password" /></template>
          <template v-else-if="column.dataIndex === 'action'"><Button danger size="small" type="link" @click="rows = rows.filter((item) => item.key !== record.key)">删除</Button></template>
        </template>
      </Table>
      <div class="mt-3 text-right"><Button :loading="saving" type="primary" @click="saveAll">添加并检测（{{ selectedRowKeys.length }}）</Button></div>
    </Card>
  </Modal>
</template>
