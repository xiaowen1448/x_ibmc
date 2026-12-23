<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';

import { Page } from '@vben/common-ui';

import { Alert, Button, Card, Descriptions, Empty, Form, Input, InputNumber, Modal, Popconfirm, Popover, Progress, Select, Space, Spin, Switch, Table, Tabs, Tag, message } from 'ant-design-vue';

import { deleteOsConfigRecordApi, detectOsConfigGpuApi, getGpuJobApi, getOsConfigLogCollectionApi, getOsConfigTemplateConfigApi, getOsIpmiJobApi, installOsConfigGpuApi, listAccountsApi, listLocalNicsApi, listOsCollectJobsApi, listOsConfigRecordsApi, listOsConfigTemplatesApi, previewOsConfigTemplateApi, resolveAccountApi, resumeGpuJobApi, retryGpuJobApi, saveOsConfigLogCollectionApi, saveOsConfigTemplateConfigApi, scanOsConfigHostsApi, startOsCollectJobApi, startOsIpmiJobApi, uninstallOsConfigGpuApi, updateOsConfigRecordApi, type AccountItem, type LogCollectionConfig, type OsCollectJob, type OsConfigRecord, type OsConfigTemplate, type OsTemplateConfig } from '#/api';
import { downloadFile } from '#/api/download';
import { connectOsConfigHostApi } from '#/api';
import { setOsConfigSshApi } from '#/api';
import { selectOsConfigGpuProfileApi } from '#/api';
import { updateOsConfigTemplateApi } from '#/api';
import { getOsConfigRecordCredentialApi, saveDefaultOsConfigTemplateApi, setDefaultOsConfigTemplateApi } from '#/api';
import { getOsConfigRecordApi } from '#/api';
import { listOperationLogsApi, recordStressOperationApi, type OperationLog } from '#/api';
import { deleteOsConfigTemplateApi } from '#/api';
import { listDomesticGpuProfilesApi, listGpuJobsApi, listGpuProfilesApi, type DomesticGpuProfile, type GpuProfile } from '#/api';
import ToolAction from '../shared/ToolAction.vue';
import HardwareInfoTabs from './hardware-info-tabs.vue';

defineOptions({ name: 'XibmcServersOsConfig' });
const router = useRouter();

interface HostRow {
  key: string;
  name: string;
  host: string;
  port: number;
  openPorts: number[];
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
const portsText = ref('22');
const timeout = ref(1);
const scanLogs = ref<string[]>([]);
const collecting = ref(false);
const dataViewOpen = ref(false);
const ipmiRunning = ref('');
const ipmiJobs = ref<Record<string, any>>({});
const gpuRunning = ref('');
const gpuJobs = ref<Record<string, any>>({});
const gpuDetectionOpen = ref(false);
const gpuDetectionTitle = ref('GPU 检测结果');
const gpuDetectionText = ref('');
const gpuDetectionOk = ref(false);
const gpuProfiles = ref<(GpuProfile | DomesticGpuProfile)[]>([]);
const nvidiaSettingsOpen = ref(false);
const nvidiaSettingsRecord = ref<OsConfigRecord | null>(null);
const nvidiaSettingsProfileId = ref('');
const ascendSettingsOpen = ref(false);
const ascendSettingsRecord = ref<OsConfigRecord | null>(null);
const ascendSettingsProfileId = ref('');
const sshRunning = ref('');
const sshChecking = ref<Record<string, boolean>>({});
const connectionRefreshing = ref(false);
let connectionTimer: ReturnType<typeof setInterval> | undefined;
let gpuJobTimer: ReturnType<typeof setInterval> | undefined;
let collectionJobTimer: ReturnType<typeof setInterval> | undefined;
let restoringGpuJobs = false;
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
const collectionJobs = ref<Record<string, OsCollectJob>>({});
const completedCollectionRecordIds = ref<Record<string, boolean>>({});
let logRefreshTimer: ReturnType<typeof setInterval> | undefined;
let logRefreshAttempts = 0;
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
  log_collect: false,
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
const logCollection = ref<LogCollectionConfig>({ categories: [], sources: [] });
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
  { key: 'log_collect', label: '日志收集', description: '采集完成后自动收集主流 Linux 系统日志并保存到主机目录' },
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
const visibleCollectionFields = computed(() => collectionFields.filter((field) => !String(field.key).startsWith('ipmi_') && !['ibmc', 'log_collect'].includes(String(field.key))));
const visibleTemplateFields = computed(() => collectionFields.filter((field) => !String(field.key).startsWith('ipmi_') && !['ibmc', 'log_collect'].includes(String(field.key))));
const ipmiCollectionFields = computed(() => collectionFields.filter((field) => String(field.key).startsWith('ipmi_')));
const ipmiTemplateFields = computed(() => collectionFields.filter((field) => String(field.key).startsWith('ipmi_')));
const systemConfigAllEnabled = computed(() => visibleCollectionFields.value.some((field) => Boolean(templateConfig.value[field.key])));
const systemTemplateAllEnabled = computed(() => visibleTemplateFields.value.some((field) => Boolean(templateFormConfig.value[field.key])));
const ipmiConfigAllEnabled = computed(() => ipmiCollectionFields.value.some((field) => Boolean(templateConfig.value[field.key])));
const ipmiTemplateAllEnabled = computed(() => ipmiTemplateFields.value.some((field) => Boolean(templateFormConfig.value[field.key])));
const logConfigAllEnabled = computed(() => Boolean(templateConfig.value.log_collect));
const logTemplateAllEnabled = computed(() => Boolean(templateFormConfig.value.log_collect));
const collectionFieldPreview = computed(() => {
  if (!selectedCollectionField.value) return templatePreview.value;
  const key = selectedCollectionField.value;
  if (key === 'log_collect') {
    return {
      enabled: Boolean(templateConfig.value.log_collect),
      categories: logCollection.value.categories,
      sources: logCollection.value.sources,
    };
  }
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
  { title: '主机名称', dataIndex: 'name', key: 'name' },
  { title: 'IP 地址', dataIndex: 'host', key: 'host' },
  { title: '状态', dataIndex: 'status', key: 'status' },
  { title: '操作系统', dataIndex: 'system', key: 'system' },
  { title: 'GPU 驱动', dataIndex: 'gpu', key: 'gpu' },
  { title: 'IPMI', dataIndex: 'ipmi', key: 'ipmi' },
  { title: '操作', dataIndex: 'action', key: 'action' },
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
  { title: '数据模板', dataIndex: 'json_path', key: 'json_path', width: 360 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 180 },
];
const systemRows = computed(() => current.value ? Object.entries(current.value.system).map(([key, value]) => ({ key, label: key, value })) : []);
const gpuDetailRows = computed(() => {
  const nvlink = current.value?.system?.gpu_nvlink || {};
  return [
    { key: 'available', label: 'NVLink 可用', value: nvlink.available === true ? '是' : nvlink.available === false ? '否' : '未采集' },
    { key: 'active_links', label: 'Active 链路数', value: nvlink.active_links ?? '—' },
    { key: 'topology', label: 'NVLink 拓扑', value: nvlink.topology || '未采集' },
    { key: 'status', label: 'NVLink 链路状态', value: nvlink.status || '未采集' },
    { key: 'counters', label: 'NVLink 计数器', value: nvlink.counters || '未采集' },
    { key: 'kernel_modules', label: 'NVIDIA / NVLink 内核模组', value: nvlink.kernel_modules || '未采集' },
    { key: 'nvswitch_devices', label: 'NVSwitch 设备', value: nvlink.nvswitch_devices || '未采集' },
    { key: 'fabric_manager', label: 'NVIDIA Fabric Manager', value: nvlink.fabric_manager || '未采集' },
  ];
});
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

async function load() {
  loading.value = true;
  try {
    const [recordResult, templateResult, gpuResult, ascendResult] = await Promise.all([listOsConfigRecordsApi(), listOsConfigTemplatesApi(), listGpuProfilesApi(), listDomesticGpuProfilesApi()]);
    records.value = recordResult.records ?? [];
    templates.value = templateResult.templates ?? [];
    gpuProfiles.value = [...(gpuResult.profiles ?? []), ...(ascendResult.profiles ?? [])];
    if (!current.value && records.value[0]) current.value = records.value[0];
    void refreshConnectionStates();
    void restoreGpuJobs();
  } finally {
    loading.value = false;
  }
}

async function restoreGpuJobs() {
  if (restoringGpuJobs) return;
  restoringGpuJobs = true;
  try {
    await Promise.all(records.value.map(async (record) => {
      let hostId = record.gpu_info?.stress_host_id;
      const lastJobId = record.gpu_info?.last_job_id;
      if (!lastJobId) {
        delete gpuJobs.value[record.id];
        return;
      }
      if (!hostId && record.gpu_info?.last_job_id) {
        try {
          const allJobs = await listGpuJobsApi();
          hostId = allJobs.jobs?.find((job) => job.id === record.gpu_info?.last_job_id)?.host_id || '';
        } catch {
          hostId = '';
        }
      }
      if (!hostId) return;
      try {
        const result = await listGpuJobsApi(hostId);
        const jobs = result.jobs || [];
        const job = jobs.find((item) => item.id === lastJobId);
        if (job) gpuJobs.value[record.id] = job;
        else delete gpuJobs.value[record.id];
      } catch {
        /* 保留已有任务状态 */
      }
    }));
  } finally {
    restoringGpuJobs = false;
  }
}

function gpuJobFor(record: OsConfigRecord, component: { key: string; vendor: string }) {
  const job = gpuJobs.value[record.id];
  if (!job) return null;
  const components = job.components || [];
  const jobVendor = job.vendor || job.profile?.vendor
    || (components.some((key: string) => ['firmware', 'cann'].includes(key)) ? 'ascend' : 'nvidia');
  if (jobVendor !== component.vendor) return null;
  return !components.length || components.includes(component.key) ? job : null;
}

async function refreshConnectionStates() {
  if (connectionRefreshing.value) return;
  const targets = [...records.value];
  if (!targets.length) return;
  connectionRefreshing.value = true;
  let cursor = 0;
  const worker = async () => {
    while (cursor < targets.length) {
        const record = targets[cursor];
        cursor += 1;
        if (!record) continue;
      sshChecking.value[record.id] = true;
      record.connection_status = 'connecting';
      try {
        const result = await setOsConfigSshApi(record.id, 'connect', true);
        updateGpuRecord(result.record);
        if (current.value?.id === record.id) current.value = result.record;
      } catch (error: any) {
        try {
          const latest = (await getOsConfigRecordApi(record.id)).record;
          updateGpuRecord(latest);
          if (current.value?.id === record.id) current.value = latest;
        } catch {
          record.connection_status = 'disconnected';
          record.connection_message = error?.message || 'SSH 连接失败';
          record.connection_checked_at = Date.now() / 1000;
          if (current.value?.id === record.id) current.value = { ...record };
        }
      } finally {
        delete sshChecking.value[record.id];
      }
    }
  };
  try {
    await Promise.all(Array.from({ length: Math.min(4, targets.length) }, worker));
  } finally {
    connectionRefreshing.value = false;
  }
}

function addHostRow(host = '') {
  const key = `host-${Date.now()}-${rows.value.length}`;
  rows.value.push({ key, name: host, host, port: 22, openPorts: [], username: 'root', password: '', accountId: '' });
  selectedRowKeys.value.push(key);
}

function openAddModal() {
  batchScan.value = false;
  portsText.value = '22';
  timeout.value = 1;
  scanLogs.value = [];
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
  const ports = portsText.value.split(/[,，\s]+/).filter(Boolean).map(Number);
  if (!ports.length || ports.some((port) => !Number.isInteger(port) || port < 1 || port > 65535)) {
    return message.warning('扫描端口格式不正确');
  }
  scanning.value = true;
  scanLogs.value = [];
  const log = (text: string) => scanLogs.value.push(`[${new Date().toLocaleTimeString('zh-CN', { hour12: false })}] ${text}`);
  log(`开始扫描，目标 ${payload.length} 个，端口 ${ports.join(',')}，超时 ${timeout.value}s`);
  try {
    const result = await scanOsConfigHostsApi({ targets: payload, ports, timeout: timeout.value });
    const scanned = result.hosts ?? [];
    log(`扫描完成，发现 ${scanned.length} 台 SSH 主机`);
    const existing = new Set(rows.value.map((row) => row.host.trim()).filter(Boolean));
    let added = 0;
    for (const item of scanned) {
      if (existing.has(item.host)) continue;
      const blank = rows.value.find((row) => !row.host.trim());
      if (blank) {
        blank.host = item.host;
        blank.name ||= item.host;
        blank.port = item.port;
        blank.openPorts = item.open_ports ?? [];
      } else {
        addHostRow(item.host);
        rows.value.at(-1)!.port = item.port;
        rows.value.at(-1)!.openPorts = item.open_ports ?? [];
      }
      log(`${item.host} 可用端口：${(item.open_ports ?? [item.port]).join(',')}`);
      existing.add(item.host);
      added += 1;
    }
    message.success(`扫描完成，填充 ${added} 台主机`);
  } catch (error: any) {
    log(`扫描失败：${error?.message ?? '未知错误'}`);
    message.error(error?.message ?? '扫描失败');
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
  try {
    current.value = (await getOsConfigRecordApi(record.id)).record;
  } catch {
    current.value = record;
  }
  dataViewOpen.value = true;
}

watch(dataViewOpen, (open) => {
  if (logRefreshTimer) clearInterval(logRefreshTimer);
  logRefreshTimer = undefined;
  if (!open) return;
  logRefreshAttempts = 0;
  logRefreshTimer = setInterval(async () => {
    if (!current.value?.last_log_job_id || logRefreshAttempts >= 20) return;
    logRefreshAttempts += 1;
    try {
      const updated = (await getOsConfigRecordApi(current.value.id)).record;
      current.value = updated;
      records.value = records.value.map((item) => item.id === updated.id ? updated : item);
      if ((updated.log_files?.length || 0) > 1) {
        if (logRefreshTimer) clearInterval(logRefreshTimer);
        logRefreshTimer = undefined;
      }
    } catch {
      /* 保留当前数据，下一次轮询重试 */
    }
  }, 3000);
});

function exportRecord(record: OsConfigRecord) {
  void auditHost(record, 'EXPORT', 200, '导出采集数据 ZIP');
  const suffix = Math.random().toString(16).slice(2, 10);
  void downloadFile(`/os-config/records/${encodeURIComponent(record.id)}/export`, {
    params: { format: 'zip' },
    filename: `${record.name || record.host}_${suffix}.zip`,
  });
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

async function installComponent(record: OsConfigRecord, component: 'driver' | 'cuda' | 'firmware' | 'cann', vendor: string) {
  const currentProfile = gpuProfiles.value.find((item) => item.id === record.gpu_info?.profile_id);
  const profile = currentProfile?.vendor === vendor ? currentProfile : gpuProfiles.value.find((item) => item.vendor === vendor && gpuProfileOptions(record).some((option) => option.value === item.id));
  if (!profile) {
    message.warning(`请先选择${vendor === 'ascend' ? '昇腾' : ' NVIDIA'}驱动 / CANN 版本`);
    openGpuSettings(record, vendor);
    return;
  }
  const components: ('driver' | 'firmware' | 'cuda' | 'cann')[] = vendor === 'ascend' && component === 'driver' ? ['driver', 'firmware'] : [component];
  await runGpuAction(record, 'install', component, vendor, components, profile.id);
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
  return [
    { key: 'driver' as const, label: 'NVIDIA 驱动', vendor: 'nvidia', installed: Boolean(record.gpu_info?.driver_installed), version: record.gpu_info?.nvidia_driver_version || (selectedProfile?.vendor === 'nvidia' ? record.gpu_info?.driver_version : '') || nvidiaProfile?.driver_version || '' },
    { key: 'cuda' as const, label: 'CUDA', vendor: 'nvidia', installed: Boolean(record.gpu_info?.cuda_installed), version: record.gpu_info?.nvidia_cuda_version || (selectedProfile?.vendor === 'nvidia' ? record.gpu_info?.cuda_version : '') || (nvidiaProfile && 'cuda_version' in nvidiaProfile ? nvidiaProfile.cuda_version : '') || '' },
    { key: 'driver' as const, label: '昇腾驱动', vendor: 'ascend', installed: Boolean(record.gpu_info?.ascend_driver_installed && record.gpu_info?.firmware_installed), version: record.gpu_info?.ascend_driver_version || (selectedProfile?.vendor === 'ascend' ? record.gpu_info?.driver_version : '') || ascendProfile?.driver_version || '' },
    { key: 'cann' as const, label: '昇腾 CANN', vendor: 'ascend', installed: Boolean(record.gpu_info?.ascend_cann_installed), version: record.gpu_info?.ascend_cann_version || (selectedProfile?.vendor === 'ascend' ? record.gpu_info?.cann_version : '') || (ascendProfile && 'cann_version' in ascendProfile ? ascendProfile.cann_version : '') || '' },
  ];
}

async function detectGpu(record: OsConfigRecord, component: 'driver' | 'cuda' | 'firmware' | 'cann' = 'driver', vendor = 'nvidia') {
  gpuRunning.value = `${record.id}:${vendor}:${component}:detect`;
  try {
    const result = await detectOsConfigGpuApi(record.id, vendor, component);
    updateGpuRecord(result.record);
    gpuDetectionTitle.value = `${vendor === 'ascend' ? '昇腾' : 'NVIDIA'} ${component.toUpperCase()} 检测结果`;
    gpuDetectionText.value = result.detection?.detail || result.gpu_info.environment_error || '检测完成';
    gpuDetectionOk.value = result.detection?.ok ?? false;
    gpuDetectionOpen.value = true;
  } catch (error: any) {
    message.error(error?.message ?? 'GPU 检测失败');
  } finally {
    gpuRunning.value = '';
  }
}

async function detectAscendEnvironment(record: OsConfigRecord) {
  gpuRunning.value = `${record.id}:ascend:detect`;
  try {
    const result = await detectOsConfigGpuApi(record.id);
    updateGpuRecord(result.record);
    gpuDetectionTitle.value = '昇腾环境检测结果';
    gpuDetectionText.value = result.gpu_info.environment_error || result.detection?.detail || '检测完成';
    gpuDetectionOk.value = Boolean(result.gpu_info.ascend_driver_installed && result.gpu_info.firmware_installed && result.gpu_info.ascend_cann_installed);
    gpuDetectionOpen.value = true;
  } catch (error: any) {
    message.error(error?.message ?? 'GPU 检测失败');
  } finally {
    gpuRunning.value = '';
  }
}

async function runGpuAction(
  record: OsConfigRecord,
  action: 'install' | 'uninstall',
  component: 'driver' | 'cuda' | 'firmware' | 'cann' = 'driver',
  vendor = '',
  components?: ('driver' | 'cuda' | 'firmware' | 'cann')[],
  profileId?: string,
) {
  const selectedComponents = [...(components || [component])];
  if (vendor === 'ascend' && selectedComponents.includes('driver') && !selectedComponents.includes('firmware')) {
    selectedComponents.push('firmware');
  }
  const selectedProfileId = profileId || record.gpu_info?.profile_id || '';
  gpuRunning.value = `${record.id}:${vendor}:${selectedComponents.join(',')}:${action}`;
  gpuJobs.value[record.id] = { id: '', kind: action, action, vendor, components: selectedComponents, status: 'running', progress: 0, logs: [], error: '' };
  try {
    const result = action === 'install'
      ? await installOsConfigGpuApi(record.id, selectedProfileId, selectedComponents, vendor)
      : await uninstallOsConfigGpuApi(record.id, selectedComponents, vendor);
    record = {
      ...record,
      gpu_info: { ...(record.gpu_info || {}), ...(result.gpu_info || {}) },
    };
    updateGpuRecord(record);
    gpuJobs.value[record.id] = { id: result.job_id, kind: action, action, vendor, components: selectedComponents, status: 'running', progress: 0, logs: [], error: '' };
    message.success({ content: action === 'install' ? 'GPU 驱动 / CUDA 安装任务已启动' : 'GPU 驱动 / CUDA 卸载任务已启动', key: `os-gpu-${record.id}`, duration: 0 });
    const deadline = Date.now() + 2 * 60 * 60 * 1000;
    while (Date.now() < deadline) {
      const job = await getGpuJobApi(result.job_id);
      gpuJobs.value[record.id] = job;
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
    gpuJobs.value[record.id] = { id: '', kind: action, action, vendor, components: selectedComponents, status: 'failed', progress: 0, logs: [], error: error?.message || 'GPU 操作失败' };
    message.error({ content: error?.message ?? 'GPU 操作失败', key: `os-gpu-${record.id}` });
  } finally {
    gpuRunning.value = '';
  }
}

async function retryGpuJob(record: OsConfigRecord, component: 'driver' | 'cuda' | 'firmware' | 'cann', vendor: string) {
  const job = gpuJobFor(record, { key: component, vendor });
  if (job?.kind === 'install') {
    try {
      await retryGpuJobApi(job.id);
      gpuJobs.value[record.id] = await getGpuJobApi(job.id);
      message.success({ content: '已开始重试，成功步骤将自动跳过', key: `os-gpu-retry-${job.id}` });
    } catch (error: any) {
      message.error({ content: error?.message ?? '重试任务失败', key: `os-gpu-retry-${job.id}` });
    }
    return;
  }
  if (job?.kind === 'uninstall') await runGpuAction(record, 'uninstall', component, vendor);
  else await installComponent(record, component, vendor);
}

async function resumeGpuJob(record: OsConfigRecord, component: 'driver' | 'cuda' | 'firmware' | 'cann', vendor: string) {
  const job = gpuJobFor(record, { key: component, vendor });
  if (!job || job.status !== 'paused') return;
  try {
    await resumeGpuJobApi(job.id);
    gpuJobs.value[record.id] = await getGpuJobApi(job.id);
    message.success({ content: '任务已继续执行', key: `os-gpu-resume-${job.id}` });
  } catch (error: any) {
    message.error({ content: error?.message ?? '继续任务失败', key: `os-gpu-resume-${job.id}` });
  }
}

async function refreshCollectionJobs(notify = true) {
  try {
    const response = await listOsCollectJobsApi();
    const latestRecordIds = new Set<string>();
    for (const job of response.jobs) {
      if (!job.record_id) continue;
      if (latestRecordIds.has(job.record_id)) continue;
      latestRecordIds.add(job.record_id);
      const previous = collectionJobs.value[job.record_id];
      if (previous?.status === 'running' && !previous.id) continue;
      if (previous?.id && job.created_at < previous.created_at) continue;
      collectionJobs.value[job.record_id] = job;
      if (job.status === 'done') {
        completedCollectionRecordIds.value[job.record_id] = true;
        if (notify && previous?.status === 'running') {
          if (job.result) {
            current.value = job.result;
            records.value = records.value.map((item) => item.id === job.record_id ? job.result! : item);
          }
          message.success('采集数据已更新');
          await auditHost(job.result || { id: job.record_id, host: job.host } as OsConfigRecord, 'COLLECT_DONE', 200, '采集数据已更新');
          await load();
        }
      } else if (job.status === 'failed' && notify && previous?.status === 'running') {
        const detail = job.error || '采集失败';
        message.error(detail);
        await auditHost({ id: job.record_id, host: job.host } as OsConfigRecord, 'COLLECT_FAILED', 400, detail);
      }
    }
  } catch {
    /* 轮询失败保留当前任务状态 */
  }
}

async function recollectRecord(record: OsConfigRecord) {
  if (collectionJobs.value[record.id]?.status === 'running') return;
  const selectedTemplate = templates.value.find((item) => item.id === record.template_id);
  const collectionConfig = selectedTemplate?.collection_config ?? record.collection_config ?? templateConfig.value;
  const hasCategory = Object.entries(collectionConfig).some(([key, value]) => key !== 'ibmc_supported' && Boolean(value));
  if (!hasCategory) {
    message.warning('未配置采集类别');
    return;
  }
  const password = await ipmiPassword(record);
  if (!password) return message.warning('请先在编辑页填写并保存主机登录密码');
  completedCollectionRecordIds.value[record.id] = false;
  collectionJobs.value[record.id] = {
    id: '', record_id: record.id, name: record.name, host: record.host,
    status: 'running', progress: 0, logs: [], error: '', created_at: Date.now() / 1000,
    updated_at: Date.now() / 1000, finished_at: 0,
  };
  await auditHost(record, 'COLLECT_START', 200, '开始采集数据');
  try {
    const started = await startOsCollectJobApi({
      record_id: record.id,
      name: record.name,
      host: record.host,
      port: record.port,
      username: record.username,
      password,
      use_ipmi: record.ipmi_enabled === true,
      collection_config: selectedTemplate ? undefined : collectionConfig,
    });
    collectionJobs.value[record.id] = { ...collectionJobs.value[record.id]!, id: started.job_id };
  } catch (error: any) {
    const detail = error?.message ?? '采集失败';
    const failedMessage = /authentication|No authentication methods/i.test(detail) ? `SSH 认证失败：${detail}。请检查用户名和密码。` : detail;
    collectionJobs.value[record.id] = { ...collectionJobs.value[record.id]!, status: 'failed', error: failedMessage };
    message.error(failedMessage);
    await auditHost(record, 'COLLECT_FAILED', 400, failedMessage);
  }
}

onBeforeUnmount(() => {
  if (logRefreshTimer) clearInterval(logRefreshTimer);
  if (connectionTimer) clearInterval(connectionTimer);
  if (gpuJobTimer) clearInterval(gpuJobTimer);
  if (collectionJobTimer) clearInterval(collectionJobTimer);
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
    const [result, logResult] = await Promise.all([getOsConfigTemplateConfigApi(), getOsConfigLogCollectionApi()]);
    templateConfig.value = result.config;
    logCollection.value = logResult;
  } catch {
    /* 保留默认配置 */
  }
  await previewTemplate();
}

async function saveTemplateConfig() {
  templateConfigSaving.value = true;
  try {
    templateConfig.value = (await saveOsConfigTemplateConfigApi(templateConfig.value)).config;
    logCollection.value = await saveOsConfigLogCollectionApi(
      Object.fromEntries(logCollection.value.categories.map((category) => [category.key, category.enabled])),
    );
    await saveDefaultOsConfigTemplateApi({ name: templateConfigName.value.trim() || '默认模板', collection_config: templateConfig.value });
    await load();
    message.success('默认系统模板已保存，新添加主机将默认使用');
    await previewTemplate();
  } finally {
    templateConfigSaving.value = false;
  }
}

async function toggleLogCategory(category: LogCollectionConfig['categories'][number], enabled: boolean) {
  category.enabled = enabled;
  try {
    logCollection.value = await saveOsConfigLogCollectionApi(
      Object.fromEntries(logCollection.value.categories.map((item) => [item.key, item.enabled])),
    );
    if (selectedCollectionField.value === 'log_collect') await previewTemplate();
  } catch (error: any) {
    category.enabled = !enabled;
    message.error(error?.message || '日志分类配置保存失败');
  }
}

function toggleSystemFields(config: OsTemplateConfig, enabled: boolean) {
  for (const field of visibleCollectionFields.value) config[field.key] = enabled;
}

function toggleIpmiFields(config: OsTemplateConfig, enabled: boolean) {
  for (const field of ipmiCollectionFields.value) config[field.key] = enabled;
}

async function toggleAllLogCategories(enabled: boolean) {
  for (const category of logCollection.value.categories) category.enabled = enabled;
  try {
    logCollection.value = await saveOsConfigLogCollectionApi(
      Object.fromEntries(logCollection.value.categories.map((category) => [category.key, category.enabled])),
    );
  } catch (error: any) {
    message.error(error?.message || '日志分类配置保存失败');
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

async function setTemplateDefault(template: OsConfigTemplate) {
  await setDefaultOsConfigTemplateApi(template.id);
  message.success(`“${template.name}”已设为默认模板`);
  await load();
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
  await refreshCollectionJobs(false);
  collectionJobTimer = setInterval(() => void refreshCollectionJobs(), 3000);
  connectionTimer = setInterval(() => void refreshConnectionStates(), 60_000);
  gpuJobTimer = setInterval(() => {
    const hasConnectedActiveJob = Object.entries(gpuJobs.value).some(([recordId, job]) => {
      const record = records.value.find((item) => item.id === recordId);
      return record?.connection_status === 'connected' && ['running', 'paused'].includes(job.status);
    });
    if (hasConnectedActiveJob) {
      void restoreGpuJobs();
    }
  }, 3000);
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
  <Page title="操作系统配置">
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
              <button type="button" class="flex items-center gap-1 text-xs hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-50" :disabled="sshRunning === record.id || sshChecking[record.id]" :title="record.connection_message || (record.connection_status === 'connected' ? '点击断开 SSH' : '点击连接 SSH')" @click="toggleSsh(record as OsConfigRecord)">
                <svg v-if="sshRunning === record.id || sshChecking[record.id]" class="h-4 w-4 shrink-0 animate-spin text-blue-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" opacity="0.25" /><path d="M21 12a9 9 0 0 0-9-9" /></svg>
                <svg v-else-if="record.connection_status === 'connected'" class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></svg>
                <svg v-else class="h-4 w-4 shrink-0 text-red-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m9 9 6 6m0-6-6 6" /></svg>
                <span :class="record.connection_status === 'connected' ? 'text-green-600' : record.connection_status === 'connecting' ? 'text-blue-600' : 'text-red-500'">{{ sshRunning === record.id ? '连接中' : sshChecking[record.id] ? '检测中' : record.connection_status === 'connected' ? '已连接' : '已断开' }}</span>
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
              <div class="flex flex-wrap items-start gap-0">
                <div v-for="component in gpuComponents(record as OsConfigRecord)" :key="component.label" class="flex min-w-0 flex-1 basis-[220px] flex-col whitespace-nowrap px-1 py-0.5">
                  <div class="flex w-full min-w-0 flex-nowrap items-center gap-1">
                    <svg v-if="gpuJobFor(record as OsConfigRecord, component)?.status === 'running'" class="h-4 w-4 shrink-0 animate-spin text-blue-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                      <circle cx="12" cy="12" r="9" opacity="0.25" /><path d="M21 12a9 9 0 0 0-9-9" />
                    </svg>
                    <button
                      v-else-if="gpuJobFor(record as OsConfigRecord, component)?.status === 'paused'"
                      type="button"
                      class="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-orange-500 hover:bg-orange-50 hover:text-orange-600"
                      title="继续执行任务"
                      @click.stop="resumeGpuJob(record as OsConfigRecord, component.key, component.vendor)"
                    >
                      <svg class="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                        <path d="M8 5v14l11-7z" />
                      </svg>
                    </button>
                    <button
                      v-else-if="gpuJobFor(record as OsConfigRecord, component)?.status === 'failed'"
                      type="button"
                      class="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-red-600 hover:bg-red-50"
                      :title="`重试${component.label}任务`"
                      @click="retryGpuJob(record as OsConfigRecord, component.key, component.vendor)"
                    >
                      <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                        <path d="M20 11a8 8 0 0 0-14-5L3 9m0-5v5h5M4 13a8 8 0 0 0 14 5l3-3m0 5v-5h-5" />
                      </svg>
                    </button>
                    <svg v-else-if="component.installed" class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></svg>
                    <ToolAction v-else icon="install" :label="`安装${component.label}`" icon-only :loading="gpuRunning === `${record.id}:${component.vendor}:${component.key}:install`" @click="installComponent(record as OsConfigRecord, component.key, component.vendor)" />
                    <ToolAction v-if="component.vendor !== 'ascend' || component.key === 'driver'" icon="detect" :label="component.vendor === 'ascend' ? '检测昇腾环境' : `检测${component.label}`" icon-only :loading="gpuRunning === `${record.id}:${component.vendor}:detect`" @click="component.vendor === 'ascend' ? detectAscendEnvironment(record as OsConfigRecord) : detectGpu(record as OsConfigRecord, component.key, component.vendor)" />
                    <ToolAction v-if="component.installed" icon="uninstall" :label="`卸载${component.label}`" icon-only danger :loading="gpuRunning === `${record.id}:${component.vendor}:${component.key}:uninstall`" @click="runGpuAction(record as OsConfigRecord, 'uninstall', component.key, component.vendor)" />
                    <ToolAction icon="config" :label="`选择${component.vendor === 'ascend' ? '昇腾驱动 / CANN' : 'NVIDIA 驱动 / CUDA'}版本`" icon-only @click="openGpuSettings(record as OsConfigRecord, component.vendor)" />
                    <ToolAction v-if="gpuJobFor(record as OsConfigRecord, component)" icon="info" label="查看执行任务" icon-only @click="router.push('/xibmc/execution')" />
                    <span class="min-w-0 truncate font-medium text-gray-600 dark:text-gray-300" :title="component.label">{{ component.label }}</span>
                    <span class="shrink-0" :class="component.installed ? 'text-green-600' : 'text-orange-500'">{{ component.installed ? '已安装' : '未安装' }}</span>
                    <span v-if="!gpuProfileMismatch(record as OsConfigRecord)" class="min-w-0 flex-1 truncate text-left font-mono text-gray-400" :title="component.version">{{ component.version || '-' }}</span>
                  </div>
                  <div v-if="['running', 'paused'].includes(gpuJobFor(record as OsConfigRecord, component)?.status)" class="mt-1 flex w-32 max-w-full items-center gap-2 pl-5">
                    <Progress class="min-w-0 flex-1" :percent="gpuJobFor(record as OsConfigRecord, component)?.progress || 0" size="small" :show-info="false" />
                    <span class="shrink-0 text-xs" :class="gpuJobFor(record as OsConfigRecord, component)?.status === 'paused' ? 'text-orange-600' : 'text-blue-600'">{{ gpuJobFor(record as OsConfigRecord, component)?.progress || 0 }}%</span>
                  </div>
                </div>
              </div>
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
                  <ToolAction icon="detect" label="检测 IPMI 工具" icon-only :loading="ipmiRunning === `${record.id}:check`" @click="runIpmiAction(record as OsConfigRecord, 'check')" />
                  <ToolAction icon="uninstall" label="卸载 IPMI 工具" icon-only danger :loading="ipmiRunning === `${record.id}:uninstall`" @click="runIpmiAction(record as OsConfigRecord, 'uninstall')" />
                  <span class="min-w-0 truncate font-medium text-gray-600 dark:text-gray-300">ipmitool</span>
                  <span class="shrink-0 text-green-600">已安装</span>
                  <span class="max-w-24 shrink-0 truncate font-mono text-gray-400" :title="record.ipmi_client.version">{{ ipmiVersionText(record.ipmi_client.version) }}</span>
                </div>
                <div v-else class="flex flex-nowrap items-center gap-1 whitespace-nowrap">
                  <ToolAction icon="install" label="安装 IPMI 工具" icon-only :loading="ipmiRunning === `${record.id}:install`" @click="runIpmiAction(record as OsConfigRecord, 'install')" />
                  <ToolAction icon="detect" label="检测 IPMI 工具" icon-only :loading="ipmiRunning === `${record.id}:check`" @click="runIpmiAction(record as OsConfigRecord, 'check')" />
                  <span class="min-w-0 truncate font-medium text-gray-600 dark:text-gray-300">ipmitool</span>
                  <span class="shrink-0 text-orange-500">未安装</span>
                </div>
              <div v-if="record.ipmi_client" class="max-w-64 truncate text-xs" :class="record.ipmi_client.ibmc?.present ? 'text-green-600' : 'text-gray-400'">
                {{ record.ipmi_client.ibmc?.present ? `iBMC 可用 ${record.ipmi_client.ibmc.version}` : '未检测到 iBMC芯片' }}
              </div>
              </template>
              <template v-if="ipmiJobs[record.id]">
                <div v-if="ipmiJobs[record.id].status === 'running' && ipmiJobs[record.id].action !== 'check'" class="mt-1 flex w-16 max-w-full items-center gap-2">
                  <Progress class="min-w-0 flex-1" :percent="ipmiJobs[record.id].progress || 0" size="small" :show-info="false" />
                  <span class="shrink-0 text-xs text-blue-600">{{ ipmiJobs[record.id].progress || 0 }}%</span>
                </div>
                <div v-else-if="ipmiJobs[record.id].status === 'failed'" class="text-xs text-red-500">{{ ipmiJobs[record.id].error }}</div>
              </template>
            </div>
          </template>
          <template v-else-if="column.dataIndex === 'action'">
            <Space wrap :size="4">
              <Button size="small" type="link" @click="showRecord(record as OsConfigRecord)">查看数据</Button>
              <Button size="small" type="link" @click="openEditRecord(record as OsConfigRecord)">编辑</Button>
              <Button :loading="collectionJobs[record.id]?.status === 'running'" :disabled="collectionJobs[record.id]?.status === 'running'" size="small" type="link" @click="recollectRecord(record as OsConfigRecord)">{{ collectionJobs[record.id]?.status === 'running' ? '采集执行中' : '采集数据' }}</Button>
              <svg v-if="completedCollectionRecordIds[record.id]" class="h-4 w-4 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-label="采集已完成"><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></svg>
              <Button size="small" type="link" @click="openLogs(record as OsConfigRecord)">日志记录</Button>
              <Popconfirm title="确认删除该采集记录？" @confirm="removeRecord(record as OsConfigRecord)"><Button danger size="small" type="link">删除</Button></Popconfirm>
            </Space>
          </template>
        </template>
      </Table>
    </Card>

    <Modal v-model:open="dataViewOpen" :title="`查看数据 · ${current?.name || ''}`" width="1100px" :footer="null">
    <Card v-if="current" size="small">
      <div class="mb-3 flex justify-end gap-2">
        <Button size="small" type="primary" @click="exportRecord(current)">导出采集数据</Button>
      </div>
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
        <Tabs.TabPane key="gpu" tab="GPU 信息">
          <Empty v-if="!current.system.gpu && !current.system.gpu_nvlink && !current.gpu_info" description="暂无 GPU 信息，请重新采集" />
          <template v-else>
            <Descriptions bordered size="small" :column="3" class="mb-4">
              <Descriptions.Item label="GPU 型号">{{ current.gpu_info?.models?.join('、') || '见下方采集详情' }}</Descriptions.Item>
              <Descriptions.Item label="NVIDIA 驱动">{{ current.gpu_info?.nvidia_driver_version || current.gpu_info?.driver_version || '—' }}</Descriptions.Item>
              <Descriptions.Item label="CUDA">{{ current.gpu_info?.nvidia_cuda_version || current.gpu_info?.cuda_version || '—' }}</Descriptions.Item>
              <Descriptions.Item label="GPU 配置组合">{{ current.gpu_info?.profile_name || '—' }}</Descriptions.Item>
              <Descriptions.Item label="最近检测">{{ current.gpu_info?.checked_at ? formatLogTime(current.gpu_info.checked_at) : '—' }}</Descriptions.Item>
              <Descriptions.Item label="检测状态">{{ current.gpu_info?.environment_error || '正常' }}</Descriptions.Item>
            </Descriptions>
            <div class="mb-4">
              <div class="mb-2 font-medium">NVLink 详细信息</div>
              <Table :data-source="gpuDetailRows" row-key="key" size="small" :pagination="false" :columns="[{ title: '配置项', dataIndex: 'label', width: 220 }, { title: '内容', dataIndex: 'value' }]">
                <template #bodyCell="{ column, record }"><pre v-if="column.dataIndex === 'value'" class="m-0 max-h-64 overflow-auto whitespace-pre-wrap text-xs">{{ record.value }}</pre></template>
              </Table>
            </div>
            <div v-if="current.system.gpu">
              <div class="mb-2 font-medium">GPU 完整采集信息</div>
              <pre class="max-h-96 overflow-auto rounded bg-[#1e1e1e] p-3 text-xs leading-5 text-[#d4d4d4]">{{ current.system.gpu }}</pre>
            </div>
          </template>
        </Tabs.TabPane>
        <Tabs.TabPane key="logs" tab="日志文件">
          <Empty v-if="!current.log_files?.length" description="暂无日志文件，请先完成数据采集" />
          <Table v-else :data-source="current.log_files.map((name) => ({ name }))" row-key="name" size="small" :pagination="false" :columns="[{ title: '日志文件名', dataIndex: 'name' }]" />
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
          <Form.Item label="本机网卡" class="!mb-0"><Select :options="nics.map((item) => ({ label: `${item.name} · ${item.ip} · ${item.cidr}${item.virtual ? '（虚拟网卡）' : ''}`, value: item.name }))" class="!w-80" placeholder="选择网卡自动填网段" @change="(value: any) => applyNic(String(value))" /></Form.Item>
          <Form.Item label="扫描端口" class="!mb-0"><Input v-model:value="portsText" class="!w-48" placeholder="22,5985" /></Form.Item>
          <Form.Item label="超时（秒）" class="!mb-0"><InputNumber v-model:value="timeout" :min="0.2" :max="10" :step="0.5" class="!w-28" /></Form.Item>
          <Button :loading="scanning" type="primary" @click="scan">开始扫描</Button>
        </div>
        <pre v-if="scanLogs.length" class="mt-3 max-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in scanLogs" :key="index" class="block whitespace-pre-wrap">{{ line }}</span></pre>
      </Card>
      <Card size="small" title="主机列表">
        <template #extra><Button size="small" @click="addHostRow()">添加主机</Button></template>
        <Table :columns="hostColumns" :data-source="rows" row-key="key" size="small" :scroll="{ x: 880 }" :row-selection="{ selectedRowKeys, onChange: (keys: (string | number)[]) => selectedRowKeys = keys.map(String) }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'name'"><Input v-model:value="record.name" placeholder="主机名称" /></template>
            <template v-else-if="column.dataIndex === 'host'"><Input v-model:value="record.host" placeholder="IP / 主机名" /></template>
            <template v-else-if="column.dataIndex === 'port'">
              <div v-if="record.openPorts.length" class="mb-1"><Tag v-for="port in record.openPorts" :key="port" color="green">{{ port }}</Tag></div>
              <InputNumber v-model:value="record.port" :min="1" :max="65535" class="!w-24" />
            </template>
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

    <Modal v-model:open="templateModalOpen" title="编辑系统模板" width="720px" ok-text="保存" @ok="saveTemplate">
      <Form layout="vertical">
        <Form.Item label="模板名称"><Input v-model:value="templateName" /></Form.Item>
        <Card v-if="editingTemplateId" size="small" title="采集项配置">
          <details open class="mb-3 rounded border p-3">
            <summary class="flex cursor-pointer list-none items-center justify-between">
              <span class="flex items-center gap-2 font-medium"><span class="details-arrow">▶</span>系统级别</span>
              <Switch :checked="systemTemplateAllEnabled" @click.stop @change="(checked: boolean | string | number) => toggleSystemFields(templateFormConfig, Boolean(checked))" />
            </summary>
            <div class="mt-3 grid grid-cols-2 gap-3">
              <Form.Item v-for="field in visibleTemplateFields" :key="field.key" :label="field.label" :extra="field.description">
                <Switch v-if="systemTemplateAllEnabled" v-model:checked="templateFormConfig[field.key]" size="small" :disabled="field.key === 'ibmc' && !templateFormConfig.ibmc_supported" />
                <span v-else class="text-xs text-gray-400">未开启</span>
              </Form.Item>
            </div>
          </details>
          <details open class="rounded border p-3">
            <summary class="flex cursor-pointer list-none items-center justify-between">
              <span class="flex items-center gap-2 font-medium"><span class="details-arrow">▶</span>IPMI 级别</span>
              <Switch :checked="ipmiTemplateAllEnabled" @click.stop @change="(checked: boolean | string | number) => toggleIpmiFields(templateFormConfig, Boolean(checked))" />
            </summary>
            <div class="mt-2 text-xs text-gray-400">此处仅配置 IPMI 参数，是否执行由编辑主机页的 IPMI 功能开关决定。</div>
            <div class="mt-3 grid grid-cols-2 gap-3">
              <Form.Item v-for="field in ipmiTemplateFields" :key="field.key" :label="field.label" :extra="field.description">
                <Switch v-if="ipmiTemplateAllEnabled" v-model:checked="templateFormConfig[field.key]" size="small" />
                <span v-else class="text-xs text-gray-400">未开启</span>
              </Form.Item>
            </div>
          </details>
          <details open class="mt-3 rounded border p-3">
            <summary class="flex cursor-pointer list-none items-center justify-between">
              <span class="flex items-center gap-2 font-medium"><span class="details-arrow">▶</span>日志收集</span>
              <Switch :checked="logTemplateAllEnabled" @click.stop @change="(checked: boolean | string | number) => { templateFormConfig.log_collect = Boolean(checked); toggleAllLogCategories(Boolean(checked)); }" />
            </summary>
            <div class="mt-3 space-y-2">
              <div v-for="category in logCollection.categories" :key="category.key" class="rounded border p-2">
                <div class="flex items-center justify-between">
                  <span class="text-sm font-medium">{{ category.label }}</span>
                  <Switch v-if="templateFormConfig.log_collect" size="small" :checked="category.enabled" @click.stop @change="(checked: boolean | string | number) => toggleLogCategory(category, Boolean(checked))" />
                  <span v-else class="text-xs text-gray-400">未开启</span>
                </div>
                <div class="mt-2 flex flex-wrap gap-1">
                  <Tag v-for="item in category.items" :key="item.key">{{ item.label }}</Tag>
                </div>
              </div>
            </div>
          </details>
        </Card>
      </Form>
    </Modal>

    <Modal v-model:open="templateExportOpen" title="系统模板配置" width="1240px" :footer="null" :body-style="{ maxHeight: '72vh', overflowY: 'auto' }">
      <Tabs v-model:activeKey="templateConfigTab">
        <Tabs.TabPane key="config" tab="采集配置与预览">
          <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card size="small" title="采集项配置" class="flex h-[62vh] min-h-0 flex-col">
              <div class="max-h-[42vh] overflow-y-auto">
              <details open class="mb-3 rounded border p-2">
              <summary class="flex cursor-pointer list-none items-center justify-between">
                <span class="flex items-center gap-2 font-medium"><span class="details-arrow">▶</span>系统级别</span>
                <Switch :checked="systemConfigAllEnabled" @click.stop @change="(checked: boolean | string | number) => { toggleSystemFields(templateConfig, Boolean(checked)); previewTemplate(); }" />
              </summary>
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
                      v-if="systemConfigAllEnabled"
                      size="small"
                      :checked="templateConfig[record.key as keyof OsTemplateConfig]"
                      :disabled="record.key === 'ibmc' && !templateConfig.ibmc_supported"
                      @change="(checked: boolean | string | number) => { templateConfig[record.key as keyof OsTemplateConfig] = Boolean(checked); previewTemplate(); }"
                    />
                    <span v-else class="text-xs text-gray-400">未开启</span>
                  </template>
                </template>
              </Table>
              </details>
              <details open class="rounded border p-2">
              <summary class="flex cursor-pointer list-none items-center justify-between">
                <span class="flex items-center gap-2 font-medium"><span class="details-arrow">▶</span>IPMI 级别</span>
                <Switch :checked="ipmiConfigAllEnabled" @click.stop @change="(checked: boolean | string | number) => { toggleIpmiFields(templateConfig, Boolean(checked)); previewTemplate(); }" />
              </summary>
              <div class="mb-2 text-xs text-gray-400">仅配置 IPMI 采集参数，是否执行由编辑主机页的 IPMI 功能开关决定。</div>
              <Table
                :columns="[
                  { dataIndex: 'label', key: 'label' },
                  { dataIndex: 'enabled', key: 'enabled', width: 70 },
                ]"
                :data-source="ipmiCollectionFields"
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
                      v-if="ipmiConfigAllEnabled"
                      size="small"
                      :checked="templateConfig[record.key as keyof OsTemplateConfig]"
                      @change="(checked: boolean | string | number) => { templateConfig[record.key as keyof OsTemplateConfig] = Boolean(checked); previewTemplate(); }"
                    />
                    <span v-else class="text-xs text-gray-400">未开启</span>
                  </template>
                </template>
              </Table>
              </details>
              <details open class="mt-3 rounded border p-2">
                <summary class="flex cursor-pointer list-none items-center justify-between">
                  <span class="flex items-center gap-2 font-medium"><span class="details-arrow">▶</span>日志收集</span>
                  <Switch :checked="logConfigAllEnabled" @click.stop @change="(checked: boolean | string | number) => { templateConfig.log_collect = Boolean(checked); selectedCollectionField = 'log_collect'; toggleAllLogCategories(Boolean(checked)); previewTemplate(); }" />
                </summary>
                <div class="mt-3 space-y-2">
                  <div v-for="category in logCollection.categories" :key="category.key" class="rounded border p-2">
                    <div class="flex items-center justify-between">
                      <span class="text-sm font-medium">{{ category.label }}</span>
                      <Switch v-if="templateConfig.log_collect" size="small" :checked="category.enabled" @click.stop @change="(checked: boolean | string | number) => toggleLogCategory(category, Boolean(checked))" />
                      <span v-else class="text-xs text-gray-400">未开启</span>
                    </div>
                    <div class="mt-2 flex flex-wrap gap-1">
                      <Tag v-for="item in category.items" :key="item.key">{{ item.label }}</Tag>
                    </div>
                  </div>
                </div>
              </details>
              </div>
              <div class="mt-4 flex items-center gap-2">
                <span class="shrink-0 text-sm font-medium">模板名称</span>
                <Input v-model:value="templateConfigName" @change="previewTemplate" />
              </div>
              <div class="mt-4 text-right">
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
              <template v-else-if="column.dataIndex === 'json_path'"><span class="break-all font-mono text-xs text-gray-500">{{ record.json_path || '-' }}</span></template>
              <template v-else-if="column.dataIndex === 'action'">
                <Space>
                  <Button size="small" type="link" @click="openTemplateEdit(record as OsConfigTemplate)">编辑</Button>
                  <Button v-if="!record.is_default" size="small" type="link" @click="setTemplateDefault(record as OsConfigTemplate)">设为默认</Button>
                  <Popconfirm v-if="!record.is_default" title="确认删除该系统模板？" @confirm="removeTemplate(record as OsConfigTemplate)"><Button danger size="small" type="link">删除</Button></Popconfirm>
                </Space>
              </template>
            </template>
          </Table>
          <Empty v-if="!templates.length" description="采集主机后自动生成系统模板" />
        </Tabs.TabPane>
      </Tabs>
    </Modal>
    <Modal v-model:open="gpuDetectionOpen" :title="gpuDetectionTitle" :footer="null" width="860px">
      <Alert :type="gpuDetectionOk ? 'success' : 'warning'" show-icon :message="gpuDetectionOk ? '检测到已安装组件' : '未检测到组件或命令执行失败'" class="mb-3" />
      <Input.TextArea :value="gpuDetectionText" :rows="16" readonly class="font-mono text-xs" />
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

  </Page>
</template>

<style scoped>
summary::-webkit-details-marker {
  display: none;
}

.details-arrow {
  display: inline-block;
  font-size: 12px;
  transition: transform 0.15s ease;
}

details[open] > summary .details-arrow {
  transform: rotate(90deg);
}
</style>
