<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';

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
  listDomesticGpuProfilesApi,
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
  type DomesticGpuProfile,
} from '#/api';

import { usePolling } from '#/composables/usePolling';
import ToolAction from '../shared/ToolAction.vue';

defineOptions({ name: 'XibmcStressTools' });
const router = useRouter();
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
  cpu_duration_min?: number;
  memory_duration_min?: number;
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
  source_ids?: string[];
  gpu_profile_id?: string;
  host_id?: string;
  disk_options?: StressDiskOptions;
  result_template_id?: string;
  result_template_ids?: string[];
  sample_result?: Record<string, any>;
}

const rows = ref<ToolRow[]>([]);
const sources = ref<StressSource[]>([]);
const gpuProfiles = ref<(GpuProfile | DomesticGpuProfile)[]>([]);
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
  filename: '/root/xibmc-fio-disk.dat', size: '8G', rw: 'write', rwmixread: 70, bs: '1M',
  numjobs: 1, iodepth: 1, ioengine: 'libaio', direct: true, warmup_sec: 30,
  verify: false, verify_fatal: true, continue_on_error: false, fsync: false, end_fsync: false,
  rate_iops: 0, rate_mib_s: 0, thinktime_us: 0, nice: 0, cpumask: '', numa_membind: '',
  clat_percentiles: false, repeat: 1, unlink: false, overwrite: false, sparse: false,
  fallocate: false, write_barrier: false, iodepth_batch: 0, iodepth_batch_complete: 0,
  randseed: 0, offset: '', area_unit: '', log_avg_msec: 1000, time_based: true, group_reporting: true,
  benchmark_mode: 'as_ssd', as_ssd_duration_sec: 600, as_ssd_size: '8G',
  as_ssd_tests: ['seq-read', 'seq-write', 'random-read', 'random-write', 'mixed-70', 'combined', 'sustained-write'],
  iodepth_scan_values: [1, 32, 128], numjobs_scan_values: [1, 4, 8],
  as_ssd_test_configs: {
    'seq-read': { label: '顺序读取', bs: '1M', numjobs: 1, iodepth: 32, duration_sec: 600 },
    'seq-write': { label: '顺序写入', bs: '1M', numjobs: 1, iodepth: 32, duration_sec: 600 },
    '4k-read': { label: '4K 随机读取 QD1', bs: '4k', numjobs: 1, iodepth: 1, duration_sec: 300 },
    '4k-write': { label: '4K 随机写入 QD1', bs: '4k', numjobs: 1, iodepth: 1, duration_sec: 300 },
    'random-read': { label: '4K 随机读取', bs: '4k', numjobs: 4, iodepth: 32, duration_sec: 300 },
    'random-write': { label: '4K 随机写入', bs: '4k', numjobs: 4, iodepth: 32, duration_sec: 300 },
    'mixed-70': { label: '4K 混合随机读写 70/30', bs: '4k', numjobs: 4, iodepth: 32, rwmixread: 70, duration_sec: 300 },
    'mixed-50': { label: '4K 混合随机读写 50/50', bs: '4k', numjobs: 4, iodepth: 32, rwmixread: 50, duration_sec: 300 },
    'mixed-30': { label: '4K 混合随机读写 30/70', bs: '4k', numjobs: 4, iodepth: 32, rwmixread: 30, duration_sec: 300 },
    combined: { label: '综合混合负载', bs: '4k', bssplit: '4k/70:1M/30', numjobs: 4, iodepth: 32, rwmixread: 70, duration_sec: 300 },
    'qd-read': { label: '4K 随机读队列深度扫描', bs: '4k', numjobs: 1, iodepth: 32, duration_sec: 300 },
    'qd-write': { label: '4K 随机写队列深度扫描', bs: '4k', numjobs: 1, iodepth: 32, duration_sec: 300 },
    'jobs-read': { label: '4K 随机读并发数扫描', bs: '4k', numjobs: 4, iodepth: 32, duration_sec: 300 },
    'jobs-write': { label: '4K 随机写并发数扫描', bs: '4k', numjobs: 4, iodepth: 32, duration_sec: 300 },
    'sustained-write': { label: '持续写入（SLC Cache 耗尽后）', bs: '1M', numjobs: 1, iodepth: 32, duration_sec: 900 },
    stability: { label: '长时间混合负载稳定性', bs: '4k', numjobs: 4, iodepth: 32, rwmixread: 70, duration_sec: 3600 },
  },
  result_metrics: ['bandwidth', 'iops', 'access_time', 'p99_latency', 'p999_latency', 'errors', 'cpu_utilization', 'device_utilization', 'stability'],
};

const STORAGE_MAIN_TEST_KEYS = ['seq-read', 'seq-write', 'random-read', 'random-write', 'mixed-70', 'combined', 'sustained-write', 'stability'];
const STORAGE_VISIBLE_TEST_KEYS = [...STORAGE_MAIN_TEST_KEYS];

function mergeDiskOptions(options?: StressDiskOptions): StressDiskOptions {
  const aliases: Record<string, string> = { '4k-read': 'random-read', '4k-write': 'random-write' };
  const selectedTests = options?.as_ssd_tests ?? DEFAULT_DISK_OPTIONS.as_ssd_tests ?? [];
  const tests = [...new Set(selectedTests.map((key) => aliases[key] || key))].filter((key) => STORAGE_VISIBLE_TEST_KEYS.includes(key));
  return {
    ...DEFAULT_DISK_OPTIONS,
    ...(options ?? {}),
    as_ssd_tests: tests,
    as_ssd_test_configs: {
      ...DEFAULT_DISK_OPTIONS.as_ssd_test_configs,
      ...(options?.as_ssd_test_configs ?? {}),
    },
  };
}
const form = ref({
  name: '',
  description: '',
  kinds: [] as string[],
  durationMin: 10,
  cpuDurationMin: 10,
  memoryDurationMin: 10,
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
  sourceIds: [] as string[],
  gpuProfileId: '',
  hostId: '',
  resultTemplateId: '',
  resultTemplateIds: [] as string[],
  diskOptions: mergeDiskOptions(),
});

const storageSuiteJobCount = computed(() => {
  const tests = form.value.diskOptions.as_ssd_tests ?? [];
  return tests.length;
});

const storageSuiteDurationMin = computed(() => {
  const tests = form.value.diskOptions.as_ssd_tests ?? [];
  const seconds = tests.reduce((total, key) => {
    const config = form.value.diskOptions.as_ssd_test_configs?.[key];
    const duration = Math.max(300, config?.duration_sec ?? form.value.diskOptions.as_ssd_duration_sec ?? 600);
    return total + duration;
  }, 0);
  return Math.max(5, Math.ceil(seconds / 60));
});

const storageTestColumns = [
  { title: '测试项目', dataIndex: 'label', key: 'label', width: '30%' },
  { title: '块大小', dataIndex: 'bs', key: 'bs', width: '12%' },
  { title: '并发数', dataIndex: 'numjobs', key: 'numjobs', width: '20%' },
  { title: 'IO 深度', dataIndex: 'iodepth', key: 'iodepth', width: '20%' },
  { title: '时长（秒）', dataIndex: 'duration_sec', key: 'duration_sec', width: '18%' },
];

const storageTestRows = computed(() => {
  return (form.value.diskOptions.as_ssd_tests ?? []).map((key) => {
    const config = form.value.diskOptions.as_ssd_test_configs?.[key];
    return {
      key,
      label: config?.label || key,
      config,
    };
  });
});

const storageTestOptions = computed(() => {
  const configs = form.value.diskOptions.as_ssd_test_configs ?? {};
  return STORAGE_MAIN_TEST_KEYS.filter((key) => configs[key]).map((key) => ({ label: configs[key]?.label || key, value: key }));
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
  { title: '关联测试工具 / 主机', dataIndex: 'association', key: 'association', width: '10%' },
  { title: '结果模板', dataIndex: 'result_template', key: 'result_template', width: '10%' },
  { title: '操作', dataIndex: 'action', key: 'action', width: '8%' },
];
const isBuiltinEdit = computed(() => editingId.value.startsWith('preset:'));
const availableKinds = computed(() => {
  const kinds = selectedSources.value.flatMap((source) => source.kinds ?? []);
  if (kinds.length) return [...new Set(kinds)];
  return isBuiltinEdit.value ? form.value.kinds : [];
});
const selectedSources = computed(() => sources.value.filter((item) => form.value.sourceIds.includes(item.id)));
const isGpuBurnSource = computed(() => selectedSources.value.some((source) => /gpu[-_]?burn/i.test(source.name)));
const activeKinds = computed(() => [...new Set([
  ...selectedSources.value.flatMap((source) => source.kinds ?? []),
  ...form.value.kinds,
  ...(isGpuBurnSource.value ? ['nvidia_gpu'] : []),
])]);
const showParameters = computed(() => Boolean(form.value.sourceIds.length) || isBuiltinEdit.value);
const isCpuParameter = computed(() => activeKinds.value.some((kind) => ['cpu', 'x86cpu', 'armcpu'].includes(kind)));
const isMemoryParameter = computed(() => activeKinds.value.includes('memory'));
const isGpuParameter = computed(() => activeKinds.value.some((kind) => ['gpu', 'nvidia_gpu', 'ascend_gpu'].includes(kind)) || isGpuBurnSource.value);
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
const currentInstallJob = computed(() => installJobs.value.find((job) => job.host_id === selectedHostId.value));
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
      if (options.benchmark_mode === 'as_ssd') {
        return `${row.duration_min} 分钟 · ${options.as_ssd_tests?.length ?? 0} 项存储套件 · ${options.as_ssd_size || '8G'} · ${options.ioengine || 'libaio'} · ${options.direct === false ? '缓存' : '直写'}`;
      }
      return `${row.duration_min} 分钟 · ${options.size || '1G'} · ${options.rw || 'write'} · bs ${options.bs || '1M'} · jobs ${options.numjobs || 1} · depth ${options.iodepth || 1} · ${options.ioengine || 'sync'} · ${options.direct === false ? '缓存' : '直写'}`;
    }
    if (kind === 'memory') return `${row.duration_min} 分钟 · 占用 ${row.percent}%`;
    if (['gpu', 'nvidia_gpu', 'ascend_gpu'].includes(kind)) return `${row.duration_min} 分钟 · ${kindLabel(kind)} ${row.gpu_index || 'all'}`;
    return `${row.duration_min} 分钟 · ${row.percent}% · worker ${row.workers || 'auto'} · ${row.cpu_method}`;
  });
  return `${parts.join('；')} ${sample}`.trim();
}

function displayCommand(row: ToolRow) {
  return row.kinds.map((kind) => {
    if (kind === 'disk') {
      const options = row.disk_options ?? {};
      if (options.benchmark_mode === 'as_ssd') {
        return `[disk] fio 企业级存储套件（${(options.as_ssd_tests ?? []).join(', ')}；file=${options.as_ssd_size || '8G'}；warmup=${options.warmup_sec ?? 30}s）`;
      }
      return `[disk] fio --name=stress --filename=${options.filename || '/root/xibmc-fio-disk.dat'} --size=${options.size || '1G'} --rw=${options.rw || 'write'} --bs=${options.bs || '1M'} --numjobs=${options.numjobs || 1} --iodepth=${options.iodepth || 1} --ioengine=${options.ioengine || 'sync'} --time_based --runtime=${row.duration_min * 60} --direct=${options.direct === false ? 0 : 1} --group_reporting`;
    }
    const template = row.kind_commands?.[kind] || row.command;
    const binary = row.builtin_tool || (['gpu', 'nvidia_gpu', 'ascend_gpu'].includes(kind) ? 'gpu_burn' : 'stress-ng');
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
    const [presetResult, customResult, sourceResult, hostResult, installResult, gpuProfileResult, ascendResult, templateResult] = await Promise.all([getStressToolPresetsApi(), listStressToolConfigsApi(), listStressSourcesApi(), listStressHostsApi(), listStressInstallJobsApi(), listGpuProfilesApi(), listDomesticGpuProfilesApi(), listStressResultTemplatesApi()]);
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
      source_ids: item.source_ids,
      gpu_profile_id: item.gpu_profile_id,
      host_id: item.host_id,
      disk_options: item.disk_options ?? {},
      result_template_id: item.result_template_id ?? '',
    }));
    rows.value = [...presetRows, ...customRows];
    sources.value = sourceResult.sources ?? [];
    gpuProfiles.value = [...(gpuProfileResult.profiles ?? []), ...(ascendResult.profiles ?? [])];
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
    cpuDurationMin: 10, memoryDurationMin: 10,
    percent: 99, memMb: 0, workers: 0, cpuMethod: 'all', gpuIndex: 0, systemTypes: [],
    dependencies: '', hardwareTypes: [], command: '{tool} -d {duration}',
    buildCommand: '', installScript: '', uninstallScript: '', installTimeout: 1800,
    uninstallTimeout: 300, resultFields: '', builtinTool: '', sourceId: '', sourceIds: [], gpuProfileId: '', resultTemplateId: '', resultTemplateIds: [], kindCommands: {},
    hostId: '',
    diskOptions: mergeDiskOptions(),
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
    cpuDurationMin: row.cpu_duration_min ?? row.duration_min,
    memoryDurationMin: row.memory_duration_min ?? row.duration_min,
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
    sourceIds: [...(row.source_ids ?? (row.source_id ? [row.source_id] : []))],
    gpuProfileId: row.gpu_profile_id ?? '',
    hostId: row.host_id ?? '',
    resultTemplateId: row.result_template_id ?? '',
    resultTemplateIds: [...(row.result_template_ids ?? (row.result_template_id ? [row.result_template_id] : []))],
    diskOptions: mergeDiskOptions(row.disk_options),
  };
  if (form.value.hostId) selectHost(form.value.hostId);
  modalOpen.value = true;
}

function selectHost(hostId: string) {
  form.value.hostId = hostId;
}

function templateKind(kind: string) {
  return ['cpu', 'x86cpu', 'armcpu'].includes(kind) ? 'cpu' : ['gpu', 'nvidia_gpu', 'ascend_gpu'].includes(kind) ? 'gpu' : kind;
}

function kindLabel(kind: string) {
  if (kind === 'nvidia_gpu') return 'NVIDIA GPU';
  if (kind === 'ascend_gpu') return '昇腾 GPU';
  if (kind === 'gpu') return 'GPU';
  return kind.toUpperCase();
}

function sourceNamesForKinds(kinds: string[]) {
  return selectedSources.value
    .filter((source) => (source.kinds ?? []).some((kind) => kinds.includes(kind)))
    .map((source) => source.name)
    .join('、') || '未关联';
}

function selectSources(sourceIds: string[]) {
  form.value.sourceIds = sourceIds;
  form.value.sourceId = sourceIds[0] ?? '';
  const selected = sources.value.filter((item) => sourceIds.includes(item.id));
  const allowed = [...new Set(selected.flatMap((source) => source.kinds ?? []))];
  form.value.kinds = [...allowed];
  form.value.builtinTool = '';
  form.value.systemTypes = [...new Set(selected.flatMap((source) => source.system_types ?? []))];
  form.value.dependencies = [...new Set(selected.flatMap((source) => (source.dependencies || '').split(',')).map((item) => item.trim()).filter(Boolean))].join(', ');
  form.value.buildCommand = selected.map((source) => source.build_command).filter(Boolean).join(' && ');
  form.value.resultFields = [...new Set(selected.flatMap((source) => source.result_fields ?? []))].join(',');
  form.value.kindCommands = Object.assign({}, ...selected.map((source) => source.kind_commands ?? {}));
  form.value.command = Object.values(form.value.kindCommands)[0] ?? '';
  form.value.gpuProfileId = '';
  form.value.hardwareTypes = [];
  form.value.resultTemplateIds = [...new Set(allowed.flatMap((kind) => resultTemplates.value
    .filter((template) => template.enabled && template.kind === templateKind(kind))
    .map((template) => template.id)))];
  form.value.resultTemplateId = form.value.resultTemplateIds[0] ?? '';
}

function selectGpuProfile(profileId: string) {
  form.value.gpuProfileId = profileId;
  const profile = selectedGpuProfile.value;
  if (!profile) return;
  form.value.kinds = [...(availableKinds.value.length ? availableKinds.value : [selectedGpuProfile.value?.vendor === 'ascend' ? 'ascend_gpu' : 'nvidia_gpu'])];
  form.value.systemTypes = [...profile.systems];
  form.value.hardwareTypes = [...profile.gpu_models];
}

async function save() {
  if (!form.value.name.trim()) {
    message.warning('请填写参数名称');
    return;
  }
  if (!form.value.builtinTool && !form.value.sourceIds.length && !isBuiltinEdit.value) {
    message.warning('请选择关联测试工具');
    return;
  }
  if (isGpuBurnSource.value && !form.value.gpuProfileId) {
    message.warning('请选择 NVIDIA 驱动 / CUDA 组合');
    return;
  }
  if (form.value.kinds.includes('disk') && form.value.diskOptions.benchmark_mode === 'as_ssd') {
    if (!form.value.diskOptions.as_ssd_tests?.length) return message.warning('请至少选择一个存储测试项目');
    if (form.value.diskOptions.as_ssd_tests.some((key) => (form.value.diskOptions.as_ssd_test_configs?.[key]?.duration_sec ?? 0) < 300)) {
      return message.warning('每个存储测试项目时长不得少于 5 分钟');
    }
  }
  saving.value = true;
  try {
    const payload = {
      name: form.value.name,
      description: form.value.description,
      kinds: form.value.kinds,
      duration_min: isStorageParameter && form.value.diskOptions.benchmark_mode === 'as_ssd'
        ? storageSuiteDurationMin.value
        : form.value.durationMin,
      cpu_duration_min: form.value.cpuDurationMin,
      memory_duration_min: form.value.memoryDurationMin,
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
      source_ids: form.value.sourceIds,
      gpu_profile_id: isGpuBurnSource.value ? form.value.gpuProfileId : '',
      host_id: form.value.hostId,
      disk_options: form.value.diskOptions,
      result_template_id: form.value.resultTemplateIds[0] || form.value.resultTemplateId,
      result_template_ids: form.value.resultTemplateIds,
    };
    const result = editingId.value && !isBuiltinEdit.value
      ? await updateStressToolApi(editingId.value, payload)
      : await saveStressToolApi(payload);
    const savedTool = result.tool;
    if (form.value.hostId) {
      const host = hosts.value.find((item) => item.id === form.value.hostId);
      try {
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
      } catch (error: any) {
        message.warning(`工具已保存，但主机关联失败：${error?.message || '请稍后重试'}`);
      }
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
    source_ids: row.source_ids,
    disk_options: row.disk_options,
    result_template_id: row.result_template_id,
    result_template_ids: row.result_template_ids,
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
    <template #extra><ToolAction icon="info" label="查看完整安装日志" icon-only @click="router.push('/xibmc/execution')" /></template>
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
          <Tag v-for="kind in record.kinds" :key="kind" color="blue">{{ kindLabel(kind) }}</Tag>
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
          <div class="text-xs">测试工具：{{ (record.source_ids?.length ? record.source_ids : record.source_id ? [record.source_id] : []).map((id: string) => sources.find((item) => item.id === id)?.name).filter(Boolean).join('、') || '未关联' }}</div>
          <div v-if="record.gpu_profile_id" class="text-xs">GPU：{{ gpuProfiles.find((item) => item.id === record.gpu_profile_id)?.name || record.gpu_profile_id }}</div>
          <div class="text-xs">主机：{{ hosts.find((item) => item.id === record.host_id)?.name || '未关联' }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'result_template'">
          <Tag v-for="templateId in (record.result_template_ids?.length ? record.result_template_ids : record.result_template_id ? [record.result_template_id] : [])" :key="templateId" color="green">{{ resultTemplates.find((template) => template.id === templateId)?.name || templateId }}</Tag>
          <span v-if="!record.result_template_ids?.length && !record.result_template_id">未关联</span>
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
          <Form.Item label="关联测试工具"><Select v-model:value="form.sourceIds" mode="multiple" :options="sources.map((item) => ({ label: `${item.name}（${item.kinds.map(kindLabel).join('/')}）`, value: item.id }))" @change="(value: any) => selectSources(Array.isArray(value) ? value.map(String) : [])" /></Form.Item>
          <Form.Item label="测试类型"><Select v-model:value="form.kinds" mode="multiple" :disabled="!availableKinds.length || Boolean(form.sourceIds.length)" :options="availableKinds.map((value) => ({ label: kindLabel(value), value }))" placeholder="请先选择测试工具" /></Form.Item>
          <Form.Item label="关联结果模板">
            <Select v-model:value="form.resultTemplateIds" mode="multiple" :options="resultTemplates.filter((template) => activeKinds.some((kind) => template.kind === templateKind(kind))).map((template) => ({ label: `${template.name}（${template.format.toUpperCase()}）`, value: template.id }))" placeholder="自动匹配全部结果模板" />
          </Form.Item>
          <Form.Item label="适配系统"><Select v-model:value="form.systemTypes" mode="multiple" :disabled="Boolean(form.sourceIds.length)" :options="formSystemOptions" /></Form.Item>
          <Form.Item v-if="showParameters && (isCpuParameter || isMemoryParameter || isGpuParameter)" label="硬件种类"><Select v-model:value="form.hardwareTypes" mode="multiple" :disabled="isGpuBurnSource && Boolean(form.gpuProfileId)" :options="formHardwareOptions" /></Form.Item>
        </div>
        <Card v-if="showParameters && isCpuParameter" class="mb-3" size="small" title="CPU 测试参数">
          <div class="mb-3 text-xs text-gray-500">关联测试工具：{{ sourceNamesForKinds(['cpu', 'x86cpu', 'armcpu']) }}</div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-4">
            <Form.Item label="目标占用（%）"><InputNumber v-model:value="form.percent" :min="1" :max="99" class="!w-full" /></Form.Item>
            <Form.Item label="CPU worker（0=自动）"><InputNumber v-model:value="form.workers" :min="0" :max="1024" class="!w-full" /></Form.Item>
            <Form.Item label="CPU 负载方式"><Select v-model:value="form.cpuMethod" :options="['all', 'int32', 'int64', 'float', 'matrix'].map((value) => ({ label: value, value }))" /></Form.Item>
            <Form.Item label="CPU 测试时长（分钟）"><InputNumber v-model:value="form.cpuDurationMin" :min="1" :max="10080" class="!w-full" /></Form.Item>
          </div>
        </Card>
        <Card v-if="showParameters && isMemoryParameter" class="mb-3" size="small" title="内存测试参数">
          <div class="mb-3 text-xs text-gray-500">关联测试工具：{{ sourceNamesForKinds(['memory']) }}</div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <Form.Item label="目标占用（%）"><InputNumber v-model:value="form.percent" :min="1" :max="99" class="!w-full" /></Form.Item>
            <Form.Item label="内存大小（MB，0=按比例）"><InputNumber v-model:value="form.memMb" :min="0" :max="1048576" class="!w-full" /></Form.Item>
            <Form.Item label="内存测试时长（分钟）"><InputNumber v-model:value="form.memoryDurationMin" :min="1" :max="10080" class="!w-full" /></Form.Item>
          </div>
        </Card>
        <Card v-if="showParameters && (isGpuParameter || isGpuBurnSource)" class="mb-3" size="small" title="GPU 测试参数">
          <div class="mb-3 text-xs text-gray-500">关联测试工具：{{ sourceNamesForKinds(['gpu', 'nvidia_gpu', 'ascend_gpu']) }}</div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Form.Item label="GPU 目标占用（%）"><InputNumber v-model:value="form.percent" :min="1" :max="99" class="!w-full" /></Form.Item>
            <Form.Item label="测试时长（分钟）"><InputNumber v-model:value="form.durationMin" :min="1" :max="10080" class="!w-full" /></Form.Item>
            <Form.Item label="GPU 序号（0=全部）"><InputNumber v-model:value="form.gpuIndex" :min="0" :max="64" class="!w-full" /></Form.Item>
            <Form.Item v-if="isGpuParameter" label="GPU 驱动 / CANN 组合">
              <Select v-model:value="form.gpuProfileId" :options="gpuProfiles.map((profile) => ({ label: profile.name, value: profile.id }))" placeholder="请选择 GPU 驱动 / CANN 组合" @change="(value: any) => selectGpuProfile(String(value || ''))" />
            </Form.Item>
          </div>
        </Card>
        <Card v-if="showParameters && isStorageParameter" class="mb-3" size="small" title="存储测试套件">
          <div class="mb-3 text-xs text-gray-500">关联测试工具：{{ sourceNamesForKinds(['disk']) }}</div>
          <Form.Item label="测试项目">
            <Checkbox.Group v-model:value="form.diskOptions.as_ssd_tests" class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <Checkbox v-for="item in storageTestOptions" :key="item.value" :value="item.value">{{ item.label }}</Checkbox>
            </Checkbox.Group>
          </Form.Item>
          <Table v-if="storageTestRows.length" :data-source="storageTestRows" :columns="storageTestColumns" row-key="key" size="small" :pagination="false" class="mb-3">
            <template #bodyCell="{ column, record }">
              <Input v-if="column.key === 'bs'" v-model:value="record.config.bs" size="small" />
              <InputNumber v-else-if="column.key === 'numjobs'" v-model:value="record.config.numjobs" :min="1" :max="256" size="small" class="!w-full" />
              <InputNumber v-else-if="column.key === 'iodepth'" v-model:value="record.config.iodepth" :min="1" :max="1024" size="small" class="!w-full" />
              <InputNumber v-else-if="column.key === 'duration_sec'" v-model:value="record.config.duration_sec" :min="300" :max="86400" size="small" class="!w-full" />
              <span v-else>{{ record.label }}</span>
            </template>
          </Table>
          <Alert class="mb-3" type="info" show-icon :message="`当前套件共 ${storageSuiteJobCount} 个实际测试任务，预计运行 ${storageSuiteDurationMin} 分钟；每个项目最少 5 分钟，保存时自动调整任务总时长。`" />
          <Collapse ghost>
            <Collapse.Panel key="defaults" header="高级参数：预热与固定测试条件">
              <div class="grid grid-cols-2 gap-3">
                <Form.Item label="测试文件路径"><Input v-model:value="form.diskOptions.filename" placeholder="/root/xibmc-fio-disk.dat" /></Form.Item>
                <Form.Item label="测试文件大小"><Input v-model:value="form.diskOptions.as_ssd_size" placeholder="8G" /></Form.Item>
                <Form.Item label="直写磁盘"><Radio.Group v-model:value="form.diskOptions.direct"><Radio :value="true">是</Radio><Radio :value="false">否</Radio></Radio.Group></Form.Item>
                <Form.Item label="IO 引擎"><Select v-model:value="form.diskOptions.ioengine" :options="['libaio', 'io_uring', 'sync', 'psync'].map((value) => ({ label: value, value }))" /></Form.Item>
                <Form.Item label="预热时间（秒）"><InputNumber v-model:value="form.diskOptions.warmup_sec" :min="0" :max="3600" class="!w-full" /></Form.Item>
              </div>
              <Alert type="warning" show-icon message="顺序读写建议 10 分钟，随机读写建议 5 分钟以上；持续写建议 15 分钟，稳定性测试建议 1 小时以上。测试文件建议 4G～20G。" />
            </Collapse.Panel>
          </Collapse>
        </Card>
        <Card class="mb-3" size="small" title="关联测试主机">
          <Form.Item label="选择测试主机">
            <Select v-model:value="form.hostId" :options="[{ label: '不关联测试主机', value: '' }, ...hosts.filter((item) => item.id !== 'local').map((item) => ({ label: item.name, value: item.id }))]" @change="(value: any) => selectHost(String(value || ''))" />
          </Form.Item>
        </Card>
        <Form.Item label="依赖环境"><Input v-model:value="form.dependencies" :disabled="Boolean(form.sourceIds.length)" placeholder="根据源代码自动计算" /></Form.Item>
        <Form.Item label="执行命令"><Input v-model:value="form.command" :disabled="Boolean(form.sourceIds.length)" placeholder="根据源代码自动计算" /></Form.Item>
        <Form.Item v-if="form.sourceIds.length" label="分类型执行命令">
          <pre class="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-gray-50 p-2 text-xs dark:bg-gray-900"><span v-for="(command, kind) in form.kindCommands" :key="kind" class="block">[{{ kind }}] {{ command }}</span></pre>
        </Form.Item>
        <Form.Item label="编译命令"><Input v-model:value="form.buildCommand" :disabled="Boolean(form.sourceIds.length)" placeholder="根据源代码自动计算" /></Form.Item>
        <Form.Item label="结果字段"><Input v-model:value="form.resultFields" :disabled="Boolean(form.sourceIds.length)" placeholder="根据源代码自动计算" /></Form.Item>
      </Form>
    </Modal>

  </Card>
  </div>
</template>
