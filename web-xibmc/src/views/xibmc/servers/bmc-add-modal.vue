<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import { Alert, Button, Card, Input, InputNumber, Modal, Popover, Select, Space, Switch, Table, message } from 'ant-design-vue';

import { createBmcApi, identifyBmcApi, listBmcsApi, listLocalNicsApi, resolveVendorCredentialsApi, scanDiscoveryBatchApi } from '#/api';

defineOptions({ name: 'XibmcBmcAddModal' });
const open = defineModel<boolean>('open', { default: false });
const emit = defineEmits<{ saved: [] }>();

interface BmcRow {
  key: string;
  name: string;
  host: string;
  vendor: string;
  port: number;
  accountId: string;
  username: string;
  password: string;
}

interface ScanTarget {
  key: number;
  mode: 'cidr' | 'range';
  cidr: string;
  start: string;
  end: string;
}

const rows = ref<BmcRow[]>([]);
const selectedRowKeys = ref<string[]>([]);
const batchScan = ref(false);
const targets = ref<ScanTarget[]>([]);
const nics = ref<{ name: string; ip: string; cidr: string; virtual: boolean }[]>([]);
const vendorCredentials = ref<{ vendor: string; label: string; username: string; password: string }[]>([]);
const scanning = ref(false);
const saving = ref(false);
const credentialPopoverKey = ref('');
let sequence = 0;

const accountOptions = computed(() => [{ label: '手动输入账户密码', value: '' }, ...vendorCredentials.value.map((item) => ({ label: `${item.label} · ${item.username}`, value: `vendor:${item.vendor}` }))]);
const selectedRows = computed(() => rows.value.filter((row) => selectedRowKeys.value.includes(row.key)));
const columns = [
  { title: '名称', dataIndex: 'name', key: 'name', width: 140 },
  { title: 'iBMC 地址', dataIndex: 'host', key: 'host', width: 150 },
  { title: '端口', dataIndex: 'port', key: 'port', width: 80 },
  { title: '用户名', dataIndex: 'username', key: 'username', width: 130 },
  { title: '密码', dataIndex: 'password', key: 'password', width: 240 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 70 },
];

function addRow(host = '') {
  const key = `bmc-${Date.now()}-${rows.value.length}`;
  rows.value.push({ key, name: host, host, vendor: 'generic', port: 443, accountId: '', username: '', password: '' });
  selectedRowKeys.value.push(key);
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
  else {
    addTarget();
    targets.value.at(-1)!.cidr = nic.cidr;
  }
}

async function scan() {
  const payload = targets.value.filter((item) => item.mode === 'cidr' ? item.cidr.trim() : item.start.trim() && item.end.trim()).map((item) => item.mode === 'cidr'
    ? { mode: 'cidr' as const, cidr: item.cidr.trim() }
    : { mode: 'range' as const, start: item.start.trim(), end: item.end.trim() });
  if (!payload.length) return message.warning('请至少填写一个网段或 IP 范围');
  scanning.value = true;
  try {
    const result = await scanDiscoveryBatchApi({ targets: payload, timeout: 1, deep: true, collect_inventory: false } as any);
    const existingBmcs = await listBmcsApi();
    const savedHosts = new Set(existingBmcs.map((item) => item.host));
    const existing = new Set(rows.value.filter((row) => row.host.trim()).map((row) => row.host.trim()));
    const blankRows = rows.value.filter((row) => !row.host.trim());
    const added = (result.hosts ?? []).filter((item) => {
      if (existing.has(item.host) || savedHosts.has(item.host)) return false;
      existing.add(item.host);
      return true;
    });
    for (const item of added) {
      const blankRow = blankRows.shift();
      if (blankRow) {
        blankRow.name ||= item.host;
        blankRow.host = item.host;
        blankRow.vendor = item.vendor || 'generic';
        blankRow.port = item.port || 443;
        blankRow.username ||= item.suggested?.username || item.login?.username || '';
        if (!selectedRowKeys.value.includes(blankRow.key)) selectedRowKeys.value.push(blankRow.key);
        continue;
      }
      const key = `bmc-${item.host}`;
      rows.value.push({
        key, name: item.host, host: item.host,
        vendor: item.vendor || 'generic', port: item.port || 443,
        accountId: '', username: item.suggested?.username || item.login?.username || '',
        password: '',
      });
      selectedRowKeys.value.push(key);
    }
    let persisted = 0;
    for (const row of rows.value.filter((item) => added.some((host) => host.host === item.host))) {
      if (savedHosts.has(row.host)) continue;
      try {
        await createBmcApi({ name: row.name || row.host, host: row.host, vendor: row.vendor, port: row.port, username: row.username });
        try {
          await identifyBmcApi((await listBmcsApi()).find((item) => item.host === row.host)?.id || '');
          row.vendor = (await listBmcsApi()).find((item) => item.host === row.host)?.vendor || row.vendor;
        } catch {
          /* 已入库，识别失败不影响其他设备 */
        }
        savedHosts.add(row.host);
        persisted += 1;
      } catch {
        /* 单台失败不阻断其他扫描结果 */
      }
    }
    if (persisted) emit('saved');
    message.success(`扫描完成，新增 ${added.length} 台 iBMC，已自动录入 ${persisted} 台`);
  } finally {
    scanning.value = false;
  }
}

async function fillAccount(row: BmcRow, accountId: string) {
  row.accountId = accountId;
  if (!accountId) return;
  const vendor = accountId.replace(/^vendor:/, '');
  const credential = vendorCredentials.value.find((item) => item.vendor === vendor);
  if (!credential) return;
  row.username = credential.username;
  row.password = credential.password;
  row.vendor = credential.vendor;
}

async function fillCurrent(row: BmcRow) {
  if (!row.accountId) return message.warning('请先选择账户密码');
  await fillAccount(row, row.accountId);
  credentialPopoverKey.value = '';
  message.success('当前 iBMC 账户密码已填充');
}

async function fillAll(row: BmcRow) {
  if (!row.accountId) return message.warning('请先选择账户密码');
  for (const item of rows.value) await fillAccount(item, row.accountId);
  credentialPopoverKey.value = '';
  message.success('全部 iBMC 账户密码已填充');
}

async function save() {
  if (!selectedRows.value.length) return message.warning('请勾选要新增的 iBMC');
  if (selectedRows.value.some((row) => !row.host.trim() || !row.vendor)) return message.warning('请完整填写 iBMC 地址和厂商');
  saving.value = true;
  let saved = 0;
  try {
    for (const row of selectedRows.value) {
      await createBmcApi({ name: row.name || row.host, host: row.host, vendor: row.vendor, port: row.port, username: row.username, password: row.password });
      try {
        await identifyBmcApi((await listBmcsApi()).find((item) => item.host === row.host)?.id || '');
        row.vendor = (await listBmcsApi()).find((item) => item.host === row.host)?.vendor || row.vendor;
      } catch {
        /* 保留已保存记录，后续可在服务器列表重新识别 */
      }
      saved += 1;
    }
    message.success(`已登录并识别 ${saved} 台 iBMC`);
    open.value = false;
    emit('saved');
  } finally {
    saving.value = false;
  }
}

watch(open, async (value) => {
  if (!value) return;
  batchScan.value = false;
  targets.value = [];
  addTarget();
  rows.value = [];
  selectedRowKeys.value = [];
  addRow();
  try {
    const [credentialResult, nicResult] = await Promise.all([resolveVendorCredentialsApi(), listLocalNicsApi()]);
    vendorCredentials.value = credentialResult;
    nics.value = nicResult.nics ?? [];
  } catch {
    /* 保留手动配置能力 */
  }
});
</script>

<template>
  <Modal v-model:open="open" title="新增 iBMC" width="1240px" :footer="null" destroy-on-close>
    <div class="mb-4 flex items-center gap-3"><strong>批量扫描主机</strong><Switch v-model:checked="batchScan" /></div>
    <Card v-if="batchScan" class="mb-4" size="small" title="扫描 iBMC">
      <Alert class="mb-3" type="info" show-icon message="扫描结果优先填充列表中的空白行，空白行不足时追加新行，不覆盖已有主机。" />
      <div class="mb-3">
        <div v-for="target in targets" :key="target.key" class="mb-2">
          <Space wrap align="start">
            <Select v-model:value="target.mode" class="!w-28" :options="[{ label: 'CIDR 网段', value: 'cidr' }, { label: 'IP 范围', value: 'range' }]" />
            <Input v-if="target.mode === 'cidr'" v-model:value="target.cidr" class="!w-64" placeholder="192.168.10.0/24 或 192.168.10.40" />
            <template v-else><Input v-model:value="target.start" class="!w-40" placeholder="起始 IP" /><Input v-model:value="target.end" class="!w-40" placeholder="结束 IP" /></template>
            <Button :disabled="targets.length === 1" danger size="small" type="link" @click="targets = targets.filter((item) => item.key !== target.key)">删除</Button>
          </Space>
        </div>
        <Button size="small" @click="addTarget">＋ 添加目标</Button>
      </div>
      <div class="flex flex-wrap items-end gap-4">
        <Select :options="nics.map((item) => ({ label: `${item.name} · ${item.ip} · ${item.cidr}`, value: item.name }))" class="!w-80" placeholder="选择网卡自动填网段" @change="(value: any) => applyNic(String(value))" />
        <Button :loading="scanning" type="primary" @click="scan">开始扫描</Button>
      </div>
    </Card>
    <Card size="small" title="iBMC 列表">
      <template #extra><Button size="small" @click="addRow()">添加 iBMC</Button></template>
      <Table :columns="columns" :data-source="rows" row-key="key" size="small" :scroll="{ x: 750 }" :row-selection="{ selectedRowKeys, onChange: (keys: (string | number)[]) => selectedRowKeys = keys.map(String) }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'"><Input v-model:value="record.name" placeholder="名称" /></template>
          <template v-else-if="column.dataIndex === 'host'"><Input v-model:value="record.host" placeholder="iBMC IP" /></template>
          <template v-else-if="column.dataIndex === 'port'"><InputNumber v-model:value="record.port" :min="1" :max="65535" class="!w-full" /></template>
          <template v-else-if="column.dataIndex === 'username'">
            <Popover :open="credentialPopoverKey === `${record.key}:username`" trigger="click" placement="bottomLeft" @update:open="credentialPopoverKey = $event ? `${record.key}:username` : ''">
              <template #content><div class="w-72"><div class="mb-2 text-sm font-medium">选择 iBMC 账户密码</div><Select v-model:value="record.accountId" :options="accountOptions" class="mb-3 !w-full" @change="(value: any) => fillAccount(record as BmcRow, String(value))" /><div class="flex gap-2"><Button size="small" type="primary" @click="fillCurrent(record as BmcRow)">当前填充</Button><Button size="small" @click="fillAll(record as BmcRow)">所有填充</Button></div></div></template>
              <Input v-model:value="record.username" placeholder="点击填充账户" />
            </Popover>
          </template>
          <template v-else-if="column.dataIndex === 'password'">
            <Popover :open="credentialPopoverKey === `${record.key}:password`" trigger="click" placement="bottomLeft" @update:open="credentialPopoverKey = $event ? `${record.key}:password` : ''">
              <template #content><div class="w-72"><div class="mb-2 text-sm font-medium">选择 iBMC 账户密码</div><Select v-model:value="record.accountId" :options="accountOptions" class="mb-3 !w-full" @change="(value: any) => fillAccount(record as BmcRow, String(value))" /><div class="flex gap-2"><Button size="small" type="primary" @click="fillCurrent(record as BmcRow)">当前填充</Button><Button size="small" @click="fillAll(record as BmcRow)">所有填充</Button></div></div></template>
              <Input.Password v-model:value="record.password" placeholder="点击选择账户密码" />
            </Popover>
          </template>
          <template v-else-if="column.dataIndex === 'action'"><Button danger size="small" type="link" @click="rows = rows.filter((item) => item.key !== record.key)">删除</Button></template>
        </template>
      </Table>
      <div class="mt-3 text-right"><Button :loading="saving" type="primary" @click="save">登录并识别（{{ selectedRows.length }}）</Button></div>
    </Card>
  </Modal>
</template>
