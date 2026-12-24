<script setup lang="ts">
import { computed, h, nextTick, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';

import { Page } from '@vben/common-ui';

import {
  Button,
  Card,
  Alert,
  Drawer,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Progress,
  Radio,
  Select,
  Space,
  Spin,
  Steps,
  Table,
  Tabs,
  Tag,
  message,
} from 'ant-design-vue';

import { usePolling } from '#/composables/usePolling';

import {
  deleteStressHostApi,
  disconnectStressHostApi,
  testStressHostConnectionApi,
  exportStressRuntimeResultApi,
  getStressRuntimeRunApi,
  getStressHostCredentialApi,
  listOperationLogsApi,
  recordStressOperationApi,
  listStressInstallJobsApi,
  listGpuJobsApi,
  listGpuProfilesApi,
  listDomesticGpuProfilesApi,
  autoInstallHostGpuApi,
  deleteGpuJobApi,
  stopStressInstallJobApi,
  listStressRuntimeRunsApi,
  listStressSourcesApi,
  getStressToolsApi,
  getStressToolPresetsApi,
  listStressToolConfigsApi,
  listAccountsApi,
  listStressHostsApi,
  loginStressHostApi,
  installStressHostToolsApi,
  runHostButtonScriptApi,
  checkStressHostToolsApi,
  uninstallStressToolApi,
  getStressHostMetricsApi,
  startStressHostTaskApi,
  startStressRuntimeApi,
  stopStressHostTaskApi,
  stopStressRuntimeRunApi,
  updateStressHostApi,
  uninstallHostGpuApi,
  type AccountItem,
  type StressHost,
  type OperationLog,
  type StressInstallJob,
  type GpuJob,
  type GpuProfile,
  type DomesticGpuProfile,
  type StressKind,
  type StressMetric,
  type StressRuntimeRun,
  type StressSource,
  type StressTool,
  type StressToolPreset,
} from '#/api';

import StressTools from './tools.vue';
import StressResultTemplates from './result-templates.vue';
import BulkHostModal from './bulk-host-modal.vue';
import ToolAction from '../shared/ToolAction.vue';

defineOptions({ name: 'XibmcStress' });
const router = useRouter();

const LOCAL_HOST: StressHost = {
  id: 'local',
  name: '客户端（本机）',
  host: '127.0.0.1',
  port: 0,
  username: '-',
  os: 'linux',
  system_type: 'linux',
  distro: 'generic',
  detected_distro: '',
  detected_system: '',
  os_version: '',
  arch: '',
  transport: 'ssh',
  note: '直接在当前控制台服务端执行',
  created_at: 0,
  connection_status: 'connected',
  message: '',
  tools: { cpu: '内置 Python', memory: '内置 Python', gpu: 'gpu_burn' },
  last_login_at: 0,
  task_status: '已就绪',
  active_run_id: '',
  last_run_id: '',
  kinds: ['x86cpu', 'memory', 'nvidia_gpu'],
  duration_min: 10,
  percent: 99,
  workers: 0,
  cpu_method: 'all',
  mem_mb: 0,
  gpu_index: 0,
  tool: 'auto',
  exe_path: '',
  parameter_id: '',
};

interface ExecutionLogTask {
  id: string;
  kind: 'run' | 'install' | 'operation';
  name: string;
  target: string;
  status: string;
  statusText: string;
  color: string;
  startedAt: number;
  finishedAt: number;
  logs: string[];
  steps?: any[];
  tools?: Record<string, any>;
  error?: string;
  deletable?: boolean;
  progress?: number;
  current_step?: string;
}

const activeTab = ref('hosts');
const versionRefreshing = ref(false);
const versionCheckAttempted = new Set<string>();
const toolOptions = ref<{ value: string; label: string; custom: boolean }[]>([]);
const toolPresets = ref<StressToolPreset[]>([]);
const toolConfigs = ref<StressTool[]>([]);
const stressSources = ref<StressSource[]>([]);
const hostEdit = ref({
  name: '',
  host: '',
  port: 22,
  transport: 'ssh' as 'ssh' | 'winrm',
  username: 'root',
  password: '',
  systemType: 'linux' as 'linux' | 'windows' | 'adaptive',
  distro: 'adaptive',
  accountId: '',
});
const credentialLoading = ref(false);
const hosts = ref<StressHost[]>([LOCAL_HOST]);
const passwordAccounts = ref<AccountItem[]>([]);
const selectedHostId = ref('local');
const kinds = ref<StressKind[]>(['x86cpu', 'memory', 'nvidia_gpu']);
const durationMin = ref(10);
const percent = ref(99);
const workers = ref(0);
const cpuMethod = ref('all');
const memMb = ref(0);
const gpuIndex = ref(0);
const tool = ref('auto');
const exePath = ref('');
const selectedParameterId = ref('');
const gpuProfileId = ref('');
const gpuInstallEnabled = ref(false);
const resultTemplateId = ref('');

const bulkHostOpen = ref(false);
const savingParameters = ref(false);

const currentRun = ref<StressRuntimeRun | null>(null);
const starting = ref(false);
const taskStopping = ref(false);
const installingHostId = ref('');
const runningButtonAction = ref<{ hostId: string; action: string } | null>(null);
const checkingTools = ref(new Set<string>());
const queuedToolChecks = ref(new Set<string>());
const toolCheckSignature = ref('');
const toolCheckResults = ref<Record<string, Record<string, { ok: boolean; detail: string; name: string }>>>({});
const testingHostId = ref('');
const connectionChecking = ref(new Set<string>());
const connectionRefreshing = ref(false);
const uninstallingHostTool = ref('');
const operationLogs = ref<OperationLog[]>([]);
const installJobs = ref<StressInstallJob[]>([]);
const gpuJobs = ref<GpuJob[]>([]);
const gpuProfiles = ref<GpuProfile[]>([]);
const ascendProfiles = ref<DomesticGpuProfile[]>([]);
const runtimeRuns = ref<StressRuntimeRun[]>([]);
const logDetailOpen = ref(false);
const logDetailLoading = ref(false);
const logDetailTask = ref<ExecutionLogTask | null>(null);
const logDetailPre = ref<HTMLElement | null>(null);
const paramsOpen = ref(false);
const monitorOpen = ref(false);
const hostMetric = ref<StressMetric | null>(null);
const monitorTab = ref<'cpu' | 'memory' | 'gpu' | 'disk'>('cpu');
const diskOptions = ref<Record<string, any>>({});
const monitorRequestPending = ref(false);

const selectedHost = computed(() => hosts.value.find((item) => item.id === selectedHostId.value) ?? LOCAL_HOST);
const isLocal = computed(() => selectedHostId.value === 'local');
const running = computed(() => ['pending', 'running'].includes(currentRun.value?.status ?? ''));
const monitorMetric = computed(() => hostMetric.value ?? currentRun.value?.metrics?.at(-1) ?? null);
const monitorParameter = computed(() => toolPresets.value.find((item) => item.id === (currentRun.value?.tool || selectedHost.value.parameter_id || selectedParameterId.value)));
const monitorKinds = computed<StressKind[]>(() => currentRun.value?.kinds ?? monitorParameter.value?.kinds ?? selectedHost.value.kinds ?? []);
function gpuJobTarget(job: GpuJob) {
  if (job.kind !== 'download') {
    const component = job.components?.length === 1 ? job.components[0] : '';
    const profile = job.profile as typeof job.profile & { cann_version?: string };
    const vendor = job.vendor || profile?.vendor;
    if (component === 'driver') return `${vendor === 'ascend' ? '昇腾驱动' : 'NVIDIA 驱动'} ${profile?.driver_version || ''}`.trim();
    if (component === 'cuda') return `CUDA ${profile?.cuda_version || ''}`.trim();
    if (component === 'firmware') return '昇腾固件';
    if (component === 'cann') return `昇腾 CANN ${profile?.cann_version || ''}`.trim();
    return job.name || job.profile?.name || job.filename || '';
  }
  const component = job.components?.length === 1 ? job.components[0] : '';
  if (component === 'driver') return `NVIDIA ${job.profile?.driver_version || ''}`.trim();
  if (component === 'cuda') return `CUDA ${job.profile?.cuda_version || ''}`.trim();
  return job.name || job.profile?.name || job.filename || '';
}
const executionTasks = computed<ExecutionLogTask[]>(() => {
  const runTasks: ExecutionLogTask[] = runtimeRuns.value.filter((run) => Boolean(run.host_id)).map((run) => ({
    id: run.id,
    kind: 'run',
    name: `${run.hostname || hosts.value.find((item) => item.id === run.host_id)?.name || '压力测试'} · ${(run.kinds ?? []).map((kind) => kindLabels[kind] ?? kind).join(' + ')}`,
    target: run.hostname || run.host || '本机',
    status: run.status,
    statusText: runStatusMeta[run.status] ?? run.status,
    color: run.status === 'done' ? 'success' : run.status === 'failed' ? 'error' : run.status === 'stopped' ? 'warning' : 'processing',
    startedAt: run.started_at,
    finishedAt: run.finished_at,
    logs: [],
    error: run.result?.error,
    progress: run.progress,
    current_step: run.current_step,
    steps: run.steps,
  }));
  const installTasks: ExecutionLogTask[] = installJobs.value.map((job) => {
    const host = hosts.value.find((item) => item.id === job.host_id);
    const tool = toolConfigs.value.find((item) => item.id === job.tool_id);
    return {
      id: job.id,
      kind: 'install',
      name: `${host?.name || job.host_id} · 工具安装${tool ? `（${tool.name}）` : ''}`,
      target: host?.host || job.host_id,
      status: job.status,
      statusText: job.status === 'done' ? '已完成' : job.status === 'failed' ? '失败' : '安装中',
      color: job.status === 'done' ? 'success' : job.status === 'failed' ? 'error' : 'processing',
      startedAt: job.created_at,
      finishedAt: job.updated_at,
      logs: job.logs,
      steps: job.steps,
      tools: job.tools,
      error: job.error,
      progress: job.progress,
    };
  });
  const gpuTasks: ExecutionLogTask[] = gpuJobs.value.map((job) => {
    const host = hosts.value.find((item) => item.id === job.host_id);
    const action = job.kind === 'uninstall' ? 'GPU 卸载' : job.kind === 'download' ? 'GPU 安装包下载' : 'GPU 安装';
    const target = gpuJobTarget(job);
    const name = job.name && job.kind !== 'download'
      ? job.name
      : `${action}${target ? ` · ${target}` : ''}`;
    return {
      id: job.id,
      kind: 'install',
      name: `${host?.name || job.host_id || 'GPU 环境'} · ${name}`,
      target: host?.host || job.host_id,
      status: job.status,
      statusText: job.status === 'done' ? '已完成' : job.status === 'failed' ? '失败' : job.status === 'paused' ? '已暂停' : job.status === 'stopped' ? '已停止' : '执行中',
      color: job.status === 'done' ? 'success' : job.status === 'failed' ? 'error' : job.status === 'paused' || job.status === 'stopped' ? 'warning' : 'processing',
      startedAt: job.created_at,
      finishedAt: job.finished_at || job.updated_at || job.created_at,
      logs: job.logs,
      steps: job.steps,
      tools: job.tools,
      error: job.error,
      progress: job.progress,
      deletable: true,
    };
  });
  const operationTasks: ExecutionLogTask[] = operationLogs.value.filter((log) => log.method === 'UI' || log.status >= 400).map((log) => {
    const success = log.status >= 200 && log.status < 400;
    return {
      id: log.id,
      kind: 'operation',
      name: operationLabel(log),
      target: log.path,
      status: success ? 'done' : 'failed',
      statusText: success ? (log.method === 'UI' ? '已执行' : '成功') : '失败',
      color: success ? 'success' : 'error',
      startedAt: log.timestamp,
      finishedAt: log.timestamp,
      logs: [`${log.method} ${log.path}`, log.message].filter(Boolean),
      error: success ? '' : log.message,
    };
  });
  return [...runTasks, ...installTasks, ...gpuTasks, ...operationTasks].sort((left, right) => right.startedAt - left.startedAt);
});

function operationLabel(log: OperationLog) {
  if (log.method === 'UI') return log.message || log.path;
  const path = log.path || '';
  const labels: [RegExp, string][] = [
    [/gpu-auto-install/, '安装 GPU 驱动 / CUDA'],
    [/gpu-uninstall/, '卸载 GPU 驱动 / CUDA'],
    [/gpu-detect/, '检测 GPU 环境'],
    [/test-connection/, '测试主机连接'],
    [/install-tools/, '安装压力测试工具'],
    [/check-tools/, '检测压力测试工具'],
    [/\/login$/, '登录主机'],
    [/\/disconnect$/, '登出主机'],
    [/\/start$/, '启动压力测试任务'],
    [/\/stop$/, '停止压力测试任务'],
    [/install-jobs.*\/stop/, '停止安装任务'],
    [/\/uninstall$/, '卸载测试工具'],
    [/\/export$/, '导出测试结果'],
    [/^UI$/, '页面按钮操作'],
  ];
  return labels.find(([pattern]) => pattern.test(path))?.[1] || log.message || `${log.method} ${path}`;
}
const logDetailStepCurrent = computed(() => {
  const steps = logDetailTask.value?.steps ?? [];
  const activeIndex = steps.findIndex((item) => item.status === 'running' || item.status === 'failed');
  if (activeIndex >= 0) return activeIndex;
  return steps.filter((item) => item.status === 'done' || item.status === 'skipped').length;
});
watch(
  () => logDetailTask.value?.logs?.length ?? 0,
  async () => {
    await nextTick();
    if (logDetailPre.value) logDetailPre.value.scrollTop = logDetailPre.value.scrollHeight;
  },
);
const memoryPercent = computed(() => {
  const metric = monitorMetric.value;
  if (!metric?.memory_total_bytes) return 0;
  return Number(((metric.memory_used_bytes / metric.memory_total_bytes) * 100).toFixed(1));
});
const monitorPrimaryPercent = computed(() => {
  if (monitorTab.value === 'cpu') return Number(monitorMetric.value?.cpu_percent ?? 0);
  if (monitorTab.value === 'memory') return memoryPercent.value;
  const gpus = monitorMetric.value?.gpus ?? [];
  return gpus.length ? Number((gpus.reduce((total, gpu) => total + Number(gpu.utilization || 0), 0) / gpus.length).toFixed(1)) : 0;
});
const monitorDiskRead = computed(() => Number(monitorMetric.value?.disk_read_bytes_sec ?? 0) / 1024 / 1024);
const monitorDiskWrite = computed(() => Number(monitorMetric.value?.disk_write_bytes_sec ?? 0) / 1024 / 1024);
const monitorPrimaryText = computed(() => monitorTab.value === 'disk' ? `${monitorDiskRead.value.toFixed(1)} / ${monitorDiskWrite.value.toFixed(1)} MB/s` : `${monitorPrimaryPercent.value}%`);
const monitorProgressPercent = computed(() => monitorTab.value === 'disk' ? Math.min(100, Math.round((monitorDiskRead.value + monitorDiskWrite.value) / 2)) : monitorPrimaryPercent.value);
const monitorResourceRows = computed(() => {
  const metric = monitorMetric.value;
  if (!metric) return [];
  if (monitorTab.value === 'cpu') {
    return [{ key: 'cpu', name: 'CPU 总体', utilization: metric.cpu_percent, usage: '-', temperature: '-' }];
  }
  if (monitorTab.value === 'memory') {
    return [{ key: 'memory', name: '物理内存', utilization: memoryPercent.value, usage: `${formatBytes(metric.memory_used_bytes)} / ${formatBytes(metric.memory_total_bytes)}`, temperature: '-' }];
  }
  if (monitorTab.value === 'disk') {
    return [{ key: 'disk-read', name: '磁盘读取', utilization: `${monitorDiskRead.value.toFixed(1)} MB/s`, usage: '-', temperature: '-' }, { key: 'disk-write', name: '磁盘写入', utilization: `${monitorDiskWrite.value.toFixed(1)} MB/s`, usage: '-', temperature: '-' }];
  }
  return (metric.gpus ?? []).map((gpu) => ({
    key: `gpu-${gpu.index}`,
    name: `GPU ${gpu.index}`,
    utilization: gpu.utilization,
    usage: `${gpu.memory_used_mb} / ${gpu.memory_total_mb} MiB`,
    temperature: `${gpu.temperature_c}°C`,
  }));
});

const distroOptions = [
  { label: '自适应', value: 'adaptive' },
  { label: '通用 Linux', value: 'generic' },
  { label: 'Ubuntu', value: 'ubuntu' },
  { label: 'CentOS', value: 'centos' },
  { label: 'Red Hat', value: 'redhat' },
  { label: 'openEuler', value: 'openeuler' },
  { label: 'Kylin', value: 'kylin' },
];
const distroLabels: Record<string, string> = {
  adaptive: '自适应',
  generic: '通用',
  ubuntu: 'Ubuntu',
  centos: 'CentOS',
  redhat: 'Red Hat',
  openeuler: 'openEuler',
  kylin: 'Kylin',
  windows: 'Windows Server',
};
const selectableParameters = computed(() => toolPresets.value.filter((item) => !/source|源码/i.test(item.name)));
const parameterOptions = computed(() => selectableParameters.value.map((item) => ({ label: item.name, value: item.id })));

const runStatusMeta: Record<string, string> = {
  pending: '等待中',
  running: '运行中',
  done: '已完成',
  failed: '失败',
  stopped: '已停止',
};
const kindLabels: Record<string, string> = { cpu: 'CPU（兼容）', x86cpu: 'x86 CPU', armcpu: 'ARM CPU', memory: '内存', disk: '存储（硬盘）', gpu: 'GPU', nvidia_gpu: 'NVIDIA GPU', ascend_gpu: '昇腾 GPU' };
function isGpuKind(kind: string) {
  return ['gpu', 'nvidia_gpu', 'ascend_gpu'].includes(kind);
}
const hostColumns = [
  { title: '任务名称', dataIndex: 'name', key: 'name', width: 190 },
  { title: 'IP 地址 / 主机名', dataIndex: 'host', key: 'host', width: 210 },
  { title: '连接类型', dataIndex: 'transport', key: 'transport', width: 160 },
  { title: '压力测试参数', dataIndex: 'parameter_summary', key: 'parameter_summary', width: 280 },
  { title: '关联测试工具', dataIndex: 'source', key: 'source', width: 160 },
  { title: '工具配置', dataIndex: 'tool_config', key: 'tool_config', width: 300 },
  { title: '操作', key: 'action', width: 480 },
];

const executionColumns = [
  { title: '任务名称', dataIndex: 'name', key: 'name' },
  { title: '主机 / 目标', dataIndex: 'target', key: 'target', width: 220 },
  { title: '状态', dataIndex: 'statusText', key: 'status', width: 160 },
  { title: '开始时间', dataIndex: 'startedAt', key: 'startedAt', width: 170 },
  { title: '耗时', dataIndex: 'duration', key: 'duration', width: 100 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 100 },
];

function formatBytes(value = 0) {
  if (!value) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return `${(value / 1024 ** index).toFixed(index > 2 ? 1 : 0)} ${units[index]}`;
}

function formatTime(value?: number) {
  if (!value) return '-';
  return new Date(value * 1000).toLocaleString('zh-CN', { hour12: false });
}

function formatDuration(startedAt: number, finishedAt: number) {
  if (!startedAt) return '-';
  const seconds = Math.max(0, Math.round((finishedAt || timeNow()) - startedAt));
  if (seconds < 60) return `${seconds} 秒`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
  return `${Math.floor(seconds / 3600)} 时 ${Math.floor((seconds % 3600) / 60)} 分`;
}

function timeNow() {
  return Date.now() / 1000;
}

function executionTaskKey(task: ExecutionLogTask) {
  return `${task.kind}:${task.id}`;
}

function displayInstallLog(line: string) {
  if (!line.includes('Unable to find a match: stress-ng')) return line;
  const prefix = line.match(/^\[[^\]]+\]\s*/)?.[0] ?? '';
  return `${prefix}系统仓库未提供 stress-ng，Python 备用引擎已就绪，继续尝试源码编译安装`;
}

function installStepStatus(status: StressInstallJob['steps'][number]['status']) {
  if (status === 'done' || status === 'skipped') return 'finish' as const;
  if (status === 'failed') return 'error' as const;
  if (status === 'running') return 'process' as const;
  return 'wait' as const;
}

function sourceLinksFor(hostKinds: StressKind[], toolId: string) {
  const custom = toolConfigs.value.find((item) => item.id === toolId);
  const candidates = custom ? [custom] : toolConfigs.value.filter((item) => (item.source_ids?.length || item.source_id) && item.kinds.some((kind) => hostKinds.includes(kind)));
  const links = new Map<string, { sourceId: string; sourceName: string; kinds: StressKind[] }>();
  for (const candidate of candidates) {
    const sourceIds = candidate.source_ids?.length ? candidate.source_ids : candidate.source_id ? [candidate.source_id] : [];
    for (const sourceId of sourceIds) {
      const current = links.get(sourceId) ?? {
        sourceId,
        sourceName: stressSources.value.find((item) => item.id === sourceId)?.name ?? sourceId,
        kinds: [],
      };
      current.kinds = [...new Set([...current.kinds, ...candidate.kinds.filter((kind) => hostKinds.includes(kind))])];
      links.set(sourceId, current);
    }
  }
  return [...links.values()];
}

function hostSourceSummary(host: StressHost) {
  const links = sourceLinksFor(hostTestKinds(host), host.tool ?? '');
  const names = links.map((item) => item.sourceName);
  return names.length ? names.join('、') : '未关联测试工具';
}

function hostTestKinds(host: StressHost): StressKind[] {
  const parameter = toolPresets.value.find((item) => item.id === host.parameter_id);
  return parameter?.kinds ?? host.kinds ?? [];
}

function hostParameterSummary(host: StressHost) {
  const preset = toolPresets.value.find((item) => item.id === host.parameter_id);
  return preset?.name ?? '未关联';
}

function hostSystemLabel(host: StressHost) {
  const archLabel = host.arch ? ` · ${host.arch}` : '';
  const systemLabel = host.system_type === 'windows'
    ? 'Windows'
    : host.system_type === 'linux'
      ? 'Linux'
      : host.detected_system || '自适应';
  if (host.system_type === 'adaptive' && !host.detected_system) return `${systemLabel}（待登录识别）${archLabel}`;
  const specified = host.distro && !['adaptive', 'generic'].includes(host.distro);
  const distro = specified ? host.distro : host.detected_distro || host.distro;
  const label = distroLabels[distro] || host.detected_system || distro || '未识别';
  return `${systemLabel} · ${label}${host.os_version ? ` ${host.os_version}` : ''}${archLabel}`.trim();
}

function hostParameterTools(host: StressHost) {
  const selected = toolConfigs.value.find((item) => item.id === host.tool);
  const candidates = selected
    ? [selected]
    : toolConfigs.value.filter((item) => (item.source_ids?.length || item.source_id) && item.kinds.some((kind) => hostTestKinds(host).includes(kind)));
  const groups = new Map<string, { key: string; label: string; sourceId: string; toolIds: string[]; installed: boolean; version: string }>();
  for (const tool of candidates) {
    const sourceIds = tool.source_ids?.length ? tool.source_ids : [tool.source_id || tool.builtin_tool || tool.id];
    for (const sourceId of sourceIds) {
      const current = groups.get(sourceId) ?? {
        key: sourceId,
        label: stressSources.value.find((item) => item.id === sourceId)?.name || tool.name || ({ cpu: 'CPU 测试工具', x86cpu: 'CPU 测试工具', armcpu: 'CPU 测试工具', memory: '内存测试工具', disk: '存储测试工具', gpu: 'GPU 测试工具' } as Record<string, string>)[tool.kinds.find((kind) => hostTestKinds(host).includes(kind)) || ''] || '测试工具',
        sourceId,
        toolIds: [],
        installed: false,
        version: '',
      };
      if (!current.toolIds.includes(tool.id)) current.toolIds.push(tool.id);
      const deployed = (host.tools?.custom_by_kind ?? {}) as Record<string, any>;
      const deployedEntries = [
        ...Object.values(deployed),
        ...(host.tools?.custom_tool ? [host.tools] : []),
      ];
      const matchesTool = (item: any) => item?.custom_tool?.id === tool.id && item?.custom_tool?.source_id === sourceId;
      const liveResult = toolCheckResults.value[host.id]?.[`${sourceId}:${tool.id}`];
      current.installed ||= liveResult ? liveResult.ok : deployedEntries.some(matchesTool);
      if (!current.version) {
        const deployedTool = liveResult ?? deployedEntries.find(matchesTool);
        current.version = String(deployedTool?.version || deployedTool?.detail || host.tools?.gpu_burn_version || (host.tools?.stress_ng ? host.tools?.version : '') || '');
      }
      groups.set(sourceId, current);
    }
  }
  return [...groups.values()];
}

function shortToolVersion(version?: string) {
  const text = String(version || '').trim();
  const match = text.match(/\d+(?:\.\d+){1,3}/);
  return match?.[0] || text || '—';
}

function gpuDependenciesReady(host: StressHost) {
  return hostGpuEnvironment(host).every((component) => component.installed);
}

async function refreshMissingToolVersions() {
  if (versionRefreshing.value) return;
  const targets = hosts.value.filter((host) => host.id !== 'local'
    && !versionCheckAttempted.has(host.id)
    && hostParameterTools(host).some((tool) => tool.installed && !tool.version));
  if (!targets.length) return;
  versionRefreshing.value = true;
  try {
    for (const host of targets) {
      versionCheckAttempted.add(host.id);
      try {
        await refreshToolStates();
      } catch {
        /* 保留手动重新检测入口 */
      }
    }
    await loadHosts();
  } finally {
    versionRefreshing.value = false;
  }
}

function hostNeedsGpuEnvironment(host: StressHost) {
  if (host.gpu_install_enabled) return true;
  const selected = toolConfigs.value.find((item) => item.id === host.tool);
  const candidates = selected
    ? [selected]
    : toolConfigs.value.filter((item) => (item.source_ids?.length || item.source_id) && item.kinds.some((kind) => hostTestKinds(host).includes(kind)));
  return candidates.some((tool) => {
    const sourceIds = tool.source_ids?.length ? tool.source_ids : tool.source_id ? [tool.source_id] : [];
    return tool.kinds.some(isGpuKind) && sourceIds.some((sourceId) => {
      const source = stressSources.value.find((item) => item.id === sourceId);
      return Boolean(tool.gpu_profile_id || /cuda|gpu[-_]?burn/i.test(`${tool.dependencies || ''} ${source?.dependencies || ''} ${source?.name || ''}`));
    });
  });
}

function hostGpuEnvironment(host: StressHost) {
  const preset = toolPresets.value.find((item) => item.id === host.parameter_id);
  const config = toolConfigs.value.find((item) => item.id === host.tool);
  const hostSources = new Set(config?.source_ids?.length ? config.source_ids : config?.source_id ? [config.source_id] : []);
  const relatedGpuConfig = toolConfigs.value.find((item) => item.gpu_profile_id && item.kinds.some(isGpuKind) && (!hostSources.size || (item.source_ids ?? []).some((sourceId) => hostSources.has(sourceId))));
  const profileId = config?.gpu_profile_id || preset?.gpu_profile_id || relatedGpuConfig?.gpu_profile_id || host.gpu_profile_id || '';
  const profile = gpuProfiles.value.find((item) => item.id === profileId);
  const ascendProfile = ascendProfiles.value.find((item) => item.id === host.ascend_profile_id);
  if (host.gpu_vendor === 'ascend' || ascendProfile) {
    const tools = host.tools ?? {};
    return [
      { key: 'driver', label: '昇腾驱动', vendor: 'ascend', installed: Boolean(tools.ascend_driver && tools.ascend_firmware), version: ascendProfile?.driver_version || tools.ascend_driver_version || '' },
      { key: 'cann', label: '昇腾 CANN', vendor: 'ascend', installed: Boolean(tools.ascend_cann || tools.ascend_cann_version), version: ascendProfile?.cann_version || tools.ascend_cann_version || '' },
    ];
  }
  const tools = host.tools ?? {};
  return [
    { ...{
      key: 'driver',
      label: '驱动',
      vendor: 'nvidia',
      installed: Boolean(tools.cuda_driver || tools.cuda_driver_version),
      version: tools.cuda_driver_version || (tools.gpu_environment as { driver_version?: string } | undefined)?.driver_version || (!tools.cuda_driver ? profile?.driver_version : '') || '',
    } },
    { ...{
      key: 'cuda',
      label: 'CUDA',
      vendor: 'nvidia',
      installed: Boolean(tools.cuda_toolkit || tools.cuda_toolkit_version),
      version: tools.cuda_toolkit_version || (tools.gpu_environment as { cuda_version?: string } | undefined)?.cuda_version || (!tools.cuda_toolkit ? profile?.cuda_version : '') || '',
    } },
  ];
}

function runtimePayload() {
  return {
    mode: isLocal.value ? ('local' as const) : ('remote' as const),
    host_id: isLocal.value ? '' : selectedHostId.value,
    kinds: kinds.value,
    duration_min: durationMin.value,
    percent: percent.value,
    workers: workers.value,
    cpu_method: cpuMethod.value,
    mem_mb: memMb.value,
    gpu_index: gpuIndex.value,
    exe_path: exePath.value,
    tool: tool.value,
    disk_options: diskOptions.value,
    result_template_id: resultTemplateId.value,
  };
}

function hostPayload() {
  return {
    name: selectedHost.value.name,
    host: selectedHost.value.host,
    port: selectedHost.value.port,
    username: selectedHost.value.username,
    os: selectedHost.value.os,
    system_type: selectedHost.value.system_type,
    distro: selectedHost.value.distro,
    transport: selectedHost.value.transport,
    note: selectedHost.value.note,
    kinds: kinds.value,
    duration_min: durationMin.value,
    percent: percent.value,
    workers: workers.value,
    cpu_method: cpuMethod.value,
    mem_mb: memMb.value,
    gpu_index: gpuIndex.value,
    tool: tool.value,
    exe_path: exePath.value,
    parameter_id: selectedParameterId.value,
    disk_options: diskOptions.value,
    gpu_install_enabled: gpuInstallEnabled.value,
    gpu_profile_id: gpuProfileId.value,
  };
}

async function loadHosts() {
  try {
    const result = await listStressHostsApi();
    const remoteHosts = [...(result.hosts ?? [])].sort((left, right) => (right.created_at ?? 0) - (left.created_at ?? 0));
    hosts.value = [LOCAL_HOST, ...remoteHosts].map((host) => connectionChecking.value.has(host.id)
      ? { ...host, connection_status: 'connecting' as const }
      : host);
    if (installingHostId.value) {
      const current = hosts.value.find((item) => item.id === installingHostId.value);
      if (!current || current.task_status !== '安装工具中') installingHostId.value = '';
    }
  } catch {
    /* 拦截器已提示 */
  }
  void refreshMissingToolVersions();
}

async function refreshConnectionStates() {
  if (connectionRefreshing.value || testingHostId.value) return;
  const targets = hosts.value.filter((host) => host.id !== 'local');
  if (!targets.length) return;
  connectionRefreshing.value = true;
  let cursor = 0;
  const worker = async () => {
    while (cursor < targets.length) {
      const host = targets[cursor];
      cursor += 1;
      if (!host || testingHostId.value) continue;
      connectionChecking.value.add(host.id);
      const current = hosts.value.find((item) => item.id === host.id);
      if (current) current.connection_status = 'connecting';
      try {
        const result = await testStressHostConnectionApi(host.id, true, true);
        const updated = (result.host ?? []).find((item: StressHost) => item.id === host.id);
        if (updated) {
          hosts.value = hosts.value.map((item) => item.id === host.id ? updated : item);
        }
      } catch (error: any) {
        hosts.value = hosts.value.map((item) => item.id === host.id
          ? { ...item, connection_status: 'disconnected' as const, message: error?.message || '连接失败' }
          : item);
      } finally {
        connectionChecking.value.delete(host.id);
      }
    }
  };
  try {
    await Promise.all(Array.from({ length: Math.min(4, targets.length) }, worker));
  } finally {
    connectionRefreshing.value = false;
    await loadHosts();
  }
}

async function refreshHostToolStates(hostId: string) {
  const nextResults = { ...toolCheckResults.value };
  delete nextResults[hostId];
  toolCheckResults.value = nextResults;
  toolCheckSignature.value = '';
  await loadHosts();
  await refreshToolStates();
}

async function loadOperationLogs() {
  try {
    operationLogs.value = (await listOperationLogsApi(300)).logs ?? [];
  } catch {
    /* 拦截器已提示 */
  }
}

async function loadInstallJobs() {
  try {
    const previous = new Map(installJobs.value.map((item) => [item.id, item.status]));
    const previousGpu = new Map(gpuJobs.value.map((item) => [item.id, item.status]));
    const [installResult, gpuResult] = await Promise.all([listStressInstallJobsApi(), listGpuJobsApi()]);
    const nextJobs = installResult.jobs ?? [];
    gpuJobs.value = gpuResult.jobs ?? [];
    const finished = nextJobs.some((item) => ['done', 'failed'].includes(item.status) && previous.get(item.id) === 'running');
    installJobs.value = nextJobs;
    if (installingHostId.value) {
      const current = installJobs.value.find((item) => item.host_id === installingHostId.value && item.status === 'running');
      if (!current) installingHostId.value = '';
    }
    const gpuFinished = gpuJobs.value.some((item) => ['done', 'failed'].includes(item.status) && previousGpu.get(item.id) === 'running');
    if (finished || gpuFinished) {
      toolCheckSignature.value = '';
      await Promise.all([loadHosts(), loadTools(), loadOperationLogs()]);
      await refreshToolStates();
    }
  } catch {
    /* 拦截器已提示 */
  }
}

async function loadRuntimeRuns() {
  try {
    runtimeRuns.value = (await listStressRuntimeRunsApi(50)).runs ?? [];
  } catch {
    /* 拦截器已提示 */
  }
}

async function loadPasswordAccounts() {
  try {
    passwordAccounts.value = (await listAccountsApi()).filter((item) => item.scope === 'os');
  } catch {
    /* 拦截器已提示 */
  }
}

async function loadTools() {
  try {
    const [dropdown, presets, custom, sourceResult, profileResult, ascendResult] = await Promise.all([
      getStressToolsApi(),
      getStressToolPresetsApi(),
      listStressToolConfigsApi(),
      listStressSourcesApi(),
      listGpuProfilesApi(),
      listDomesticGpuProfilesApi(),
    ]);
    toolConfigs.value = custom.tools ?? [];
    stressSources.value = sourceResult.sources ?? [];
    gpuProfiles.value = profileResult.profiles ?? [];
    ascendProfiles.value = ascendResult.profiles ?? [];
    toolOptions.value = (dropdown.tools ?? []).map((item) => {
      const config = toolConfigs.value.find((candidate) => candidate.id === item.value);
      const sourceIds = config?.source_ids?.length ? config.source_ids : config?.source_id ? [config.source_id] : [];
      const sourceNames = sourceIds.map((id) => stressSources.value.find((candidate) => candidate.id === id)?.name).filter(Boolean).join('、');
      return { ...item, label: sourceNames ? `${item.label}（测试工具：${sourceNames}）` : item.label };
    });
    const customPresets: StressToolPreset[] = (custom.tools ?? []).map((item) => ({
      id: item.id,
      name: item.name,
      kinds: item.kinds,
      tool: item.id,
      duration_min: item.duration_min,
      percent: item.percent,
      mem_mb: item.mem_mb,
      workers: item.workers,
      cpu_method: item.cpu_method,
      gpu_index: item.gpu_index,
      system_types: item.system_types,
      dependencies: item.dependencies,
      hardware_types: item.hardware_types,
      command: item.command,
      result_fields: item.result_fields,
      sample_result: {},
      source_log: '',
      gpu_profile_id: item.gpu_profile_id,
      source_ids: item.source_ids,
      disk_options: item.disk_options,
      result_template_id: item.result_template_id,
      result_template_ids: item.result_template_ids,
    }));
    toolPresets.value = [...(presets.presets ?? []), ...customPresets];
  } catch {
    /* 拦截器已提示 */
  }
}

function changeEditSystemType(value: 'linux' | 'windows' | 'adaptive') {
  hostEdit.value.systemType = value;
  hostEdit.value.distro = 'adaptive';
  if (value !== 'adaptive') {
    hostEdit.value.transport = value === 'windows' ? 'winrm' : 'ssh';
    hostEdit.value.port = value === 'windows' ? 5985 : 22;
  }
}

async function login(host: StressHost) {
  await recordUiOperation('login-host', host, '登录主机');
  testingHostId.value = host.id;
  try {
    message.loading({ content: '正在登录并安装压力测试工具', key: 'stress-login', duration: 0 });
    await loginStressHostApi(host.id);
    message.success({ content: '登录成功，工具已就绪', key: 'stress-login' });
    await refreshHostToolStates(host.id);
  } catch (error: any) {
    activeTab.value = 'logs';
    message.error({ content: error?.message ?? '登录失败', key: 'stress-login' });
    await loadHosts();
  } finally {
    testingHostId.value = '';
  }
}

async function installTools(host: StressHost, toolId = '', sourceId = '') {
  if (host.connection_status !== 'connected') {
    message.warning(host.transport === 'winrm' ? 'WinRM 服务器无法连接，已取消安装' : 'SSH 服务器无法连接，已取消安装');
    return;
  }
  await recordUiOperation('install-tools', host, '安装压力测试工具');
  installingHostId.value = host.id;
  try {
    message.loading({ content: '正在通过 SSH 安装压力测试工具', key: 'stress-tools', duration: 0 });
    await installStressHostToolsApi(host.id, toolId, sourceId);
    message.success({ content: '安装任务已启动，请在工具配置列查看进度', key: 'stress-tools' });
    await loadInstallJobs();
    await loadHosts();
    await loadOperationLogs();
  } catch (error: any) {
    message.error({ content: error?.message ?? '工具安装失败', key: 'stress-tools' });
    await loadHosts();
  }
}

async function toggleToolInstall(host: StressHost, toolId = '', sourceId = '') {
  if (installJobForHost(host)) {
    await stopInstallForHost(host);
    return;
  }
  await installTools(host, toolId, sourceId);
}

async function runGpuToolAction(host: StressHost, action: 'install_gpu_burn' | 'uninstall_gpu_burn' | 'install_nvidia' | 'uninstall_nvidia' | 'install_ascend' | 'uninstall_ascend' | 'check_ascend' | 'ascend_install_driver' | 'ascend_install_cann' | 'ascend_uninstall_driver' | 'ascend_uninstall_cann', component: 'driver' | 'cuda' | 'firmware' | 'cann' = 'driver') {
  if (runningButtonAction.value) return;
  if (action.startsWith('install_') && host.connection_status !== 'connected') {
    message.warning(host.transport === 'winrm' ? 'WinRM 服务器无法连接，已取消安装' : 'SSH 服务器无法连接，已取消安装');
    return;
  }
  const labels: Record<string, string> = {
    install_gpu_burn: '安装 gpu-burn',
    uninstall_gpu_burn: '卸载 gpu-burn',
    install_nvidia: '安装 NVIDIA 驱动 / CUDA',
    uninstall_nvidia: '卸载 NVIDIA 驱动 / CUDA',
    install_ascend: '一键安装昇腾驱动 / CANN',
    uninstall_ascend: '一键卸载昇腾驱动 / CANN',
    ascend_install_driver: '安装昇腾驱动（含固件）',
    ascend_install_cann: '安装昇腾 CANN',
    ascend_uninstall_driver: '卸载昇腾驱动（含固件）',
    ascend_uninstall_cann: '卸载昇腾 CANN',
    check_ascend: '检测昇腾环境',
  };
  await recordUiOperation(action, host, labels[action] || action);
  runningButtonAction.value = { hostId: host.id, action };
  try {
    if (action === 'install_nvidia') {
      await autoInstallHostGpuApi(host.id, [component as 'driver' | 'cuda'], host.gpu_profile_id || '');
    } else {
      await runHostButtonScriptApi(host.id, action);
    }
    message.success({ content: `${labels[action]}任务已启动`, key: `gpu-action-${host.id}`, duration: 0 });
    await Promise.all([loadInstallJobs(), loadHosts(), loadOperationLogs()]);
  } catch (error: any) {
    message.error({ content: error?.message ?? `${labels[action]}失败`, key: `gpu-action-${host.id}` });
  } finally {
    runningButtonAction.value = null;
  }
}

async function uninstallGpuComponent(host: StressHost, component: 'driver' | 'cuda') {
  if (runningButtonAction.value) return;
  const label = component === 'driver' ? 'NVIDIA 驱动' : 'CUDA';
  await recordUiOperation('uninstall_nvidia', host, `卸载${label}`);
  runningButtonAction.value = { hostId: host.id, action: 'uninstall_nvidia' };
  try {
    await uninstallHostGpuApi(host.id, [component]);
    message.success({ content: `${label}卸载任务已启动`, key: `gpu-uninstall-${host.id}-${component}`, duration: 0 });
    await Promise.all([loadInstallJobs(), loadHosts(), loadOperationLogs()]);
  } catch (error: any) {
    message.error({ content: error?.message ?? `${label}卸载失败`, key: `gpu-uninstall-${host.id}-${component}` });
  } finally {
    runningButtonAction.value = null;
  }
}

async function handleToolInstall(host: StressHost, tool: { label: string; toolIds: string[]; sourceId: string }) {
  if (tool.label.toLowerCase() === 'gpu-burn') {
    if (!gpuDependenciesReady(host)) {
      message.warning('gpu-burn 依赖未安装，请先安装 NVIDIA 驱动和 CUDA');
      return;
    }
    await runGpuToolAction(host, 'install_gpu_burn');
    return;
  }
  await toggleToolInstall(host, tool.toolIds[0] || '', tool.sourceId);
}

async function handleToolUninstall(host: StressHost, tool: { label: string; toolIds: string[]; sourceId: string }) {
  if (tool.label.toLowerCase() === 'gpu-burn') {
    await runGpuToolAction(host, 'uninstall_gpu_burn');
    return;
  }
  await uninstallParameterTools(host, tool.toolIds, tool.label, tool.sourceId);
}

function toolCheckKey(host: StressHost, tool: { toolIds: string[]; sourceId: string }) {
  return `${host.id}:${tool.sourceId}:${tool.toolIds.join(',')}`;
}

async function checkInstalledTools(host: StressHost, tool?: { label: string; toolIds: string[]; sourceId: string }, notify = true, component?: { key: string; vendor: string; label: string }) {
  if (notify) await recordUiOperation('check-tools', host, tool ? `检测工具：${tool.label}` : '检测压力测试工具与 GPU 环境');
  const key = tool ? toolCheckKey(host, tool) : host.id;
  if (checkingTools.value.has(key) || queuedToolChecks.value.has(key)) return;
  queuedToolChecks.value = new Set([...queuedToolChecks.value, key]);
  try {
    const results = [];
    if (tool) {
      for (const toolId of tool.toolIds) results.push(await checkStressHostToolsApi(host.id, toolId, tool.sourceId));
    } else if (component) {
      results.push(await checkStressHostToolsApi(host.id, '', '', component.key, component.vendor));
    } else {
      results.push(await checkStressHostToolsApi(host.id));
    }
    const result = results[0]!;
    for (const item of results) {
      if (item.host) {
        hosts.value = hosts.value.map((hostItem) => hostItem.id === host.id ? item.host! : hostItem);
      }
      if (item.tool_states) {
        toolCheckResults.value = {
          ...toolCheckResults.value,
          [host.id]: { ...toolCheckResults.value[host.id], ...item.tool_states },
        };
      }
    }
    if (notify) {
      const checkResults = component
        ? result.display_checks ?? result.checks
        : results.flatMap((item) => item.display_checks ?? item.checks).filter((item, index, items) => items.findIndex((candidate) => candidate.name === item.name) === index);
      Modal.info({
        title: component ? `${component.label} 检测结果` : tool ? `${tool.label} 检测结果` : '工具检测结果',
        content: h('div', { class: 'space-y-2' }, checkResults.length
          ? checkResults.map((item) => h('div', { class: 'break-words' }, `${item.ok ? '✓' : '✗'} ${item.name}：${item.detail || (item.ok ? '已安装' : '未安装')}`))
          : '没有可检查的项目'),
      });
    }
    await loadOperationLogs();
  } finally {
    queuedToolChecks.value = new Set([...queuedToolChecks.value].filter((item) => item !== key));
  }
}

async function refreshToolStates() {
  const tasks = hosts.value.filter((host) => host.id !== 'local').flatMap((host) => hostParameterTools(host).map((tool) => ({ host, tool })));
  const signature = JSON.stringify(tasks.map(({ host, tool }) => [host.id, tool.sourceId, tool.toolIds]));
  if (signature === toolCheckSignature.value) return;
  toolCheckSignature.value = signature;
  for (const { host, tool } of tasks) {
    const key = toolCheckKey(host, tool);
    if (checkingTools.value.has(key)) continue;
    checkingTools.value = new Set([...checkingTools.value, key]);
    try {
      await checkInstalledTools(host, tool, false);
    } catch {
      /* 单个主机检测失败不影响其他主机 */
    } finally {
      checkingTools.value = new Set([...checkingTools.value].filter((item) => item !== key));
    }
  }
}

async function uninstallParameterTools(host: StressHost, toolIds: string[], label: string, sourceId = '') {
  if (!toolIds.length) {
    message.warning('未找到可卸载的工具配置');
    return;
  }
  Modal.confirm({
    title: `卸载 ${label}？`,
    content: '将删除目标主机上的对应工具文件；同源码被其他工具使用时保留共享二进制。',
    onOk: async () => {
      await recordUiOperation('uninstall-tools', host, `卸载测试工具：${label}`);
      const key = `${host.id}:${sourceId}:${toolIds.join(',')}`;
      uninstallingHostTool.value = key;
      try {
        for (const toolId of toolIds) await uninstallStressToolApi(toolId, host.id, sourceId);
        const nextResults = { ...toolCheckResults.value };
        delete nextResults[host.id];
        toolCheckResults.value = nextResults;
        message.success('工具已卸载');
        toolCheckSignature.value = '';
        await loadHosts();
        await loadOperationLogs();
        await refreshToolStates();
      } finally {
        uninstallingHostTool.value = '';
      }
    },
  });
}

async function disconnect(host: StressHost) {
  await recordUiOperation('logout-host', host, '登出主机');
  await disconnectStressHostApi(host.id);
  message.success('已断开');
  await loadHosts();
}

async function toggleHostConnection(host: StressHost) {
  if (testingHostId.value) return;
  if (host.connection_status === 'connected') await disconnect(host);
  else await login(host);
}

async function removeHost(host: StressHost) {
  Modal.confirm({
    title: `删除主机 ${host.host}？`,
    content: '只会删除压力测试主机档案，不影响目标服务器。',
    onOk: async () => {
      await recordUiOperation('delete-host', host, '删除测试主机');
      await deleteStressHostApi(host.id);
      if (selectedHostId.value === host.id) selectedHostId.value = 'local';
      await loadHosts();
    },
  });
}

async function recordUiOperation(action: string, host: StressHost, message: string, status = 200) {
  try {
    await recordStressOperationApi({ action, host_id: host.id, status, message });
    await loadOperationLogs();
  } catch {
    /* 审计记录失败不阻断主操作 */
  }
}

async function exportRunResult(runId: string) {
  try {
    await exportStressRuntimeResultApi(runId);
    message.success('测试结果已导出');
  } catch (error: any) {
    message.error(error?.message ?? '测试结果导出失败');
  }
}

async function fillParameters(host: StressHost) {
  await recordUiOperation('edit-host', host, '打开主机和参数编辑');
  selectedHostId.value = host.id;
  hostEdit.value = {
    name: host.name,
    host: host.host,
    port: host.port,
    transport: host.transport,
    username: host.username,
    password: '',
    systemType: host.system_type,
    distro: host.distro,
    accountId: '',
  };
  selectedParameterId.value = host.parameter_id || toolPresets.value.find((item) => item.tool === host.tool)?.id || '';
  const parameter = toolPresets.value.find((item) => item.id === selectedParameterId.value);
  diskOptions.value = { ...(parameter?.disk_options ?? host.disk_options ?? {}) };
  resultTemplateId.value = parameter?.result_template_id ?? host.result_template_id ?? '';
  kinds.value = [...(parameter?.kinds ?? host.kinds ?? ['x86cpu', 'memory', 'nvidia_gpu'])];
  durationMin.value = parameter?.duration_min ?? host.duration_min ?? 10;
  percent.value = parameter?.percent ?? host.percent ?? 99;
  memMb.value = parameter?.mem_mb ?? host.mem_mb ?? 0;
  workers.value = parameter?.workers ?? host.workers ?? 0;
  cpuMethod.value = parameter?.cpu_method ?? host.cpu_method ?? 'all';
  memMb.value = host.mem_mb ?? 0;
  gpuIndex.value = parameter?.gpu_index ?? host.gpu_index ?? 0;
  tool.value = parameter?.tool ?? host.tool ?? 'auto';
  exePath.value = host.exe_path ?? '';
  gpuProfileId.value = parameter?.gpu_profile_id || host.gpu_profile_id || '';
  gpuInstallEnabled.value = Boolean(host.gpu_install_enabled);
  paramsOpen.value = true;
  if (host.id !== 'local') {
    credentialLoading.value = true;
    try {
      const credential = await getStressHostCredentialApi(host.id);
      if (selectedHostId.value === host.id) {
        hostEdit.value.username = credential.username;
        hostEdit.value.password = credential.password;
      }
    } catch {
      message.warning('已保存密码读取失败，请重新输入密码');
    } finally {
      credentialLoading.value = false;
    }
  }
}

function applyToolPreset(preset: StressToolPreset) {
  selectedParameterId.value = preset.id;
  diskOptions.value = { ...(preset.disk_options ?? {}) };
  resultTemplateId.value = preset.result_template_id ?? '';
  kinds.value = [...preset.kinds];
  durationMin.value = preset.duration_min;
  percent.value = preset.percent;
  memMb.value = preset.mem_mb ?? 0;
  workers.value = preset.workers ?? 0;
  cpuMethod.value = preset.cpu_method ?? 'all';
  gpuIndex.value = preset.gpu_index ?? 0;
  tool.value = preset.tool;
  gpuProfileId.value = preset.gpu_profile_id ?? '';
  gpuInstallEnabled.value = Boolean(preset.gpu_profile_id);
  activeTab.value = 'hosts';
  paramsOpen.value = true;
  message.success(`已应用 ${preset.name}`);
}

function selectParameterPreset(parameterId: string) {
  const preset = toolPresets.value.find((item) => item.id === parameterId);
  if (!preset) return;
  selectedParameterId.value = preset.id;
  diskOptions.value = { ...(preset.disk_options ?? {}) };
  resultTemplateId.value = preset.result_template_id ?? '';
  kinds.value = [...preset.kinds];
  durationMin.value = preset.duration_min;
  percent.value = preset.percent;
  memMb.value = preset.mem_mb ?? 0;
  workers.value = preset.workers ?? 0;
  cpuMethod.value = preset.cpu_method ?? 'all';
  gpuIndex.value = preset.gpu_index ?? 0;
  tool.value = preset.tool;
  gpuProfileId.value = preset.gpu_profile_id ?? '';
  gpuInstallEnabled.value = Boolean(preset.gpu_profile_id);
}

async function saveParameters() {
  if (savingParameters.value) return;
  if (!isLocal.value) {
    if (credentialLoading.value) {
      message.warning('正在读取已保存密码，请稍候');
      return;
    }
    if (!hostEdit.value.name.trim() || !hostEdit.value.host.trim() || !hostEdit.value.username.trim()) {
      message.warning('请完整填写任务名称、IP 地址和用户名');
      return;
    }
    savingParameters.value = true;
    try {
      await updateStressHostApi(selectedHostId.value, {
        ...hostPayload(),
        name: hostEdit.value.name,
        host: hostEdit.value.host,
        port: hostEdit.value.port,
        transport: hostEdit.value.transport,
        username: hostEdit.value.username,
        password: hostEdit.value.password || undefined,
        os: hostEdit.value.systemType === 'adaptive'
          ? (hostEdit.value.transport === 'winrm' ? 'windows' : 'linux')
          : hostEdit.value.systemType,
        system_type: hostEdit.value.systemType,
        distro: hostEdit.value.distro,
      });
      paramsOpen.value = false;
      message.success('主机和测试参数已保存');
      await recordUiOperation('save-host', selectedHost.value, '保存主机和测试参数');
      void (async () => {
        try {
          await loginStressHostApi(selectedHostId.value);
        } catch {
          message.warning('参数已保存，但自动重连失败，请在连接类型列重新连接');
        }
        await refreshHostToolStates(selectedHostId.value);
      })();
    } catch (error: any) {
      message.error(error?.message ?? '保存失败，请检查填写内容');
    } finally {
      savingParameters.value = false;
    }
  }
  if (isLocal.value) {
    paramsOpen.value = false;
    message.success('测试参数已保存');
  }
}

async function refreshRun(runId: string) {
  const result = await getStressRuntimeRunApi(runId);
  currentRun.value = result;
}

async function viewExecutionTask(task: ExecutionLogTask) {
  logDetailTask.value = { ...task };
  logDetailOpen.value = true;
  if (task.kind !== 'run') return;
  logDetailLoading.value = true;
  try {
    const run = await getStressRuntimeRunApi(task.id);
    logDetailTask.value = {
      ...task,
      status: run.status,
      statusText: runStatusMeta[run.status] ?? run.status,
      color: run.status === 'done' ? 'success' : run.status === 'failed' ? 'error' : run.status === 'stopped' ? 'warning' : 'processing',
      finishedAt: run.finished_at,
      logs: run.logs ?? [],
      error: run.result?.error,
      progress: run.progress,
      current_step: run.current_step,
      steps: run.steps,
    };
  } finally {
    logDetailLoading.value = false;
  }
}

async function deleteExecutionTask(task: ExecutionLogTask) {
  await deleteGpuJobApi(task.id, true);
  message.success('GPU 任务及对应下载文件已删除');
  await loadInstallJobs();
}

async function refreshLogDetail() {
  if (logDetailTask.value?.kind === 'run' && ['pending', 'running'].includes(logDetailTask.value.status)) {
    await viewExecutionTask(logDetailTask.value);
    return;
  }
  if (logDetailTask.value?.kind === 'install' && ['running', 'paused', 'stopped'].includes(logDetailTask.value.status)) {
    const job = installJobs.value.find((item) => item.id === logDetailTask.value?.id)
      ?? gpuJobs.value.find((item) => item.id === logDetailTask.value?.id);
    if (job) {
      logDetailTask.value = {
        ...logDetailTask.value,
        status: job.status,
        statusText: job.status === 'done' ? '已完成' : job.status === 'failed' ? '失败' : job.status === 'paused' ? '已暂停' : job.status === 'stopped' ? '已停止' : '安装中',
        color: job.status === 'done' ? 'success' : job.status === 'failed' ? 'error' : job.status === 'paused' || job.status === 'stopped' ? 'warning' : 'processing',
        finishedAt: job.updated_at,
        logs: job.logs,
        steps: job.steps,
        tools: job.tools,
        error: job.error,
      };
    }
  }
}

watch(installJobs, async () => {
  if (logDetailOpen.value && logDetailTask.value?.kind === 'install') {
    await refreshLogDetail();
  }
}, { deep: true });
watch(gpuJobs, async () => {
  if (logDetailOpen.value && logDetailTask.value?.kind === 'install') {
    await refreshLogDetail();
  }
}, { deep: true });

async function startSelected() {
  if (!isLocal.value && selectedHost.value.parameter_id && selectedHost.value.parameter_id !== selectedParameterId.value) {
    selectParameterPreset(selectedHost.value.parameter_id);
  }
  if (isLocal.value && !kinds.value.length) {
    message.warning('请至少选择一种测试类型');
    return;
  }
  starting.value = true;
  await recordUiOperation('start-task', selectedHost.value, '启动压力测试任务');
  try {
    const result = isLocal.value
      ? await startStressRuntimeApi(runtimePayload())
      : await startStressHostTaskApi(selectedHostId.value, { parameter_id: selectedParameterId.value || selectedHost.value.parameter_id });
    currentRun.value = null;
    message.success(`压力测试已启动：${result.run_id}`);
    await refreshRun(result.run_id);
    await loadHosts();
    await loadRuntimeRuns();
    activeTab.value = 'hosts';
  } finally {
    starting.value = false;
  }
}

async function stopSelected() {
  starting.value = true;
  await recordUiOperation('stop-task', selectedHost.value, '停止压力测试任务');
  try {
    if (isLocal.value && currentRun.value) await stopStressRuntimeRunApi(currentRun.value.id);
    else if (!isLocal.value) await stopStressHostTaskApi(selectedHostId.value);
    message.success('任务已停止');
    if (currentRun.value) await refreshRun(currentRun.value.id);
    await loadHosts();
  } finally {
    starting.value = false;
  }
}

function installJobForHost(host: StressHost) {
  return installJobs.value.find((job) => job.host_id === host.id && job.status === 'running');
}

function installJobSources(job: StressInstallJob) {
  if (job.source_id) return [job.source_id];
  const config = toolConfigs.value.find((item) => item.id === job.tool_id);
  const sources = config?.source_ids?.length ? config.source_ids : config?.source_id ? [config.source_id] : [];
  return sources.length ? sources : ['*'];
}

function installJobForTool(host: StressHost, tool: { toolIds: string[]; sourceId: string }) {
  const running = installJobs.value.find((job) => {
    if (job.status !== 'running') return false;
    const jobHost = hosts.value.find((item) => item.id === job.host_id);
    if (!jobHost || jobHost.host !== host.host || jobHost.port !== host.port) return false;
    return installJobSources(job).includes('*') || installJobSources(job).includes(tool.sourceId);
  });
  if (!running) return undefined;
  return running;
}

function latestInstallJobForTool(host: StressHost, tool: { toolIds: string[]; sourceId: string }) {
  return installJobs.value.find((job) => {
    const jobHost = hosts.value.find((item) => item.id === job.host_id);
    if (!jobHost || jobHost.host !== host.host || jobHost.port !== host.port) return false;
    return installJobSources(job).includes('*') || installJobSources(job).includes(tool.sourceId);
  });
}

function gpuJobForComponent(host: StressHost, component: { key: string; vendor: string }) {
  return gpuJobs.value.find((job) => {
    if (job.host_id !== host.id) return false;
    const components = (job.components ?? []) as string[];
    const jobVendor = (job as any).vendor || job.profile?.vendor
      || (components.some((key) => ['firmware', 'cann'].includes(key)) ? 'ascend' : 'nvidia');
    return jobVendor === component.vendor && (!components.length || components.includes(component.key));
  });
}

async function stopInstallForHost(host: StressHost) {
  const job = installJobForHost(host);
  if (!job) return;
  taskStopping.value = true;
  await recordUiOperation('stop-install', host, '停止安装任务');
  try {
    await stopStressInstallJobApi(job.id);
    message.success('安装已停止');
    await loadInstallJobs();
    await loadHosts();
  } finally {
    taskStopping.value = false;
  }
}

async function openHostMonitor(host: StressHost = selectedHost.value) {
  await recordUiOperation('open-monitor', host, '打开实时监控');
  selectedHostId.value = host.id;
  const parameter = toolPresets.value.find((item) => item.id === host.parameter_id);
  const firstKind = parameter?.kinds?.[0] ?? host.kinds?.[0];
  monitorTab.value = firstKind === 'disk' ? 'disk' : firstKind === 'memory' ? 'memory' : isGpuKind(firstKind || '') ? 'gpu' : 'cpu';
  if (host.id === 'local') {
    message.warning('请选择远程测试主机');
    return;
  }
  hostMetric.value = null;
  monitorOpen.value = true;
  await refreshHostMetric(host.id);
}

async function refreshHostMetric(hostId = selectedHost.value.id) {
  if (!hostId || hostId === 'local') return;
  if (monitorRequestPending.value) return;
  monitorRequestPending.value = true;
  try {
    hostMetric.value = await getStressHostMetricsApi(hostId);
  } finally {
    monitorRequestPending.value = false;
  }
}

usePolling(
  async () => {
    if (currentRun.value && running.value) await refreshRun(currentRun.value.id);
  },
  { interval: 2000, enabled: running },
);
usePolling(loadHosts, { interval: 5000 });
usePolling(refreshConnectionStates, { interval: 60_000 });
usePolling(() => {
  if (activeTab.value === 'hosts') {
    toolCheckSignature.value = '';
    return refreshToolStates();
  }
}, { interval: 60_000 });
usePolling(loadOperationLogs, { interval: 5000 });
usePolling(loadInstallJobs, { interval: 1000 });
usePolling(loadRuntimeRuns, { interval: 3000 });
usePolling(refreshLogDetail, { interval: 1000, enabled: logDetailOpen });
usePolling(refreshHostMetric, { interval: 2000, enabled: monitorOpen });
watch(activeTab, (value) => {
  if (value === 'hosts') {
    toolCheckSignature.value = '';
    void loadTools().then(refreshToolStates);
  }
});

onMounted(async () => {
  await Promise.all([loadHosts(), loadPasswordAccounts(), loadTools(), loadOperationLogs(), loadInstallJobs(), loadRuntimeRuns()]);
  await refreshToolStates();
  void refreshConnectionStates();
});
</script>

<template>
  <Page title="压力测试">
    <template #extra>
      <Button type="primary" @click="bulkHostOpen = true">添加主机</Button>
    </template>

    <Tabs v-model:active-key="activeTab" class="mb-3">
      <Tabs.TabPane key="hosts" tab="测试主机" />
      <Tabs.TabPane key="tools" tab="压力测试参数" />
      <Tabs.TabPane key="result-templates" tab="测试结果模板" />
    </Tabs>

    <template v-if="activeTab === 'hosts'">
    <Card size="small" title="测试主机">
      <Table :columns="hostColumns" :data-source="hosts.filter((item) => item.id !== 'local')" :pagination="false" row-key="id" size="small">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'host'">
            <span class="font-mono">{{ record.host }}</span>
            <div class="text-xs text-gray-400">{{ hostSystemLabel(record as StressHost) }}</div>
          </template>
          <template v-else-if="column.key === 'name'">
            <div><Radio :checked="selectedHostId === record.id" @change="selectedHostId = record.id" /><span class="ml-2">{{ record.name }}</span></div>
          </template>
          <template v-else-if="column.key === 'transport'">
            <div class="space-y-1 text-xs">
              <div>{{ record.transport === 'winrm' ? 'WinRM' : 'SSH' }}</div>
              <button type="button" class="flex items-center gap-1 whitespace-normal text-left text-xs hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-50" :disabled="testingHostId === record.id || record.connection_status === 'connecting'" :title="record.connection_status === 'connected' ? '点击断开连接' : '点击重新连接 SSH'" @click="toggleHostConnection(record as StressHost)">
                <svg v-if="testingHostId === record.id || record.connection_status === 'connecting'" class="h-4 w-4 shrink-0 animate-spin text-blue-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" opacity="0.25" /><path d="M21 12a9 9 0 0 0-9-9" />
                </svg>
                <svg v-else-if="record.connection_status === 'connected'" class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" />
                </svg>
                <svg v-else class="h-4 w-4 shrink-0 text-red-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" /><path d="m9 9 6 6m0-6-6 6" />
                </svg>
                <span :class="record.connection_status === 'connected' ? 'text-green-600' : 'text-red-500'">{{ testingHostId === record.id || record.connection_status === 'connecting' ? '连接中' : record.connection_status === 'connected' ? '已连接' : '已断开' }}</span>
              </button>
            </div>
          </template>
          <template v-else-if="column.key === 'parameter_summary'">
            {{ hostParameterSummary(record as StressHost) }}
          </template>
          <template v-else-if="column.key === 'source'">{{ hostSourceSummary(record as StressHost) }}</template>
          <template v-else-if="column.key === 'tool_config'">
            <span v-if="!sourceLinksFor(hostTestKinds(record as StressHost), record.tool ?? '').length" class="text-gray-400">未关联</span>
            <div v-else class="space-y-1">
              <div class="divide-y divide-gray-100 dark:divide-gray-800">
                <div v-for="tool in hostParameterTools(record as StressHost)" :key="tool.key" class="py-0.5">
                  <div class="min-w-0 text-xs">
                    <div class="flex w-full min-w-0 items-center justify-start gap-1">
                    <ToolAction v-if="!tool.installed && !installJobForTool(record as StressHost, tool)" icon="install" label="安装工具" icon-only :disabled="record.task_status === '运行中'" :loading="runningButtonAction?.hostId === record.id && runningButtonAction?.action === 'install_gpu_burn'" @click="handleToolInstall(record as StressHost, tool)" />
                    <ToolAction v-if="!tool.installed && installJobForTool(record as StressHost, tool)?.host_id === record.id" icon="stop" label="停止安装" icon-only @click="stopInstallForHost(record as StressHost)" />
                    <ToolAction v-if="!tool.installed && installJobForTool(record as StressHost, tool) && installJobForTool(record as StressHost, tool)?.host_id !== record.id" icon="install" label="已有安装进程" disabled />
                    <svg v-if="tool.installed" class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-label="已安装" title="已安装">
                      <circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" />
                    </svg>
                    <ToolAction v-if="tool.installed" icon="uninstall" label="删除工具" icon-only danger :disabled="record.task_status === '运行中'" :loading="uninstallingHostTool === `${record.id}:${tool.sourceId}:${tool.toolIds.join(',')}` || (runningButtonAction?.hostId === record.id && runningButtonAction?.action === 'uninstall_gpu_burn')" @click="handleToolUninstall(record as StressHost, tool)" />
                    <ToolAction icon="refresh" label="重新检测" icon-only :disabled="record.task_status === '运行中'" :loading="checkingTools.has(`${record.id}:${tool.sourceId}:${tool.toolIds.join(',')}`)" @click="checkInstalledTools(record as StressHost, tool)" />
                    <ToolAction v-if="latestInstallJobForTool(record as StressHost, tool)" icon="info" label="查看安装日志" icon-only @click="router.push('/xibmc/execution')" />
                    <span class="max-w-32 min-w-0 truncate font-medium text-gray-600 dark:text-gray-300">{{ tool.label }}</span>
                    <span v-if="tool.installed" class="shrink-0 text-green-600">已安装</span>
                    <span v-else class="shrink-0 text-orange-500">未安装</span>
                    <span v-if="tool.installed" class="max-w-32 shrink-0 truncate font-mono text-gray-400" :title="tool.version || '点击重新检测获取版本'">{{ shortToolVersion(tool.version) }}</span>
                    <div v-if="uninstallingHostTool === `${record.id}:${tool.sourceId}:${tool.toolIds.join(',')}`" class="h-1 w-16 shrink-0 overflow-hidden rounded bg-gray-100 dark:bg-gray-800">
                      <div class="h-full w-1/3 animate-pulse rounded bg-orange-400" />
                    </div>
                    </div>
                    <div v-if="installJobForTool(record as StressHost, tool)" class="mt-1 flex items-center gap-2 pl-5">
                      <div class="h-1 w-16 shrink-0 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                        <div class="h-full rounded-full bg-blue-500 transition-all" :style="{ width: `${installJobForTool(record as StressHost, tool)?.progress || 0}%` }" />
                      </div>
                      <span class="shrink-0 font-mono text-gray-400">{{ installJobForTool(record as StressHost, tool)?.progress || 0 }}%</span>
                    </div>
                  </div>
                </div>
              </div>
              <div v-if="hostNeedsGpuEnvironment(record as StressHost)" class="mt-1 space-y-1">
                  <div v-for="component in hostGpuEnvironment(record as StressHost)" :key="component.key" class="flex w-full items-center justify-start gap-1 text-xs">
                    <ToolAction v-if="!component.installed" icon="install" :label="`安装${component.label}`" icon-only :disabled="record.task_status === '运行中' || Boolean(installJobForHost(record as StressHost)) || gpuJobForComponent(record as StressHost, component)?.status === 'running'" :loading="runningButtonAction?.hostId === record.id && runningButtonAction?.action === (component.vendor === 'ascend' ? (component.key === 'cann' ? 'ascend_install_cann' : 'ascend_install_driver') : 'install_nvidia')" @click="runGpuToolAction(record as StressHost, component.vendor === 'ascend' ? (component.key === 'cann' ? 'ascend_install_cann' : 'ascend_install_driver') : 'install_nvidia', component.key as 'driver' | 'cuda' | 'firmware' | 'cann')" />
                    <svg v-if="component.installed" class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                      <circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" />
                    </svg>
                    <ToolAction icon="refresh" label="重新检测" icon-only :disabled="record.task_status === '运行中' || Boolean(installJobForHost(record as StressHost)) || gpuJobForComponent(record as StressHost, component)?.status === 'running'" :loading="checkingTools.has(record.id)" @click="checkInstalledTools(record as StressHost, undefined, true, component)" />
                    <ToolAction v-if="gpuJobForComponent(record as StressHost, component)" icon="info" label="查看安装日志" icon-only @click="router.push('/xibmc/execution')" />
                    <ToolAction v-if="component.vendor === 'ascend' && component.key === 'driver'" icon="detect" label="检测昇腾环境" icon-only :disabled="record.task_status === '运行中' || Boolean(installJobForHost(record as StressHost)) || gpuJobForComponent(record as StressHost, component)?.status === 'running'" :loading="runningButtonAction?.hostId === record.id && runningButtonAction?.action === 'check_ascend'" @click="runGpuToolAction(record as StressHost, 'check_ascend')" />
                    <ToolAction v-if="component.installed" icon="uninstall" :label="`卸载${component.label}`" icon-only danger :disabled="record.task_status === '安装工具中' || record.task_status === '运行中' || gpuJobForComponent(record as StressHost, component)?.status === 'running'" :loading="runningButtonAction?.hostId === record.id && runningButtonAction?.action === (component.vendor === 'ascend' ? (component.key === 'cann' ? 'ascend_uninstall_cann' : 'ascend_uninstall_driver') : 'uninstall_nvidia')" @click="component.vendor === 'ascend' ? runGpuToolAction(record as StressHost, component.key === 'cann' ? 'ascend_uninstall_cann' : 'ascend_uninstall_driver', component.key as 'driver' | 'cann') : uninstallGpuComponent(record as StressHost, component.key as 'driver' | 'cuda')" />
                    <span class="shrink-0 font-medium text-gray-600 dark:text-gray-300">{{ component.label }}</span>
                    <span class="ml-1 max-w-32 min-w-0 truncate" :class="component.installed ? 'text-green-600' : 'text-orange-500'">
                      <span v-if="component.installed">{{ component.version || '已安装' }}</span>
                      <span v-else>{{ component.version || '版本未关联' }} · 远端缺失</span>
                    </span>
                  </div>
              </div>
            </div>
          </template>
          <template v-else-if="column.key === 'action'">
            <Space wrap :size="4">
              <Button size="small" type="link" @click="fillParameters(record as StressHost)">编辑主机和参数</Button>
              <Button size="small" type="link" @click="openHostMonitor(record as StressHost)">实时监控</Button>
              <div class="inline-block align-middle">
                <Button :disabled="record.task_status === '运行中' || record.task_status === '安装工具中'" :loading="starting && selectedHostId === record.id" size="small" type="link" @click="selectedHostId = record.id; startSelected()">启动任务</Button>
                <Progress v-if="selectedHostId === record.id && currentRun && running" :percent="currentRun.progress || 0" size="small" class="mt-1 w-20" />
              </div>
              <Button :disabled="record.task_status !== '运行中'" danger size="small" type="link" @click="selectedHostId = record.id; stopSelected()">停止任务</Button>
              <template v-if="record.id !== 'local'">
                <Button danger size="small" type="link" @click="removeHost(record as StressHost)">删除</Button>
              </template>
            </Space>
          </template>
        </template>
      </Table>
    </Card>

    <Card v-if="currentRun?.result && Object.keys(currentRun.result).length" class="mt-4" size="small" title="测试结果">
      <pre class="max-h-64 overflow-auto rounded bg-gray-50 p-3 text-xs">{{ JSON.stringify(currentRun.result, null, 2) }}</pre>
    </Card>
    </template>

    <StressTools v-else-if="activeTab === 'tools'" :host-id="selectedHostId" :host-kinds="selectedHost.kinds" @apply="applyToolPreset" />
    <StressResultTemplates v-else-if="activeTab === 'result-templates'" />


    <Card v-else size="small" title="执行日志">
      <Table :columns="executionColumns" :data-source="executionTasks" :pagination="{ pageSize: 20 }" :row-key="executionTaskKey" size="small">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'statusText'">
            <Tag :color="record.color">{{ record.statusText }}</Tag>
            <Progress v-if="['pending', 'running'].includes(record.status)" :percent="record.progress || 0" size="small" class="mt-1 w-24" />
          </template>
          <template v-else-if="column.dataIndex === 'startedAt'">{{ formatTime(record.startedAt) }}</template>
          <template v-else-if="column.dataIndex === 'duration'">{{ formatDuration(record.startedAt, record.finishedAt) }}</template>
          <template v-else-if="column.dataIndex === 'action'">
            <Button size="small" type="link" @click="viewExecutionTask(record as ExecutionLogTask)">查看</Button>
            <Button v-if="record.kind === 'run' && ['done', 'stopped'].includes(record.status)" size="small" type="link" @click="exportRunResult(record.id)">导出结果</Button>
            <Popconfirm v-if="record.deletable" title="删除任务并清理对应安装包和临时文件？" @confirm="deleteExecutionTask(record as ExecutionLogTask)"><Button danger size="small" type="link">删除</Button></Popconfirm>
          </template>
        </template>
      </Table>
    </Card>

    <Modal v-model:open="logDetailOpen" :title="logDetailTask?.name ?? '任务详情'" width="960px" :footer="null">
      <Spin :spinning="logDetailLoading">
        <Alert v-if="logDetailTask?.error" class="mb-3" type="error" show-icon :message="logDetailTask.error" />
        <Table v-if="logDetailTask?.kind === 'run' && logDetailTask.steps?.length" class="mb-4" row-key="key" size="small" :pagination="false" :data-source="logDetailTask.steps" :columns="[{ title: '测试菜单', dataIndex: 'label' }, { title: '状态', dataIndex: 'status' }, { title: '当前执行', dataIndex: 'current' }]">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'status'">
              <Tag :color="record.status === 'done' ? 'success' : record.status === 'failed' ? 'error' : record.status === 'running' ? 'processing' : 'default'">{{ record.status === 'done' ? '已完成' : record.status === 'failed' ? '失败' : record.status === 'running' ? '进行中' : record.status === 'stopped' ? '已停止' : '未完成' }}</Tag>
            </template>
            <span v-else-if="column.dataIndex === 'current'">{{ logDetailTask.current_step === record.label ? '当前执行' : '' }}</span>
          </template>
        </Table>
        <Steps v-else-if="logDetailTask?.steps?.length" class="mb-4" direction="vertical" size="small" :current="logDetailStepCurrent" :items="logDetailTask.steps.map((item) => ({ title: item.title, status: installStepStatus(item.status) }))" />
        <div v-if="Object.keys(logDetailTask?.tools ?? {}).length" class="mb-3 text-xs text-gray-500">
          安装结果：stress-ng={{ logDetailTask?.tools?.stress_ng ?? '-' }}，Python={{ logDetailTask?.tools?.python3 ?? '-' }}，CUDA={{ logDetailTask?.tools?.cuda_driver ?? '-' }}，gpu_burn={{ logDetailTask?.tools?.gpu_burn ?? '-' }}
        </div>
        <pre ref="logDetailPre" class="max-h-[65vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in logDetailTask?.logs ?? []" :key="index" class="block whitespace-pre-wrap">{{ displayInstallLog(line) }}</span><span v-if="!logDetailTask?.logs?.length" class="text-gray-500">暂无日志</span></pre>
      </Spin>
    </Modal>

    <BulkHostModal v-model:open="bulkHostOpen" :accounts="passwordAccounts" :parameters="selectableParameters" @saved="loadHosts" />

    <Drawer v-model:open="paramsOpen" title="编辑主机和参数" width="820px">
      <Card size="small">
        <Card class="mb-3" size="small" title="主机连接信息">
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Form.Item label="任务名称"><Input v-model:value="hostEdit.name" /></Form.Item>
            <Form.Item label="IP 地址 / 主机名"><Input v-model:value="hostEdit.host" /></Form.Item>
            <Form.Item label="系统类别"><Select v-model:value="hostEdit.systemType" class="!w-56" :options="[{ label: '自适应', value: 'adaptive' }, { label: 'Linux', value: 'linux' }, { label: 'Windows', value: 'windows' }]" @change="(value: any) => changeEditSystemType(value)" /></Form.Item>
            <Form.Item label="连接类型"><Select v-model:value="hostEdit.transport" class="!w-56" :options="hostEdit.systemType === 'windows' ? [{ label: 'WinRM', value: 'winrm' }] : hostEdit.systemType === 'adaptive' ? [{ label: 'SSH', value: 'ssh' }, { label: 'WinRM', value: 'winrm' }] : [{ label: 'SSH', value: 'ssh' }]" @change="hostEdit.port = hostEdit.transport === 'ssh' ? 22 : 5985" /></Form.Item>
            <Form.Item label="端口"><InputNumber v-model:value="hostEdit.port" :min="1" :max="65535" class="!w-32" /></Form.Item>
            <Form.Item label="用户名"><Input v-model:value="hostEdit.username" /></Form.Item>
            <Form.Item label="密码"><Input.Password v-model:value="hostEdit.password" :loading="credentialLoading" placeholder="自动读取已保存密码" /></Form.Item>
            <Form.Item label="系统种类 / 发行版"><Select v-model:value="hostEdit.distro" class="!w-64" :options="hostEdit.systemType === 'windows' ? [{ label: '自适应', value: 'adaptive' }, { label: 'Windows Server', value: 'windows' }, { label: 'Windows 通用', value: 'generic' }] : distroOptions" /></Form.Item>
          </div>
        </Card>
        <Form layout="vertical">
          <Form.Item label="压力测试配置">
            <Select
              v-model:value="selectedParameterId"
              class="!w-96"
              placeholder="请选择压力测试参数"
              :options="parameterOptions"
              @change="(value: any) => selectParameterPreset(String(value || ''))"
            />
          </Form.Item>
          <Space>
            <Button type="primary" :loading="savingParameters" @click="saveParameters">保存主机和参数</Button>
          </Space>
        </Form>
      </Card>
    </Drawer>

    <Drawer v-model:open="monitorOpen" title="实时监控" width="960px">
      <Card size="small">
        <div class="mb-3 text-xs text-gray-500">
          {{ selectedHost.name }} · {{ selectedHost.host }} ·
          {{ monitorMetric ? `更新于 ${new Date(monitorMetric.timestamp * 1000).toLocaleTimeString('zh-CN', { hour12: false })}` : '数据异步采集更新中…' }}
        </div>
        <Tabs v-model:active-key="monitorTab">
          <Tabs.TabPane v-if="monitorKinds.some((kind) => ['cpu', 'x86cpu', 'armcpu'].includes(kind))" key="cpu" tab="CPU利用率" />
          <Tabs.TabPane v-if="monitorKinds.includes('memory')" key="memory" tab="内存利用率" />
          <Tabs.TabPane v-if="monitorKinds.some(isGpuKind)" key="gpu" tab="GPU利用率" />
          <Tabs.TabPane v-if="monitorKinds.includes('disk')" key="disk" tab="磁盘IO" />
        </Tabs>
        <div class="my-4 rounded bg-gray-50 p-4 dark:bg-gray-900">
          <div class="mb-2 flex items-center justify-between text-sm">
            <span>{{ monitorTab === 'disk' ? '磁盘读取 / 写入速率' : monitorTab === 'cpu' ? 'CPU 实时利用率' : monitorTab === 'memory' ? '内存实时利用率' : 'GPU 平均利用率' }}</span>
            <span class="font-semibold">{{ monitorPrimaryText }}</span>
          </div>
          <Progress :percent="monitorProgressPercent" :stroke-color="monitorTab === 'cpu' ? '#1677ff' : monitorTab === 'memory' ? '#52c41a' : monitorTab === 'disk' ? '#fa8c16' : '#722ed1'" />
        </div>
        <Table
          class="mt-3"
          :columns="[
            { title: '资源', dataIndex: 'name', key: 'name' },
            { title: '实时利用率', dataIndex: 'utilization', key: 'utilization' },
            { title: '已用 / 总量', dataIndex: 'usage', key: 'usage' },
            { title: '温度', dataIndex: 'temperature', key: 'temperature' },
          ]"
          :data-source="monitorResourceRows"
          :pagination="false"
          row-key="key"
          size="small"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'utilization'">{{ record.utilization }}%</template>
          </template>
        </Table>
      </Card>
    </Drawer>

  </Page>
</template>
