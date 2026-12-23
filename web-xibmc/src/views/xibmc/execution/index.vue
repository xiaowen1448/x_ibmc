<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import { Page } from '@vben/common-ui';

import { Button, Card, Dropdown, Menu, Modal, Popconfirm, Progress, Space, Spin, Table, Tabs, Tag, message } from 'ant-design-vue';

import { usePolling } from '#/composables/usePolling';

import {
  deleteGpuJobApi,
  exportStressRuntimeResultApi,
  getGpuJobApi,
  getOsCollectJobApi,
  getOsIpmiJobApi,
  getStressRuntimeRunApi,
  getStressInstallJobApi,
  getTaskApi,
  listGpuJobsApi,
  listOsCollectJobsApi,
  listOsIpmiJobsApi,
  listOperationLogsApi,
  listStressHostsApi,
  listStressInstallJobsApi,
  listStressRuntimeRunsApi,
  listTasksApi,
  stopStressRuntimeRunApi,
  type GpuJob,
  type OsCollectJob,
  type OsIpmiJob,
  type OperationLog,
  type StressHost,
  type StressInstallJob,
  type StressRuntimeRun,
  type TaskItem,
} from '#/api';
import LogpullPage from '../logpull/index.vue';
import GpuJobDetail from '../shared/GpuJobDetail.vue';

defineOptions({ name: 'XibmcExecutionLogs' });

interface ExecutionRow {
  id: string;
  kind: 'gpu' | 'install' | 'run' | 'collect' | 'ipmi';
  name: string;
  target: string;
  status: string;
  startedAt: number;
  finishedAt: number;
  logs: string[];
  steps?: any[];
  tools?: Record<string, any>;
  error?: string;
  progress?: number;
  current_step?: string;
  tool_name?: string;
  source_name?: string;
  failed_step?: string;
}

type ExportFormat = 'json' | 'markdown' | 'html' | 'text' | 'xlsx';

const exportFormats: { label: string; value: ExportFormat }[] = [
  { label: 'JSON', value: 'json' },
  { label: 'Markdown', value: 'markdown' },
  { label: 'HTML 网页', value: 'html' },
  { label: 'TXT 文本', value: 'text' },
  { label: 'Excel 报表', value: 'xlsx' },
];

const activeTab = ref('stress');
const loading = ref(false);
const hosts = ref<StressHost[]>([]);
const runs = ref<StressRuntimeRun[]>([]);
const installJobs = ref<StressInstallJob[]>([]);
const gpuJobs = ref<GpuJob[]>([]);
const collectJobs = ref<OsCollectJob[]>([]);
const ipmiJobs = ref<OsIpmiJob[]>([]);
const platformTasks = ref<TaskItem[]>([]);
const operationLogs = ref<OperationLog[]>([]);
const detailOpen = ref(false);
const detailLoading = ref(false);
const detailTitle = ref('');
const detailData = ref<any>(null);
const detailKind = ref<'gpu' | 'install' | 'platform' | 'run' | 'collect' | 'ipmi' | ''>('');
const detailId = ref('');
const stepErrorOpen = ref(false);
const stepErrorTitle = ref('');
const stepErrorDetail = ref('');

const statusMeta: Record<string, { label: string; color: string }> = {
  pending: { label: '等待中', color: 'processing' },
  running: { label: '运行中', color: 'processing' },
  done: { label: '已完成', color: 'success' },
  success: { label: '已完成', color: 'success' },
  failed: { label: '失败', color: 'error' },
  stopped: { label: '已停止', color: 'warning' },
  paused: { label: '已暂停', color: 'warning' },
};
const kindLabels: Record<string, string> = {
  cpu: 'CPU测试',
  x86cpu: 'x86 CPU测试',
  armcpu: 'ARM CPU测试',
  memory: '内存测试',
  gpu: 'GPU测试',
  disk: '存储测试',
};
const ipmiActionLabels: Record<string, string> = {
  check: '检测',
  install: '安装',
  uninstall: '卸载',
};

function gpuJobName(job: GpuJob) {
  if (job.kind === 'download') return `GPU 安装包下载：${job.filename || job.profile?.name || ''}`;
  const profile = job.profile as typeof job.profile & { cann_version?: string };
  const components = job.components || [];
  const vendor = job.vendor || profile?.vendor;
  const labels: Record<string, string> = {
    driver: `${vendor === 'ascend' ? '昇腾驱动' : 'NVIDIA 驱动'} ${profile?.driver_version || ''}`.trim(),
    cuda: `CUDA ${profile?.cuda_version || ''}`.trim(),
    firmware: '昇腾固件',
    cann: `昇腾 CANN ${profile?.cann_version || ''}`.trim(),
  };
  const action = job.kind === 'uninstall' ? '卸载' : '安装';
  return `${action}：${components.map((component) => labels[component] || component).join(' + ') || 'GPU'}`;
}

const executionRows = computed<ExecutionRow[]>(() => {
  const hostName = (id: string) => hosts.value.find((item) => item.id === id)?.name || id || '本机';
  const runRows: ExecutionRow[] = runs.value.filter((run) => run.host_id).map((run) => ({
    id: run.id,
    kind: 'run',
    name: `${hostName(run.host_id)} · ${(run.kinds ?? []).map((kind) => kindLabels[kind] || kind).join(' + ')}`,
    target: run.hostname || run.host || hostName(run.host_id),
    status: run.status,
    startedAt: run.started_at,
    finishedAt: run.finished_at,
    logs: [],
    error: run.result?.error,
    progress: run.progress,
    current_step: run.current_step,
    steps: run.steps,
  }));
  const installRows: ExecutionRow[] = installJobs.value.map((job) => ({
    id: job.id,
    kind: 'install',
    name: `${hostName(job.host_id)} · 安装工具：${job.tool_name || job.tools?.custom_tool?.name || '压力测试工具'}${job.source_name ? `（${job.source_name}）` : ''}`,
    target: hostName(job.host_id),
    status: job.status,
    startedAt: job.created_at,
    finishedAt: job.updated_at,
    logs: job.logs,
    steps: job.steps,
    tools: job.tools,
    error: job.error,
    progress: job.progress,
    current_step: job.current_step,
    tool_name: job.tool_name,
    source_name: job.source_name,
    failed_step: job.failed_step,
  }));
  const gpuRows: ExecutionRow[] = gpuJobs.value.map((job) => ({
    id: job.id,
    kind: 'gpu',
    name: `${hostName(job.host_id)} · ${job.name || gpuJobName(job)}`,
    target: hostName(job.host_id),
    status: job.status,
    startedAt: job.created_at,
    finishedAt: job.finished_at || job.updated_at,
    logs: job.logs,
    steps: job.steps,
    tools: job.tools,
    error: job.error,
    progress: job.progress,
  }));
  const collectRows: ExecutionRow[] = collectJobs.value.map((job) => ({
    id: job.id,
    kind: 'collect',
    name: `${job.name || job.host} · 数据采集`,
    target: job.host,
    status: job.status,
    startedAt: job.created_at,
    finishedAt: job.finished_at || job.updated_at,
    logs: job.logs,
    error: job.error,
    progress: job.progress,
  }));
  const ipmiRows: ExecutionRow[] = ipmiJobs.value.map((job) => ({
    id: job.id,
    kind: 'ipmi',
    name: `${job.name || job.host || job.record_id} · IPMI 工具${ipmiActionLabels[job.action] || job.action}`,
    target: job.host || job.name || job.record_id,
    status: job.status,
    startedAt: job.created_at,
    finishedAt: job.finished_at || job.updated_at,
    logs: job.logs ?? [],
    error: job.error,
    progress: job.progress,
  }));
  return [...runRows, ...installRows, ...gpuRows, ...collectRows, ...ipmiRows].sort((left, right) => right.startedAt - left.startedAt);
});

const executionColumns = [
  { title: '任务名称', dataIndex: 'name', key: 'name' },
  { title: '主机 / 目标', dataIndex: 'target', key: 'target', width: 220 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 160 },
  { title: '开始时间', dataIndex: 'startedAt', key: 'startedAt', width: 170 },
  { title: '操作', key: 'action', width: 180 },
];

const platformColumns = [
  { title: '任务 ID', dataIndex: 'id', key: 'id', width: 180 },
  { title: '类型', dataIndex: 'kind', key: 'kind', width: 130 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 100 },
  { title: '进度', dataIndex: 'progress', key: 'progress', width: 90 },
  { title: '目标数', dataIndex: 'targets', key: 'targets', width: 90 },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
  { title: '操作', key: 'action', width: 100 },
];

const operationColumns = [
  { title: '时间', dataIndex: 'timestamp', key: 'timestamp', width: 180 },
  { title: '类型', dataIndex: 'method', key: 'method', width: 100 },
  { title: '路径', dataIndex: 'path', key: 'path' },
  { title: '状态', dataIndex: 'status', key: 'status', width: 90 },
  { title: '内容', dataIndex: 'message', key: 'message' },
];

function formatTime(value?: number | string) {
  if (!value) return '-';
  const date = new Date(typeof value === 'number' ? value * 1000 : value);
  return date.toLocaleString('zh-CN', { hour12: false });
}

function installStepTitle(step: any) {
  if (step?.key === 'connect') return '连接服务器';
  return step?.title || step?.key || '安装步骤';
}

function showStepError(step: any) {
  stepErrorTitle.value = `${installStepTitle(step)} · 错误详情`;
  stepErrorDetail.value = stepDetail(step);
  stepErrorOpen.value = true;
}

function stepDetail(step: any) {
  const sections: string[] = [];
  if (step.error) sections.push(`错误信息：\n${step.error}`);
  if (step.warning) sections.push(`检查提示：\n${step.warning}`);
  if (step.version) sections.push(`版本：${step.version}`);
  if (step.output) sections.push(`执行输出：\n${step.output}`);
  return sections.join('\n\n') || '该步骤已执行完成，暂无更多详细信息。';
}

function installStepStatus(step: any) {
  if (step?.status === 'done') return '已完成';
  if (step?.status === 'failed') return '失败';
  if (step?.status === 'paused') return '已暂停';
  if (step?.status === 'running') {
    if (step.key === 'prepare_packages') {
      if (step.upload_progress?.status === 'uploading') return '上传中';
      if (step.download_progress?.status === 'downloading') return '下载中';
      return '准备中';
    }
    if (step.key === 'connect') return '连接服务器';
    if (step.key === 'source_upload') return '上传中';
    if (step.key === 'compile') return '正在编译';
    return '执行中';
  }
  if (step?.status === 'skipped') return '已跳过';
  return '等待中';
}

const detailModalTitle = computed(() => {
  if (!['install', 'gpu'].includes(detailKind.value) || !detailData.value) return detailTitle.value;
  const step = detailCurrentStep.value;
  const phase = step ? ` · ${installStepTitle(step)}` : detailData.value.status === 'done' ? ' · 已完成' : '';
  return `${detailTitle.value}${phase}`;
});

function packageComponentLabel(component?: string) {
  return ({ firmware: '固件', driver: '驱动', cann: 'CANN', cuda: 'CUDA' } as Record<string, string>)[component || ''] || component || '安装包';
}

function packageProgressEntries(step: any): any[] {
  const entries = step?.package_progress;
  if (entries && typeof entries === 'object' && Object.keys(entries).length) return Object.values(entries);
  if (step?.download_progress || step?.upload_progress) {
    return [{
      file: step.download_progress?.file || step.upload_progress?.file || '',
      component: step.download_progress?.component || step.upload_progress?.component,
      download_progress: step.download_progress,
      upload_progress: step.upload_progress,
    }];
  }
  return [];
}

function legacyAscendPackageProgress(logs: any): Record<string, any> {
  const entries: Record<string, any> = {};
  const lines = Array.isArray(logs) ? logs.map(String) : [];
  const start = lines.findIndex((line) => line.includes('开始执行：获取固件与驱动'));
  const end = lines.findIndex((line, index) => index > start && line.includes('开始执行：'));
  const relevant = start >= 0 ? lines.slice(start, end >= 0 ? end : undefined) : lines;
  const ensure = (file: string, component = '') => {
    const key = file || component;
    const inferred = component || (/firmware/i.test(file) ? 'firmware' : /driver/i.test(file) ? 'driver' : /cann/i.test(file) ? 'cann' : '');
    return entries[key] ||= { file, component: inferred };
  };
  for (const line of relevant) {
    let match = line.match(/本地(.+?)安装包已存在，无需下载：(.+)$/);
    if (match) {
      const entry = ensure(match[2] || '', match[1] || '');
      entry.download_progress = { file: match[2], component: match[1], status: 'done', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/(.+?)安装包下载完成：(.+)$/);
    if (match) {
      const entry = ensure(match[2] || '', match[1] || '');
      entry.download_progress = { file: match[2], component: match[1], status: 'done', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/下载本地(.+?)安装包：(.+?)（(\d+)%）/);
    if (match) {
      const entry = ensure(match[2] || '', match[1] || '');
      entry.download_progress = { file: match[2], component: match[1], status: 'downloading', percent: Number(match[3]), total: 0 };
      continue;
    }
    match = line.match(/文件已存在且 SHA-256 一致，跳过上传：(.+)$/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'skipped', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/安装包上传完成，SHA-256 校验一致：(.+)$/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'done', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/开始上传安装包文件：(.+?)（/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'uploading', percent: 0, total: 0 };
      continue;
    }
    match = line.match(/上传安装包文件：(.+?) .*?（(\d+)%）/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'uploading', percent: Number(match[2]), total: 0 };
    }
  }
  for (const entry of Object.values(entries)) {
    if (entry.upload_progress && !entry.download_progress) {
      entry.download_progress = { file: entry.file, component: entry.component, status: 'done', percent: 100, total: 0 };
    }
  }
  return entries;
}

const detailSteps = computed<any[]>(() => {
  let steps: any[] = (detailData.value?.steps ?? []).map((step: any) => ({ ...step }));
  const components = detailData.value?.components;
  const vendor = detailData.value?.vendor || detailData.value?.profile?.vendor;
  if (detailKind.value === 'gpu' && detailData.value?.kind === 'install' && vendor === 'ascend') {
    const fetchStep = steps.find((step) => step.key === 'fetch_packages');
    const installStep = steps.find((step) => step.key === 'install_driver');
    if (fetchStep) {
      const merged: Record<string, any> = {
        ...legacyAscendPackageProgress(detailData.value?.logs),
        ...(fetchStep.package_progress || {}),
        ...(installStep?.package_progress || {}),
      };
      const mergeSingle = (state: any, phase: string) => {
        if (!state?.file) return;
        const entry = merged[state.file] ||= { file: state.file, component: state.component || '' };
        entry[phase] = state;
      };
      for (const phase of ['download_progress', 'upload_progress']) {
        mergeSingle(fetchStep[phase], phase);
        mergeSingle(installStep?.[phase], phase);
        mergeSingle(detailData.value?.[phase], phase);
      }
      for (const entry of Object.values(merged)) {
        if (entry.upload_progress && !entry.download_progress) {
          entry.download_progress = {
            file: entry.upload_progress.file || entry.file || '',
            component: entry.component,
            status: 'done',
            percent: 100,
            downloaded: entry.upload_progress.uploaded ?? entry.upload_progress.total ?? 0,
            total: entry.upload_progress.total ?? 0,
          };
        }
      }
      if (Object.keys(merged).length) fetchStep.package_progress = merged;
      if (installStep) {
        delete installStep.download_progress;
        delete installStep.upload_progress;
        delete installStep.package_progress;
      }
    }
    return steps;
  }
  if (detailKind.value !== 'gpu' || detailData.value?.kind !== 'install' || vendor === 'ascend' || !Array.isArray(components) || !components.length) {
    return steps;
  }
  const selected = new Set(components);
  steps = steps.filter((step) => !['driver', 'cuda'].includes(step.key) || selected.has(step.key));
  let prepareStep = steps.find((step) => step.key === 'prepare_packages');
  if (!prepareStep) {
    const progress: Record<string, any> = {};
    for (const phase of ['download_progress', 'upload_progress']) {
      progress[phase] = steps.find((step) => ['driver', 'cuda'].includes(step.key) && step[phase])?.[phase]
        || detailData.value?.[phase];
    }
    const progressStates = [progress.download_progress?.status, progress.upload_progress?.status];
    const installStarted = steps.some((step) => selected.has(step.key) && ['running', 'done', 'failed', 'paused'].includes(step.status));
    const status = detailData.value?.status === 'done'
      ? 'done'
      : progressStates.some((state) => ['uploading', 'downloading'].includes(state))
        ? 'running'
        : progressStates.some((state) => ['done', 'skipped'].includes(state)) && installStarted
          ? 'done'
          : 'pending';
    prepareStep = { key: 'prepare_packages', title: '安装文件进度', status, ...progress };
    const insertAt = steps.findIndex((step) => step.key === 'connect') + 1;
    steps.splice(insertAt > 0 ? insertAt : 0, 0, prepareStep);
  }
  prepareStep.title = '安装文件进度';
  for (const phase of ['download_progress', 'upload_progress']) {
    if (!prepareStep[phase]) {
      prepareStep[phase] = steps.find((step) => ['driver', 'cuda'].includes(step.key) && step[phase])?.[phase]
        || detailData.value?.[phase];
    }
    for (const step of steps) {
      if (['driver', 'cuda'].includes(step.key)) delete step[phase];
    }
  }
  return steps.map((step) => {
    if (step.key !== 'verify') return step;
    const title = selected.size === 1 && selected.has('driver')
      ? '验证 NVIDIA 驱动并记录版本'
      : selected.size === 1 && selected.has('cuda')
        ? '验证 nvcc 并记录版本'
        : step.title;
    return { ...step, title };
  });
});

const detailCurrentStep = computed<any | null>(() => {
  const steps = detailSteps.value;
  return steps.find((step) => step.key === detailData.value?.current_step)
    || steps.find((step) => step.status === 'running')
    || steps.find((step) => step.status === 'failed')
    || null;
});

const detailCurrentStepTitle = computed(() => {
  if (detailCurrentStep.value) {
    const title = installStepTitle(detailCurrentStep.value);
    return detailCurrentStep.value.status === 'paused' ? `已暂停：${title}` : title;
  }
  if (detailData.value?.status === 'done') return '已完成';
  if (detailData.value?.status === 'failed') return '执行失败';
  return '等待开始';
});

const detailDoneCount = computed(() => detailSteps.value.filter((step) => step.status === 'done').length);
const showDetailSteps = computed(() => ['install', 'gpu'].includes(detailKind.value) && detailSteps.value.length > 0);

async function load() {
  loading.value = true;
  try {
    const [hostResult, runResult, installResult, gpuResult, collectResult, ipmiResult, taskResult, logResult] = await Promise.all([
      listStressHostsApi(),
      listStressRuntimeRunsApi(100),
      listStressInstallJobsApi(),
      listGpuJobsApi(),
      listOsCollectJobsApi(),
      listOsIpmiJobsApi(),
      listTasksApi({ limit: 100 }),
      listOperationLogsApi(500),
    ]);
    hosts.value = hostResult.hosts ?? [];
    runs.value = runResult.runs ?? [];
    installJobs.value = installResult.jobs ?? [];
    gpuJobs.value = gpuResult.jobs ?? [];
    collectJobs.value = collectResult.jobs ?? [];
    ipmiJobs.value = ipmiResult.jobs ?? [];
    platformTasks.value = taskResult ?? [];
    operationLogs.value = logResult.logs ?? [];
  } finally {
    loading.value = false;
  }
}

async function refreshActiveTab() {
  if (activeTab.value === 'logs') return;
  if (activeTab.value === 'platform') {
    platformTasks.value = (await listTasksApi({ limit: 100 })) ?? [];
    return;
  }
  if (activeTab.value === 'operations') {
    const result = await listOperationLogsApi(500);
    operationLogs.value = result.logs ?? [];
    return;
  }
  const [hostResult, runResult, installResult, gpuResult, collectResult, ipmiResult] = await Promise.all([
    listStressHostsApi(),
    listStressRuntimeRunsApi(100),
    listStressInstallJobsApi(),
    listGpuJobsApi(),
    listOsCollectJobsApi(),
    listOsIpmiJobsApi(),
  ]);
  hosts.value = hostResult.hosts ?? [];
  runs.value = runResult.runs ?? [];
  installJobs.value = installResult.jobs ?? [];
  gpuJobs.value = gpuResult.jobs ?? [];
  collectJobs.value = collectResult.jobs ?? [];
  ipmiJobs.value = ipmiResult.jobs ?? [];
}

async function showExecution(row: ExecutionRow) {
  detailTitle.value = row.name;
  detailKind.value = row.kind;
  detailId.value = row.id;
  detailOpen.value = true;
  detailLoading.value = true;
  detailData.value = { ...row, logs: row.logs };
  try {
    if (row.kind === 'run') {
      const run = await getStressRuntimeRunApi(row.id);
      detailData.value = { ...row, ...run, logs: run.logs ?? [] };
    } else if (row.kind === 'gpu') {
      const job = await getGpuJobApi(row.id);
      detailData.value = { ...row, ...job };
    } else if (row.kind === 'install') {
      const job = await getStressInstallJobApi(row.id);
      detailData.value = { ...row, ...job };
    } else if (row.kind === 'collect') {
      const response = await getOsCollectJobApi(row.id);
      detailData.value = { ...row, ...response.job };
    } else if (row.kind === 'ipmi') {
      const job = await getOsIpmiJobApi(row.id);
      detailData.value = { ...row, ...job };
    }
  } finally {
    detailLoading.value = false;
  }
}

async function showPlatformTask(task: TaskItem) {
  detailTitle.value = `平台任务 · ${task.id}`;
  detailKind.value = 'platform';
  detailId.value = task.id;
  detailOpen.value = true;
  detailLoading.value = true;
  try {
    detailData.value = await getTaskApi(task.id);
  } finally {
    detailLoading.value = false;
  }
}

async function refreshDetail() {
  if (!detailOpen.value || !detailId.value || detailLoading.value) return;
  try {
    if (detailKind.value === 'run') {
      const run = await getStressRuntimeRunApi(detailId.value);
      detailData.value = { ...detailData.value, ...run, logs: run.logs ?? [] };
    } else if (detailKind.value === 'gpu') {
      const job = await getGpuJobApi(detailId.value);
      detailData.value = { ...detailData.value, ...job };
    } else if (detailKind.value === 'install') {
      const job = await getStressInstallJobApi(detailId.value);
      detailData.value = { ...detailData.value, ...job };
    } else if (detailKind.value === 'platform') {
      detailData.value = await getTaskApi(detailId.value);
    } else if (detailKind.value === 'collect') {
      const response = await getOsCollectJobApi(detailId.value);
      detailData.value = { ...detailData.value, ...response.job };
    } else if (detailKind.value === 'ipmi') {
      const job = await getOsIpmiJobApi(detailId.value);
      detailData.value = { ...detailData.value, ...job };
    }
  } catch {
    /* 轮询失败保留上次内容 */
  }
}

async function stopRun(row: ExecutionRow) {
  await stopStressRuntimeRunApi(row.id);
  message.success('任务已停止');
  await load();
}

async function removeGpuJob(row: ExecutionRow) {
  await deleteGpuJobApi(row.id);
  message.success('任务已删除');
  await load();
}

watch(activeTab, () => {
  void refreshActiveTab().catch(() => undefined);
});
usePolling(refreshActiveTab, { interval: 3000, immediate: false });
usePolling(refreshDetail, { interval: 1000, enabled: detailOpen, immediate: false });
load();
</script>

<template>
  <Page title="任务和日志">
    <template #extra>
      <Button :loading="loading" @click="load">刷新</Button>
    </template>

    <Tabs v-model:active-key="activeTab">
      <Tabs.TabPane key="stress" tab="执行任务">
        <Card size="small" :title="`执行任务（${executionRows.length}）`">
          <Table :columns="executionColumns" :data-source="executionRows" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 20 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'status'">
                <Tag :color="statusMeta[record.status]?.color || 'default'">{{ statusMeta[record.status]?.label || record.status }}</Tag>
                <Progress v-if="['pending', 'running'].includes(record.status)" :percent="record.progress || 0" size="small" class="mt-1 w-24" />
              </template>
              <template v-else-if="column.dataIndex === 'error'">
                <span v-if="record.error" class="text-xs text-red-600">失败</span>
                <span v-else class="text-gray-400">-</span>
              </template>
              <template v-else-if="column.dataIndex === 'startedAt'">{{ formatTime(record.startedAt) }}</template>
              <template v-else-if="column.key === 'action'">
                <Space :size="4">
                  <Button size="small" type="link" @click="showExecution(record as ExecutionRow)">查看</Button>
                  <Button v-if="record.kind === 'run' && ['pending', 'running'].includes(record.status)" size="small" type="link" @click="stopRun(record as ExecutionRow)">停止</Button>
                  <Dropdown.Button v-if="record.kind === 'run' && ['done', 'stopped'].includes(record.status)" size="small" type="link" trigger="click" @click="exportStressRuntimeResultApi(record.id)">
                    导出结果
                    <template #overlay>
                      <Menu @click="({ key }) => exportStressRuntimeResultApi(record.id, key as ExportFormat)">
                        <Menu.Item v-for="item in exportFormats" :key="item.value">{{ item.label }}</Menu.Item>
                      </Menu>
                    </template>
                  </Dropdown.Button>
                  <Popconfirm v-if="record.kind === 'gpu'" title="确认删除该任务？" @confirm="removeGpuJob(record as ExecutionRow)"><Button danger size="small" type="link">删除</Button></Popconfirm>
                </Space>
              </template>
            </template>
          </Table>
        </Card>
      </Tabs.TabPane>

      <Tabs.TabPane key="platform" tab="平台任务">
        <Card size="small" :title="`平台任务（${platformTasks.length}）`">
          <Table :columns="platformColumns" :data-source="platformTasks" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 20 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'status'"><Tag :color="statusMeta[record.status]?.color || 'default'">{{ statusMeta[record.status]?.label || record.status }}</Tag></template>
              <template v-else-if="column.dataIndex === 'progress'">{{ record.progress ?? 0 }}%</template>
              <template v-else-if="column.dataIndex === 'targets'">{{ record.targets?.length ?? 0 }}</template>
              <template v-else-if="column.dataIndex === 'created_at'">{{ formatTime(record.created_at) }}</template>
              <template v-else-if="column.key === 'action'"><Button size="small" type="link" @click="showPlatformTask(record as TaskItem)">查看日志</Button></template>
            </template>
          </Table>
        </Card>
      </Tabs.TabPane>

      <Tabs.TabPane key="logs" tab="系统采集日志">
        <LogpullPage embedded />
      </Tabs.TabPane>

      <Tabs.TabPane key="operations" tab="操作日志">
        <Card size="small" :title="`操作审计（${operationLogs.length}）`">
          <Table :columns="operationColumns" :data-source="operationLogs" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 20 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'timestamp'">{{ formatTime(record.timestamp) }}</template>
              <template v-else-if="column.dataIndex === 'status'"><Tag :color="record.status >= 200 && record.status < 400 ? 'success' : 'error'">{{ record.status }}</Tag></template>
            </template>
          </Table>
        </Card>
      </Tabs.TabPane>
    </Tabs>

    <Modal v-model:open="detailOpen" :title="detailModalTitle" width="960px" :footer="null">
      <Spin :spinning="detailLoading">
        <GpuJobDetail v-if="detailKind === 'gpu'" :job="detailData" />
        <template v-else>
          <template v-if="Array.isArray(detailData?.logs)">
          <Card v-if="showDetailSteps" size="small" class="mb-3" :title="`${detailData.name || detailTitle} · 执行进度`">
            <div class="mb-3 flex flex-wrap items-center gap-3 text-xs text-gray-600 dark:text-gray-300">
              <span>当前步骤：<strong>{{ detailCurrentStepTitle }}</strong></span>
              <span>已执行 {{ detailDoneCount }}/{{ detailSteps.length }} 步</span>
              <Progress :percent="detailData.progress || 0" class="w-56" size="small" />
              <span>{{ detailData.progress || 0 }}%</span>
            </div>
            <Table row-key="key" size="small" :pagination="false" :data-source="detailSteps" :row-class-name="(record: any) => record.status === 'done' ? 'bg-green-50 dark:bg-green-950/30' : record.status === 'failed' ? 'bg-red-50 dark:bg-red-950/30' : record.status === 'paused' ? 'bg-orange-50 dark:bg-orange-950/30' : ''" :columns="[{ title: '安装步骤', dataIndex: 'title' }, { title: '状态', dataIndex: 'status' }, { title: '下载 / 上传进度', dataIndex: 'package_progress' }]">
              <template #bodyCell="{ column, record }">
                <template v-if="column.dataIndex === 'title'">
                  <span :class="record.status === 'done' ? 'font-medium text-green-700 dark:text-green-400' : record.status === 'failed' ? 'font-medium text-red-700 dark:text-red-400' : ''">{{ installStepTitle(record) }}</span>
                </template>
                <template v-else-if="column.dataIndex === 'status'">
                  <Tag :color="record.status === 'done' ? 'success' : record.status === 'failed' ? 'error' : record.status === 'paused' ? 'warning' : record.status === 'running' ? 'processing' : 'default'">{{ installStepStatus(record) }}</Tag>
                  <Button v-if="['done', 'failed', 'warning', 'skipped'].includes(record.status)" type="link" size="small" aria-label="查看详细信息" title="查看详细信息" @click="showStepError(record)">
                    <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                      <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0Z" />
                      <circle cx="12" cy="12" r="3" />
                    </svg>
                    详情
                  </Button>
                </template>
                <template v-else-if="column.dataIndex === 'package_progress'">
                  <div v-if="packageProgressEntries(record).length" class="min-w-48 space-y-2 text-xs">
                    <div v-for="entry in packageProgressEntries(record)" :key="entry.file" class="space-y-1 rounded border border-gray-100 p-2 dark:border-gray-700">
                      <div class="flex items-center gap-2">
                        <span class="shrink-0 font-medium text-gray-600 dark:text-gray-300">{{ packageComponentLabel(entry.component) }}</span>
                        <span class="truncate font-mono text-gray-400" :title="entry.file">{{ entry.file }}</span>
                      </div>
                      <div v-if="entry.download_progress" class="flex items-center gap-2">
                        <span class="shrink-0 text-blue-600">下载</span>
                        <Progress :percent="entry.download_progress.percent || 0" size="small" class="w-24" />
                        <span class="shrink-0">{{ entry.download_progress.percent || 0 }}%</span>
                      </div>
                      <div v-if="entry.upload_progress" class="flex items-center gap-2">
                        <span class="shrink-0 text-orange-600">{{ entry.upload_progress.status === 'skipped' ? '跳过' : '上传' }}</span>
                        <Progress :percent="entry.upload_progress.percent || 0" size="small" class="w-24" />
                        <span class="shrink-0">{{ entry.upload_progress.percent || 0 }}%</span>
                      </div>
                    </div>
                  </div>
                  <span v-else class="text-gray-400">-</span>
                </template>
              </template>
            </Table>
          </Card>
          <Card v-if="detailData.storage_report" size="small" class="mb-3" title="存储性能测试报告">
            <div class="grid grid-cols-2 gap-2 text-xs md:grid-cols-4">
              <div>设备型号：{{ detailData.storage_report.device.model }}</div>
              <div>序列号：{{ detailData.storage_report.device.serial }}</div>
              <div>文件系统：{{ detailData.storage_report.device.filesystem }}</div>
              <div>内核版本：{{ detailData.storage_report.device.kernel_version }}</div>
              <div>fio 版本：{{ detailData.storage_report.device.fio_version }}</div>
              <div>读写模式：{{ detailData.storage_report.parameters.rw }}</div>
              <div v-if="detailData.storage_report.parameters.bs">块大小：{{ detailData.storage_report.parameters.bs }}</div>
              <div v-if="detailData.storage_report.parameters.iodepth">iodepth：{{ detailData.storage_report.parameters.iodepth }}</div>
              <div v-if="detailData.storage_report.parameters.numjobs">numjobs：{{ detailData.storage_report.parameters.numjobs }}</div>
              <div>模式：{{ detailData.storage_report.parameters.direct_mode }}</div>
              <div>测试时长：{{ detailData.storage_report.parameters.duration_sec }} 秒</div>
              <div>预热时间：{{ detailData.storage_report.parameters.warmup_sec }} 秒</div>
              <div>带宽：{{ detailData.storage_report.results.bandwidth_mib_s }} MiB/s</div>
              <div>IOPS：{{ detailData.storage_report.results.iops }}</div>
              <div>读速度：{{ detailData.storage_report.results.read_bandwidth_mib_s ?? 0 }} MiB/s</div>
              <div>写速度：{{ detailData.storage_report.results.write_bandwidth_mib_s ?? 0 }} MiB/s</div>
              <div>读 IOPS：{{ detailData.storage_report.results.read_iops ?? 0 }}</div>
              <div>写 IOPS：{{ detailData.storage_report.results.write_iops ?? 0 }}</div>
              <div>读数据量：{{ detailData.storage_report.results.read_total_gib ?? 0 }} GiB</div>
              <div>写数据量：{{ detailData.storage_report.results.write_total_gib ?? 0 }} GiB</div>
              <div>读平均延迟：{{ detailData.storage_report.results.read_avg_latency_ms ?? 0 }} ms</div>
              <div>写平均延迟：{{ detailData.storage_report.results.write_avg_latency_ms ?? 0 }} ms</div>
              <div>读 P99：{{ detailData.storage_report.results.read_p99_latency_ms ?? 0 }} ms</div>
              <div>写 P99：{{ detailData.storage_report.results.write_p99_latency_ms ?? 0 }} ms</div>
              <div>平均延迟：{{ detailData.storage_report.results.avg_latency_ms }} ms</div>
              <div>P99 延迟：{{ detailData.storage_report.results.p99_latency_ms }} ms</div>
              <div>P99.9 延迟：{{ detailData.storage_report.results.p999_latency_ms }} ms</div>
              <div>错误数：{{ detailData.storage_report.results.errors }}</div>
              <div>CPU 使用率：{{ detailData.storage_report.results.cpu_percent }}%</div>
              <div>设备利用率：{{ detailData.storage_report.results.device_utilization_percent == null ? '未获取' : `${detailData.storage_report.results.device_utilization_percent}%` }}</div>
            </div>
            <div v-if="detailData.storage_report.as_ssd?.enabled" class="mt-3 border-t pt-3">
              <div class="mb-2 font-medium">测试项目汇总</div>
              <Table :data-source="detailData.storage_report.as_ssd.tests" row-key="name" size="small" :pagination="false" :scroll="{ x: 1800 }" :columns="[{ title: '测试项目', dataIndex: 'label' }, { title: '块大小', dataIndex: 'block_size' }, { title: 'BW/IOPS 配比', dataIndex: 'bssplit' }, { title: 'MB/s', dataIndex: 'bandwidth_mib_s' }, { title: 'IOPS', dataIndex: 'iops' }, { title: '平均延迟 (ms)', dataIndex: 'avg_latency_ms' }, { title: 'P99 (ms)', dataIndex: 'p99_latency_ms' }, { title: 'P99.9 (ms)', dataIndex: 'p999_latency_ms' }, { title: '错误数', dataIndex: 'errors' }, { title: 'CPU (%)', dataIndex: 'cpu_percent' }, { title: 'util (%)', dataIndex: 'device_utilization_percent' }, { title: 'BW 波动 (%)', dataIndex: 'bw_stability_percent' }, { title: 'IOPS 波动 (%)', dataIndex: 'iops_stability_percent' }, { title: '持续写 MB/s', dataIndex: 'sustained_bw_mib_s' }, { title: '说明', dataIndex: 'metrics_note' }]" />
              <div class="mt-2 text-xs text-gray-500">说明：顺序测试使用 1M 块大小时，IOPS 与 MiB/s 数值相同属于正常结果。</div>
            </div>
          </Card>
          <Card v-if="detailData.error" size="small" class="mb-3" title="任务结果">
            <div class="grid grid-cols-2 gap-2 text-xs">
              <div>状态：<strong class="text-red-600">{{ statusMeta[detailData.status]?.label || detailData.status || '-' }}</strong></div>
              <div>开始时间：{{ formatTime(detailData.startedAt || detailData.started_at) }}</div>
            </div>
            <div class="mt-2 whitespace-pre-wrap break-words rounded bg-red-50 p-2 text-xs text-red-600 dark:bg-red-950/30">{{ detailData.error }}</div>
          </Card>
          <div v-else class="mb-3 grid grid-cols-2 gap-2 rounded bg-gray-50 p-3 text-xs dark:bg-gray-900">
            <div>状态：<strong>{{ statusMeta[detailData.status]?.label || detailData.status || '-' }}</strong></div>
            <div>开始时间：{{ formatTime(detailData.startedAt || detailData.started_at) }}</div>
          </div>
          <Table v-if="detailKind === 'run' && detailData.steps?.length" class="mb-3" row-key="key" size="small" :pagination="false" :data-source="detailData.steps" :columns="[{ title: '测试菜单', dataIndex: 'label' }, { title: '状态', dataIndex: 'status' }, { title: '当前执行', dataIndex: 'current' }]">
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'status'">
                <Tag :color="record.status === 'done' ? 'success' : record.status === 'failed' ? 'error' : record.status === 'running' ? 'processing' : 'default'">{{ record.status === 'done' ? '已完成' : record.status === 'failed' ? '失败' : record.status === 'running' ? '执行中' : record.status === 'stopped' ? '已停止' : record.status === 'pending' ? '排队中' : '未完成' }}</Tag>
              </template>
              <span v-else-if="column.dataIndex === 'current'">{{ detailData.current_step === record.label ? '当前执行' : '' }}</span>
            </template>
          </Table>
          <div class="mb-2 font-medium">执行过程日志</div>
          <pre class="max-h-[65vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in detailData.logs" :key="index" class="block whitespace-pre-wrap">{{ line }}</span><span v-if="!detailData.logs.length" class="text-gray-500">暂无执行日志</span></pre>
          </template>
          <pre v-else class="max-h-[65vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]">{{ JSON.stringify(detailData, null, 2) }}</pre>
        </template>
      </Spin>
    </Modal>
    <Modal v-model:open="stepErrorOpen" :title="stepErrorTitle" width="800px" :footer="null">
      <pre class="max-h-[60vh] overflow-auto whitespace-pre-wrap break-words rounded bg-red-50 p-3 font-mono text-xs leading-5 text-red-600 dark:bg-red-950/30">{{ stepErrorDetail }}</pre>
    </Modal>
  </Page>
</template>
