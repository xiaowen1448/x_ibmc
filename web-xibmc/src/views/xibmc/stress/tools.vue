<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';

import {
  Alert,
  Button,
  Card,
  Checkbox,
  Collapse,
  Form,
  Input,
  InputNumber,
  Modal,
  Progress,
  Radio,
  Select,
  Switch,
  Table,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';

import {
  deleteStressToolApi,
  deleteStressToolPresetApi,
  getStressToolPresetsApi,
  listStressToolConfigsApi,
  listStressSourcesApi,
  listStressResultTemplatesApi,
  listStressHostsApi,
  listStressInstallJobsApi,
  listGpuProfilesApi,
  updateStressHostApi,
  saveStressToolApi,
  updateStressToolApi,
  type StressToolPreset,
  type StressSource,
  type StressHost,
  type StressKind,
  type StressInstallJob,
  type StressDiskOptions,
  type StressResultTemplate,
  type GpuProfile,
} from '#/api';

import { usePolling } from '#/composables/usePolling';

defineOptions({ name: 'XibmcStressTools' });
const emit = defineEmits<{ apply: [preset: StressToolPreset] }>();
const props = withDefaults(defineProps<{ hostId?: string; hostKinds?: StressKind[] }>(), {
  hostId: '',
  hostKinds: () => [],
});

interface ToolRow {
  id: string;
  builtin: boolean;
  name: string;
  kinds: string[];
  duration_min: number;
  percent: number;
  mem_mb: number;
  workers: number;
  cpu_method: string;
  gpu_index: number;
  system_types: string[];
  dependencies: string;
  hardware_types: string[];
  command: string;
  kind_commands: Record<string, string>;
  build_command: string;
  install_script: string;
  uninstall_script: string;
  install_timeout: number;
  uninstall_timeout: number;
  result_fields: string[];
  builtin_tool: string;
  source_id?: string;
  gpu_profile_id?: string;
  host_id?: string;
  disk_options?: StressDiskOptions;
  result_template_id?: string;
  sample_result?: Record<string, any>;
}

const rows = ref<ToolRow[]>([]);
const sources = ref<StressSource[]>([]);
const gpuProfiles = ref<GpuProfile[]>([]);
const resultTemplates = ref<StressResultTemplate[]>([]);
const hosts = ref<StressHost[]>([]);
const installJobs = ref<StressInstallJob[]>([]);
const selectedHostId = ref(props.hostId === 'local' ? '' : props.hostId);
const hostSelectionTouched = ref(Boolean(props.hostId && props.hostId !== 'local'));
const loading = ref(false);
const modalOpen = ref(false);
const saving = ref(false);
const editingId = ref('');
const installLogPre = ref<HTMLElement | null>(null);
const DEFAULT_DISK_OPTIONS: StressDiskOptions = {
  filename: '/root/xibmc-fio-disk.dat', size: '1G', rw: 'write', rwmixread: 70, bs: '1M',
  numjobs: 1, iodepth: 1, ioengine: 'sync', direct: true, warmup_sec: 0,
  verify: false, verify_fatal: true, continue_on_error: false, fsync: false, end_fsync: false,
  rate_iops: 0, rate_mib_s: 0, thinktime_us: 0, nice: 0, cpumask: '', numa_membind: '',
  clat_percentiles: false, repeat: 1, unlink: false, overwrite: false, sparse: false,
  fallocate: false, write_barrier: false, iodepth_batch: 0, iodepth_batch_complete: 0,
  randseed: 0, offset: '', area_unit: '', log_avg_msec: 1000, time_based: true, group_reporting: true,
  benchmark_mode: 'as_ssd', as_ssd_duration_sec: 180, as_ssd_size: '64M',
  as_ssd_tests: ['seq-read', 'seq-write', '4k-read', '4k-write', 'random-read', 'random-write'],
  as_ssd_test_configs: {
    'seq-read': { label: '顺序读取', bs: '1M', numjobs: 1, iodepth: 1, duration_sec: 30 },
    'seq-write': { label: '顺序写入', bs: '1M', numjobs: 1, iodepth: 1, duration_sec: 30 },
    '4k-read': { label: '4K 读取', bs: '4k', numjobs: 1, iodepth: 1, duration_sec: 30 },
    '4k-write': { label: '4K 写入', bs: '4k', numjobs: 1, iodepth: 1, duration_sec: 30 },
    'random-read': { label: '随机读取', bs: '4k', numjobs: 64, iodepth: 64, duration_sec: 30 },
    'random-write': { label: '随机写入', bs: '4k', numjobs: 64, iodepth: 64, duration_sec: 30 },
  },
  result_metrics: ['bandwidth', 'iops', 'access_time'],
};
const form = ref({
  name: '',
  description: '',
  kinds: [] as string[],
  durationMin: 10,
  percent: 99,
  memMb: 0,
  workers: 0,
  cpuMethod: 'all',
  gpuIndex: 0,
  systemTypes: [] as string[],
  dependencies: '',
  hardwareTypes: [] as string[],
  command: '{tool} -d {duration}',
  kindCommands: {} as Record<string, string>,
  buildCommand: '',
  installScript: '',
  uninstallScript: '',
  installTimeout: 1800,
  uninstallTimeout: 300,
  resultFields: '',
  builtinTool: '',
  sourceId: '',
  gpuProfileId: '',
  hostId: '',
  resultTemplateId: '',
  diskOptions: { ...DEFAULT_DISK_OPTIONS },
});

const systemOptions = [
  { label: 'Linux', value: 'linux' },
  { label: 'Windows', value: 'windows' },
  { label: 'openEuler', value: 'openeuler' },
  { label: 'Kylin', value: 'kylin' },
  { label: 'Ubuntu', value: 'ubuntu' },
  { label: 'CentOS', value: 'centos' },
  { label: 'Red Hat', value: 'redhat' },
];
const hardwareOptions = ['Kunpeng 920', 'CPU', 'Memory', 'NVIDIA H20-3e', 'NVIDIA L20', 'NVIDIA L40', 'Iluvatar MR-V100', 'Moore Threads MTT S3000', 'AMD'].map((value) => ({ label: value, value }));
const gpuSystemLabels: Record<string, string> = {
  ubuntu2204: 'Ubuntu 22.04',
  ubuntu2404: 'Ubuntu 24.04',
  rhel7: 'RHEL 7',
  rhel8: 'RHEL 8',
  rhel9: 'RHEL 9',
  rhel10: 'RHEL 10',
  openeuler2203sp3: 'openEuler 22.03 SP3',
  openeuler2203sp4: 'openEuler 22.03 SP4',
  openeuler2403: 'openEuler 24.03 LTS',
  'kylin-v10': 'Kylin V10 SP3',
  'kylin-v11': 'Kylin V11',
  generic: '通用 Linux',
};
const columns = [
  { title: '参数名称', dataIndex: 'name', key: 'name', width: '18%' },
  { title: '测试类型', dataIndex: 'kinds', key: 'kinds', width: '10%' },
  { title: '参数', dataIndex: 'parameters', key: 'parameters', width: '20%' },
  { title: '系统 / 依赖 / 硬件', dataIndex: 'environment', key: 'environment', width: '18%' },
  { title: '执行命令', dataIndex: 'command', key: 'command', width: '16%' },
  { title: '关联源码 / 主机', dataIndex: 'association', key: 'association', width: '10%' },
  { title: '结果模板', dataIndex: 'result_template', key: 'result_template', width: '10%' },
  { title: '操作', dataIndex: 'action', key: 'action', width: '8%' },
];
const isBuiltinEdit = computed(() => editingId.value.startsWith('preset:'));
const availableKinds = computed(() => {
  const source = sources.value.find((item) => item.id === form.value.sourceId);
  if (source?.kinds?.length) return source.kinds;
  return isBuiltinEdit.value ? form.value.kinds : [];
});
const selectedSource = computed(() => sources.value.find((item) => item.id === form.value.sourceId));
const isGpuBurnSource = computed(() => /gpu[-_]?burn/i.test(selectedSource.value?.name || ''));
const activeKinds = computed(() => form.value.kinds.length ? form.value.kinds : selectedSource.value?.kinds ?? []);
const showParameters = computed(() => Boolean(form.value.sourceId) || isBuiltinEdit.value);
const isCpuParameter = computed(() => activeKinds.value.some((kind) => ['cpu', 'x86cpu', 'armcpu'].includes(kind)));
const isMemoryParameter = computed(() => activeKinds.value.includes('memory'));
const isGpuParameter = computed(() => activeKinds.value.includes('gpu'));
const isStorageParameter = computed(() => activeKinds.value.includes('disk'));
const selectedGpuProfile = computed(() => gpuProfiles.value.find((item) => item.id === form.value.gpuProfileId));
const formSystemOptions = computed(() => {
  if (!selectedGpuProfile.value) return systemOptions;
  return selectedGpuProfile.value.systems.map((systemId) => ({ label: gpuSystemLabels[systemId] || systemId, value: systemId }));
});
const formHardwareOptions = computed(() => {
  if (!selectedGpuProfile.value) return hardwareOptions;
  return selectedGpuProfile.value.gpu_models.map((value) => ({ label: value, value }));
});
const selectedHost = computed(() => hosts.value.find((item) => item.id === selectedHostId.value));
const currentInstallJob = computed(() => installJobs.value.find((job) => job.host_id === selectedHostId.value && job.status === 'running'));
watch(
  () => currentInstallJob.value?.logs.length ?? 0,
  async () => {
    await nextTick();
    if (installLogPre.value) installLogPre.value.scrollTop = installLogPre.value.scrollHeight;
  },
);
watch(() => props.hostId, (value) => {
  selectedHostId.value = value === 'local' ? '' : value || '';
  hostSelectionTouched.value = Boolean(value && value !== 'local');
});

function parameterSummary(row: ToolRow) {
  const sample = row.sample_result && Object.keys(row.sample_result).length ? `实测：${JSON.stringify(row.sample_result)}` : '';
  const parts = row.kinds.map((kind) => {
    if (kind === 'disk') {
      const options = row.disk_options ?? {};
      return `${row.duration_min} 分钟 · ${options.size || '1G'} · ${options.rw || 'write'} · bs ${options.bs || '1M'} · jobs ${options.numjobs || 1} · depth ${options.iodepth || 1} · ${options.ioengine || 'sync'} · ${options.direct === false ? '缓存' : '直写'}`;
    }
    if (kind === 'memory') return `${row.duration_min} 分钟 · 占用 ${row.percent}%`;
    if (kind === 'gpu') return `${row.duration_min} 分钟 · GPU ${row.gpu_index || 'all'}`;
    return `${row.duration_min} 分钟 · ${row.percent}% · worker ${row.workers || 'auto'} · ${row.cpu_method}`;
  });
  return `${parts.join('；')} ${sample}`.trim();
}

function displayCommand(row: ToolRow) {
  return row.kinds.map((kind) => {
    if (kind === 'disk') {
      const options = row.disk_options ?? {};
      return `[disk] fio --name=stress --filename=${options.filename || '/root/xibmc-fio-disk.dat'} --size=${options.size || '1G'} --rw=${options.rw || 'write'} --bs=${options.bs || '1M'} --numjobs=${options.numjobs || 1} --iodepth=${options.iodepth || 1} --ioengine=${options.ioengine || 'sync'} --time_based --runtime=${row.duration_min * 60} --direct=${options.direct === false ? 0 : 1} --group_reporting`;
    }
    const template = row.kind_commands?.[kind] || row.command;
    const binary = row.builtin_tool || (kind === 'gpu' ? 'gpu_burn' : 'stress-ng');
    return `[${kind}] ${template
      .replaceAll('{tool}', binary)
      .replaceAll('{duration}', String(row.duration_min * 60))
      .replaceAll('{percent}', String(row.percent))
      .replaceAll('{workers}', String(row.workers || 'auto'))
      .replaceAll('{method}', row.cpu_method)
      .replaceAll('{gpu_index}', String(row.gpu_index || 'all'))}`;
  }).join('\n');
}

function displayInstallLog(line: string) {
  if (!line.includes('Unable to find a match: stress-ng')) return line;
  const prefix = line.match(/^\[[^\]]+\]\s*/)?.[0] ?? '';
  return `${prefix}系统仓库未提供 stress-ng，Python 备用引擎已就绪，继续尝试源码编译安装`;
}

async function refreshHosts() {
  const result = await listStressHostsApi();
  hosts.value = result.hosts ?? [];
  if (!hostSelectionTouched.value && !selectedHostId.value) {
    selectedHostId.value = hosts.value.find((item) => item.id !== 'local')?.id ?? '';
  }
}

async function refreshInstallJobs() {
  installJobs.value = (await listStressInstallJobsApi()).jobs ?? [];
}

async function load() {
  loading.value = true;
  try {
    const [presetResult, customResult, sourceResult, hostResult, installResult, gpuProfileResult, templateResult] = await Promise.all([getStressToolPresetsApi(), listStressToolConfigsApi(), listStressSourcesApi(), listStressHostsApi(), listStressInstallJobsApi(), listGpuProfilesApi(), listStressResultTemplatesApi()]);
    resultTemplates.value = templateResult.templates ?? [];
    const presetRows: ToolRow[] = (presetResult.presets ?? []).map((item) => ({
      id: `preset:${item.id}`, builtin: true, name: item.name, kinds: item.kinds,
      duration_min: item.duration_min, percent: item.percent, workers: item.workers ?? 0,
      mem_mb: 0,
      cpu_method: item.cpu_method ?? 'all', gpu_index: item.gpu_index ?? 0,
      system_types: item.system_types, dependencies: item.dependencies,
      hardware_types: item.hardware_types, command: item.command,
      kind_commands: {},
      build_command: '', install_script: '', uninstall_script: '', install_timeout: 1800,
      uninstall_timeout: 300, result_fields: item.result_fields, builtin_tool: item.tool,
      sample_result: item.sample_result,
      gpu_profile_id: '',
      disk_options: {},
      result_template_id: templateResult.templates?.find((template) => template.kind === templateKind(item.kinds[0] || ''))?.id ?? '',
    }));
    const customRows: ToolRow[] = (customResult.tools ?? []).map((item) => ({
      id: item.id, builtin: false, name: item.name, kinds: item.kinds,
      duration_min: item.duration_min, percent: item.percent, workers: item.workers,
      mem_mb: item.mem_mb ?? 0,
      cpu_method: item.cpu_method, gpu_index: item.gpu_index,
      system_types: item.system_types, dependencies: item.dependencies,
      hardware_types: item.hardware_types, command: item.command,
      kind_commands: item.kind_commands ?? {},
      build_command: item.build_command, result_fields: item.result_fields,
      install_script: item.install_script, uninstall_script: item.uninstall_script,
      install_timeout: item.install_timeout, uninstall_timeout: item.uninstall_timeout,
      builtin_tool: item.builtin_tool,
      source_id: item.source_id,
      gpu_profile_id: item.gpu_profile_id,
      host_id: item.host_id,
      disk_options: item.disk_options ?? {},
      result_template_id: item.result_template_id ?? '',
    }));
    rows.value = [...presetRows, ...customRows];
    sources.value = sourceResult.sources ?? [];
    gpuProfiles.value = gpuProfileResult.profiles ?? [];
    hosts.value = hostResult.hosts ?? [];
    installJobs.value = installResult.jobs ?? [];
    if (!hostSelectionTouched.value && !selectedHostId.value) {
      selectedHostId.value = hosts.value.find((item) => item.id !== 'local')?.id ?? '';
    }
  } finally {
    loading.value = false;
  }
}

function resetForm() {
  form.value = {
    name: '', description: '', kinds: [], durationMin: 10,
    percent: 99, memMb: 0, workers: 0, cpuMethod: 'all', gpuIndex: 0, systemTypes: [],
    dependencies: '', hardwareTypes: [], command: '{tool} -d {duration}',
    buildCommand: '', installScript: '', uninstallScript: '', installTimeout: 1800,
    uninstallTimeout: 300, resultFields: '', builtinTool: '', sourceId: '', gpuProfileId: '', kindCommands: {},
    hostId: '',
    resultTemplateId: '',
    diskOptions: { ...DEFAULT_DISK_OPTIONS },
  };
}

function openNew() {
  editingId.value = '';
  resetForm();
  modalOpen.value = true;
}

function edit(row: ToolRow) {
  editingId.value = row.id;
  form.value = {
    name: row.name,
    description: '',
    kinds: [...row.kinds],
    durationMin: row.duration_min,
    percent: row.percent,
    memMb: row.mem_mb ?? 0,
    workers: row.workers,
    cpuMethod: row.cpu_method,
    gpuIndex: row.gpu_index,
    systemTypes: [...row.system_types],
    dependencies: row.dependencies,
    hardwareTypes: [...row.hardware_types],
    command: row.command,
    kindCommands: { ...(row.kind_commands ?? {}) },
    buildCommand: row.build_command,
    installScript: row.install_script,
    uninstallScript: row.uninstall_script,
    installTimeout: row.install_timeout,
    uninstallTimeout: row.uninstall_timeout,
    resultFields: Array.isArray(row.result_fields) ? row.result_fields.join(',') : String(row.result_fields ?? ''),
    builtinTool: row.builtin_tool,
    sourceId: row.source_id ?? '',
    gpuProfileId: row.gpu_profile_id ?? '',
    hostId: row.host_id ?? '',
    resultTemplateId: row.result_template_id ?? '',
    diskOptions: { ...DEFAULT_DISK_OPTIONS, ...(row.disk_options ?? {}) },
  };
  if (form.value.hostId) selectHost(form.value.hostId);
  modalOpen.value = true;
}

function selectHost(hostId: string) {
  form.value.hostId = hostId;
}

function templateKind(kind: string) {
  return ['cpu', 'x86cpu', 'armcpu'].includes(kind) ? 'cpu' : kind;
}

function asSsdPerTestDuration() {
  const count = Math.max(1, form.value.diskOptions.as_ssd_tests?.length ?? 0);
  return Math.max(5, Math.floor((form.value.durationMin * 60) / count));
}

function asSsdCommand(key: string) {
  const config = form.value.diskOptions.as_ssd_test_configs?.[key];
  if (!config) return '';
  const rw = key.endsWith('write') ? (key.startsWith('random') ? 'randwrite' : 'write') : (key.startsWith('random') ? 'randread' : 'read');
  return `fio --name=${key} --rw=${rw} --bs=${config.bs} --numjobs=${config.numjobs} --iodepth=${config.iodepth} --runtime=${asSsdPerTestDuration()} --direct=${form.value.diskOptions.direct ? 1 : 0} --filename=${form.value.diskOptions.filename} --size=${form.value.diskOptions.as_ssd_size}`;
}

function selectSource(sourceId: string) {
  form.value.sourceId = sourceId;
  const source = sources.value.find((item) => item.id === sourceId);
  const allowed = source?.kinds ?? [];
  form.value.kinds = [...allowed];
  form.value.builtinTool = '';
  form.value.systemTypes = [...(source?.system_types ?? [])];
  form.value.dependencies = source?.dependencies ?? '';
  form.value.buildCommand = source?.build_command ?? '';
  form.value.resultFields = (source?.result_fields ?? []).join(',');
  form.value.kindCommands = { ...(source?.kind_commands ?? {}) };
  form.value.command = Object.values(form.value.kindCommands)[0] ?? '';
  form.value.gpuProfileId = '';
  form.value.hardwareTypes = [];
  form.value.resultTemplateId = resultTemplates.value.find((template) => template.kind === templateKind(allowed[0] || ''))?.id ?? '';
}

function selectGpuProfile(profileId: string) {
  form.value.gpuProfileId = profileId;
  const profile = selectedGpuProfile.value;
  if (!profile) return;
  form.value.kinds = [...(selectedSource.value?.kinds?.length ? selectedSource.value.kinds : ['gpu'])];
  form.value.systemTypes = [...profile.systems];
  form.value.hardwareTypes = [...profile.gpu_models];
}

async function save() {
  if (!form.value.name.trim()) {
    message.warning('请填写参数名称');
    return;
  }
  if (!form.value.builtinTool && !form.value.sourceId && !isBuiltinEdit.value) {
    message.warning('请选择关联源代码');
    return;
  }
  if (isGpuBurnSource.value && !form.value.gpuProfileId) {
    message.warning('请选择 NVIDIA 驱动 / CUDA 组合');
    return;
  }
  if (form.value.kinds.includes('disk') && form.value.diskOptions.benchmark_mode === 'as_ssd') {
    if (!form.value.diskOptions.as_ssd_tests?.length) return message.warning('请至少选择一个存储测试项目');
    if (!form.value.diskOptions.result_metrics?.length) return message.warning('请至少选择一个结果指标');
    if (form.value.durationMin * 60 < form.value.diskOptions.as_ssd_tests.length * 5) return message.warning('测试时长至少为勾选任务数 × 5 秒');
  }
  saving.value = true;
  try {
    const payload = {
      name: form.value.name,
      description: form.value.description,
      kinds: form.value.kinds,
      duration_min: form.value.durationMin,
      percent: form.value.percent,
      mem_mb: form.value.memMb,
      workers: form.value.workers,
      cpu_method: form.value.cpuMethod,
      gpu_index: form.value.gpuIndex,
      system_types: form.value.systemTypes,
      dependencies: form.value.dependencies,
      hardware_types: form.value.hardwareTypes,
      command: form.value.command,
      kind_commands: form.value.kindCommands,
      build_command: form.value.buildCommand,
      install_script: form.value.installScript,
      uninstall_script: form.value.uninstallScript,
      install_timeout: form.value.installTimeout,
      uninstall_timeout: form.value.uninstallTimeout,
      result_fields: form.value.resultFields,
      builtin_tool: form.value.builtinTool,
      source_id: form.value.sourceId,
      gpu_profile_id: isGpuBurnSource.value ? form.value.gpuProfileId : '',
      host_id: form.value.hostId,
      disk_options: form.value.diskOptions,
      result_template_id: form.value.resultTemplateId,
    };
    const result = editingId.value && !isBuiltinEdit.value
      ? await updateStressToolApi(editingId.value, payload)
      : await saveStressToolApi(payload);
    const savedTool = result.tool;
    if (form.value.hostId) {
      const host = hosts.value.find((item) => item.id === form.value.hostId);
      await updateStressHostApi(form.value.hostId, {
        name: host?.name ?? '',
        host: host?.host ?? '',
        port: host?.port ?? 22,
        transport: host?.transport ?? 'ssh',
        username: host?.username ?? '',
        os: host?.os ?? 'linux',
        system_type: host?.system_type ?? 'linux',
        distro: host?.distro ?? 'adaptive',
        note: host?.note ?? '',
        kinds: savedTool.kinds,
        duration_min: savedTool.duration_min,
        percent: savedTool.percent,
        workers: savedTool.workers,
        cpu_method: savedTool.cpu_method,
        gpu_index: savedTool.gpu_index,
        tool: savedTool.id,
        parameter_id: savedTool.id,
        disk_options: savedTool.disk_options,
        gpu_install_enabled: Boolean(savedTool.gpu_profile_id),
        gpu_profile_id: savedTool.gpu_profile_id || '',
      });
    }
    modalOpen.value = false;
    message.success('工具配置已保存，程序将自动调用');
    await load();
  } finally {
    saving.value = false;
  }
}

async function remove(row: ToolRow) {
  Modal.confirm({
    title: `删除测试参数 ${row.name}？`,
    onOk: async () => {
      if (row.builtin) await deleteStressToolPresetApi(row.id.replace(/^preset:/, ''));
      else await deleteStressToolApi(row.id);
      await load();
    },
  });
}

function apply(row: ToolRow) {
  emit('apply', {
    id: row.id,
    name: row.name,
    kinds: row.kinds as StressToolPreset['kinds'],
    tool: row.builtin ? row.builtin_tool : row.id,
    duration_min: row.duration_min,
    percent: row.percent,
    workers: row.workers,
    cpu_method: row.cpu_method,
    gpu_index: row.gpu_index,
    system_types: row.system_types,
    dependencies: row.dependencies,
    hardware_types: row.hardware_types,
    command: row.command,
    result_fields: row.result_fields,
    sample_result: row.sample_result ?? {},
    source_log: '',
    disk_options: row.disk_options,
    result_template_id: row.result_template_id,
    gpu_profile_id: row.gpu_profile_id,
  });
}

usePolling(refreshHosts, { interval: 5000 });
usePolling(refreshInstallJobs, { interval: 1000 });
onMounted(load);
</script>

<template>
  <div class="flex flex-col gap-4">
  <Card v-if="currentInstallJob" size="small" :title="`工具安装任务 · ${selectedHost?.name ?? currentInstallJob.host_id}`">
    <Progress :percent="currentInstallJob.progress" size="small" />
    <div class="mt-1 text-xs text-gray-500">任务 ID：{{ currentInstallJob.id }} · 详细日志请在“任务和日志”菜单查看。</div>
    <pre ref="installLogPre" class="mt-2 max-h-40 overflow-auto rounded bg-[#1e1e1e] p-2 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in currentInstallJob.logs.slice(-6)" :key="index" class="block whitespace-pre-wrap">{{ displayInstallLog(line) }}</span></pre>
  </Card>
  <Card size="small" title="测试参数">
    <template #extra>
      <Button type="primary" @click="openNew">新建测试参数</Button>
    </template>
    <Table :columns="columns" :data-source="rows" :loading="loading" :pagination="{ pageSize: 20 }" row-key="id" size="small" table-layout="fixed">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'name'">
          <div>{{ record.name }}</div>
          <Button size="small" type="link" @click="apply(record as ToolRow)">应用配置</Button>
        </template>
        <template v-if="column.dataIndex === 'kinds'">
          <Tag v-for="kind in record.kinds" :key="kind" color="blue">{{ kind.toUpperCase() }}</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'parameters'">
          <Tooltip :title="parameterSummary(record as ToolRow)">
            <div
              class="text-xs text-gray-500"
              style="display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden;"
            >
              {{ parameterSummary(record as ToolRow) }}
            </div>
          </Tooltip>
        </template>
        <template v-else-if="column.dataIndex === 'command'">
          <div class="font-mono text-xs text-gray-500" style="display: block; width: 100%; max-width: 100%; height: 24px; line-height: 20px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis;" :title="displayCommand(record as ToolRow)">{{ displayCommand(record as ToolRow) }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'environment'">
          <div class="whitespace-normal break-words text-xs">系统：{{ record.system_types.join('、') }}</div>
          <div class="whitespace-normal break-words text-xs">依赖：{{ record.dependencies || '-' }}</div>
          <div class="whitespace-normal break-words text-xs">硬件：{{ record.hardware_types.join('、') || '-' }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'association'">
          <div class="text-xs">源码：{{ sources.find((item) => item.id === record.source_id)?.name || '未关联' }}</div>
          <div v-if="record.gpu_profile_id" class="text-xs">GPU：{{ gpuProfiles.find((item) => item.id === record.gpu_profile_id)?.name || record.gpu_profile_id }}</div>
          <div class="text-xs">主机：{{ hosts.find((item) => item.id === record.host_id)?.name || '未关联' }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'result_template'">
          <Tag :color="record.result_template_id ? 'green' : 'default'">{{ resultTemplates.find((template) => template.id === record.result_template_id)?.name || '未关联' }}</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'action'">
          <Button size="small" type="link" @click="edit(record as ToolRow)">编辑</Button>
          <Button danger size="small" type="link" @click="remove(record as ToolRow)">删除</Button>
        </template>
      </template>
    </Table>

    <Modal v-model:open="modalOpen" :title="editingId ? (isBuiltinEdit ? '微调推荐测试参数' : '编辑测试参数') : '新建测试参数'" :confirm-loading="saving" width="860px" @ok="save">
      <Form layout="vertical">
        <div class="grid grid-cols-2 gap-3">
          <Form.Item label="参数名称"><Input v-model:value="form.name" /></Form.Item>
          <Form.Item label="关联源代码"><Select v-model:value="form.sourceId" :options="[{ label: '不关联源代码', value: '' }, ...sources.map((item) => ({ label: `${item.name}（${item.kinds.map((kind) => kind.toUpperCase()).join('/')}）`, value: item.id }))]" @change="(value: any) => selectSource(String(value || ''))" /></Form.Item>
          <Form.Item v-if="isGpuBurnSource" label="NVIDIA 驱动 / CUDA 组合" class="col-span-2">
            <Select
              v-model:value="form.gpuProfileId"
              :options="gpuProfiles.map((profile) => ({ label: profile.name, value: profile.id }))"
              placeholder="请选择 NVIDIA 驱动 / CUDA 组合"
              @change="(value: any) => selectGpuProfile(String(value || ''))"
            />
          </Form.Item>
          <Form.Item label="测试类型"><Select v-model:value="form.kinds" mode="multiple" :disabled="!availableKinds.length || Boolean(form.sourceId)" :options="availableKinds.map((value) => ({ label: value.toUpperCase(), value }))" placeholder="请先选择源代码" /></Form.Item>
          <Form.Item label="关联结果模板">
            <Select v-model:value="form.resultTemplateId" :options="resultTemplates.filter((template) => activeKinds.some((kind) => template.kind === templateKind(kind))).map((template) => ({ label: `${template.name}（${template.format.toUpperCase()}）`, value: template.id }))" placeholder="选择导出结果模板" />
          </Form.Item>
          <Form.Item label="适配系统"><Select v-model:value="form.systemTypes" mode="multiple" :disabled="Boolean(form.sourceId)" :options="formSystemOptions" /></Form.Item>
          <Form.Item v-if="showParameters" label="测试时长（分钟）"><InputNumber v-model:value="form.durationMin" :min="1" :max="10080" class="!w-full" /></Form.Item>
          <Form.Item v-if="showParameters && (isCpuParameter || isMemoryParameter || isGpuParameter)" label="目标占用（%）"><InputNumber v-model:value="form.percent" :min="1" :max="99" class="!w-full" /></Form.Item>
          <Form.Item v-if="showParameters && isCpuParameter" label="CPU worker（0=自动）"><InputNumber v-model:value="form.workers" :min="0" :max="1024" class="!w-full" /></Form.Item>
          <Form.Item v-if="showParameters && isCpuParameter" label="CPU 负载方式"><Select v-model:value="form.cpuMethod" :options="['all', 'int32', 'int64', 'float', 'matrix'].map((value) => ({ label: value, value }))" /></Form.Item>
          <Form.Item v-if="showParameters && isGpuParameter" label="GPU 序号（0=全部）"><InputNumber v-model:value="form.gpuIndex" :min="0" :max="64" class="!w-full" /></Form.Item>
          <Form.Item v-if="showParameters && isMemoryParameter" label="内存大小（MB，0=按比例）"><InputNumber v-model:value="form.memMb" :min="0" :max="1048576" class="!w-full" /></Form.Item>
          <Form.Item v-if="showParameters && (isCpuParameter || isMemoryParameter || isGpuParameter)" label="硬件种类"><Select v-model:value="form.hardwareTypes" mode="multiple" :disabled="isGpuBurnSource && Boolean(form.gpuProfileId)" :options="formHardwareOptions" /></Form.Item>
        </div>
        <Card v-if="showParameters && isStorageParameter" class="mb-3" size="small" title="存储测试套件">
          <Form.Item label="测试项目">
            <Checkbox.Group v-model:value="form.diskOptions.as_ssd_tests" class="block w-full max-w-full space-y-2">
              <div v-for="(config, key) in form.diskOptions.as_ssd_test_configs" :key="key" class="w-full min-w-0 max-w-full">
                <Checkbox :value="key">{{ config.label }}</Checkbox>
                <div class="mt-1 block max-h-24 w-full max-w-full overflow-auto whitespace-pre-wrap break-all rounded bg-gray-50 p-2 font-mono text-xs dark:bg-gray-900" :title="asSsdCommand(key)">{{ asSsdCommand(key) }}</div>
              </div>
            </Checkbox.Group>
          </Form.Item>
          <Form.Item label="结果指标（点击按钮勾选）">
            <Checkbox.Group v-model:value="form.diskOptions.result_metrics" :options="[
              { label: 'MB/s 读写速度', value: 'bandwidth' },
              { label: 'IOPS', value: 'iops' },
              { label: '访问时间 / 延迟', value: 'access_time' },
            ]" />
          </Form.Item>
          <Collapse ghost>
            <Collapse.Panel key="defaults" header="默认参数（通常无需修改）">
              <div class="grid grid-cols-2 gap-3">
                <Form.Item label="测试文件路径"><Input v-model:value="form.diskOptions.filename" placeholder="/root/xibmc-fio-disk.dat" /></Form.Item>
                <Form.Item label="测试文件大小"><Input v-model:value="form.diskOptions.as_ssd_size" placeholder="64M" /></Form.Item>
                <Form.Item label="直写磁盘"><Radio.Group v-model:value="form.diskOptions.direct"><Radio :value="true">是</Radio><Radio :value="false">否</Radio></Radio.Group></Form.Item>
              </div>
            </Collapse.Panel>
          </Collapse>
        </Card>
        <Card v-if="false" class="mb-3" size="small" title="存储测试参数">
          <Form.Item label="测试套件">
            <Select v-model:value="form.diskOptions.benchmark_mode" :options="[{ label: '自定义 fio 参数', value: 'custom' }, { label: 'AS SSD Benchmark 全功能套件', value: 'as_ssd' }]" />
          </Form.Item>
          <Card v-if="form.diskOptions.benchmark_mode === 'as_ssd'" size="small" class="mb-3" title="AS SSD Benchmark 参数">
            <div class="grid grid-cols-2 gap-3">
              <Form.Item label="每项测试时长（秒）"><InputNumber v-model:value="form.diskOptions.as_ssd_duration_sec" :min="5" :max="3600" class="!w-full" /></Form.Item>
              <Form.Item label="测试文件大小"><Input v-model:value="form.diskOptions.as_ssd_size" placeholder="64M" /></Form.Item>
            </div>
            <Alert type="info" show-icon message="自动执行顺序读写、4K-64 随机读写、4K QD1 随机读写，并计算访问时间、IOPS 与 MB/s。" />
          </Card>
          <div v-if="form.diskOptions.benchmark_mode !== 'as_ssd'" class="grid grid-cols-2 gap-3">
            <Form.Item label="测试文件路径"><Input v-model:value="form.diskOptions.filename" placeholder="/root/xibmc-fio-disk.dat" /></Form.Item>
            <Form.Item label="测试文件大小"><Input v-model:value="form.diskOptions.size" placeholder="1G" /></Form.Item>
            <Form.Item label="读写模式"><Select v-model:value="form.diskOptions.rw" :options="['write', 'read', 'randwrite', 'randread', 'readwrite', 'randrw'].map((value) => ({ label: value, value }))" /></Form.Item>
            <Form.Item label="块大小"><Input v-model:value="form.diskOptions.bs" placeholder="1M" /></Form.Item>
            <Form.Item label="并发任务数"><InputNumber v-model:value="form.diskOptions.numjobs" :min="1" :max="256" class="!w-full" /></Form.Item>
            <Form.Item label="IO 深度"><InputNumber v-model:value="form.diskOptions.iodepth" :min="1" :max="1024" class="!w-full" /></Form.Item>
            <Form.Item label="IO 引擎"><Select v-model:value="form.diskOptions.ioengine" :options="['sync', 'libaio', 'io_uring', 'psync'].map((value) => ({ label: value, value }))" /></Form.Item>
            <Form.Item label="直写磁盘（绕过缓存）"><Radio.Group v-model:value="form.diskOptions.direct"><Radio :value="true">是</Radio><Radio :value="false">否</Radio></Radio.Group></Form.Item>
          </div>
          <div v-if="form.diskOptions.benchmark_mode !== 'as_ssd'" class="mt-3 grid grid-cols-2 gap-3 border-t pt-3">
            <Form.Item label="预热时间（秒）"><InputNumber v-model:value="form.diskOptions.warmup_sec" :min="0" :max="3600" class="!w-full" /></Form.Item>
            <Form.Item v-if="['readwrite', 'randrw', 'trimwrite'].includes(form.diskOptions.rw || '')" label="读混合比例（%）"><InputNumber v-model:value="form.diskOptions.rwmixread" :min="0" :max="100" class="!w-full" /></Form.Item>
            <Form.Item label="IOPS 限速（0=不限）"><InputNumber v-model:value="form.diskOptions.rate_iops" :min="0" :max="10000000" class="!w-full" /></Form.Item>
            <Form.Item label="日志采样间隔（毫秒）"><InputNumber v-model:value="form.diskOptions.log_avg_msec" :min="0" :max="60000" class="!w-full" /></Form.Item>
            <Form.Item label="数据校验"><Switch v-model:checked="form.diskOptions.verify" /></Form.Item>
            <Form.Item label="校验失败立即停止"><Switch v-model:checked="form.diskOptions.verify_fatal" /></Form.Item>
            <Form.Item label="出错后继续测试"><Switch v-model:checked="form.diskOptions.continue_on_error" /></Form.Item>
            <Form.Item label="每次写入 fsync"><Switch v-model:checked="form.diskOptions.fsync" /></Form.Item>
            <Form.Item label="结束前 fsync"><Switch v-model:checked="form.diskOptions.end_fsync" /></Form.Item>
            <Form.Item label="按时间运行"><Switch v-model:checked="form.diskOptions.time_based" /></Form.Item>
            <Form.Item label="汇总多个任务"><Switch v-model:checked="form.diskOptions.group_reporting" /></Form.Item>
          </div>
          <div v-if="form.diskOptions.benchmark_mode !== 'as_ssd'" class="mt-3 grid grid-cols-2 gap-3 border-t pt-3">
            <div class="col-span-2 text-sm font-medium">企业级高级参数</div>
            <Form.Item label="带宽限速（MiB/s，0=不限）"><InputNumber v-model:value="form.diskOptions.rate_mib_s" :min="0" :max="1000000" class="!w-full" /></Form.Item>
            <Form.Item label="请求间隔（微秒）"><InputNumber v-model:value="form.diskOptions.thinktime_us" :min="0" :max="10000000" class="!w-full" /></Form.Item>
            <Form.Item label="进程优先级（nice）"><InputNumber v-model:value="form.diskOptions.nice" :min="-20" :max="19" class="!w-full" /></Form.Item>
            <Form.Item label="CPU 绑定掩码"><Input v-model:value="form.diskOptions.cpumask" placeholder="例如 0-3 或 2,4" /></Form.Item>
            <Form.Item label="NUMA 节点绑定"><Input v-model:value="form.diskOptions.numa_membind" placeholder="例如 0 或 0,1" /></Form.Item>
            <Form.Item label="重复执行次数"><InputNumber v-model:value="form.diskOptions.repeat" :min="1" :max="100" class="!w-full" /></Form.Item>
            <Form.Item label="iodepth batch"><InputNumber v-model:value="form.diskOptions.iodepth_batch" :min="0" :max="1024" class="!w-full" /></Form.Item>
            <Form.Item label="iodepth batch complete"><InputNumber v-model:value="form.diskOptions.iodepth_batch_complete" :min="0" :max="1024" class="!w-full" /></Form.Item>
            <Form.Item label="随机种子"><InputNumber v-model:value="form.diskOptions.randseed" :min="0" :max="2147483647" class="!w-full" /></Form.Item>
            <Form.Item label="起始偏移"><Input v-model:value="form.diskOptions.offset" placeholder="例如 1G" /></Form.Item>
            <Form.Item label="区域单位"><Input v-model:value="form.diskOptions.area_unit" placeholder="例如 4k" /></Form.Item>
            <Form.Item label="延迟百分位输出"><Switch v-model:checked="form.diskOptions.clat_percentiles" /></Form.Item>
            <Form.Item label="完成后删除测试文件"><Switch v-model:checked="form.diskOptions.unlink" /></Form.Item>
            <Form.Item label="覆盖已有文件"><Switch v-model:checked="form.diskOptions.overwrite" /></Form.Item>
            <Form.Item label="稀疏文件"><Switch v-model:checked="form.diskOptions.sparse" /></Form.Item>
            <Form.Item label="预分配空间"><Switch v-model:checked="form.diskOptions.fallocate" /></Form.Item>
            <Form.Item label="写屏障"><Switch v-model:checked="form.diskOptions.write_barrier" /></Form.Item>
          </div>
        </Card>
        <Card class="mb-3" size="small" title="关联测试主机">
          <Form.Item label="选择测试主机">
            <Select v-model:value="form.hostId" :options="[{ label: '不关联测试主机', value: '' }, ...hosts.filter((item) => item.id !== 'local').map((item) => ({ label: item.name, value: item.id }))]" @change="(value: any) => selectHost(String(value || ''))" />
          </Form.Item>
        </Card>
        <Form.Item label="依赖环境"><Input v-model:value="form.dependencies" :disabled="Boolean(form.sourceId)" placeholder="根据源代码自动计算" /></Form.Item>
        <Form.Item label="执行命令"><Input v-model:value="form.command" :disabled="Boolean(form.sourceId)" placeholder="根据源代码自动计算" /></Form.Item>
        <Form.Item v-if="form.sourceId" label="分类型执行命令">
          <pre class="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-gray-50 p-2 text-xs dark:bg-gray-900"><span v-for="(command, kind) in form.kindCommands" :key="kind" class="block">[{{ kind }}] {{ command }}</span></pre>
        </Form.Item>
        <Form.Item label="编译命令"><Input v-model:value="form.buildCommand" :disabled="Boolean(form.sourceId)" placeholder="根据源代码自动计算" /></Form.Item>
        <Form.Item label="结果字段"><Input v-model:value="form.resultFields" :disabled="Boolean(form.sourceId)" placeholder="根据源代码自动计算" /></Form.Item>
      </Form>
    </Modal>

  </Card>
  </div>
</template>
