<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Button,
  Card,
  Checkbox,
  Descriptions,
  Drawer,
  Form,
  Input,
  InputNumber,
  Modal,
  Radio,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  message,
} from 'ant-design-vue';

import { usePolling } from '#/composables/usePolling';
import { useRouter } from 'vue-router';

import {
  deleteStressHostApi,
  deleteStressTaskApi,
  disconnectStressHostApi,
  getStressRuntimeRunApi,
  listStressHostsApi,
  listStressTasksApi,
  listStressRuntimeRunsApi,
  loginStressHostApi,
  previewStressRuntimeApi,
  saveStressHostApi,
  saveStressTaskApi,
  startStressTaskApi,
  stopStressRuntimeRunApi,
  updateStressTaskApi,
  listAccountsApi,
  resolveAccountApi,
  type AccountItem,
  type StressHost,
  type StressKind,
  type StressRuntimeRun,
  type StressTask,
} from '#/api';

defineOptions({ name: 'XibmcStress' });

const LOCAL_HOST: StressHost = {
  id: 'local',
  name: '客户端（本机）',
  host: '127.0.0.1',
  port: 0,
  username: '-',
  os: 'linux',
  transport: 'ssh',
  note: '直接在当前控制台服务端执行',
  connection_status: 'connected',
  message: '内置 CPU / 内存负载，GPU 使用 gpu_burn',
  tools: { cpu: '内置 Python', memory: '内置 Python', gpu: 'gpu_burn' },
  last_login_at: 0,
};

const hosts = ref<StressHost[]>([LOCAL_HOST]);
const records = ref<StressRuntimeRun[]>([]);
const tasks = ref<StressTask[]>([]);
const passwordAccounts = ref<AccountItem[]>([]);
const taskName = ref('');
const editingTaskId = ref('');
const selectedHostId = ref('local');
const activeTab = ref('workbench');
const kinds = ref<StressKind[]>(['cpu', 'memory', 'gpu']);
const durationMin = ref(10);
const percent = ref(99);
const workers = ref(0);
const cpuMethod = ref('all');
const memMb = ref(0);
const gpuIndex = ref(0);
const exePath = ref('');
const tool = ref('auto');

const hostModalOpen = ref(false);
const hostSaving = ref(false);
const hostForm = ref<{
  name: string;
  host: string;
  port: number;
  username: string;
  password: string;
  accountId: string;
  transport: 'ssh' | 'winrm';
  note: string;
}>({
  name: '',
  host: '',
  port: 22,
  username: 'root',
  password: '',
  accountId: '',
  transport: 'ssh',
  note: '',
});

const currentRun = ref<StressRuntimeRun | null>(null);
const logs = ref<string[]>([]);
const seenLogCount = ref(0);
const starting = ref(false);
const detailOpen = ref(false);
const detail = ref<any>(null);
const preview = ref<{ parameter_summary: Record<string, any>; commands: Record<string, string> } | null>(null);
const paramsOpen = ref(false);
const monitorOpen = ref(false);
const logsOpen = ref(false);
const router = useRouter();

const selectedHost = computed(() => hosts.value.find((item) => item.id === selectedHostId.value) ?? LOCAL_HOST);
const isLocal = computed(() => selectedHostId.value === 'local');
const running = computed(() => ['pending', 'running'].includes(currentRun.value?.status ?? ''));
const latestMetric = computed(() => currentRun.value?.metrics?.at(-1) ?? null);
const memoryPercent = computed(() => {
  const metric = latestMetric.value;
  if (!metric?.memory_total_bytes) return 0;
  return Number(((metric.memory_used_bytes / metric.memory_total_bytes) * 100).toFixed(1));
});

const statusMeta: Record<string, { label: string; color: string }> = {
  not_logged_in: { label: '未登录', color: 'default' },
  connecting: { label: '连接中', color: 'processing' },
  connected: { label: '已连接 SSH', color: 'success' },
  disconnected: { label: '已断开', color: 'error' },
};
const runStatusMeta: Record<string, { label: string; color: string }> = {
  pending: { label: '等待中', color: 'default' },
  running: { label: '运行中', color: 'processing' },
  done: { label: '已完成', color: 'success' },
  failed: { label: '失败', color: 'error' },
  stopped: { label: '已停止', color: 'warning' },
};
const kindLabels: Record<string, string> = { cpu: 'CPU', memory: '内存', gpu: 'GPU' };
const toolLabels: Record<string, string> = {
  auto: '自动选择（推荐）',
  'stress-ng': 'stress-ng（CPU/内存主流）',
  gpu_burn: 'gpu_burn（GPU 主流）',
  'cuda-driver': 'CUDA Driver API',
};

const hostColumns = [
  { title: 'IP 地址 / 主机名', dataIndex: 'host', key: 'host', width: 190 },
  { title: '主机名', dataIndex: 'name', key: 'name', width: 150 },
  { title: '连接类型', dataIndex: 'transport', key: 'transport', width: 110 },
  { title: '连接状态', dataIndex: 'connection_status', key: 'connection_status', width: 130 },
  { title: '压力测试工具', dataIndex: 'tools', key: 'tools' },
  { title: '操作', key: 'action', width: 380 },
];

const recordColumns = [
  { title: '开始时间', dataIndex: 'started_at', key: 'started_at', width: 170 },
  { title: '目标主机', dataIndex: 'hostname', key: 'hostname', width: 170 },
  { title: '测试类型', dataIndex: 'kinds', key: 'kinds', width: 150 },
  { title: '时长', dataIndex: 'duration_min', key: 'duration_min', width: 90 },
  { title: '参数', dataIndex: 'percent', key: 'percent', width: 220 },
  { title: '工具', dataIndex: 'tool', key: 'tool', width: 130 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 100 },
  { title: '操作', key: 'action', width: 140 },
];

const taskColumns = [
  { title: '任务名称', dataIndex: 'name', key: 'name', width: 180 },
  { title: '目标主机', dataIndex: 'host_id', key: 'host_id', width: 170 },
  { title: '测试类型', dataIndex: 'kinds', key: 'kinds', width: 150 },
  { title: '时长', dataIndex: 'duration_min', key: 'duration_min', width: 90 },
  { title: '参数', dataIndex: 'percent', key: 'percent', width: 200 },
  { title: '工具', dataIndex: 'tool', key: 'tool', width: 170 },
  { title: '最近状态', dataIndex: 'last_status', key: 'last_status', width: 110 },
  { title: '操作', key: 'action', width: 180 },
];

function formatTime(value?: number) {
  if (!value) return '-';
  return new Date(value * 1000).toLocaleString('zh-CN', { hour12: false });
}

function formatBytes(value = 0) {
  if (!value) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return `${(value / 1024 ** index).toFixed(index > 2 ? 1 : 0)} ${units[index]}`;
}

function transportLabel(host: StressHost) {
  if (host.id === 'local') return '本地客户端';
  return host.transport === 'winrm' ? 'WinRM' : 'SSH';
}

function statusLabel(host: StressHost) {
  if (host.id === 'local') return { label: '已连接', color: 'success' };
  if (host.connection_status === 'connected' && host.transport === 'winrm') {
    return { label: '已连接 WinRM', color: 'success' };
  }
  return statusMeta[host.connection_status] ?? statusMeta.not_logged_in!;
}

function toolSummary(host: StressHost) {
  if (host.id === 'local') return '内置 CPU / 内存 · gpu_burn';
  const tools = host.tools ?? {};
  const items: string[] = [];
  if (tools.stress_ng) items.push('stress-ng');
  if (tools.cuda_driver) items.push('CUDA Driver');
  if (tools.gpu_burn) items.push('gpu_burn');
  if (tools.windows_builtin) items.push('PowerShell');
  return items.length ? items.join(' · ') : '未安装';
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
  };
}

function openHostWindow(host: StressHost, window: 'paramsOpen' | 'monitorOpen' | 'logsOpen') {
  selectedHostId.value = host.id;
  if (window === 'paramsOpen') paramsOpen.value = true;
  if (window === 'monitorOpen') monitorOpen.value = true;
  if (window === 'logsOpen') logsOpen.value = true;
}

function parameterText(run: any) {
  const summary = run?.parameter_summary ?? {};
  const items: string[] = [];
  if (summary.cpu) items.push(`CPU ${summary.cpu.percent}%`);
  if (summary.memory) items.push(`内存 ${summary.memory.percent}%`);
  if (summary.gpu) items.push(`GPU ${summary.gpu.memory_percent}%`);
  return items.join(' / ') || `${run?.duration_min ?? '-'} 分钟`;
}

async function refreshPreview() {
  if (!kinds.value.length) {
    preview.value = null;
    return;
  }
  try {
    preview.value = await previewStressRuntimeApi(runtimePayload());
  } catch {
    preview.value = null;
  }
}

async function loadHosts() {
  try {
    const result = await listStressHostsApi();
    hosts.value = [LOCAL_HOST, ...(result.hosts ?? [])];
  } catch {
    /* 请求拦截器已提示 */
  }
}

async function loadRecords() {
  try {
    const result = await listStressRuntimeRunsApi(50);
    records.value = result.runs ?? [];
  } catch {
    /* 请求拦截器已提示 */
  }
}

async function loadTasks() {
  try {
    const result = await listStressTasksApi();
    tasks.value = result.tasks ?? [];
  } catch {
    /* 请求拦截器已提示 */
  }
}

async function loadPasswordAccounts() {
  try {
    const items = await listAccountsApi();
    passwordAccounts.value = items.filter((item) => item.scope === 'os');
  } catch {
    /* 请求拦截器已提示 */
  }
}

async function applyPasswordAccount(accountId: string) {
  if (!accountId) return;
  try {
    const credential = await resolveAccountApi(accountId);
    hostForm.value.username = credential.username;
    hostForm.value.password = credential.password;
    message.success('已自动填充账户密码');
  } catch {
    /* 拦截器已提示 */
  }
}

function openHostModal() {
  hostForm.value = { name: '', host: '', port: 22, username: 'root', password: '', accountId: '', transport: 'ssh', note: '' };
  hostModalOpen.value = true;
}

async function saveHost() {
  if (!hostForm.value.host.trim() || !hostForm.value.username.trim()) {
    message.warning('请填写 IP 地址 / 主机名和用户名');
    return;
  }
  hostSaving.value = true;
  try {
    await saveStressHostApi(hostForm.value);
    hostModalOpen.value = false;
    message.success('主机已保存，请点击登录并安装工具');
    await loadHosts();
  } finally {
    hostSaving.value = false;
  }
}

async function login(host: StressHost) {
  try {
    message.loading({ content: '正在登录并安装压力测试工具', key: 'stress-login', duration: 0 });
    await loginStressHostApi(host.id);
    message.success({ content: '登录成功，工具已就绪', key: 'stress-login' });
    await loadHosts();
  } catch (error: any) {
    message.error({ content: error?.message ?? '登录失败', key: 'stress-login' });
    await loadHosts();
  }
}

async function disconnect(host: StressHost) {
  await disconnectStressHostApi(host.id);
  message.success('已断开');
  await loadHosts();
}

async function removeHost(host: StressHost) {
  Modal.confirm({
    title: `删除主机 ${host.host}？`,
    content: '只会删除压力测试主机档案，不影响目标服务器。',
    onOk: async () => {
      await deleteStressHostApi(host.id);
      if (selectedHostId.value === host.id) selectedHostId.value = 'local';
      await loadHosts();
    },
  });
}

function openNewTask() {
  taskName.value = '';
  editingTaskId.value = '';
  paramsOpen.value = true;
}

function taskPayload() {
  return {
    name: taskName.value.trim(),
    mode: isLocal.value ? ('local' as const) : ('remote' as const),
    host_id: isLocal.value ? '' : selectedHostId.value,
    kinds: kinds.value,
    duration_min: durationMin.value,
    percent: percent.value,
    workers: workers.value,
    cpu_method: cpuMethod.value,
    mem_mb: memMb.value,
    gpu_index: gpuIndex.value,
    tool: tool.value,
    exe_path: exePath.value,
  };
}

async function saveTask(startImmediately = false) {
  if (!kinds.value.length) {
    message.warning('请至少选择一种测试类型');
    return;
  }
  if (!taskName.value.trim()) {
    message.warning('请填写任务名称');
    return;
  }
  if (startImmediately && !isLocal.value && selectedHost.value.connection_status !== 'connected') {
    message.warning('请先登录目标主机并完成工具安装');
    return;
  }
  starting.value = true;
  try {
    const result = editingTaskId.value
      ? await updateStressTaskApi(editingTaskId.value, taskPayload())
      : await saveStressTaskApi(taskPayload());
    const taskId = result.task.id as string;
    editingTaskId.value = taskId;
    await loadTasks();
    paramsOpen.value = false;
    if (!startImmediately) {
      message.success('任务已保存，可在任务列表启动');
      return;
    }
    const run = await startStressTaskApi(taskId);
    logs.value = [];
    seenLogCount.value = 0;
    currentRun.value = null;
    activeTab.value = 'workbench';
    message.success(`压力测试已启动：${run.run_id}`);
    await refreshRun(run.run_id);
  } finally {
    starting.value = false;
  }
}

async function startTask(task: StressTask) {
  const host = hosts.value.find((item) => item.id === task.host_id);
  if (task.mode === 'remote' && host?.connection_status !== 'connected') {
    message.warning('请先登录目标主机并完成工具安装');
    return;
  }
  starting.value = true;
  try {
    const result = await startStressTaskApi(task.id);
    logs.value = [];
    seenLogCount.value = 0;
    currentRun.value = null;
    activeTab.value = 'workbench';
    message.success(`任务已启动：${result.run_id}`);
    await refreshRun(result.run_id);
    await loadTasks();
  } finally {
    starting.value = false;
  }
}

function editTask(task: StressTask) {
  taskName.value = task.name;
  editingTaskId.value = task.id;
  selectedHostId.value = task.mode === 'local' ? 'local' : task.host_id;
  kinds.value = [...task.kinds];
  durationMin.value = task.duration_min;
  percent.value = task.percent;
  workers.value = task.workers;
  cpuMethod.value = task.cpu_method;
  memMb.value = task.mem_mb;
  gpuIndex.value = task.gpu_index;
  tool.value = task.tool;
  exePath.value = task.exe_path;
  paramsOpen.value = true;
}

async function removeTask(task: StressTask) {
  Modal.confirm({
    title: `删除任务 ${task.name}？`,
    content: '只删除任务配置，不删除历史运行记录。',
    onOk: async () => {
      await deleteStressTaskApi(task.id);
      await loadTasks();
    },
  });
}

function taskHostName(task: StressTask) {
  if (task.mode === 'local') return '客户端（本机）';
  return hosts.value.find((item) => item.id === task.host_id)?.name || task.host_id || '-';
}

async function refreshRun(runId: string) {
  const result = await getStressRuntimeRunApi(runId);
  currentRun.value = result;
  const allLogs = result.logs ?? [];
  if (allLogs.length > seenLogCount.value) {
    logs.value.push(...allLogs.slice(seenLogCount.value));
    seenLogCount.value = allLogs.length;
  }
}

async function stop() {
  if (!currentRun.value) return;
  await stopStressRuntimeRunApi(currentRun.value.id);
  message.success('已请求停止');
}

async function openDetail(record: StressRuntimeRun) {
  detail.value = await getStressRuntimeRunApi(record.id);
  detailOpen.value = true;
}

async function stopRecord(record: StressRuntimeRun) {
  await stopStressRuntimeRunApi(record.id);
  message.success('已请求停止');
  await loadRecords();
}

usePolling(
  async () => {
    if (currentRun.value && running.value) await refreshRun(currentRun.value.id);
  },
  { interval: 2000, enabled: running },
);
usePolling(loadRecords, { interval: 5000 });
usePolling(loadTasks, { interval: 5000 });
watch(
  () => [selectedHostId.value, kinds.value, durationMin.value, percent.value, workers.value, cpuMethod.value, memMb.value, gpuIndex.value, exePath.value, tool.value],
  refreshPreview,
  { immediate: true, deep: true },
);

onMounted(async () => {
  await Promise.all([loadHosts(), loadRecords(), loadTasks(), loadPasswordAccounts()]);
});
</script>

<template>
  <Page description="统一管理客户端与远程主机，执行 CPU、内存、GPU 联合压力测试并实时查看资源与日志。" title="压力测试">
    <Tabs :active-key="activeTab" @update:active-key="activeTab = String($event)">
      <Tabs.TabPane key="workbench" tab="测试工作台" />
      <Tabs.TabPane key="tasks" tab="测试任务" />
      <Tabs.TabPane key="records" tab="运行记录" />
    </Tabs>

    <template v-if="activeTab === 'workbench'">
      <Card class="mb-4" size="small" title="测试主机">
        <template #extra>
          <Space>
            <Button size="small" @click="openNewTask">新建任务</Button>
            <Button size="small" type="primary" @click="openHostModal">新建主机</Button>
          </Space>
        </template>
        <Table
          :columns="hostColumns"
          :data-source="hosts"
          :pagination="false"
          row-key="id"
          size="small"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'host'">
              <Radio :checked="selectedHostId === record.id" @change="selectedHostId = record.id" />
              <span class="ml-2 font-mono">{{ record.host }}</span>
            </template>
            <template v-else-if="column.key === 'name'">{{ record.name }}</template>
            <template v-else-if="column.key === 'transport'">
              <Tag :color="record.id === 'local' ? 'blue' : 'geekblue'">{{ transportLabel(record as StressHost) }}</Tag>
              <span v-if="record.id !== 'local'" class="ml-1 text-xs text-gray-400">:{{ record.port }}</span>
            </template>
            <template v-else-if="column.key === 'connection_status'">
              <Tag :color="statusLabel(record as StressHost).color">{{ statusLabel(record as StressHost).label }}</Tag>
              <div v-if="record.message" class="mt-1 max-w-56 truncate text-xs text-gray-400" :title="record.message">
                {{ record.message }}
              </div>
            </template>
            <template v-else-if="column.key === 'tools'">
              <span class="text-xs">{{ toolSummary(record as StressHost) }}</span>
            </template>
            <template v-else-if="column.key === 'action'">
              <Button size="small" type="link" @click="openHostWindow(record as StressHost, 'paramsOpen')">测试参数</Button>
              <Button size="small" type="link" @click="openHostWindow(record as StressHost, 'monitorOpen')">实时监控</Button>
              <Button size="small" type="link" @click="openHostWindow(record as StressHost, 'logsOpen')">执行日志</Button>
              <template v-if="record.id !== 'local'">
                <Button v-if="record.connection_status !== 'connected'" size="small" type="link" @click="login(record as StressHost)">登录并安装工具</Button>
                <Button v-else size="small" type="link" @click="disconnect(record as StressHost)">断开</Button>
                <Button size="small" type="link" danger @click="removeHost(record as StressHost)">删除</Button>
              </template>
            </template>
          </template>
        </Table>
      </Card>

        <Drawer v-model:open="paramsOpen" title="测试参数" width="760px">
          <Card size="small" title="测试参数">
          <Form layout="vertical">
            <Form.Item label="任务名称">
              <Input v-model:value="taskName" placeholder="例如：GPU 服务器 99% 十分钟压测" />
            </Form.Item>
            <Form.Item label="测试类型（可多选，同时执行）">
              <Checkbox.Group v-model:value="kinds">
                <Space>
                  <Checkbox value="cpu">CPU</Checkbox>
                  <Checkbox value="memory">内存</Checkbox>
                  <Checkbox value="gpu">GPU</Checkbox>
                </Space>
              </Checkbox.Group>
            </Form.Item>
            <div class="grid grid-cols-2 gap-3">
              <Form.Item label="测试时长（分钟）">
                <InputNumber v-model:value="durationMin" :min="1" :max="10080" class="!w-full" />
              </Form.Item>
              <Form.Item label="目标占用（%）">
                <InputNumber v-model:value="percent" :min="1" :max="99" class="!w-full" />
              </Form.Item>
              <Form.Item label="CPU worker 数（0=自动）">
                <InputNumber v-model:value="workers" :min="0" :max="1024" class="!w-full" />
              </Form.Item>
              <Form.Item label="CPU 负载方式">
                <Select v-model:value="cpuMethod" :options="['all', 'int32', 'int64', 'float', 'matrix'].map((value) => ({ label: value, value }))" />
              </Form.Item>
              <Form.Item label="内存大小（MB，0=按百分比）">
                <InputNumber v-model:value="memMb" :min="0" :max="1048576" class="!w-full" />
              </Form.Item>
              <Form.Item label="GPU 序号（0=全部）">
                <InputNumber v-model:value="gpuIndex" :min="0" :max="64" class="!w-full" />
              </Form.Item>
              <Form.Item label="压力测试工具">
                <Select v-model:value="tool" :options="Object.entries(toolLabels).map(([value, label]) => ({ label, value }))" />
              </Form.Item>
              <Form.Item label="GPU 工具路径（可选）">
                <Input v-model:value="exePath" placeholder="留空使用自动部署的工具" />
              </Form.Item>
            </div>
            <div class="mb-3 rounded bg-gray-50 p-2 text-xs text-gray-500">
              目标：{{ selectedHost.name }} / {{ selectedHost.host }} · {{ kinds.map((item) => kindLabels[item]).join(' + ') }} ·
              {{ durationMin }} 分钟 · {{ percent }}%
            </div>
            <Space>
              <Button :loading="starting" @click="saveTask(false)">仅保存任务</Button>
              <Button :disabled="running" :loading="starting" type="primary" @click="saveTask(true)">保存并启动</Button>
              <Button :disabled="!running" danger @click="stop">停止</Button>
            </Space>
          </Form>
          <Card class="mt-4" size="small" title="启动参数与命令预览">
            <pre class="max-h-52 overflow-auto rounded bg-gray-50 p-3 text-xs">{{ JSON.stringify(preview?.parameter_summary ?? {}, null, 2) }}</pre>
            <pre class="mt-2 max-h-52 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs text-[#d4d4d4]"><span v-for="(command, kind) in preview?.commands ?? {}" :key="kind" class="mb-2 block">[{{ kind }}] {{ command }}</span></pre>
          </Card>
          </Card>
        </Drawer>

        <div class="flex min-w-0 flex-col gap-4">
          <Drawer v-model:open="monitorOpen" title="实时监控" width="960px">
            <Card size="small" title="实时监控">
            <div v-if="!latestMetric" class="py-8 text-center text-gray-400">暂无运行数据</div>
            <template v-else>
              <div class="grid grid-cols-2 gap-3 md:grid-cols-4">
                <div class="rounded bg-blue-50 p-3">
                  <div class="text-xs text-gray-500">CPU 利用率</div>
                  <div class="text-2xl font-semibold text-blue-600">{{ latestMetric.cpu_percent }}%</div>
                </div>
                <div class="rounded bg-green-50 p-3">
                  <div class="text-xs text-gray-500">内存利用率</div>
                  <div class="text-2xl font-semibold text-green-600">{{ memoryPercent }}%</div>
                  <div class="text-xs text-gray-400">{{ formatBytes(latestMetric.memory_used_bytes) }} / {{ formatBytes(latestMetric.memory_total_bytes) }}</div>
                </div>
                <div class="rounded bg-purple-50 p-3">
                  <div class="text-xs text-gray-500">GPU 数量</div>
                  <div class="text-2xl font-semibold text-purple-600">{{ latestMetric.gpus.length }}</div>
                </div>
                <div class="rounded bg-orange-50 p-3">
                  <div class="text-xs text-gray-500">运行状态</div>
                  <Tag :color="runStatusMeta[currentRun?.status ?? 'pending']?.color">{{ runStatusMeta[currentRun?.status ?? 'pending']?.label }}</Tag>
                  <div class="mt-1 text-xs text-gray-400">{{ currentRun?.id }}</div>
                </div>
              </div>
              <Table
                class="mt-3"
                :columns="[
                  { title: 'GPU', dataIndex: 'index', key: 'index', width: 70 },
                  { title: '利用率', dataIndex: 'utilization', key: 'utilization' },
                  { title: '显存', dataIndex: 'memory', key: 'memory' },
                  { title: '温度', dataIndex: 'temperature_c', key: 'temperature_c' },
                ]"
                :data-source="latestMetric.gpus"
                :pagination="false"
                row-key="index"
                size="small"
              >
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'utilization'">{{ record.utilization }}%</template>
                  <template v-else-if="column.key === 'memory'">{{ record.memory_used_mb }} / {{ record.memory_total_mb }} MiB</template>
                  <template v-else-if="column.key === 'temperature_c'">{{ record.temperature_c }}°C</template>
                </template>
              </Table>
            </template>
            </Card>
          </Drawer>

          <Drawer v-model:open="logsOpen" title="执行日志" width="960px">
            <Card size="small" title="执行日志">
              <pre class="max-h-[70vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in logs" :key="index" class="block">{{ line }}</span><span v-if="!logs.length" class="text-gray-500">暂无日志</span></pre>
            </Card>
          </Drawer>

          <Card v-if="currentRun?.result && Object.keys(currentRun.result).length" size="small" title="测试结果">
            <pre class="max-h-64 overflow-auto rounded bg-gray-50 p-3 text-xs">{{ JSON.stringify(currentRun.result, null, 2) }}</pre>
          </Card>
      </div>
    </template>

    <Card v-else-if="activeTab === 'records'" size="small" title="运行记录">
      <Table :columns="recordColumns" :data-source="records" :pagination="{ pageSize: 20 }" row-key="id" size="small">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'started_at'">{{ formatTime(record.started_at) }}</template>
          <template v-else-if="column.key === 'hostname'">
            <div>{{ record.hostname || record.host || '本机' }}</div>
            <div class="text-xs text-gray-400">{{ record.host || '127.0.0.1' }}</div>
          </template>
          <template v-else-if="column.key === 'kinds'">
            <Tag v-for="kind in record.kinds" :key="kind" color="blue">{{ kindLabels[kind] }}</Tag>
          </template>
          <template v-else-if="column.key === 'duration_min'">{{ record.duration_min }} 分钟</template>
          <template v-else-if="column.key === 'percent'">{{ parameterText(record) }}</template>
          <template v-else-if="column.key === 'tool'">{{ toolLabels[record.tool] ?? record.tool }}</template>
          <template v-else-if="column.key === 'status'">
            <Tag :color="runStatusMeta[record.status]?.color">{{ runStatusMeta[record.status]?.label ?? record.status }}</Tag>
          </template>
          <template v-else-if="column.key === 'action'">
            <Button size="small" type="link" @click="openDetail(record as StressRuntimeRun)">详情</Button>
            <Button v-if="record.status === 'running'" danger size="small" type="link" @click="stopRecord(record as StressRuntimeRun)">停止</Button>
          </template>
        </template>
      </Table>
    </Card>

    <Card v-else size="small" title="测试任务">
      <template #extra>
        <Button type="primary" @click="openNewTask">新建任务</Button>
      </template>
      <Table :columns="taskColumns" :data-source="tasks" :pagination="{ pageSize: 20 }" row-key="id" size="small">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'host_id'">{{ taskHostName(record as StressTask) }}</template>
          <template v-else-if="column.key === 'kinds'">
            <Tag v-for="kind in record.kinds" :key="kind" color="blue">{{ kindLabels[kind] }}</Tag>
          </template>
          <template v-else-if="column.key === 'duration_min'">{{ record.duration_min }} 分钟</template>
          <template v-else-if="column.key === 'percent'">
            {{ record.kinds.includes('cpu') ? `CPU ${record.percent}%` : '' }}
            {{ record.kinds.includes('memory') ? `内存 ${record.percent}%` : '' }}
            {{ record.kinds.includes('gpu') ? `GPU ${record.percent}%` : '' }}
          </template>
          <template v-else-if="column.key === 'tool'">{{ toolLabels[record.tool] ?? record.tool }}</template>
          <template v-else-if="column.key === 'last_status'">
            <Tag :color="record.last_status === 'done' ? 'success' : record.last_status === 'running' ? 'processing' : record.last_status === 'failed' ? 'error' : 'default'">
              {{ record.last_status || '未运行' }}
            </Tag>
          </template>
          <template v-else-if="column.key === 'action'">
            <Button :disabled="record.last_status === 'running'" size="small" type="link" @click="startTask(record as StressTask)">启动任务</Button>
            <Button size="small" type="link" @click="editTask(record as StressTask)">编辑</Button>
            <Button danger size="small" type="link" @click="removeTask(record as StressTask)">删除</Button>
          </template>
        </template>
      </Table>
    </Card>

    <Modal v-model:open="hostModalOpen" title="新建压力测试主机" :confirm-loading="hostSaving" @ok="saveHost">
      <Form layout="vertical">
        <div class="grid grid-cols-2 gap-3">
          <div class="col-span-2 flex flex-col gap-1">
            <span class="text-xs text-gray-500">密码配置（自动填充）</span>
            <Select
              v-model:value="hostForm.accountId"
              :options="[{ label: '手动填写账户密码', value: '' }, ...passwordAccounts.map((item) => ({ label: `${item.username}${item.note ? `（${item.note}）` : ''}`, value: item.id }))]"
              @change="(value: any) => applyPasswordAccount(String(value || ''))"
            />
            <Button size="small" type="link" @click="router.push('/xibmc/cred')">前往密码配置页</Button>
          </div>
          <Form.Item label="主机别名"><Input v-model:value="hostForm.name" placeholder="例如：GPU 测试机 01" /></Form.Item>
          <Form.Item label="IP 地址 / 主机名"><Input v-model:value="hostForm.host" placeholder="192.168.10.24" /></Form.Item>
          <Form.Item label="连接类型">
            <Select v-model:value="hostForm.transport" :options="[{ label: 'SSH', value: 'ssh' }, { label: 'WinRM', value: 'winrm' }]" @change="hostForm.port = hostForm.transport === 'ssh' ? 22 : 5985" />
          </Form.Item>
          <Form.Item label="端口"><InputNumber v-model:value="hostForm.port" :min="1" :max="65535" class="!w-full" /></Form.Item>
          <Form.Item label="用户名"><Input v-model:value="hostForm.username" /></Form.Item>
          <Form.Item label="密码"><Input.Password v-model:value="hostForm.password" /></Form.Item>
        </div>
        <Form.Item label="备注"><Input v-model:value="hostForm.note" placeholder="机房、机柜、用途等" /></Form.Item>
      </Form>
    </Modal>

    <Drawer :open="detailOpen" :title="`运行详情 ${detail?.id ?? ''}`" width="860px" @close="detailOpen = false">
      <template v-if="detail">
        <Card class="mb-4" size="small" title="基本信息">
          <Descriptions :column="2" bordered size="small">
            <Descriptions.Item label="目标主机">{{ detail.hostname || detail.host || '本机' }}</Descriptions.Item>
            <Descriptions.Item label="测试类型">{{ (detail.kinds ?? []).map((item: string) => kindLabels[item]).join(' + ') }}</Descriptions.Item>
            <Descriptions.Item label="时长">{{ detail.duration_min }} 分钟</Descriptions.Item>
            <Descriptions.Item label="状态">{{ runStatusMeta[detail.status]?.label ?? detail.status }}</Descriptions.Item>
            <Descriptions.Item label="开始时间">{{ formatTime(detail.started_at) }}</Descriptions.Item>
            <Descriptions.Item label="结束时间">{{ formatTime(detail.finished_at) }}</Descriptions.Item>
            <Descriptions.Item label="实际耗时">{{ detail.elapsed_sec ?? '-' }} 秒</Descriptions.Item>
            <Descriptions.Item label="停止请求">{{ detail.stop_requested_at ? formatTime(detail.stop_requested_at) : '未请求停止' }}</Descriptions.Item>
            <Descriptions.Item label="停止原因">{{ detail.stop_reason || '-' }}</Descriptions.Item>
          </Descriptions>
        </Card>
        <Card class="mb-4" size="small" title="启动参数明细">
          <Table
            :columns="[
              { title: '资源', dataIndex: 'resource', key: 'resource' },
              { title: '参数', dataIndex: 'params', key: 'params' },
            ]"
            :data-source="Object.entries(detail.parameter_summary ?? {}).filter(([key]) => ['cpu', 'memory', 'gpu'].includes(key)).map(([resource, params]) => ({ resource, params }))"
            :pagination="false"
            row-key="resource"
            size="small"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'resource'">{{ kindLabels[record.resource] ?? record.resource }}</template>
              <template v-else-if="column.key === 'params'"><pre class="text-xs">{{ JSON.stringify(record.params, null, 2) }}</pre></template>
            </template>
          </Table>
        </Card>
        <Card class="mb-4" size="small" title="实时监控采样（最近 20 条）">
          <Table
            :columns="[
              { title: '时间', dataIndex: 'timestamp', key: 'timestamp' },
              { title: 'CPU', dataIndex: 'cpu_percent', key: 'cpu_percent' },
              { title: '内存', dataIndex: 'memory', key: 'memory' },
              { title: 'GPU', dataIndex: 'gpus', key: 'gpus' },
            ]"
            :data-source="(detail.metrics ?? []).slice(-20)"
            :pagination="false"
            row-key="timestamp"
            size="small"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'timestamp'">{{ formatTime(record.timestamp) }}</template>
              <template v-else-if="column.key === 'cpu_percent'">{{ record.cpu_percent }}%</template>
              <template v-else-if="column.key === 'memory'">{{ formatBytes(record.memory_used_bytes) }} / {{ formatBytes(record.memory_total_bytes) }}</template>
              <template v-else-if="column.key === 'gpus'">
                <span v-for="gpu in record.gpus" :key="gpu.index" class="mr-2">GPU{{ gpu.index }} {{ gpu.utilization }}%</span>
                <span v-if="!record.gpus?.length">-</span>
              </template>
            </template>
          </Table>
        </Card>
        <Card class="mb-4" size="small" title="执行命令">
          <pre class="overflow-auto rounded bg-gray-50 p-3 text-xs">{{ detail.command || '-' }}</pre>
        </Card>
        <Card class="mb-4" size="small" title="测试结果">
          <pre class="max-h-72 overflow-auto rounded bg-gray-50 p-3 text-xs">{{ JSON.stringify(detail.result ?? {}, null, 2) }}</pre>
        </Card>
        <Card size="small" title="执行日志">
          <pre class="max-h-96 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in detail.logs ?? []" :key="index" class="block">{{ line }}</span></pre>
        </Card>
      </template>
    </Drawer>
  </Page>
</template>
