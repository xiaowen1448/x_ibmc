<script setup lang="ts">
import { computed, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Alert, Button, Card, Modal, Popconfirm, Select, Space, Spin, Table, Tabs, Tag, message } from 'ant-design-vue';

import { usePolling } from '#/composables/usePolling';

import {
  deleteGpuJobApi,
  exportStressRuntimeResultApi,
  getGpuJobApi,
  getStressRuntimeRunApi,
  getStressInstallJobApi,
  getTaskApi,
  listGpuJobsApi,
  listOperationLogsApi,
  listStressHostsApi,
  listStressInstallJobsApi,
  listStressRuntimeRunsApi,
  listTasksApi,
  stopStressRuntimeRunApi,
  type GpuJob,
  type OperationLog,
  type StressHost,
  type StressInstallJob,
  type StressRuntimeRun,
  type TaskItem,
} from '#/api';

defineOptions({ name: 'XibmcExecutionLogs' });

interface ExecutionRow {
  id: string;
  kind: 'gpu' | 'install' | 'run';
  name: string;
  target: string;
  status: string;
  startedAt: number;
  finishedAt: number;
  logs: string[];
  steps?: StressInstallJob['steps'];
  tools?: Record<string, any>;
  error?: string;
}

const activeTab = ref('stress');
const exportFormat = ref<'html' | 'xlsx'>('xlsx');
const loading = ref(false);
const hosts = ref<StressHost[]>([]);
const runs = ref<StressRuntimeRun[]>([]);
const installJobs = ref<StressInstallJob[]>([]);
const gpuJobs = ref<GpuJob[]>([]);
const platformTasks = ref<TaskItem[]>([]);
const operationLogs = ref<OperationLog[]>([]);
const detailOpen = ref(false);
const detailLoading = ref(false);
const detailTitle = ref('');
const detailData = ref<any>(null);
const detailKind = ref<'gpu' | 'install' | 'platform' | 'run' | ''>('');
const detailId = ref('');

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
  }));
  const installRows: ExecutionRow[] = installJobs.value.map((job) => ({
    id: job.id,
    kind: 'install',
    name: `${hostName(job.host_id)} · 工具安装`,
    target: hostName(job.host_id),
    status: job.status,
    startedAt: job.created_at,
    finishedAt: job.updated_at,
    logs: job.logs,
    steps: job.steps,
    tools: job.tools,
    error: job.error,
  }));
  const gpuRows: ExecutionRow[] = gpuJobs.value.map((job) => ({
    id: job.id,
    kind: 'gpu',
    name: `${hostName(job.host_id)} · GPU ${job.kind === 'download' ? '下载' : job.kind === 'uninstall' ? '卸载' : '安装'}`,
    target: hostName(job.host_id),
    status: job.status,
    startedAt: job.created_at,
    finishedAt: job.finished_at || job.updated_at,
    logs: job.logs,
    steps: job.steps,
    tools: job.tools,
    error: job.error,
  }));
  return [...runRows, ...installRows, ...gpuRows].sort((left, right) => right.startedAt - left.startedAt);
});

const executionColumns = [
  { title: '任务名称', dataIndex: 'name', key: 'name' },
  { title: '主机 / 目标', dataIndex: 'target', key: 'target', width: 220 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 100 },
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

async function load() {
  loading.value = true;
  try {
    const [hostResult, runResult, installResult, gpuResult, taskResult, logResult] = await Promise.all([
      listStressHostsApi(),
      listStressRuntimeRunsApi(100),
      listStressInstallJobsApi(),
      listGpuJobsApi(),
      listTasksApi({ limit: 100 }),
      listOperationLogsApi(500),
    ]);
    hosts.value = hostResult.hosts ?? [];
    runs.value = runResult.runs ?? [];
    installJobs.value = installResult.jobs ?? [];
    gpuJobs.value = gpuResult.jobs ?? [];
    platformTasks.value = taskResult ?? [];
    operationLogs.value = logResult.logs ?? [];
  } finally {
    loading.value = false;
  }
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

usePolling(load, { interval: 3000 });
usePolling(refreshDetail, { interval: 1000, enabled: detailOpen });
load();
</script>

<template>
  <Page description="平台统一任务和日志：汇总压力测试任务、平台任务和全局操作审计。" title="任务和日志">
    <template #extra>
      <Button :loading="loading" @click="load">刷新</Button>
    </template>

    <Tabs v-model:active-key="activeTab">
      <Tabs.TabPane key="stress" tab="压力测试任务">
        <Card size="small" :title="`执行任务（${executionRows.length}）`">
          <template #extra>
            <Select v-model:value="exportFormat" :options="[{ label: 'Excel 报表', value: 'xlsx' }, { label: 'HTML 网页', value: 'html' }]" class="!w-36" size="small" />
          </template>
          <Table :columns="executionColumns" :data-source="executionRows" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 20 }">
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'status'">
                <Tag :color="statusMeta[record.status]?.color || 'default'">{{ statusMeta[record.status]?.label || record.status }}</Tag>
              </template>
              <template v-else-if="column.dataIndex === 'startedAt'">{{ formatTime(record.startedAt) }}</template>
              <template v-else-if="column.key === 'action'">
                <Space :size="4">
                  <Button size="small" type="link" @click="showExecution(record as ExecutionRow)">查看</Button>
                  <Button v-if="record.kind === 'run' && ['pending', 'running'].includes(record.status)" size="small" type="link" @click="stopRun(record as ExecutionRow)">停止</Button>
                  <Button v-if="record.kind === 'run' && ['done', 'stopped'].includes(record.status)" size="small" type="link" @click="exportStressRuntimeResultApi(record.id, exportFormat)">导出结果</Button>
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

    <Modal v-model:open="detailOpen" :title="detailTitle" width="960px" :footer="null">
      <Spin :spinning="detailLoading">
        <Alert v-if="detailData?.error" class="mb-3" type="error" show-icon :message="detailData.error" />
        <template v-if="Array.isArray(detailData?.logs)">
          <Card v-if="detailData.storage_report" size="small" class="mb-3" title="存储性能测试报告">
            <div class="grid grid-cols-2 gap-2 text-xs md:grid-cols-4">
              <div>设备型号：{{ detailData.storage_report.device.model }}</div>
              <div>序列号：{{ detailData.storage_report.device.serial }}</div>
              <div>文件系统：{{ detailData.storage_report.device.filesystem }}</div>
              <div>内核版本：{{ detailData.storage_report.device.kernel_version }}</div>
              <div>fio 版本：{{ detailData.storage_report.device.fio_version }}</div>
              <div>读写模式：{{ detailData.storage_report.parameters.rw }}</div>
              <div>块大小：{{ detailData.storage_report.parameters.bs }}</div>
              <div>iodepth：{{ detailData.storage_report.parameters.iodepth }}</div>
              <div>numjobs：{{ detailData.storage_report.parameters.numjobs }}</div>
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
              <div class="mb-2 font-medium">AS SSD Benchmark 测试</div>
              <Table :data-source="detailData.storage_report.as_ssd.tests" row-key="name" size="small" :pagination="false" :columns="[{ title: '测试项目', dataIndex: 'label' }, { title: 'MB/s', dataIndex: 'bandwidth_mib_s' }, { title: 'IOPS', dataIndex: 'iops' }, { title: '访问时间 (ms)', dataIndex: 'avg_latency_ms' }]" />
            </div>
          </Card>
          <div class="mb-3 grid grid-cols-2 gap-2 rounded bg-gray-50 p-3 text-xs dark:bg-gray-900">
            <div>状态：<strong>{{ statusMeta[detailData.status]?.label || detailData.status || '-' }}</strong></div>
            <div>开始时间：{{ formatTime(detailData.startedAt || detailData.started_at) }}</div>
            <div class="col-span-2 break-all">执行命令：{{ detailData.command || '安装 / 管理任务' }}</div>
          </div>
          <div class="mb-2 font-medium">执行过程日志</div>
          <pre class="max-h-[65vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in detailData.logs" :key="index" class="block whitespace-pre-wrap">{{ line }}</span><span v-if="!detailData.logs.length" class="text-gray-500">暂无执行日志</span></pre>
        </template>
        <pre v-else class="max-h-[65vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]">{{ JSON.stringify(detailData, null, 2) }}</pre>
      </Spin>
    </Modal>
  </Page>
</template>
