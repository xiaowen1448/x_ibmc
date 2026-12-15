<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Alert, Button, Card, Descriptions, Empty, Form, Input, InputNumber, Modal, Popconfirm, Popover, Select, Space, Switch, Table, Tabs, Tag, message } from 'ant-design-vue';

import { collectOsConfigApi, deleteOsConfigRecordApi, installOsIpmiApi, listAccountsApi, listLocalNicsApi, listOsConfigRecordsApi, listOsConfigTemplatesApi, resolveAccountApi, saveOsConfigTemplateApi, scanOsConfigHostsApi, type AccountItem, type OsConfigRecord, type OsConfigTemplate } from '#/api';
import { downloadFile } from '#/api/download';

defineOptions({ name: 'XibmcServersOsConfig' });

interface HostRow {
  key: string;
  name: string;
  host: string;
  port: number;
  username: string;
  password: string;
  accountId: string;
  ipmiStatus: 'idle' | 'installing' | 'installed' | 'failed';
  ipmiMessage: string;
}

interface ScanTarget {
  key: number;
  mode: 'cidr' | 'range';
  cidr: string;
  start: string;
  end: string;
}

const records = ref<OsConfigRecord[]>([]);
const templates = ref<OsConfigTemplate[]>([]);
const rows = ref<HostRow[]>([]);
const selectedRowKeys = ref<string[]>([]);
const current = ref<OsConfigRecord | null>(null);
const loading = ref(false);
const modalOpen = ref(false);
const batchScan = ref(false);
const scanning = ref(false);
const collecting = ref(false);
const ipmiInstallingKey = ref('');
const targets = ref<ScanTarget[]>([]);
const nics = ref<{ name: string; ip: string; cidr: string; virtual: boolean }[]>([]);
const accounts = ref<AccountItem[]>([]);
const credentialPopoverKey = ref('');
const logModalOpen = ref(false);
const logRecord = ref<OsConfigRecord | null>(null);
const templateModalOpen = ref(false);
const templateExportOpen = ref(false);
const templateName = ref('');
const templateRecordId = ref('');
let sequence = 0;

const recordColumns = [
  { title: '任务名称', dataIndex: 'name', key: 'name', width: 150 },
  { title: 'IP 地址', dataIndex: 'host', key: 'host', width: 140 },
  { title: '操作系统', dataIndex: 'system', key: 'system', width: 210 },
  { title: 'CPU / 内存', dataIndex: 'hardware_summary', key: 'hardware_summary', width: 230 },
  { title: 'IPMI', dataIndex: 'ipmi', key: 'ipmi', width: 100 },
  { title: '采集时间', dataIndex: 'created_at', key: 'created_at', width: 160 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 300 },
];
const hostColumns = [
  { title: '任务名称', dataIndex: 'name', key: 'name', width: 150 },
  { title: 'IP 地址', dataIndex: 'host', key: 'host', width: 160 },
  { title: '端口', dataIndex: 'port', key: 'port', width: 90 },
  { title: '用户名', dataIndex: 'username', key: 'username', width: 130 },
  { title: '密码', dataIndex: 'password', key: 'password', width: 160 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 180 },
];
const templateExportColumns = [
  { title: '模板名称', dataIndex: 'name', key: 'name' },
  { title: '来源主机', dataIndex: 'host', key: 'host', width: 140 },
  { title: '系统', dataIndex: 'system', key: 'system', width: 210 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 180 },
];
const systemRows = computed(() => current.value ? Object.entries(current.value.system).map(([key, value]) => ({ key, label: key, value })) : []);
const selectedRows = computed(() => rows.value.filter((row) => selectedRowKeys.value.includes(row.key)));
const accountOptions = computed(() => [{ label: '手动输入账户密码', value: '' }, ...accounts.value.map((item) => ({ label: `${item.username} · ${item.system_type === 'windows' ? 'Windows' : 'Linux'} · ${item.distro || '通用'}`, value: item.id }))]);

async function load() {
  loading.value = true;
  try {
    const [recordResult, templateResult] = await Promise.all([listOsConfigRecordsApi(), listOsConfigTemplatesApi()]);
    records.value = recordResult.records ?? [];
    templates.value = templateResult.templates ?? [];
    if (!current.value && records.value[0]) current.value = records.value[0];
  } finally {
    loading.value = false;
  }
}

function addHostRow(host = '') {
  const key = `host-${Date.now()}-${rows.value.length}`;
  rows.value.push({ key, name: host, host, port: 22, username: 'root', password: '', accountId: '', ipmiStatus: 'idle', ipmiMessage: '' });
  selectedRowKeys.value.push(key);
}

function openAddModal() {
  batchScan.value = false;
  targets.value = [];
  addTarget();
  rows.value = [];
  selectedRowKeys.value = [];
  addHostRow();
  modalOpen.value = true;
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

async function fillAccount(row: HostRow, accountId: string) {
  row.accountId = accountId;
  if (!accountId) return;
  const credential = await resolveAccountApi(accountId);
  row.username = credential.username;
  row.password = credential.password;
}

async function fillCurrentAccount(row: HostRow) {
  if (!row.accountId) return message.warning('请先选择账户密码');
  await fillAccount(row, row.accountId);
  credentialPopoverKey.value = '';
}

async function fillAllAccounts(row: HostRow) {
  if (!row.accountId) return message.warning('请先选择账户密码');
  for (const item of rows.value) await fillAccount(item, row.accountId);
  credentialPopoverKey.value = '';
}

async function injectIpmi(row: HostRow) {
  if (!row.host.trim() || !row.username.trim()) return message.warning('请先填写 IP 地址和用户名');
  ipmiInstallingKey.value = row.key;
  row.ipmiStatus = 'installing';
  row.ipmiMessage = '';
  try {
    const result = await installOsIpmiApi({ host: row.host, port: row.port, username: row.username, password: row.password });
    row.ipmiStatus = 'installed';
    row.ipmiMessage = result.version || result.binary;
    message.success('IPMI 客户端已成功注入');
  } catch (error: any) {
    row.ipmiStatus = 'failed';
    row.ipmiMessage = error?.message || 'IPMI 客户端注入失败';
    message.error(row.ipmiMessage);
  } finally {
    ipmiInstallingKey.value = '';
  }
}

async function scan() {
  const payload = targets.value.filter((item) => item.mode === 'cidr' ? item.cidr.trim() : item.start.trim() && item.end.trim()).map((item) => item.mode === 'cidr'
    ? { mode: 'cidr' as const, cidr: item.cidr.trim() }
    : { mode: 'range' as const, start: item.start.trim(), end: item.end.trim() });
  if (!payload.length) return message.warning('请至少填写一个网段或 IP 范围');
  scanning.value = true;
  try {
    const result = await scanOsConfigHostsApi({ targets: payload, port: 22, timeout: 1 });
    const existing = new Set(rows.value.map((row) => row.host));
    const added = (result.hosts ?? []).filter((item) => !existing.has(item.host));
    for (const item of added) addHostRow(item.host);
    message.success(`扫描完成，新增 ${added.length} 台主机`);
  } finally {
    scanning.value = false;
  }
}

async function collectSelected() {
  if (!selectedRows.value.length) return message.warning('请勾选要采集的主机');
  if (selectedRows.value.some((row) => !row.host.trim() || !row.username.trim())) return message.warning('请完整填写 IP 地址和用户名');
  collecting.value = true;
  let completed = 0;
  try {
    for (const row of selectedRows.value) {
      const result = await collectOsConfigApi({ name: row.name || row.host, host: row.host, port: row.port, username: row.username, password: row.password, use_ipmi: true });
      current.value = result.record;
      completed += 1;
    }
    message.success(`采集完成，成功 ${completed} 台，已生成临时系统模板`);
    modalOpen.value = false;
    await load();
  } finally {
    collecting.value = false;
  }
}

async function showRecord(record: OsConfigRecord) {
  current.value = record;
}

function exportRecord(record: OsConfigRecord, format: 'json' | 'md') {
  void downloadFile(`/os-config/records/${encodeURIComponent(record.id)}/export`, { filename: `os-config-${record.host}.${format}` });
}

function openLogs(record: OsConfigRecord) {
  logRecord.value = record;
  logModalOpen.value = true;
}

function openTemplateSave(record: OsConfigRecord) {
  templateRecordId.value = record.id;
  templateName.value = `临时系统模板-${record.system.pretty_name || record.host}`;
  templateModalOpen.value = true;
}

async function saveTemplate() {
  await saveOsConfigTemplateApi(templateRecordId.value, templateName.value);
  templateModalOpen.value = false;
  message.success('系统模板已保存');
  await load();
}

async function removeRecord(record: OsConfigRecord) {
  await deleteOsConfigRecordApi(record.id);
  if (current.value?.id === record.id) current.value = records.value.find((item) => item.id !== record.id) || null;
  message.success('系统配置记录已删除');
  await load();
}

function exportTemplate(template: OsConfigTemplate, format: 'json' | 'md') {
  void downloadFile(`/os-config/templates/${encodeURIComponent(template.id)}/export`, { filename: `system-template-${template.name}.${format}` });
}

function formatTime(value: number) {
  return value ? new Date(value * 1000).toLocaleString('zh-CN', { hour12: false }) : '-';
}

onMounted(async () => {
  await load();
  try {
    const [accountResult, nicResult] = await Promise.all([listAccountsApi(), listLocalNicsApi()]);
    accounts.value = accountResult.filter((item) => item.scope === 'os');
    nics.value = nicResult.nics ?? [];
  } catch {
    /* 保留手动配置能力 */
  }
});
</script>

<template>
  <Page description="扫描并登录服务器，采集操作系统与 IPMI 硬件信息，生成临时系统模板并导出配置报告。" title="操作系统配置">
    <template #extra>
      <Space>
        <Button @click="templateExportOpen = true">临时系统模板</Button>
        <Button type="primary" @click="openAddModal()">添加主机</Button>
      </Space>
    </template>

    <Card class="mb-4" size="small" title="系统配置采集记录">
      <Table :columns="recordColumns" :data-source="records" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 10 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'system'">{{ record.system.pretty_name || record.system.os_name }} · {{ record.system.kernel }}</template>
          <template v-else-if="column.dataIndex === 'hardware_summary'"><div class="truncate">{{ record.hardware_summary.cpu }}</div><div class="truncate text-xs text-gray-500">{{ record.hardware_summary.memory }}</div></template>
          <template v-else-if="column.dataIndex === 'ipmi'"><Tag :color="record.ipmi.error ? 'error' : record.hardware_summary.fru_available ? 'success' : 'warning'">{{ record.ipmi.error ? '采集失败' : record.hardware_summary.fru_available ? 'FRU 已采集' : '部分采集' }}</Tag></template>
          <template v-else-if="column.dataIndex === 'created_at'">{{ formatTime(record.created_at) }}</template>
          <template v-else-if="column.dataIndex === 'action'">
            <Space wrap :size="4">
              <Button size="small" type="link" @click="showRecord(record as OsConfigRecord)">查看数据</Button>
              <Button size="small" type="link" @click="openLogs(record as OsConfigRecord)">日志记录</Button>
              <Button size="small" type="link" @click="exportRecord(record as OsConfigRecord, 'json')">导出 JSON</Button>
              <Button size="small" type="link" @click="exportRecord(record as OsConfigRecord, 'md')">导出报告</Button>
              <Button size="small" type="link" @click="openTemplateSave(record as OsConfigRecord)">保存模板</Button>
              <Popconfirm title="确认删除该采集记录？" @confirm="removeRecord(record as OsConfigRecord)"><Button danger size="small" type="link">删除</Button></Popconfirm>
            </Space>
          </template>
        </template>
      </Table>
    </Card>

    <Card v-if="current" class="mb-4" size="small" title="系统配置数据展示">
      <Descriptions bordered size="small" :column="3" class="mb-4">
        <Descriptions.Item label="任务名称">{{ current.name }}</Descriptions.Item>
        <Descriptions.Item label="地址">{{ current.host }}:{{ current.port }}</Descriptions.Item>
        <Descriptions.Item label="操作系统">{{ current.system.pretty_name || current.system.os_name }}</Descriptions.Item>
        <Descriptions.Item label="内核 / 架构" :span="2">{{ current.system.kernel }} / {{ current.system.arch }}</Descriptions.Item>
        <Descriptions.Item label="临时模板">{{ current.template?.name || '已生成' }}</Descriptions.Item>
      </Descriptions>
      <Tabs>
        <Tabs.TabPane key="system" tab="系统详细配置">
          <Table :data-source="systemRows" row-key="key" size="small" :pagination="false" :columns="[{ title: '配置项', dataIndex: 'label', width: 180 }, { title: '内容', dataIndex: 'value' }]">
            <template #bodyCell="{ column, record }"><pre v-if="column.dataIndex === 'value'" class="m-0 max-h-80 overflow-auto whitespace-pre-wrap text-xs">{{ typeof record.value === 'object' ? JSON.stringify(record.value, null, 2) : record.value }}</pre></template>
          </Table>
        </Tabs.TabPane>
        <Tabs.TabPane key="ipmi" tab="IPMI 硬件信息">
          <Alert v-if="current.ipmi.error" class="mb-3" type="error" show-icon :message="current.ipmi.error" />
          <div v-for="(section, key) in current.ipmi.sections" :key="key" class="mb-4">
            <div class="mb-2 font-medium">{{ key }} <Tag :color="section.ok ? 'success' : 'error'">{{ section.ok ? '成功' : '失败' }}</Tag></div>
            <pre class="max-h-96 overflow-auto rounded bg-[#1e1e1e] p-3 text-xs leading-5 text-[#d4d4d4]">{{ section.output }}</pre>
          </div>
          <Empty v-if="!Object.keys(current.ipmi.sections || {}).length" description="未采集到 IPMI 硬件信息" />
        </Tabs.TabPane>
      </Tabs>
    </Card>

    <Modal v-model:open="modalOpen" title="添加主机" width="1180px" :footer="null" destroy-on-close>
      <div class="mb-4 flex items-center gap-3"><strong>批量扫描主机</strong><Switch v-model:checked="batchScan" /></div>
      <Card v-if="batchScan" class="mb-4" size="small" title="扫描服务器">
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
      <Card size="small" title="主机列表">
        <template #extra><Button size="small" @click="addHostRow()">添加主机</Button></template>
        <Table :columns="hostColumns" :data-source="rows" row-key="key" size="small" :scroll="{ x: 880 }" :row-selection="{ selectedRowKeys, onChange: (keys: (string | number)[]) => selectedRowKeys = keys.map(String) }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'name'"><Input v-model:value="record.name" placeholder="任务名称" /></template>
            <template v-else-if="column.dataIndex === 'host'"><Input v-model:value="record.host" placeholder="IP / 主机名" /></template>
            <template v-else-if="column.dataIndex === 'port'"><InputNumber v-model:value="record.port" :min="1" :max="65535" class="!w-full" /></template>
            <template v-else-if="column.dataIndex === 'username'">
              <Popover :open="credentialPopoverKey === `${record.key}:username`" trigger="click" placement="bottomLeft" @update:open="credentialPopoverKey = $event ? `${record.key}:username` : ''">
                <template #content><div class="w-72"><div class="mb-2 text-sm font-medium">选择账户密码</div><Select v-model:value="record.accountId" :options="accountOptions" class="mb-3 !w-full" @change="(value: any) => fillAccount(record as HostRow, String(value))" /><div class="flex gap-2"><Button size="small" type="primary" @click="fillCurrentAccount(record as HostRow)">当前填充</Button><Button size="small" @click="fillAllAccounts(record as HostRow)">所有填充</Button></div></div></template>
                <Input v-model:value="record.username" placeholder="点击填充账户" />
              </Popover>
            </template>
            <template v-else-if="column.dataIndex === 'password'">
              <Popover :open="credentialPopoverKey === `${record.key}:password`" trigger="click" placement="bottomLeft" @update:open="credentialPopoverKey = $event ? `${record.key}:password` : ''">
                <template #content><div class="w-72"><div class="mb-2 text-sm font-medium">选择账户密码</div><Select v-model:value="record.accountId" :options="accountOptions" class="mb-3 !w-full" @change="(value: any) => fillAccount(record as HostRow, String(value))" /><div class="flex gap-2"><Button size="small" type="primary" @click="fillCurrentAccount(record as HostRow)">当前填充</Button><Button size="small" @click="fillAllAccounts(record as HostRow)">所有填充</Button></div></div></template>
                <Input.Password v-model:value="record.password" placeholder="点击选择账户密码" />
              </Popover>
            </template>
            <template v-else-if="column.dataIndex === 'action'">
              <Space wrap :size="4">
                <Button :loading="ipmiInstallingKey === record.key" size="small" type="link" @click="injectIpmi(record as HostRow)">IPMI注入</Button>
                <Button danger size="small" type="link" @click="rows = rows.filter((item) => item.key !== record.key)">删除</Button>
              </Space>
              <div v-if="record.ipmiMessage" class="mt-1 max-w-40 truncate text-xs" :class="record.ipmiStatus === 'installed' ? 'text-green-600' : 'text-red-600'" :title="record.ipmiMessage">{{ record.ipmiMessage }}</div>
            </template>
          </template>
        </Table>
        <div class="mt-3 text-right"><Button :loading="collecting" type="primary" @click="collectSelected">采集并生成临时模板（{{ selectedRows.length }}）</Button></div>
      </Card>
    </Modal>

    <Modal v-model:open="logModalOpen" :title="`采集日志 · ${logRecord?.host || ''}`" width="900px" :footer="null">
      <pre class="max-h-[65vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 text-xs leading-5 text-[#d4d4d4]">{{ logRecord?.logs.join('\n') || '暂无日志' }}</pre>
    </Modal>

    <Modal v-model:open="templateModalOpen" title="保存系统模板" ok-text="保存" @ok="saveTemplate">
      <Form layout="vertical"><Form.Item label="模板名称"><Input v-model:value="templateName" /></Form.Item></Form>
    </Modal>

    <Modal v-model:open="templateExportOpen" title="临时系统模板导出" width="900px" :footer="null">
      <Table :columns="templateExportColumns" :data-source="templates" row-key="id" size="small" :pagination="{ pageSize: 10 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'system'">{{ record.system.pretty_name || record.system.os_name }}</template>
          <template v-else-if="column.dataIndex === 'action'">
            <Space><Button size="small" type="link" @click="exportTemplate(record as OsConfigTemplate, 'json')">导出 JSON</Button><Button size="small" type="link" @click="exportTemplate(record as OsConfigTemplate, 'md')">导出配置报告</Button></Space>
          </template>
        </template>
      </Table>
      <Empty v-if="!templates.length" description="采集主机后自动生成临时系统模板" />
    </Modal>
  </Page>
</template>
