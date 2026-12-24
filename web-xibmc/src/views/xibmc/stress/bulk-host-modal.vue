<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import {
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Modal,
  Popover,
  Select,
  Space,
  Switch,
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
  name: string;
  host: string;
  distro: string;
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
const batchScan = ref(false);
const saving = ref(false);
const rows = ref<HostRow[]>([]);
const selectedRowKeys = ref<string[]>([]);
const parameterId = ref('');
const fillAccountId = ref('');
const namePopoverKey = ref('');
const credentialPopoverKey = ref('');
const namePrefix = ref('');
let sequence = 0;

const accountOptions = computed(() => [
  { label: '手动输入账户密码', value: '' },
  ...props.accounts.filter((item) => item.scope === 'os').map((item) => ({
    label: `${item.username} · ${item.system_type === 'windows' ? 'Windows' : 'Linux'} · ${item.distro || '通用'}`,
    value: item.id,
  })),
]);
const parameterOptions = computed(() => [
  { label: '不关联测试参数', value: '' },
  ...props.parameters.map((item) => ({ label: item.name, value: item.id })),
]);
const columns = [
  { title: '任务名称', dataIndex: 'name', key: 'name', width: 120 },
  { title: 'IP 地址', dataIndex: 'host', key: 'host', width: 130 },
  { title: '连接类型', dataIndex: 'transport', key: 'transport', width: 90 },
  { title: '端口', dataIndex: 'port', key: 'port', width: 130 },
  { title: '测试参数', dataIndex: 'parameterId', key: 'parameterId', width: 180 },
  { title: '用户名', dataIndex: 'username', key: 'username', width: 110 },
  { title: '密码', dataIndex: 'password', key: 'password', width: 220 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 60 },
];

const selectedRows = computed(() => batchScan.value
  ? rows.value.filter((row) => selectedRowKeys.value.includes(row.key))
  : rows.value);

function onSelectionChange(keys: (string | number)[]) {
  selectedRowKeys.value = keys.map(String);
}

function addTarget() {
  sequence += 1;
  targets.value.push({ key: sequence, mode: 'cidr', cidr: '', start: '', end: '' });
}

function addManualRow() {
  const key = `manual-${Date.now()}-${rows.value.length}`;
  rows.value.push({
    key, name: '', host: '', distro: 'adaptive', openPorts: [], systemType: 'adaptive',
    transport: 'ssh', port: 22, accountId: fillAccountId.value, username: '', password: '',
    parameterId: parameterId.value,
  });
}

function autoName(row: HostRow) {
  row.name = `${namePrefix.value.trim()}${row.host.trim() || `主机-${rows.value.findIndex((item) => item.key === row.key) + 1}`}`;
}

function autoNameAll() {
  rows.value.forEach((row, index) => {
    row.name = `${namePrefix.value.trim()}${row.host.trim() || `主机-${index + 1}`}`;
  });
  namePopoverKey.value = '';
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
    const existingHosts = new Set(rows.value.map((row) => row.host));
    const scannedRows: HostRow[] = result.hosts.filter((item) => !existingHosts.has(item.host)).map((item) => ({
      key: item.host,
      name: item.host,
      distro: 'adaptive',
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
    const emptyIndex = rows.value.findIndex((row) => !row.host.trim());
    if (emptyIndex >= 0 && scannedRows.length) {
      rows.value.splice(emptyIndex, 1, ...scannedRows);
    } else {
      rows.value.push(...scannedRows);
    }
    if (fillAccountId.value) {
      for (const row of scannedRows) await fillAccount(row, fillAccountId.value);
    }
    selectedRowKeys.value = scannedRows.map((row) => row.key);
    message.success(`扫描完成，新增 ${scannedRows.length} 台，保留已有 ${rows.value.length - scannedRows.length} 台主机`);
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

async function fillCurrentAccount(row: HostRow) {
  if (!row.accountId) return message.warning('请先选择要填充的账户');
  await fillAccount(row, row.accountId);
  message.success('当前主机账户密码已填充');
}

async function fillAllAccounts(row: HostRow) {
  if (!row.accountId) return message.warning('请先选择要填充的账户');
  for (const item of rows.value) await fillAccount(item, row.accountId);
  message.success('全部主机账户密码已填充');
}

async function saveRows(replaceExisting: boolean) {
  if (!selectedRows.value.length) return message.warning('请先扫描并勾选要添加的主机');
  if (selectedRows.value.some((row) => row.parameterId && !props.parameters.some((item) => item.id === row.parameterId))) {
    return message.warning('所选压力测试配置不存在，请重新选择');
  }
  if (selectedRows.value.some((row) => !row.username.trim() || !row.password)) {
    return message.warning('请填写所有主机的用户名和密码');
  }
  const endpointKey = (row: Pick<HostRow, 'host' | 'port' | 'username' | 'transport'>) => [row.host.trim(), row.port, row.username.trim(), row.transport].join('|');
  const endpoints = selectedRows.value.map(endpointKey);
  if (new Set(endpoints).size !== endpoints.length) {
    return message.warning('所选主机存在重复的地址、端口、用户名和连接类型，请合并后再添加');
  }
  saving.value = true;
  let count = 0;
  let detectionFailed = 0;
  try {
    const existingHosts = (await listStressHostsApi()).hosts;
    const updatedIds = new Set<string>();
    for (const row of selectedRows.value) {
      const parameter = props.parameters.find((item) => item.id === row.parameterId);
      const payload = {
        name: row.name.trim() || row.host,
        host: row.host,
        port: row.port,
        username: row.username,
        password: row.password,
        transport: row.transport,
        os: row.transport === 'winrm' ? 'windows' as const : 'linux' as const,
        system_type: row.systemType,
        distro: row.distro,
        kinds: parameter?.kinds ?? ['x86cpu', 'memory', 'nvidia_gpu'],
        duration_min: parameter?.duration_min ?? 10,
        percent: parameter?.percent ?? 99,
        workers: parameter?.workers ?? 0,
        cpu_method: parameter?.cpu_method ?? 'all',
        gpu_index: parameter?.gpu_index ?? 0,
        tool: parameter?.tool ?? 'auto',
        parameter_id: parameter?.id ?? '',
      };
      const existing = replaceExisting
        ? existingHosts.find((item) => [item.host, item.port, item.username.trim(), item.transport].join('|') === endpointKey(row))
        : undefined;
      if (existing && updatedIds.has(existing.id)) {
        message.warning(`主机 ${row.host} 在列表中重复，已跳过重复项`);
        continue;
      }
      const result = existing
        ? await updateStressHostApi(existing.id, payload)
        : await saveStressHostApi(payload);
      if (existing) updatedIds.add(existing.id);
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
  const endpointKey = (row: Pick<HostRow, 'host' | 'port' | 'username' | 'transport'>) => [row.host.trim(), row.port, row.username.trim(), row.transport].join('|');
  const duplicates = selectedRows.value.filter((row) => existingHosts.some((item) => [item.host, item.port, item.username.trim(), item.transport].join('|') === endpointKey(row)));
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
  parameterId.value = '';
  fillAccountId.value = props.accounts.find((item) => item.scope === 'os')?.id ?? '';
  targets.value = [];
  batchScan.value = false;
  namePrefix.value = '';
  namePopoverKey.value = '';
  credentialPopoverKey.value = '';
  rows.value = [];
  selectedRowKeys.value = [];
  addManualRow();
  if (fillAccountId.value && rows.value[0]) await fillAccount(rows.value[0], fillAccountId.value);
  addTarget();
  try {
    nics.value = (await listLocalNicsApi()).nics ?? [];
  } catch {
    nics.value = [];
  }
});
</script>

<template>
  <Modal v-model:open="open" title="添加压力测试主机" width="min(1160px, 94vw)" :footer="null" destroy-on-close>
    <div class="mb-4 flex items-center gap-3">
      <strong>批量扫描主机</strong>
      <Switch v-model:checked="batchScan" />
    </div>
    <template v-if="batchScan">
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
    </template>
    <Card v-if="rows.length" size="small" title="主机列表">
      <template #extra>
        <Button v-if="!batchScan" size="small" title="添加一行" @click="addManualRow">添加主机</Button>
      </template>
      <Table :columns="columns" :data-source="rows" :pagination="false" row-key="key" size="small" :scroll="{ x: 1040 }" :row-selection="batchScan ? { selectedRowKeys, onChange: onSelectionChange } : undefined">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'">
            <Popover :open="namePopoverKey === record.key" trigger="click" placement="bottomLeft" @update:open="namePopoverKey = $event ? record.key : ''">
              <template #content>
                <Space direction="vertical" class="w-56">
                  <Input v-model:value="namePrefix" placeholder="任务名称前缀" />
                  <Button size="small" @click="autoName(record as HostRow); namePopoverKey = ''">填充当前任务</Button>
                  <Button size="small" @click="autoNameAll">填充所有任务名称</Button>
                </Space>
              </template>
              <Input v-model:value="record.name" placeholder="点击自动命名" />
            </Popover>
          </template>
          <template v-else-if="column.dataIndex === 'host'"><Input v-model:value="record.host" placeholder="IP / 主机名" /></template>
          <template v-else-if="column.dataIndex === 'transport'"><Select v-model:value="record.transport" :options="[{ label: 'SSH', value: 'ssh' }, { label: 'WinRM', value: 'winrm' }]" @change="record.port = record.transport === 'winrm' ? 5985 : 22" /></template>
          <template v-else-if="column.dataIndex === 'port'">
            <div v-if="record.openPorts.length" class="mb-1"><Tag v-for="port in record.openPorts" :key="port" color="green">{{ port }}</Tag></div>
            <InputNumber v-model:value="record.port" :min="1" :max="65535" class="!w-full" />
          </template>
          <template v-else-if="column.dataIndex === 'parameterId'">
            <Select v-model:value="record.parameterId" :options="parameterOptions" class="!w-full" />
          </template>
          <template v-else-if="column.dataIndex === 'username'">
            <Popover :open="credentialPopoverKey === `${record.key}:username`" trigger="click" placement="bottomLeft" @update:open="credentialPopoverKey = $event ? `${record.key}:username` : ''">
              <template #content>
                <div class="w-72">
                  <div class="mb-2 text-sm font-medium">选择账户密码</div>
                  <Select v-model:value="record.accountId" :options="accountOptions" class="mb-3 !w-full" placeholder="选择密码配置" @change="(value: any) => fillAccount(record as HostRow, String(value))" />
                  <div class="flex gap-2"><Button size="small" type="primary" @click="fillCurrentAccount(record as HostRow); credentialPopoverKey = ''">当前填充</Button><Button size="small" @click="fillAllAccounts(record as HostRow); credentialPopoverKey = ''">所有填充</Button></div>
                </div>
              </template>
              <Input v-model:value="record.username" placeholder="点击填充账户" />
            </Popover>
          </template>
          <template v-else-if="column.dataIndex === 'password'">
            <Popover :open="credentialPopoverKey === `${record.key}:password`" trigger="click" placement="bottomLeft" @update:open="credentialPopoverKey = $event ? `${record.key}:password` : ''">
              <template #content>
                <div class="w-72">
                  <div class="mb-2 text-sm font-medium">选择账户密码</div>
                  <Select v-model:value="record.accountId" :options="accountOptions" class="mb-3 !w-full" placeholder="选择密码配置" @change="(value: any) => fillAccount(record as HostRow, String(value))" />
                  <div class="flex gap-2"><Button size="small" type="primary" @click="fillCurrentAccount(record as HostRow); credentialPopoverKey = ''">当前填充</Button><Button size="small" @click="fillAllAccounts(record as HostRow); credentialPopoverKey = ''">所有填充</Button></div>
                </div>
              </template>
                <Input.Password v-model:value="record.password" placeholder="点击选择账户密码" />
            </Popover>
          </template>
          <template v-else-if="column.dataIndex === 'action'"><Button danger size="small" type="link" @click="rows = rows.filter((item) => item.key !== record.key)">删除</Button></template>
        </template>
      </Table>
      <div class="mt-3 text-right"><Button :loading="saving" type="primary" @click="saveAll">添加并检测（{{ selectedRows.length }}）</Button></div>
    </Card>
  </Modal>
</template>
