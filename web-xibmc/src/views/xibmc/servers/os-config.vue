<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Alert, Button, Card, Descriptions, Empty, Form, Input, InputNumber, Modal, Popconfirm, Popover, Select, Space, Spin, Steps, Switch, Table, Tabs, Tag, message } from 'ant-design-vue';

import { collectOsConfigApi, deleteOsConfigRecordApi, getOsConfigTemplateConfigApi, listAccountsApi, listLocalNicsApi, listOsConfigRecordsApi, listOsConfigTemplatesApi, previewOsConfigTemplateApi, resolveAccountApi, saveOsConfigTemplateConfigApi, scanOsConfigHostsApi, updateOsConfigRecordApi, type AccountItem, type OsConfigRecord, type OsConfigTemplate, type OsTemplateConfig } from '#/api';
import { downloadFile } from '#/api/download';
import { connectOsConfigHostApi } from '#/api';
import { manageOsIpmiApi } from '#/api';
import { updateOsConfigTemplateApi } from '#/api';
import { getOsConfigRecordCredentialApi, saveDefaultOsConfigTemplateApi } from '#/api';
import { listOperationLogsApi, recordStressOperationApi, type OperationLog } from '#/api';
import { deleteOsConfigTemplateApi } from '#/api';

defineOptions({ name: 'XibmcServersOsConfig' });

interface HostRow {
  key: string;
  name: string;
  host: string;
  port: number;
  username: string;
  password: string;
  accountId: string;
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
const dataViewOpen = ref(false);
const ipmiRunning = ref('');
const targets = ref<ScanTarget[]>([]);
const nics = ref<{ name: string; ip: string; cidr: string; virtual: boolean }[]>([]);
const accounts = ref<AccountItem[]>([]);
const credentialPopoverKey = ref('');
const logModalOpen = ref(false);
const logRecord = ref<OsConfigRecord | null>(null);
const operationLogs = ref<OperationLog[]>([]);
const logLoading = ref(false);
const editRecordOpen = ref(false);
const editingRecordId = ref('');
const editRecordForm = ref({ name: '', host: '', port: 22, username: '', password: '', template_id: '', ipmi_enabled: false });
const originalEditPassword = ref('');
const editRecordSaving = ref(false);
const recollecting = ref(false);
const collectingRecordId = ref('');
const collectionProgressOpen = ref(false);
const collectionProgressRecord = ref<OsConfigRecord | null>(null);
const collectionStage = ref(0);
const collectionElapsed = ref(0);
const collectionError = ref('');
let collectionTimer: ReturnType<typeof setInterval> | undefined;
const sessionPasswords = new Map<string, string>();
const templateModalOpen = ref(false);
const templateExportOpen = ref(false);
const templateConfigTab = ref('config');
const templateName = ref('');
const editingTemplateId = ref('');
const templateFormConfig = ref<OsTemplateConfig>({} as OsTemplateConfig);
const templateConfigName = ref('系统模板-GPU服务器示例');
const templateConfig = ref<OsTemplateConfig>({
  system: true,
  ip_address: true,
  analysis: true,
  disk: true,
  partitions: true,
  cpu: true,
  memory: true,
  network: true,
  gpu: true,
  users: true,
  ipmi_version: true,
  ibmc: false,
  ibmc_supported: false,
});
const templatePreview = ref<Record<string, any> | null>(null);
const templateConfigSaving = ref(false);
const templatePreviewLoading = ref(false);
const collectionFields: { key: keyof OsTemplateConfig; label: string; description: string }[] = [
  { key: 'system', label: '系统类型和版本', description: '操作系统、发行版、版本、内核、架构与主机名' },
  { key: 'ip_address', label: 'IP 地址', description: '主机名、主 IP 与网卡 IP 列表' },
  { key: 'analysis', label: '分析信息', description: '虚拟化、运行时长、负载与服务状态' },
  { key: 'disk', label: '磁盘信息', description: '控制器、硬盘型号、序列号、容量与健康状态' },
  { key: 'partitions', label: '分区信息', description: '分区、文件系统、挂载点、容量与使用率' },
  { key: 'cpu', label: 'CPU 信息', description: '型号、路数、物理核心、逻辑线程与主频' },
  { key: 'memory', label: '内存信息', description: '总容量、DIMM 数量、单条容量、频率与厂商' },
  { key: 'network', label: '网卡信息', description: '网卡型号、MAC、速率、驱动与 IP' },
  { key: 'gpu', label: 'GPU 信息', description: '型号、数量、显存、驱动、CUDA、PCIe 与 NVLink' },
  { key: 'users', label: '系统级用户密码', description: '用户、登录凭据来源与密码是否已配置，不保存明文密码' },
  { key: 'ipmi_version', label: 'IPMI 版本', description: 'ipmitool 客户端版本与可执行文件路径' },
  { key: 'ibmc', label: 'iBMC 信息', description: '目标系统支持时采集 FRU、LAN、机箱、传感器与 SEL' },
];
let sequence = 0;

const recordColumns = [
  { title: '主机名称', dataIndex: 'name', key: 'name', width: 150 },
  { title: 'IP 地址', dataIndex: 'host', key: 'host', width: 140 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 110 },
  { title: '操作系统', dataIndex: 'system', key: 'system', width: 210 },
  { title: 'IPMI', dataIndex: 'ipmi', key: 'ipmi', width: 220 },
  { title: '数据模板', dataIndex: 'template', key: 'template', width: 220 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 360 },
];
const hostColumns = [
  { title: '主机名称', dataIndex: 'name', key: 'name', width: 150 },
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

function recordStatus(record: OsConfigRecord | Record<string, any>) {
  return record.status ?? (record.system.pretty_name || record.system.os_name ? 'collected' : 'connected');
}

async function auditHost(record: OsConfigRecord, action: string, status = 200, detail = '') {
  try {
    await recordStressOperationApi({ action: `OS_CONFIG_${action}`, status, message: `${record.id} ${record.host} ${action}${detail ? `：${detail}` : ''}` });
  } catch {
    /* 审计失败不阻断主操作 */
  }
}

function formatLogTime(value: number) {
  return value ? new Date(value * 1000).toLocaleString('zh-CN', { hour12: false }) : '-';
}

function collectionBaseFolder(path: string) {
  const normalized = path.replace(/\\/g, '/');
  const parts = normalized.split('/').filter(Boolean);
  parts.splice(-2);
  return `${parts.join('/')}\\`;
}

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
  rows.value.push({ key, name: host, host, port: 22, username: 'root', password: '', accountId: '' });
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

async function scan() {
  const payload = targets.value.filter((item) => item.mode === 'cidr' ? item.cidr.trim() : item.start.trim() && item.end.trim()).map((item) => item.mode === 'cidr'
    ? { mode: 'cidr' as const, cidr: item.cidr.trim() }
    : { mode: 'range' as const, start: item.start.trim(), end: item.end.trim() });
  if (!payload.length) return message.warning('请至少填写一个网段或 IP 范围');
  scanning.value = true;
  try {
    const result = await scanOsConfigHostsApi({ targets: payload, port: 22, timeout: 1 });
    const scanned = result.hosts ?? [];
    const existing = new Set(rows.value.map((row) => row.host.trim()).filter(Boolean));
    let added = 0;
    for (const item of scanned) {
      if (existing.has(item.host)) continue;
      const blank = rows.value.find((row) => !row.host.trim());
      if (blank) {
        blank.host = item.host;
        blank.name ||= item.host;
      } else {
        addHostRow(item.host);
      }
      existing.add(item.host);
      added += 1;
    }
    message.success(`扫描完成，填充 ${added} 台主机`);
  } finally {
    scanning.value = false;
  }
}

async function connectHostRow(row: HostRow) {
  const result = await connectOsConfigHostApi({
    name: row.name || row.host,
    host: row.host,
    port: row.port,
    username: row.username,
    password: row.password,
  });
  sessionPasswords.set(result.record.id, row.password);
  await auditHost(result.record, 'LOGIN', 200, '连接登录成功');
  current.value = result.record;
  return result.record;
}

async function connectSelected() {
  if (!selectedRows.value.length) return message.warning('请勾选要添加的主机');
  if (selectedRows.value.some((row) => !row.host.trim() || !row.username.trim())) return message.warning('请完整填写 IP 地址和用户名');
  collecting.value = true;
  let completed = 0;
  const addedKeys: string[] = [];
  try {
    for (const row of selectedRows.value) {
      if (!row.password) {
        rows.value = rows.value.filter((item) => !addedKeys.includes(item.key));
        selectedRowKeys.value = selectedRowKeys.value.filter((key) => !addedKeys.includes(key));
        message.warning('请完整填写密码');
        if (completed) message.success(`已添加 ${completed} 台主机，剩余主机需要输入密码`);
        return;
      }
      try {
        await connectHostRow(row);
        addedKeys.push(row.key);
        completed += 1;
      } catch (error: any) {
        const detail = error?.message ?? '';
        if (/Authentication|authentication|密码|password/i.test(detail)) {
          rows.value = rows.value.filter((item) => !addedKeys.includes(item.key));
          selectedRowKeys.value = selectedRowKeys.value.filter((key) => !addedKeys.includes(key));
          message.warning('请完整填写密码');
          if (completed) message.success(`已添加 ${completed} 台主机，剩余主机需要输入密码`);
          return;
        }
        message.error(`主机 ${row.host} 添加失败：${detail}`);
        return;
      }
    }
    message.success(`已添加 ${completed} 台主机，请点击“采集数据”开始采集`);
    modalOpen.value = false;
    await load();
  } finally {
    collecting.value = false;
  }
}

async function showRecord(record: OsConfigRecord) {
  await auditHost(record, 'VIEW_DATA', 200, '查看采集数据');
  current.value = record;
  dataViewOpen.value = true;
}

function exportRecord(record: OsConfigRecord, format: 'json' | 'md') {
  void auditHost(record, 'EXPORT', 200, `导出${format.toUpperCase()}`);
  void downloadFile(`/os-config/records/${encodeURIComponent(record.id)}/export`, { filename: `os-config-${record.host}.${format}` });
}

async function openLogs(record: OsConfigRecord) {
  logRecord.value = record;
  logModalOpen.value = true;
  logLoading.value = true;
  try {
    const result = await listOperationLogsApi(500);
    operationLogs.value = (result.logs ?? []).filter((item) => item.message.includes(record.id) || item.path.includes(record.id));
  } finally {
    logLoading.value = false;
  }
  await auditHost(record, 'VIEW_LOGS', 200, '查看操作日志');
}

async function openEditRecord(record: OsConfigRecord) {
  await auditHost(record, 'EDIT_OPEN', 200, '打开编辑页面');
  editingRecordId.value = record.id;
  editRecordForm.value = {
    name: record.name,
    host: record.host,
    port: record.port,
    username: record.username,
    password: '',
    template_id: record.template_id ?? 'default',
    ipmi_enabled: record.ipmi_enabled === true,
  };
  originalEditPassword.value = '';
  const sessionPassword = sessionPasswords.get(record.id);
  if (sessionPassword) {
    editRecordForm.value.password = sessionPassword;
    originalEditPassword.value = sessionPassword;
  }
  if (record.has_password) {
    try {
      const credential = await getOsConfigRecordCredentialApi(record.id);
      editRecordForm.value.password = credential.password;
      originalEditPassword.value = credential.password;
    } catch {
      message.warning('已保存密码读取失败，请重新输入');
    }
  }
  editRecordOpen.value = true;
}

async function saveEditRecord() {
  if (!editRecordForm.value.name.trim() || !editRecordForm.value.host.trim() || !editRecordForm.value.username.trim()) return message.warning('请完整填写主机名称、IP 地址和用户名');
  editRecordSaving.value = true;
  try {
    const result = await updateOsConfigRecordApi(editingRecordId.value, {
      name: editRecordForm.value.name.trim(),
      host: editRecordForm.value.host.trim(),
      port: editRecordForm.value.port,
      username: editRecordForm.value.username.trim(),
      password: editRecordForm.value.password || undefined,
      verify_connection: Boolean(editRecordForm.value.password && editRecordForm.value.password !== originalEditPassword.value),
      template_id: editRecordForm.value.template_id,
      ipmi_enabled: editRecordForm.value.ipmi_enabled,
    });
    if (current.value?.id === editingRecordId.value) current.value = result.record;
    if (editRecordForm.value.password) sessionPasswords.set(editingRecordId.value, editRecordForm.value.password);
    editRecordOpen.value = false;
    message.success('主机信息已更新');
    await auditHost(result.record, 'EDIT_SAVE', 200, '保存主机和采集模板');
    await load();
  } finally {
    editRecordSaving.value = false;
  }
}

async function runIpmiAction(record: OsConfigRecord, action: 'check' | 'install' | 'uninstall') {
  const key = `${record.id}:${action}`;
  ipmiRunning.value = key;
  let password = sessionPasswords.get(record.id) ?? '';
  try {
    if (!password && record.has_password) password = (await getOsConfigRecordCredentialApi(record.id)).password;
    if (!password) {
      await auditHost(record, `IPMI${action}`, 400, '未保存主机登录密码，请先在编辑页填写并保存');
      return message.warning('请先在编辑页填写并保存主机登录密码');
    }
    const result = await manageOsIpmiApi(action, { record_id: record.id, password });
    sessionPasswords.set(record.id, password);
    record.ipmi_client = { installed: result.installed, binary: result.binary, version: result.version, checked_at: result.checked_at, ibmc: result.ibmc };
    const text = action === 'check' ? (result.installed ? 'IPMI 工具检测完成' : 'IPMI工具未安装') : action === 'install' ? 'IPMI 工具安装完成' : 'IPMI 工具卸载完成';
    await auditHost(record, `IPMI${action}`, 200, text);
    message.success(text);
  } catch (error: any) {
    await auditHost(record, `IPMI${action}`, 400, error?.message ?? 'IPMI 操作失败');
    message.error(error?.message ?? 'IPMI 操作失败');
  } finally {
    ipmiRunning.value = '';
  }
}

async function recollectRecord(record: OsConfigRecord) {
  const password = sessionPasswords.get(record.id) ?? '';
  collectionProgressRecord.value = record;
  collectionProgressOpen.value = true;
  collectionStage.value = 0;
  collectionElapsed.value = 0;
  collectionError.value = '';
  if (collectionTimer) clearInterval(collectionTimer);
  collectionTimer = setInterval(() => {
    collectionElapsed.value += 1;
    collectionStage.value = collectionElapsed.value < 3 ? 0 : collectionElapsed.value < 10 ? 1 : collectionElapsed.value < 20 ? 2 : 3;
  }, 1000);
  recollecting.value = true;
  collectingRecordId.value = record.id;
  await auditHost(record, 'COLLECT_START', 200, '开始采集数据');
  try {
    const selectedTemplate = templates.value.find((item) => item.id === record.template_id);
    const collectionConfig = selectedTemplate?.collection_config ?? record.collection_config ?? templateConfig.value;
    const result = await collectOsConfigApi({
      record_id: record.id,
      name: record.name,
      host: record.host,
      port: record.port,
      username: record.username,
      password,
      use_ipmi: record.ipmi_enabled === true && Boolean(collectionConfig.ipmi_version || (collectionConfig.ibmc && collectionConfig.ibmc_supported)),
      collection_config: selectedTemplate ? undefined : collectionConfig,
    });
    current.value = result.record;
    message.success('采集数据已更新');
    await auditHost(result.record, 'COLLECT_DONE', 200, '采集数据已更新');
    await load();
    collectionProgressOpen.value = false;
  } catch (error: any) {
    const detail = error?.message ?? '采集失败';
    collectionError.value = /authentication|No authentication methods/i.test(detail) ? `SSH 认证失败：${detail}。请检查用户名和密码。` : detail;
    message.error(collectionError.value);
    await auditHost(record, 'COLLECT_FAILED', 400, collectionError.value);
  } finally {
    if (collectionTimer) clearInterval(collectionTimer);
    recollecting.value = false;
    collectingRecordId.value = '';
  }
}

onBeforeUnmount(() => {
  if (collectionTimer) clearInterval(collectionTimer);
});

function openTemplateEdit(template: OsConfigTemplate) {
  editingTemplateId.value = template.id;
  templateName.value = template.name;
  templateFormConfig.value = { ...templateConfig.value, ...(template.collection_config ?? {}) };
  templateModalOpen.value = true;
}

async function openTemplateConfig() {
  templateConfigTab.value = 'config';
  templateExportOpen.value = true;
  try {
    const result = await getOsConfigTemplateConfigApi();
    templateConfig.value = result.config;
  } catch {
    /* 保留默认配置 */
  }
  await previewTemplate();
}

async function saveTemplateConfig() {
  templateConfigSaving.value = true;
  try {
    templateConfig.value = (await saveOsConfigTemplateConfigApi(templateConfig.value)).config;
    await saveDefaultOsConfigTemplateApi({ name: templateConfigName.value.trim() || '默认模板', collection_config: templateConfig.value });
    await load();
    message.success('默认系统模板已保存，新添加主机将默认使用');
    await previewTemplate();
  } finally {
    templateConfigSaving.value = false;
  }
}

async function previewTemplate() {
  templatePreviewLoading.value = true;
  try {
    templatePreview.value = (await previewOsConfigTemplateApi(templateConfig.value, templateConfigName.value)).preview;
  } finally {
    templatePreviewLoading.value = false;
  }
}

async function saveTemplate() {
  if (!templateName.value.trim()) return message.warning('请输入模板名称');
  await updateOsConfigTemplateApi(editingTemplateId.value, { name: templateName.value.trim(), collection_config: templateFormConfig.value });
  templateModalOpen.value = false;
  message.success('系统模板已保存');
  await load();
  templateConfigTab.value = 'templates';
  templateExportOpen.value = true;
}

async function removeRecord(record: OsConfigRecord) {
  await auditHost(record, 'DELETE', 200, '删除主机记录');
  await deleteOsConfigRecordApi(record.id);
  if (current.value?.id === record.id) current.value = records.value.find((item) => item.id !== record.id) || null;
  message.success('系统配置记录已删除');
  await load();
}

async function removeTemplate(template: OsConfigTemplate) {
  await deleteOsConfigTemplateApi(template.id);
  message.success('系统模板已删除');
  await load();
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
  <Page description="添加主机后仅连接登录，点击采集数据后手动采集，并在查看数据窗口中展示结果。" title="操作系统配置">
    <template #extra>
      <Space>
        <Button @click="openTemplateConfig">系统模板配置</Button>
        <Button type="primary" @click="openAddModal()">添加主机</Button>
      </Space>
    </template>

    <Card class="mb-4" size="small" title="主机列表">
      <Table :columns="recordColumns" :data-source="records" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 10 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'status'"><Tag :color="recordStatus(record) === 'collected' ? 'success' : recordStatus(record) === 'failed' ? 'error' : 'processing'">{{ recordStatus(record) === 'collected' ? '已采集' : recordStatus(record) === 'failed' ? '采集失败' : '待采集' }}</Tag></template>
          <template v-else-if="column.dataIndex === 'system'">{{ record.system.pretty_name || record.system.os_name || '尚未采集' }}{{ record.system.kernel ? ` · ${record.system.kernel}` : '' }}</template>
          <template v-else-if="column.dataIndex === 'ipmi'">
            <template v-if="record.ipmi_enabled !== true"><Tag color="default">未开启</Tag></template>
            <template v-else>
            <Tag :color="record.ipmi_client ? (record.ipmi_client.installed ? 'success' : 'warning') : 'default'">{{ record.ipmi_client ? (record.ipmi_client.installed ? '客户端可用' : 'IPMI工具未安装') : '未检测' }}</Tag>
            <div v-if="record.ipmi_client?.version" class="mt-1 max-w-44 truncate text-xs text-gray-400" :title="record.ipmi_client.version">{{ record.ipmi_client.version }}</div>
            <div v-if="record.ipmi_client?.ibmc" class="mt-1 max-w-44 truncate text-xs" :class="record.ipmi_client.ibmc.present ? 'text-green-600' : 'text-gray-400'" :title="record.ipmi_client.ibmc.present ? `ibmc芯片可用 ${record.ipmi_client.ibmc.version}` : '主机无ibmc芯片'">
              {{ record.ipmi_client.ibmc.present ? `ibmc芯片可用 ${record.ipmi_client.ibmc.version}` : '主机无ibmc芯片' }}
            </div>
            <div class="mt-1 flex flex-wrap gap-1">
              <Button :loading="ipmiRunning === `${record.id}:check`" size="small" type="link" @click="runIpmiAction(record as OsConfigRecord, 'check')">检测</Button>
              <Button v-if="!record.ipmi_client?.installed" :loading="ipmiRunning === `${record.id}:install`" size="small" type="link" @click="runIpmiAction(record as OsConfigRecord, 'install')">安装</Button>
              <Button v-else :loading="ipmiRunning === `${record.id}:uninstall`" danger size="small" type="link" @click="runIpmiAction(record as OsConfigRecord, 'uninstall')">卸载</Button>
            </div>
            </template>
          </template>
          <template v-else-if="column.dataIndex === 'template'">
            <Tag v-if="record.json_path" color="success">已保存</Tag>
            <div v-if="record.json_path" class="mt-1 break-all text-xs text-gray-500">{{ collectionBaseFolder(record.json_path) }}</div>
            <div v-else>{{ record.template_name || record.template?.name || (recordStatus(record) === 'collected' ? '已生成系统模板' : '默认模板') }}</div>
          </template>
          <template v-else-if="column.dataIndex === 'action'">
            <Space wrap :size="4">
              <Button size="small" type="link" @click="showRecord(record as OsConfigRecord)">查看数据</Button>
              <Button size="small" type="link" @click="openEditRecord(record as OsConfigRecord)">编辑</Button>
              <Button :loading="recollecting && collectingRecordId === record.id" size="small" type="link" @click="recollectRecord(record as OsConfigRecord)">{{ recordStatus(record) === 'collected' ? '重新采集' : '采集数据' }}</Button>
              <Button size="small" type="link" @click="openLogs(record as OsConfigRecord)">日志记录</Button>
              <Button :disabled="recordStatus(record) !== 'collected'" size="small" type="link" @click="exportRecord(record as OsConfigRecord, 'json')">导出 JSON</Button>
              <Popconfirm title="确认删除该采集记录？" @confirm="removeRecord(record as OsConfigRecord)"><Button danger size="small" type="link">删除</Button></Popconfirm>
            </Space>
          </template>
        </template>
      </Table>
    </Card>

    <Modal v-model:open="dataViewOpen" :title="`查看数据 · ${current?.name || ''}`" width="1100px" :footer="null">
    <Card v-if="current" size="small">
      <Descriptions bordered size="small" :column="3" class="mb-4">
        <Descriptions.Item label="任务名称">{{ current.name }}</Descriptions.Item>
        <Descriptions.Item label="地址">{{ current.host }}:{{ current.port }}</Descriptions.Item>
        <Descriptions.Item label="操作系统">{{ current.system.pretty_name || current.system.os_name }}</Descriptions.Item>
        <Descriptions.Item label="内核 / 架构" :span="2">{{ current.system.kernel }} / {{ current.system.arch }}</Descriptions.Item>
        <Descriptions.Item label="系统模板">{{ current.template?.name || '已生成' }}</Descriptions.Item>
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
    </Modal>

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
          <Select :options="nics.map((item) => ({ label: `${item.name} · ${item.ip} · ${item.cidr}${item.virtual ? '（虚拟网卡）' : ''}`, value: item.name }))" class="!w-80" placeholder="选择网卡自动填网段" @change="(value: any) => applyNic(String(value))" />
          <Button :loading="scanning" type="primary" @click="scan">开始扫描</Button>
        </div>
      </Card>
      <Card size="small" title="主机列表">
        <template #extra><Button size="small" @click="addHostRow()">添加主机</Button></template>
        <Table :columns="hostColumns" :data-source="rows" row-key="key" size="small" :scroll="{ x: 880 }" :row-selection="{ selectedRowKeys, onChange: (keys: (string | number)[]) => selectedRowKeys = keys.map(String) }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'name'"><Input v-model:value="record.name" placeholder="主机名称" /></template>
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
              <Button danger size="small" type="link" @click="rows = rows.filter((item) => item.key !== record.key)">删除</Button>
            </template>
          </template>
        </Table>
        <div class="mt-3 text-right"><Button :loading="collecting" type="primary" @click="connectSelected">添加主机（{{ selectedRows.length }}）</Button></div>
      </Card>
    </Modal>

    <Modal v-model:open="editRecordOpen" title="编辑主机和采集模板" width="820px" ok-text="保存" :confirm-loading="editRecordSaving" @ok="saveEditRecord">
      <Form layout="vertical">
        <div class="grid grid-cols-2 gap-3">
          <Form.Item label="主机名称"><Input v-model:value="editRecordForm.name" /></Form.Item>
          <Form.Item label="IP 地址"><Input v-model:value="editRecordForm.host" /></Form.Item>
          <Form.Item label="端口"><InputNumber v-model:value="editRecordForm.port" :min="1" :max="65535" class="!w-full" /></Form.Item>
          <Form.Item label="用户名"><Input v-model:value="editRecordForm.username" /></Form.Item>
        </div>
        <Form.Item label="登录密码"><Input.Password v-model:value="editRecordForm.password" placeholder="请输入登录密码" /></Form.Item>
        <Form.Item label="采集数据模板" extra="选择已保存的系统模板，采集时按该模板执行。">
          <Select v-model:value="editRecordForm.template_id" :options="templates.map((item) => ({ label: item.name, value: item.id }))" placeholder="请选择系统模板" />
        </Form.Item>
        <Form.Item label="IPMI 功能" extra="关闭后主机列表显示“未开启”，采集时跳过 IPMI。">
          <Switch v-model:checked="editRecordForm.ipmi_enabled" checked-children="开启" un-checked-children="关闭" />
        </Form.Item>
      </Form>
    </Modal>

    <Modal v-model:open="logModalOpen" :title="`采集日志 · ${logRecord?.host || ''}`" width="900px" :footer="null">
      <Spin :spinning="logLoading">
        <div class="mb-2 font-medium">操作日志</div>
        <pre class="mb-4 max-h-80 min-h-24 overflow-auto rounded bg-[#1e1e1e] p-3 text-xs leading-5 text-[#d4d4d4]"><span v-for="item in operationLogs" :key="item.id" class="block">[{{ formatLogTime(item.timestamp) }}] {{ item.message }}（{{ item.status }}）</span><span v-if="!operationLogs.length" class="text-gray-500">暂无操作日志</span></pre>
        <div class="mb-2 font-medium">采集日志</div>
        <pre class="max-h-80 min-h-24 overflow-auto rounded bg-gray-50 p-3 text-xs leading-5 dark:bg-gray-900">{{ logRecord?.logs.join('\n') || '暂无采集日志' }}</pre>
      </Spin>
    </Modal>

    <Modal v-model:open="collectionProgressOpen" title="数据采集进度" :mask-closable="false" :keyboard="false" :closable="!recollecting" :footer="recollecting ? null : undefined">
      <Spin :spinning="recollecting">
        <div class="mb-4 text-sm">主机：<strong>{{ collectionProgressRecord?.host }}</strong> · 已用时 {{ collectionElapsed }} 秒</div>
        <Steps direction="vertical" size="small" :current="collectionStage" :items="['连接主机并验证登录', '采集操作系统配置', '采集 IPMI 硬件信息', '保存采集结果和模板'].map((title, index) => ({ title, status: !recollecting && !collectionError && index < collectionStage ? 'finish' : index === collectionStage ? 'process' : 'wait' }))" />
        <Alert v-if="collectionError" class="mt-4" type="error" show-icon :message="collectionError" description="请检查主机登录密码和 SSH 服务，修正后重新点击采集。" />
      </Spin>
    </Modal>

    <Modal v-model:open="templateModalOpen" title="编辑系统模板" width="720px" ok-text="保存" @ok="saveTemplate">
      <Form layout="vertical">
        <Form.Item label="模板名称"><Input v-model:value="templateName" /></Form.Item>
        <Card v-if="editingTemplateId" size="small" title="采集项配置">
          <div class="grid grid-cols-2 gap-3">
            <Form.Item v-for="field in collectionFields" :key="field.key" :label="field.label" :extra="field.description">
              <Switch v-model:checked="templateFormConfig[field.key]" :disabled="field.key === 'ibmc' && !templateFormConfig.ibmc_supported" />
            </Form.Item>
          </div>
          <Form.Item label="目标系统支持 iBMC"><Switch v-model:checked="templateFormConfig.ibmc_supported" @change="(checked: boolean | string | number) => { if (!checked) templateFormConfig.ibmc = false; }" /></Form.Item>
        </Card>
      </Form>
    </Modal>

    <Modal v-model:open="templateExportOpen" title="系统模板配置" width="1240px" :footer="null" :body-style="{ maxHeight: '72vh', overflowY: 'auto' }">
      <Tabs v-model:activeKey="templateConfigTab">
        <Tabs.TabPane key="config" tab="采集配置与预览">
          <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card size="small" title="采集项配置">
              <Form layout="vertical">
                <Form.Item label="模板名称">
                  <Input v-model:value="templateConfigName" @change="previewTemplate" />
                </Form.Item>
              </Form>
              <Table
                :columns="[
                  { dataIndex: 'label', key: 'label' },
                  { dataIndex: 'enabled', key: 'enabled', width: 70 },
                ]"
                :data-source="collectionFields"
                row-key="key"
                size="small"
                :pagination="false"
                :show-header="false"
              >
                <template #bodyCell="{ column, record }">
                  <template v-if="column.dataIndex === 'label'">
                    <div class="font-medium">{{ record.label }}</div>
                    <div class="text-xs text-gray-500">{{ record.description }}</div>
                  </template>
                  <template v-else>
                    <Switch
                      :checked="templateConfig[record.key as keyof OsTemplateConfig]"
                      :disabled="record.key === 'ibmc' && !templateConfig.ibmc_supported"
                      @change="(checked: boolean | string | number) => { templateConfig[record.key as keyof OsTemplateConfig] = Boolean(checked); previewTemplate(); }"
                    />
                  </template>
                </template>
              </Table>
              <div class="mt-3 flex items-center justify-between rounded border border-dashed p-3">
                <div>
                  <div class="font-medium">目标系统支持 iBMC</div>
                  <div class="text-xs text-gray-500">开启后才能勾选并采集 iBMC 信息</div>
                </div>
                <Switch :checked="templateConfig.ibmc_supported" @change="(checked: boolean | string | number) => { templateConfig.ibmc_supported = Boolean(checked); if (!checked) templateConfig.ibmc = false; previewTemplate(); }" />
              </div>
              <div class="mt-4 text-right">
                <Button class="mr-2" @click="templateConfigTab = 'templates'">查看已保存模板</Button>
                <Button :loading="templateConfigSaving" type="primary" @click="saveTemplateConfig">保存默认模板</Button>
              </div>
            </Card>
            <Card size="small" title="系统模板数据格式预览">
              <template #extra>
                <Button :loading="templatePreviewLoading" size="small" @click="previewTemplate">刷新预览</Button>
              </template>
              <Alert class="mb-3" type="info" show-icon message="预览数据参考 gpu-install-linux 中的 Ubuntu 22.04 + 8×NVIDIA H20-3e 服务器报告，仅用于展示模板结构。" />
              <Spin :spinning="templatePreviewLoading">
                <pre class="max-h-[62vh] min-h-[420px] overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]">{{ JSON.stringify(templatePreview, null, 2) }}</pre>
              </Spin>
            </Card>
          </div>
        </Tabs.TabPane>
        <Tabs.TabPane key="templates" tab="已保存模板">
          <Table :columns="templateExportColumns" :data-source="templates" row-key="id" size="small" :pagination="{ pageSize: 10 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'name'"><Tag v-if="record.is_default" color="blue" class="mr-1">默认</Tag>{{ record.name }}</template>
              <template v-else-if="column.dataIndex === 'system'">{{ record.is_default ? '新添加主机默认使用' : record.system.pretty_name || record.system.os_name }}</template>
              <template v-else-if="column.dataIndex === 'action'">
                <Space>
                  <Button size="small" type="link" @click="openTemplateEdit(record as OsConfigTemplate)">编辑</Button>
                  <Popconfirm v-if="!record.is_default" title="确认删除该系统模板？" @confirm="removeTemplate(record as OsConfigTemplate)"><Button danger size="small" type="link">删除</Button></Popconfirm>
                </Space>
              </template>
            </template>
          </Table>
          <Empty v-if="!templates.length" description="采集主机后自动生成系统模板" />
        </Tabs.TabPane>
      </Tabs>
    </Modal>
  </Page>
</template>
