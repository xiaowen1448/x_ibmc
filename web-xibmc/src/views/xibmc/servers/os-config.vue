<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Alert, Button, Card, Descriptions, Empty, Form, Input, InputNumber, Modal, Popconfirm, Popover, Progress, Select, Space, Spin, Steps, Switch, Table, Tabs, Tag, message } from 'ant-design-vue';

import { collectOsConfigApi, deleteOsConfigRecordApi, detectOsConfigGpuApi, getGpuJobApi, getOsConfigTemplateConfigApi, getOsIpmiJobApi, installOsConfigGpuApi, listAccountsApi, listLocalNicsApi, listOsConfigRecordsApi, listOsConfigTemplatesApi, previewOsConfigTemplateApi, resolveAccountApi, saveOsConfigTemplateConfigApi, scanOsConfigHostsApi, startOsIpmiJobApi, uninstallOsConfigGpuApi, updateOsConfigRecordApi, type AccountItem, type OsConfigRecord, type OsConfigTemplate, type OsTemplateConfig } from '#/api';
import { downloadFile } from '#/api/download';
import { connectOsConfigHostApi } from '#/api';
import { setOsConfigSshApi } from '#/api';
import { selectOsConfigGpuProfileApi } from '#/api';
import { manageOsIpmiApi } from '#/api';
import { updateOsConfigTemplateApi } from '#/api';
import { getOsConfigRecordCredentialApi, saveDefaultOsConfigTemplateApi } from '#/api';
import { listOperationLogsApi, recordStressOperationApi, type OperationLog } from '#/api';
import { deleteOsConfigTemplateApi } from '#/api';
import { listDomesticGpuProfilesApi, listGpuProfilesApi, type DomesticGpuProfile, type GpuProfile } from '#/api';
import ToolAction from '../shared/ToolAction.vue';
import HardwareInfoTabs from './hardware-info-tabs.vue';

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
const ipmiJobs = ref<Record<string, any>>({});
const gpuRunning = ref('');
const gpuJob = ref<any>(null);
const gpuProfiles = ref<(GpuProfile | DomesticGpuProfile)[]>([]);
const gpuInstallOpen = ref(false);
const gpuInstallRecord = ref<OsConfigRecord | null>(null);
const nvidiaSettingsOpen = ref(false);
const nvidiaSettingsRecord = ref<OsConfigRecord | null>(null);
const nvidiaSettingsProfileId = ref('');
const ascendSettingsOpen = ref(false);
const ascendSettingsRecord = ref<OsConfigRecord | null>(null);
const ascendSettingsProfileId = ref('');
const gpuInstallProfileId = ref('');
const gpuInstallComponents = ref<('driver' | 'cuda' | 'firmware' | 'cann')[]>(['driver', 'cuda']);
const sshRunning = ref('');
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
const identifyingSystems = new Set<string>();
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
  ipmi_fru: true,
  ipmi_lan: true,
  ipmi_chassis: true,
  ipmi_sensors: true,
  ipmi_sel: true,
  ipmi_cpu: true,
  ipmi_pci: true,
  ipmi_mc: true,
  ipmi_sdr: true,
  ipmi_channels: true,
  ipmi_sessions: false,
  ipmi_users: false,
  ipmi_power: true,
  ipmi_firmware: true,
  ipmi_memory: true,
  ipmi_disk: true,
  ipmi_raid: true,
  ipmi_network: true,
  ipmi_gpu: true,
  ibmc: false,
  ibmc_supported: false,
});
const templatePreview = ref<Record<string, any> | null>(null);
const selectedCollectionField = ref('system');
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
  { key: 'ipmi_fru', label: 'IPMI 产品 / 主板信息', description: '厂商、型号、序列号、部件号与主板信息' },
  { key: 'ipmi_lan', label: 'IPMI BMC 网络信息', description: 'BMC IP、MAC、子网掩码与网关' },
  { key: 'ipmi_chassis', label: 'IPMI 电源 / 机箱信息', description: '电源状态、风扇与机箱入侵状态' },
  { key: 'ipmi_sensors', label: 'IPMI 传感器信息', description: '温度、电压、风扇与电源传感器' },
  { key: 'ipmi_sel', label: 'IPMI 系统事件日志', description: 'SEL 硬件事件与故障记录' },
  { key: 'ipmi_cpu', label: 'IPMI CPU 信息', description: '独立采集 CPU 型号、架构、核心数与线程数' },
  { key: 'ipmi_pci', label: 'IPMI PCI 设备', description: '采集 PCI 设备型号、厂商、设备 ID 与驱动' },
  { key: 'ipmi_mc', label: 'IPMI BMC 控制器信息', description: 'BMC 型号、固件、GUID 与设备支持能力' },
  { key: 'ipmi_sdr', label: 'IPMI 传感器原始记录', description: '完整 SDR 传感器记录与读数' },
  { key: 'ipmi_channels', label: 'IPMI 通道信息', description: 'LAN、串口等 IPMI 通道配置' },
  { key: 'ipmi_sessions', label: 'IPMI 会话信息', description: '当前 IPMI 会话与活动连接' },
  { key: 'ipmi_users', label: 'IPMI 用户信息', description: 'IPMI 用户、权限与通道状态' },
  { key: 'ipmi_power', label: 'IPMI 功耗信息', description: 'DCMI 实时功耗、峰值与电源统计' },
  { key: 'ipmi_firmware', label: 'IPMI 固件信息', description: 'BMC 与可升级固件组件状态' },
  { key: 'ipmi_memory', label: 'IPMI 内存信息', description: '内存总量、DIMM 数量、型号与容量' },
  { key: 'ipmi_disk', label: 'IPMI 硬盘信息', description: '物理硬盘、NVMe、型号、序列号与容量' },
  { key: 'ipmi_raid', label: 'IPMI RAID 信息', description: 'RAID 控制器、虚拟盘与硬盘状态' },
  { key: 'ipmi_network', label: 'IPMI 网卡信息', description: '网卡型号、MAC、速率与驱动' },
  { key: 'ipmi_gpu', label: 'IPMI GPU 信息', description: 'GPU 型号、数量、显存、驱动与温度' },
  { key: 'ibmc', label: 'iBMC 信息', description: '目标系统支持时采集 FRU、LAN、机箱、传感器与 SEL' },
];
const visibleCollectionFields = computed(() => collectionFields.filter((field) => !String(field.key).startsWith('ipmi_') && field.key !== 'ibmc'));
const visibleTemplateFields = computed(() => collectionFields.filter((field) => !String(field.key).startsWith('ipmi_') && field.key !== 'ibmc'));
const collectionFieldPreview = computed(() => {
  if (!selectedCollectionField.value) return templatePreview.value;
  const key = selectedCollectionField.value;
  const section = key.startsWith('ipmi_') && key !== 'ipmi_version'
    ? (templatePreview.value?.available_sections ?? templatePreview.value?.sections)?.ipmi_hardware?.[key.replace(/^ipmi_/, '')]
    : (templatePreview.value?.available_sections ?? templatePreview.value?.sections)?.[key];
  return section ?? { enabled: Boolean(templateConfig.value[key as keyof OsTemplateConfig]) };
});
const collectionFieldPreviewTitle = computed(() => selectedCollectionField.value
  ? `${collectionFields.find((field) => field.key === selectedCollectionField.value)?.label || selectedCollectionField.value} · JSON 预览`
  : '完整模板 · JSON 预览');
const ipmiSectionLabels: Record<string, string> = {
  fru: 'IPMI 产品 / 主板信息', lan: 'IPMI BMC 网络信息', chassis: 'IPMI 电源 / 机箱信息',
  sensors: 'IPMI 传感器信息', sel: 'IPMI 系统事件日志（SEL）', cpu: 'IPMI CPU 信息', pci: 'IPMI PCI 设备',
  mc: 'IPMI BMC 控制器信息', sdr: 'IPMI 传感器原始记录', channels: 'IPMI 通道信息', sessions: 'IPMI 会话信息',
  users: 'IPMI 用户信息', power: 'IPMI 功耗信息', firmware: 'IPMI 固件信息', memory: 'IPMI 内存信息',
  disk: 'IPMI 硬盘信息', raid: 'IPMI RAID 信息', network: 'IPMI 网卡信息', gpu: 'IPMI GPU 信息',
};
let sequence = 0;

const recordColumns = [
  { title: '主机名称', dataIndex: 'name', key: 'name', width: 150 },
  { title: 'IP 地址', dataIndex: 'host', key: 'host', width: 140 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 160 },
  { title: '操作系统', dataIndex: 'system', key: 'system', width: 210 },
  { title: 'GPU 驱动', dataIndex: 'gpu', key: 'gpu', width: 560 },
  { title: 'IPMI', dataIndex: 'ipmi', key: 'ipmi', width: 320 },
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

function recordStatusText(record: OsConfigRecord | Record<string, any>) {
  const status = recordStatus(record);
  if (status === 'collected') return '已采集';
  if (status === 'identified') return '已识别';
  if (status === 'failed') return '采集失败';
  return '待采集';
}

function ipmiVersionText(version: string) {
  const firstLine = String(version || '').trim().split(/\r?\n/)[0] || '';
  return firstLine.replace(/^ipmitool\s+(?:version\s+)?/i, '') || '-';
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
    const [recordResult, templateResult, gpuResult, ascendResult] = await Promise.all([listOsConfigRecordsApi(), listOsConfigTemplatesApi(), listGpuProfilesApi(), listDomesticGpuProfilesApi()]);
    records.value = recordResult.records ?? [];
    templates.value = templateResult.templates ?? [];
    gpuProfiles.value = [...(gpuResult.profiles ?? []), ...(ascendResult.profiles ?? [])];
    if (!current.value && records.value[0]) current.value = records.value[0];
    await identifyConnectedSystems();
  } finally {
    loading.value = false;
  }
}

async function identifyConnectedSystems() {
  const targets = records.value.filter((record) => record.connection_status === 'connected' && (!record.system?.pretty_name || !record.system?.arch));
  await Promise.all(targets.map(async (record) => {
    if (identifyingSystems.has(record.id)) return;
    identifyingSystems.add(record.id);
    try {
      const result = await setOsConfigSshApi(record.id, 'connect');
      updateGpuRecord(result.record);
      if (current.value?.id === record.id) current.value = result.record;
    } catch {
      /* 识别失败保留原记录，用户可重新连接或采集 */
    } finally {
      identifyingSystems.delete(record.id);
    }
  }));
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
    message.success(`已添加 ${completed} 台主机，系统版本和架构已自动识别，可点击“采集数据”获取完整配置`);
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

async function ipmiPassword(record: OsConfigRecord) {
  let password = sessionPasswords.get(record.id) ?? '';
  if (!password && record.has_password) password = (await getOsConfigRecordCredentialApi(record.id)).password;
  return password;
}

async function runIpmiAction(record: OsConfigRecord, action: 'check' | 'install' | 'uninstall') {
  const key = `${record.id}:${action}`;
  ipmiRunning.value = key;
  try {
    const password = await ipmiPassword(record);
    if (!password) {
      await auditHost(record, `IPMI${action}`, 400, '未保存主机登录密码，请先在编辑页填写并保存');
      return message.warning('请先在编辑页填写并保存主机登录密码');
    }
    if (action !== 'uninstall' && record.ipmi_enabled !== true) {
      const enabled = await updateOsConfigRecordApi(record.id, { ipmi_enabled: true });
      updateGpuRecord(enabled.record);
      record = enabled.record;
    }
    const started = await startOsIpmiJobApi(action, { record_id: record.id, password });
    sessionPasswords.set(record.id, password);
    ipmiJobs.value[record.id] = { id: started.job_id, action, status: 'running', progress: 0, logs: [], error: '' };
    const deadline = Date.now() + 15 * 60 * 1000;
    while (Date.now() < deadline) {
      const job = await getOsIpmiJobApi(started.job_id);
      ipmiJobs.value[record.id] = job;
      if (job.status !== 'running') break;
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    const finalJob = ipmiJobs.value[record.id];
    if (finalJob.status === 'failed') throw new Error(finalJob.error || 'IPMI 任务执行失败');
    const result = finalJob.result;
    if (!result) throw new Error('IPMI 任务未返回结果');
    record.ipmi_client = { installed: result.installed, binary: result.binary, version: result.version, checked_at: result.checked_at, ibmc: result.ibmc };
    const text = action === 'check' ? (result.installed ? 'IPMI 工具检测完成' : 'IPMI工具未安装') : action === 'install' ? 'IPMI 工具安装完成' : 'IPMI 工具卸载完成';
    await auditHost(record, `IPMI${action}`, 200, text);
    message.success(text);
    return result;
  } catch (error: any) {
    await auditHost(record, `IPMI${action}`, 400, error?.message ?? 'IPMI 操作失败');
    message.error(error?.message ?? 'IPMI 操作失败');
    return null;
  } finally {
    ipmiRunning.value = '';
  }
}

function updateGpuRecord(record: OsConfigRecord) {
  records.value = records.value.map((item) => item.id === record.id ? record : item);
}

async function toggleSsh(record: OsConfigRecord) {
  if (sshRunning.value) return;
  sshRunning.value = record.id;
  try {
    const result = await setOsConfigSshApi(record.id, record.connection_status === 'connected' ? 'disconnect' : 'connect');
    updateGpuRecord(result.record);
    message.success(result.record.connection_status === 'connected' ? 'SSH 已连接' : 'SSH 已断开');
  } catch (error: any) {
    message.error(error?.message ?? 'SSH 操作失败');
    await load();
  } finally {
    sshRunning.value = '';
  }
}

function ipmiSectionRows(section: { output?: string }) {
  const rows = (section.output || '').split('\n').map((line) => {
    const match = line.match(/^([^:=]+?)\s*[:=]\s*(.*)$/);
    return match ? { key: (match[1] || '').trim(), value: (match[2] || '').trim() } : null;
  }).filter((item): item is { key: string; value: string } => Boolean(item));
  return rows;
}

function gpuProfileOptions(record: OsConfigRecord, vendor = '') {
  const system = record.system ?? {};
  const kernel = String(system.kernel || '').toLowerCase();
  const rawArch = String(system.arch || (kernel.includes('aarch64') || kernel.includes('arm64') ? 'aarch64' : kernel.includes('x86_64') ? 'x86_64' : '')).toLowerCase();
  const normalizeArch = (value: string) => value.includes('arm') || value.includes('aarch') ? 'aarch64' : value.includes('x86') || value.includes('amd') ? 'x86_64' : value;
  const arch = normalizeArch(rawArch);
  return gpuProfiles.value.filter((profile) => (!vendor || profile.vendor === vendor) && (!arch || !profile.arch || normalizeArch(profile.arch.toLowerCase()) === arch)).map((profile) => ({
    label: profile.vendor === 'ascend'
      ? `${profile.name} · 驱动 ${profile.driver_version} · CANN ${'cann_version' in profile ? profile.cann_version : ''}`
      : `${profile.name} · 驱动 ${profile.driver_version} · CUDA ${'cuda_version' in profile ? profile.cuda_version : ''}`,
    value: profile.id,
  }));
}

function gpuProfileMismatch(record: OsConfigRecord) {
  if (!record.gpu_info?.profile_id) return false;
  return Boolean(record.gpu_info.profile_mismatch) || !gpuProfileOptions(record).some((profile) => profile.value === record.gpu_info?.profile_id);
}

const selectedGpuInstallProfile = computed(() => {
  return gpuProfiles.value.find((profile) => profile.id === gpuInstallProfileId.value);
});

function openGpuInstall(record: OsConfigRecord, component: 'driver' | 'cuda' | 'firmware' | 'cann' = 'driver', vendor = '') {
  gpuInstallRecord.value = record;
  const currentProfile = gpuProfiles.value.find((item) => item.id === record.gpu_info?.profile_id);
  const profile = currentProfile?.vendor === vendor ? currentProfile : gpuProfiles.value.find((item) => item.vendor === vendor && gpuProfileOptions(record).some((option) => option.value === item.id));
  if (!profile) {
    message.warning(`请先选择${vendor === 'ascend' ? '昇腾' : ' NVIDIA'}驱动 / CANN 版本`);
    openGpuSettings(record, vendor);
    return;
  }
  gpuInstallProfileId.value = profile.id;
  gpuInstallComponents.value = profile?.vendor === 'ascend' ? ['firmware', 'driver', 'cann'] : [component];
  gpuInstallOpen.value = true;
}

function openGpuSettings(record: OsConfigRecord, vendor = '') {
  const currentProfile = gpuProfiles.value.find((item) => item.id === record.gpu_info?.profile_id);
  if (vendor === 'ascend') {
    ascendSettingsRecord.value = record;
    const options = gpuProfileOptions(record, 'ascend');
    ascendSettingsProfileId.value = currentProfile?.vendor === 'ascend' && options.some((option) => option.value === currentProfile.id)
      ? currentProfile.id
      : options[0]?.value || '';
    ascendSettingsOpen.value = true;
    return;
  }
  nvidiaSettingsRecord.value = record;
  const options = gpuProfileOptions(record, 'nvidia');
  nvidiaSettingsProfileId.value = currentProfile?.vendor === 'nvidia' && options.some((option) => option.value === currentProfile.id)
    ? currentProfile.id
    : options[0]?.value || '';
  nvidiaSettingsOpen.value = true;
}

async function saveGpuSettings(vendor: 'nvidia' | 'ascend') {
  const record = vendor === 'ascend' ? ascendSettingsRecord.value : nvidiaSettingsRecord.value;
  const profileId = vendor === 'ascend' ? ascendSettingsProfileId.value : nvidiaSettingsProfileId.value;
  if (!record || !profileId) return message.warning(`请选择${vendor === 'ascend' ? '昇腾驱动 / CANN' : ' NVIDIA 驱动 / CUDA'}版本`);
  try {
    const result = await selectOsConfigGpuProfileApi(record.id, profileId);
    updateGpuRecord(result.record);
    if (vendor === 'ascend') ascendSettingsOpen.value = false;
    else nvidiaSettingsOpen.value = false;
    message.success('驱动 / CUDA 版本已选择');
  } catch (error: any) {
    message.error(error?.message ?? '版本选择失败');
  }
}

function gpuComponents(record: OsConfigRecord) {
  const selectedProfile = gpuProfiles.value.find((item) => item.id === record.gpu_info?.profile_id);
  const kernel = String(record.system?.kernel || '').toLowerCase();
  const rawArch = String(record.system?.arch || (kernel.includes('aarch64') || kernel.includes('arm64') ? 'aarch64' : kernel.includes('x86_64') ? 'x86_64' : '')).toLowerCase();
  const normalizeArch = (value: string) => value.includes('arm') || value.includes('aarch') ? 'aarch64' : value.includes('x86') || value.includes('amd') ? 'x86_64' : value;
  const arch = normalizeArch(rawArch);
  const matchesArch = (profile: GpuProfile | DomesticGpuProfile) => !arch || !profile.arch || normalizeArch(profile.arch.toLowerCase()) === arch;
  const nvidiaProfile = selectedProfile?.vendor === 'nvidia' ? selectedProfile : gpuProfiles.value.find((item) => item.vendor === 'nvidia' && matchesArch(item));
  const ascendProfile = selectedProfile?.vendor === 'ascend' ? selectedProfile : gpuProfiles.value.find((item) => item.vendor === 'ascend' && matchesArch(item));
  const ascendFirmwareVersion = ascendProfile && 'firmware_url' in ascendProfile
    ? ascendProfile.firmware_url?.match(/npu-firmware[_-]([0-9][0-9._-]+?)\.run/i)?.[1] || ''
    : '';
  return [
    { key: 'driver' as const, label: 'NVIDIA 驱动', vendor: 'nvidia', installed: Boolean(record.gpu_info?.driver_installed), version: record.gpu_info?.nvidia_driver_version || (selectedProfile?.vendor === 'nvidia' ? record.gpu_info?.driver_version : '') || nvidiaProfile?.driver_version || '' },
    { key: 'cuda' as const, label: 'CUDA', vendor: 'nvidia', installed: Boolean(record.gpu_info?.cuda_installed), version: record.gpu_info?.nvidia_cuda_version || (selectedProfile?.vendor === 'nvidia' ? record.gpu_info?.cuda_version : '') || (nvidiaProfile && 'cuda_version' in nvidiaProfile ? nvidiaProfile.cuda_version : '') || '' },
    { key: 'firmware' as const, label: '昇腾固件', vendor: 'ascend', installed: Boolean(record.gpu_info?.firmware_installed), version: record.gpu_info?.ascend_firmware_version || (selectedProfile?.vendor === 'ascend' ? record.gpu_info?.firmware_version : '') || ascendFirmwareVersion },
    { key: 'driver' as const, label: '昇腾驱动', vendor: 'ascend', installed: Boolean(record.gpu_info?.ascend_driver_installed), version: record.gpu_info?.ascend_driver_version || (selectedProfile?.vendor === 'ascend' ? record.gpu_info?.driver_version : '') || ascendProfile?.driver_version || '' },
    { key: 'cann' as const, label: '昇腾 CANN', vendor: 'ascend', installed: Boolean(record.gpu_info?.ascend_cann_installed), version: record.gpu_info?.ascend_cann_version || (selectedProfile?.vendor === 'ascend' ? record.gpu_info?.cann_version : '') || (ascendProfile && 'cann_version' in ascendProfile ? ascendProfile.cann_version : '') || '' },
  ];
}

async function detectGpu(record: OsConfigRecord) {
  gpuRunning.value = `${record.id}:detect`;
  try {
    const result = await detectOsConfigGpuApi(record.id);
    updateGpuRecord(result.record);
    message.success(result.gpu_info.models.length ? `检测到 GPU：${result.gpu_info.models.join('、')}` : '未检测到 GPU 硬件');
  } catch (error: any) {
    message.error(error?.message ?? 'GPU 检测失败');
  } finally {
    gpuRunning.value = '';
  }
}

async function runGpuAction(record: OsConfigRecord, action: 'install' | 'uninstall', component: 'driver' | 'cuda' | 'firmware' | 'cann' = 'driver', vendor = '') {
  gpuRunning.value = `${record.id}:${vendor}:${action === 'install' ? gpuInstallComponents.value.join(',') : component}:${action}`;
  gpuJob.value = null;
  try {
    const result = action === 'install' ? await installOsConfigGpuApi(record.id, gpuInstallProfileId.value, gpuInstallComponents.value, vendor) : await uninstallOsConfigGpuApi(record.id, [component], vendor);
    if (action === 'install') gpuInstallOpen.value = false;
    message.success({ content: action === 'install' ? 'GPU 驱动 / CUDA 安装任务已启动' : 'GPU 驱动 / CUDA 卸载任务已启动', key: `os-gpu-${record.id}`, duration: 0 });
    const deadline = Date.now() + 2 * 60 * 60 * 1000;
    while (Date.now() < deadline) {
      const job = await getGpuJobApi(result.job_id);
      gpuJob.value = job;
      if (['done', 'failed', 'stopped'].includes(job.status)) {
        if (job.status === 'done') message.success({ content: action === 'install' ? 'GPU 驱动 / CUDA 安装完成' : 'GPU 驱动 / CUDA 卸载完成', key: `os-gpu-${record.id}` });
        else message.error({ content: job.error || 'GPU 任务执行失败', key: `os-gpu-${record.id}` });
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
    const detected = await detectOsConfigGpuApi(record.id);
    updateGpuRecord(detected.record);
  } catch (error: any) {
    message.error({ content: error?.message ?? 'GPU 操作失败', key: `os-gpu-${record.id}` });
  } finally {
    gpuRunning.value = '';
    gpuJob.value = null;
  }
}

async function recollectRecord(record: OsConfigRecord) {
  const password = await ipmiPassword(record);
  if (!password) return message.warning('请先在编辑页填写并保存主机登录密码');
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
      use_ipmi: record.ipmi_enabled === true,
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
  <Page description="添加主机后自动识别系统版本和架构，点击采集数据获取完整配置；IPMI 在编辑主机或采集模板中开启。" title="操作系统配置">
    <template #extra>
      <Space>
        <Button @click="openTemplateConfig">系统模板配置</Button>
        <Button type="primary" @click="openAddModal()">添加主机</Button>
      </Space>
    </template>

    <Card class="mb-4" size="small" title="主机列表">
      <Table :columns="recordColumns" :data-source="records" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 10 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'status'">
            <div class="space-y-1">
              <div class="text-xs text-gray-500">SSH</div>
              <button type="button" class="flex items-center gap-1 text-xs hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-50" :disabled="sshRunning === record.id" :title="record.connection_message || (record.connection_status === 'connected' ? '点击断开 SSH' : '点击连接 SSH')" @click="toggleSsh(record as OsConfigRecord)">
                <svg v-if="sshRunning === record.id" class="h-4 w-4 shrink-0 animate-spin text-blue-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" opacity="0.25" /><path d="M21 12a9 9 0 0 0-9-9" /></svg>
                <svg v-else-if="record.connection_status === 'connected'" class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></svg>
                <svg v-else class="h-4 w-4 shrink-0 text-red-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m9 9 6 6m0-6-6 6" /></svg>
                <span :class="record.connection_status === 'connected' ? 'text-green-600' : 'text-red-500'">{{ sshRunning === record.id ? '连接中' : record.connection_status === 'connected' ? '已连接' : '已断开' }}</span>
              </button>
              <Tag :color="recordStatus(record) === 'collected' ? 'success' : recordStatus(record) === 'identified' ? 'blue' : recordStatus(record) === 'failed' ? 'error' : 'processing'">{{ recordStatusText(record) }}</Tag>
            </div>
          </template>
          <template v-else-if="column.dataIndex === 'system'">
            <div>{{ record.system.pretty_name || [record.system.os_name, record.system.version_id || record.system.version].filter(Boolean).join(' ') || '尚未采集' }}</div>
            <div v-if="record.system.kernel" class="text-xs text-gray-400">{{ record.system.kernel }}</div>
            <div v-if="record.system.arch" class="font-mono text-xs text-gray-400">{{ record.system.arch }}</div>
          </template>
          <template v-else-if="column.dataIndex === 'gpu'">
            <div class="text-xs">
              <div class="flex flex-wrap items-start gap-2">
                <div v-for="component in gpuComponents(record as OsConfigRecord)" :key="component.label" class="flex min-w-[220px] flex-1 flex-wrap items-center gap-1 px-1 py-1.5">
                  <svg v-if="component.installed" class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></svg>
                  <ToolAction v-else icon="install" :label="`安装${component.label}`" icon-only :loading="gpuRunning === `${record.id}:${component.vendor}:${component.key}:install`" @click="openGpuInstall(record as OsConfigRecord, component.key, component.vendor)" />
                  <span class="min-w-0 truncate font-medium text-gray-600 dark:text-gray-300">{{ component.label }}</span>
                  <span class="shrink-0" :class="component.installed ? 'text-green-600' : 'text-orange-500'">{{ component.installed ? '已安装' : '未安装' }}</span>
                  <span v-if="!gpuProfileMismatch(record as OsConfigRecord)" class="max-w-24 shrink-0 truncate font-mono text-gray-400" :title="component.version">{{ component.version || '-' }}</span>
                  <ToolAction v-if="component.installed" icon="uninstall" :label="`卸载${component.label}`" icon-only danger :loading="gpuRunning === `${record.id}:${component.vendor}:${component.key}:uninstall`" @click="runGpuAction(record as OsConfigRecord, 'uninstall', component.key, component.vendor)" />
                  <ToolAction icon="detect" :label="`检测${component.label}`" icon-only :loading="gpuRunning === `${record.id}:detect`" @click="detectGpu(record as OsConfigRecord)" />
                  <ToolAction icon="config" :label="`选择${component.vendor === 'ascend' ? '昇腾驱动 / CANN' : 'NVIDIA 驱动 / CUDA'}版本`" icon-only @click="openGpuSettings(record as OsConfigRecord, component.vendor)" />
                </div>
              </div>
              <Progress v-if="gpuJob && (gpuRunning.endsWith(':install') || gpuRunning.endsWith(':uninstall'))" :percent="gpuJob.progress || 0" size="small" class="mt-2" />
            </div>
          </template>
          <template v-else-if="column.dataIndex === 'ipmi'">
            <div class="space-y-1 text-xs">
              <template v-if="record.ipmi_enabled !== true">
                <Tag color="default">IPMI 未开启</Tag>
              </template>
              <template v-else>
                <div v-if="record.ipmi_client?.installed" class="flex flex-nowrap items-center gap-1 whitespace-nowrap">
                  <svg class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></svg>
                  <span class="min-w-0 truncate font-medium text-gray-600 dark:text-gray-300">ipmitool</span>
                  <span class="shrink-0 text-green-600">已安装</span>
                  <span class="max-w-24 shrink-0 truncate font-mono text-gray-400" :title="record.ipmi_client.version">{{ ipmiVersionText(record.ipmi_client.version) }}</span>
                  <ToolAction icon="detect" label="检测 IPMI 工具" icon-only :loading="ipmiRunning === `${record.id}:check`" @click="runIpmiAction(record as OsConfigRecord, 'check')" />
                  <ToolAction icon="uninstall" label="卸载 IPMI 工具" icon-only danger :loading="ipmiRunning === `${record.id}:uninstall`" @click="runIpmiAction(record as OsConfigRecord, 'uninstall')" />
                </div>
                <div v-else class="flex flex-nowrap items-center gap-1 whitespace-nowrap">
                  <ToolAction icon="install" label="安装 IPMI 工具" icon-only :loading="ipmiRunning === `${record.id}:install`" @click="runIpmiAction(record as OsConfigRecord, 'install')" />
                  <span class="min-w-0 truncate font-medium text-gray-600 dark:text-gray-300">ipmitool</span>
                  <span class="shrink-0 text-orange-500">未安装</span>
                  <ToolAction icon="detect" label="检测 IPMI 工具" icon-only :loading="ipmiRunning === `${record.id}:check`" @click="runIpmiAction(record as OsConfigRecord, 'check')" />
                </div>
              <div v-if="record.ipmi_client" class="max-w-64 truncate text-xs" :class="record.ipmi_client.ibmc?.present ? 'text-green-600' : 'text-gray-400'">
                {{ record.ipmi_client.ibmc?.present ? `iBMC 可用 ${record.ipmi_client.ibmc.version}` : '未检测到 iBMC芯片' }}
              </div>
              </template>
              <template v-if="ipmiJobs[record.id]">
                <div v-if="ipmiJobs[record.id].status === 'running'" class="mt-1 flex w-16 max-w-full items-center gap-2">
                  <Progress class="min-w-0 flex-1" :percent="ipmiJobs[record.id].progress || 0" size="small" :show-info="false" />
                  <span class="shrink-0 text-xs text-blue-600">{{ ipmiJobs[record.id].progress || 0 }}%</span>
                </div>
                <div v-else-if="ipmiJobs[record.id].status === 'failed'" class="text-xs text-red-500">{{ ipmiJobs[record.id].error }}</div>
              </template>
            </div>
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
        <Tabs.TabPane key="hardware" tab="硬件详情">
          <HardwareInfoTabs v-if="current.hardware" :hardware="current.hardware" />
          <Empty v-else description="暂无硬件详情，请重新采集" />
        </Tabs.TabPane>
        <Tabs.TabPane key="ipmi" tab="IPMI 硬件信息">
          <Alert v-if="current.ipmi.error" class="mb-3" type="error" show-icon :message="current.ipmi.error" />
          <div v-for="(section, key) in current.ipmi.sections" :key="key" class="mb-4">
            <div class="mb-2 font-medium">{{ ipmiSectionLabels[String(key)] || key }} <Tag :color="section.ok ? 'success' : 'error'">{{ section.ok ? '成功' : '失败' }}</Tag></div>
            <Table v-if="ipmiSectionRows(section).length" :data-source="ipmiSectionRows(section)" row-key="key" size="small" :pagination="false" :scroll="{ y: 320 }" :columns="[{ title: '硬件参数', dataIndex: 'key', width: 280 }, { title: '采集信息', dataIndex: 'value' }]" />
            <pre v-else class="max-h-96 overflow-auto rounded bg-[#1e1e1e] p-3 text-xs leading-5 text-[#d4d4d4]">{{ section.output }}</pre>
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
            <template v-else-if="column.dataIndex === 'port'"><InputNumber v-model:value="record.port" :min="1" :max="65535" class="!w-24" /></template>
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
          <Form.Item label="端口"><InputNumber v-model:value="editRecordForm.port" :min="1" :max="65535" class="!w-24" /></Form.Item>
          <Form.Item label="用户名"><Input v-model:value="editRecordForm.username" /></Form.Item>
        </div>
        <Form.Item label="登录密码"><Input.Password v-model:value="editRecordForm.password" placeholder="请输入登录密码" /></Form.Item>
        <Form.Item label="采集数据模板" extra="选择已保存的系统模板，采集时按该模板执行。">
          <Select v-model:value="editRecordForm.template_id" :options="templates.map((item) => ({ label: item.name, value: item.id }))" placeholder="请选择系统模板" />
        </Form.Item>
        <Form.Item label="IPMI 功能" extra="开启后采集时获取 IPMI/iBMC 硬件信息；主机列表显示安装状态。">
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
          <Form.Item label="IPMI 采集" extra="开启后使用该模板的新主机默认启用 IPMI，采集时获取完整 IPMI/iBMC 信息。">
            <Switch v-model:checked="templateFormConfig.ipmi_version" checked-children="开启" un-checked-children="关闭" />
          </Form.Item>
          <div class="grid grid-cols-2 gap-3">
            <Form.Item v-for="field in visibleTemplateFields" :key="field.key" :label="field.label" :extra="field.description">
              <Switch v-model:checked="templateFormConfig[field.key]" :disabled="field.key === 'ibmc' && !templateFormConfig.ibmc_supported" />
            </Form.Item>
          </div>
        </Card>
      </Form>
    </Modal>

    <Modal v-model:open="templateExportOpen" title="系统模板配置" width="1240px" :footer="null" :body-style="{ maxHeight: '72vh', overflowY: 'auto' }">
      <Tabs v-model:activeKey="templateConfigTab">
        <Tabs.TabPane key="config" tab="采集配置与预览">
          <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card size="small" title="采集项配置" class="flex h-[62vh] min-h-0 flex-col">
              <Form layout="vertical">
                <Form.Item label="模板名称">
                  <Input v-model:value="templateConfigName" @change="previewTemplate" />
                </Form.Item>
                <Form.Item label="IPMI 采集" extra="开启后使用该模板的新主机默认启用 IPMI。">
                  <Switch :checked="templateConfig.ipmi_version" @change="(checked: boolean | string | number) => { templateConfig.ipmi_version = Boolean(checked); previewTemplate(); }" checked-children="开启" un-checked-children="关闭" />
                </Form.Item>
              </Form>
              <div class="max-h-[42vh] overflow-y-auto">
              <Table
                :columns="[
                  { dataIndex: 'label', key: 'label' },
                  { dataIndex: 'enabled', key: 'enabled', width: 70 },
                ]"
                :data-source="visibleCollectionFields"
                row-key="key"
                :row-class-name="(record: any) => record.key === selectedCollectionField ? 'bg-blue-50 dark:bg-blue-950/30' : ''"
                size="small"
                :pagination="false"
                :show-header="false"
              >
                <template #bodyCell="{ column, record }">
                  <template v-if="column.dataIndex === 'label'">
                    <button type="button" class="block w-full text-left" @click="selectedCollectionField = record.key">
                      <div class="font-medium">{{ record.label }}</div>
                      <div class="text-xs text-gray-500">{{ record.description }}</div>
                    </button>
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
              </div>
              <div class="mt-4 text-right">
                <Button class="mr-2" @click="templateConfigTab = 'templates'">查看已保存模板</Button>
                <Button :loading="templateConfigSaving" type="primary" @click="saveTemplateConfig">保存默认模板</Button>
              </div>
            </Card>
            <Card size="small" :title="collectionFieldPreviewTitle" class="flex h-[62vh] min-h-0 flex-col">
              <template #extra>
                <Button size="small" @click="selectedCollectionField = ''">完整预览</Button>
              </template>
              <Spin :spinning="templatePreviewLoading" class="min-h-0 flex-1">
                <pre class="h-[52vh] overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]">{{ JSON.stringify(collectionFieldPreview, null, 2) }}</pre>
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
    <Modal v-model:open="nvidiaSettingsOpen" title="选择 NVIDIA 驱动 / CUDA 版本" ok-text="保存选择" @ok="saveGpuSettings('nvidia')">
      <Form layout="vertical">
        <Form.Item label="目标主机"><Input :value="nvidiaSettingsRecord ? `${nvidiaSettingsRecord.name} · ${nvidiaSettingsRecord.host}` : ''" disabled /></Form.Item>
        <Form.Item label="系统类型 / 架构"><Input :value="nvidiaSettingsRecord ? `${nvidiaSettingsRecord.system?.pretty_name || nvidiaSettingsRecord.system?.distro || '-'} · ${nvidiaSettingsRecord.system?.arch || '-'}` : ''" disabled /></Form.Item>
        <Form.Item label="驱动 / CUDA 版本">
          <Select v-model:value="nvidiaSettingsProfileId" class="w-full" :options="nvidiaSettingsRecord ? gpuProfileOptions(nvidiaSettingsRecord, 'nvidia') : []" placeholder="选择 NVIDIA 驱动 / CUDA 组合" />
        </Form.Item>
      </Form>
      <Alert type="info" show-icon message="仅展示与主机架构兼容的 NVIDIA 配置。" />
    </Modal>

    <Modal v-model:open="ascendSettingsOpen" title="选择昇腾驱动 / CANN 版本" ok-text="保存选择" @ok="saveGpuSettings('ascend')">
      <Form layout="vertical">
        <Form.Item label="目标主机"><Input :value="ascendSettingsRecord ? `${ascendSettingsRecord.name} · ${ascendSettingsRecord.host}` : ''" disabled /></Form.Item>
        <Form.Item label="系统类型 / 架构"><Input :value="ascendSettingsRecord ? `${ascendSettingsRecord.system?.pretty_name || ascendSettingsRecord.system?.distro || '-'} · ${ascendSettingsRecord.system?.arch || '-'}` : ''" disabled /></Form.Item>
        <Form.Item label="驱动 / 固件 / CANN 版本">
          <Select v-model:value="ascendSettingsProfileId" class="w-full" :options="ascendSettingsRecord ? gpuProfileOptions(ascendSettingsRecord, 'ascend') : []" placeholder="选择昇腾驱动 / CANN 组合" />
        </Form.Item>
      </Form>
      <Alert type="info" show-icon message="仅展示与主机架构兼容的昇腾配置。" />
    </Modal>

    <Modal v-model:open="gpuInstallOpen" :title="selectedGpuInstallProfile?.vendor === 'ascend' ? '一键安装昇腾固件 / 驱动 / CANN' : '安装 NVIDIA GPU 驱动 / CUDA'" :confirm-loading="gpuRunning === `${gpuInstallRecord?.id}:${gpuInstallComponents.join(',')}:install`" ok-text="开始安装" @ok="gpuInstallRecord && runGpuAction(gpuInstallRecord, 'install', gpuInstallComponents[0] || 'driver', selectedGpuInstallProfile?.vendor)">
      <Form layout="vertical">
        <Form.Item label="目标主机"><Input :value="gpuInstallRecord ? `${gpuInstallRecord.name} · ${gpuInstallRecord.host}` : ''" disabled /></Form.Item>
      </Form>
      <Alert v-if="selectedGpuInstallProfile" class="mb-3" type="info" show-icon :message="selectedGpuInstallProfile.vendor === 'ascend' ? `昇腾驱动 ${selectedGpuInstallProfile.driver_version} · CANN ${'cann_version' in selectedGpuInstallProfile ? selectedGpuInstallProfile.cann_version : ''}` : `NVIDIA 驱动 ${selectedGpuInstallProfile.driver_version} · CUDA ${'cuda_version' in selectedGpuInstallProfile ? selectedGpuInstallProfile.cuda_version : ''}`" description="将安装当前选择版本，安装步骤和日志可在“任务和日志”页面查看。" />
    </Modal>
  </Page>
</template>
