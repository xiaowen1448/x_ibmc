<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Button,
  Card,
  Descriptions,
  DescriptionsItem,
  Drawer,
  Empty,
  Input,
  InputNumber,
  Select,
  Space,
  Table,
  message,
} from 'ant-design-vue';

import { usePolling } from '#/composables/usePolling';

import {
  cancelLogPullJobApi,
  createLogPullJobApi,
  deleteLogPullJobApi,
  getGpuCredentialApi,
  getLogPullJobApi,
  getLogPullPushInfoApi,
  listGpuCredentialsApi,
  listLogPullJobsApi,
  listLogSourcesApi,
  listOsConfigRecordsApi,
  previewLogFileApi,
  probeLogPullApi,
  retryLogPullJobApi,
  type LogPullJob,
  type LogSourceGroup,
  type OsConfigRecord,
} from '#/api';
import { downloadFile, openDownload } from '#/api/download';

import { confirmDialog } from '../shared/confirm';
import StatusTag from '../shared/StatusTag.vue';

defineOptions({ name: 'XibmcLogpull' });

const props = withDefaults(defineProps<{ embedded?: boolean }>(), { embedded: false });

const PRESETS = [
  { label: '全部日志', value: 'all' },
  { label: '系统日志', value: 'system' },
  { label: '系统服务日志', value: 'services' },
];

const groups = ref<LogSourceGroup[]>([]);
const credentials = ref<any[]>([]);
const jobs = ref<LogPullJob[]>([]);
const records = ref<OsConfigRecord[]>([]);
const loading = ref(false);
const submitting = ref(false);
const probing = ref(false);
const probeHint = ref('');
const statusFilter = ref('');
const detail = ref<LogPullJob | null>(null);
const detailOpen = ref(false);
const previewPath = ref('');
const previewText = ref('');
const previewOpen = ref(false);
const previewLoading = ref(false);
const pushInfo = ref<Record<string, any> | null>(null);

const form = ref({
  name: '',
  host: '',
  port: 22,
  username: 'root',
  password: '',
  credentialId: '',
  os: 'linux' as 'auto' | 'linux' | 'windows',
  transport: 'auto' as 'auto' | 'ssh' | 'winrm',
  preset: 'system',
  maxBytes: 512,
  maxFiles: 2000,
  recordId: '',
});

const allKeys = computed(() =>
  groups.value.flatMap((group) => group.items.map((item) => item.key)),
);
const systemKeys = computed(() =>
  groups.value
    .filter((group) => ['系统日志', '事件日志'].includes(group.group))
    .flatMap((group) => group.items.map((item) => item.key)),
);
const serviceKeys = computed(() =>
  groups.value
    .flatMap((group) => group.items)
    .filter((item) => item.key.includes('service') || item.key.includes('failed-units'))
    .map((item) => item.key),
);
const selectedKeys = computed(() => {
  if (form.value.preset === 'all') return allKeys.value;
  if (form.value.preset === 'services') return serviceKeys.value;
  return systemKeys.value;
});

const credentialOptions = computed(() => [
  { label: '手动填写 SSH 凭据', value: '' },
  ...credentials.value.map((item) => ({
    label: `${item.name}（${item.username}@${item.host}:${item.port}）`,
    value: item.id,
  })),
]);
const recordOptions = computed(() => [
  { label: '不关联采集记录', value: '' },
  ...records.value.map((item) => ({ label: `${item.name}（${item.host}）`, value: item.id })),
]);

const statusOptions = [
  { label: '全部状态', value: '' },
  { label: '进行中', value: 'running' },
  { label: '成功', value: 'ok' },
  { label: '失败', value: 'failed' },
];

const jobColumns = [
  { title: '名称', dataIndex: 'name', width: 150, ellipsis: true },
  { title: '主机', dataIndex: 'host', width: 150 },
  { title: '系统', dataIndex: 'os_family', width: 90 },
  { title: '状态', dataIndex: 'status', width: 110 },
  { title: '文件', dataIndex: 'file_count', width: 70 },
  { title: '大小', dataIndex: 'total_bytes', width: 100 },
  { title: '时间', dataIndex: 'created_at', width: 170 },
  { title: '操作', dataIndex: 'actions', width: 230, fixed: 'right' as const },
];

const fileColumns = [
  { title: '文件', dataIndex: 'path' },
  { title: '来源', dataIndex: 'source', width: 160 },
  { title: '大小', dataIndex: 'size', width: 100 },
  { title: '操作', dataIndex: 'actions', width: 90, fixed: 'right' as const },
];

function humanSize(bytes?: number): string {
  if (!bytes) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}

async function loadMeta() {
  const [sourceRes, credentialRes, recordRes] = await Promise.all([
    listLogSourcesApi(),
    listGpuCredentialsApi(),
    listOsConfigRecordsApi(),
  ]);
  groups.value = sourceRes.items ?? [];
  credentials.value = credentialRes.credentials ?? credentialRes.items ?? [];
  records.value = recordRes.records ?? [];
}

function applyRecord(id: string) {
  const record = records.value.find((item) => item.id === id);
  if (!record) return;
  form.value.host = record.host;
  form.value.name = record.name;
  form.value.username = record.username || 'root';
  form.value.os = 'linux';
}

async function loadJobs() {
  loading.value = true;
  try {
    const res = await listLogPullJobsApi({ limit: 200, status: statusFilter.value || undefined });
    jobs.value = res.items ?? [];
  } finally {
    loading.value = false;
  }
}

async function applyCredential(id: string) {
  if (!id) return;
  const res = await getGpuCredentialApi(id);
  const credential = res.credential ?? res;
  form.value.host = credential.host ?? '';
  form.value.port = Number(credential.port ?? 22);
  form.value.username = credential.username ?? 'root';
  form.value.password = credential.password ?? '';
}

const hasRunning = computed(() =>
  jobs.value.some((job) => job.status === 'pending' || job.status === 'running'),
);

usePolling(loadJobs, { interval: 3000, enabled: hasRunning });

async function doProbe() {
  if (!form.value.host) {
    message.warning('请先填写目标主机');
    return;
  }
  probing.value = true;
  try {
    const res = await probeLogPullApi({
      host: form.value.host,
      port: form.value.port,
      os_family: form.value.os,
      transport: form.value.transport,
    });
    probeHint.value = `可用通道：${res.chosen?.transport ?? '无'}（端口 ${res.chosen?.port ?? '—'}）`;
  } finally {
    probing.value = false;
  }
}

async function submit() {
  if (!form.value.host) {
    message.warning('请填写目标主机或选择 SSH 凭据');
    return;
  }
  if (!selectedKeys.value.length) {
    message.warning('当前预设没有可用日志源');
    return;
  }
  submitting.value = true;
  try {
    await createLogPullJobApi({
      name: form.value.name || form.value.host,
      host: form.value.host,
      record_id: form.value.recordId || undefined,
      port: form.value.port,
      os_family: form.value.os,
      transport: form.value.transport,
      username: form.value.username,
      password: form.value.password,
      sources: selectedKeys.value,
      limits: {
        max_bytes: form.value.maxBytes * 1024 * 1024,
        max_files: form.value.maxFiles,
      },
    });
    message.success('拉取任务已创建，完成后自动打包');
    await loadJobs();
  } finally {
    submitting.value = false;
  }
}

async function showDetail(job: LogPullJob) {
  detailOpen.value = true;
  detail.value = null;
  previewPath.value = '';
  previewText.value = '';
  detail.value = await getLogPullJobApi(job.id);
}

async function previewFile(path: string) {
  if (!detail.value) return;
  previewPath.value = path;
  previewText.value = '';
  previewLoading.value = true;
  const child = window.open('', '_blank', 'width=1100,height=760');
  if (!child) {
    previewOpen.value = true;
  } else {
    child.document.title = `日志预览 · ${path}`;
    const output = child.document.createElement('pre');
    output.textContent = '正在加载日志…';
    output.style.margin = '16px';
    output.style.whiteSpace = 'pre-wrap';
    output.style.overflow = 'auto';
    output.style.height = 'calc(100vh - 32px)';
    output.style.fontSize = '12px';
    child.document.body.append(output);
    try {
      previewText.value = await previewLogFileApi(detail.value.id, path);
      output.textContent = previewText.value || '暂无日志内容';
    } catch (error: any) {
      output.textContent = error?.message || '日志预览失败';
    } finally {
      previewLoading.value = false;
      child.focus();
    }
    return;
  }
  try {
    previewText.value = await previewLogFileApi(detail.value.id, path);
  } catch (error: any) {
    message.error(error?.message || '日志预览失败');
  } finally {
    previewLoading.value = false;
  }
}

async function downloadJob(job: LogPullJob) {
  await downloadFile(`/log-pull/jobs/${job.id}/download`, {
    filename: `${job.name || job.host || job.id}.zip`,
  });
}

async function retry(job: LogPullJob) {
  await retryLogPullJobApi(job.id);
  message.success('已重新入队');
  await loadJobs();
}

async function cancel(job: LogPullJob) {
  await cancelLogPullJobApi(job.id);
  message.success('已取消');
  await loadJobs();
}

async function remove(job: LogPullJob) {
  const ok = await confirmDialog({
    title: '删除任务',
    content: '确认删除任务及其归档文件？',
    danger: true,
  });
  if (!ok) return;
  await deleteLogPullJobApi(job.id);
  message.success('已删除');
  await loadJobs();
}

onMounted(async () => {
  await Promise.all([loadMeta(), loadJobs(), getLogPullPushInfoApi().then((res) => (pushInfo.value = res))]);
});
</script>

<template>
  <component
    :is="props.embedded ? 'div' : Page"
    title="日志功能"
  >
    <Card class="mb-4" size="small" title="新建拉取任务">
      <div class="grid grid-cols-1 gap-4 lg:grid-cols-[1.2fr_1fr]">
        <div class="flex flex-col gap-3">
          <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">关联主机采集记录</span>
              <Select v-model:value="form.recordId" :options="recordOptions" @change="(value: any) => applyRecord(String(value || ''))" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">SSH 凭据</span>
              <Select v-model:value="form.credentialId" :options="credentialOptions" @change="(value: any) => applyCredential(String(value || ''))" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">日志类型</span>
              <Select v-model:value="form.preset" :options="PRESETS" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">目标 IP / 主机名</span>
              <Input v-model:value="form.host" placeholder="192.168.10.11" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">系统</span>
              <Select v-model:value="form.os" :options="[{ label: '自动识别', value: 'auto' }, { label: 'Linux', value: 'linux' }]" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">用户名</span>
              <Input v-model:value="form.username" placeholder="root / Administrator" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">密码</span>
              <Input v-model:value="form.password" type="password" />
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <Button :loading="submitting" type="primary" @click="submit">开始拉取并打包</Button>
            <Button :loading="probing" @click="doProbe">测试连通性</Button>
            <span class="text-xs text-gray-500">已选择 {{ selectedKeys.length }} 个日志源</span>
          </div>
          <span v-if="probeHint" class="text-xs text-gray-500">{{ probeHint }}</span>
        </div>

        <details class="rounded-md border p-3 text-xs">
          <summary class="cursor-pointer font-medium">高级参数（通常无需修改）</summary>
          <div class="mt-3 grid grid-cols-2 gap-3">
            <div class="flex flex-col gap-1">
              <span>端口</span>
              <InputNumber v-model:value="form.port" :min="1" :max="65535" class="!w-full" size="small" />
            </div>
            <div class="flex flex-col gap-1">
              <span>通道</span>
              <Select v-model:value="form.transport" :options="[{ label: '自动', value: 'auto' }, { label: 'SSH', value: 'ssh' }, { label: 'WinRM', value: 'winrm' }]" size="small" />
            </div>
            <div class="flex flex-col gap-1">
              <span>体积上限(MB)</span>
              <InputNumber v-model:value="form.maxBytes" :min="1" class="!w-full" size="small" />
            </div>
            <div class="flex flex-col gap-1">
              <span>文件数上限</span>
              <InputNumber v-model:value="form.maxFiles" :min="1" class="!w-full" size="small" />
            </div>
          </div>
        </details>
      </div>
    </Card>

    <Card size="small" title="拉取任务">
      <template #extra>
        <Select v-model:value="statusFilter" :options="statusOptions" class="!w-32" size="small" @change="loadJobs" />
      </template>
      <Table
        :columns="jobColumns"
        :data-source="jobs"
        :loading="loading"
        :pagination="{ pageSize: 10, showSizeChanger: false }"
        row-key="id"
        size="small"
        :scroll="{ x: 1100 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'status'">
            <StatusTag :status="record.status" />
            <div v-if="record.message" class="max-w-56 truncate text-xs text-gray-400" :title="record.message">
              {{ record.message }}
            </div>
          </template>
          <template v-else-if="column.dataIndex === 'total_bytes'">
            {{ humanSize(record.total_bytes) }}
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Space :size="4" wrap>
              <Button v-if="record.status === 'ok'" size="small" type="link" @click="showDetail(record as LogPullJob)">详情</Button>
              <Button v-if="record.status === 'ok'" size="small" type="link" @click="downloadJob(record as LogPullJob)">下载 ZIP</Button>
              <Button v-if="record.status === 'failed'" size="small" type="link" @click="retry(record as LogPullJob)">重试</Button>
              <Button v-if="record.status === 'pending' || record.status === 'running'" size="small" type="link" @click="cancel(record as LogPullJob)">停止</Button>
              <Button danger size="small" type="link" @click="remove(record as LogPullJob)">删除</Button>
            </Space>
          </template>
        </template>
      </Table>
      <Empty v-if="!jobs.length" description="暂无拉取任务" />
    </Card>

    <Card class="mt-4" size="small" title="推送模式（隔离网络）">
      <details>
        <summary class="cursor-pointer text-xs text-gray-500">目标机无法主动连接时，下载脚本推送到平台</summary>
        <div class="mt-3 flex flex-wrap gap-2">
          <Button @click="openDownload('/log-pull/push-script/windows')">下载 Windows 脚本</Button>
          <Button @click="openDownload('/log-pull/push-script/linux')">下载 Linux 脚本</Button>
        </div>
        <div v-if="pushInfo" class="mt-2 text-xs text-gray-500">
          上传地址：{{ pushInfo.upload_url || '—' }}
        </div>
      </details>
    </Card>

    <Drawer v-model:open="detailOpen" :title="detail?.name || '任务详情'" placement="right" width="760px">
      <Empty v-if="!detail" description="加载中…" />
      <template v-else>
        <Descriptions bordered :column="2" size="small">
          <DescriptionsItem label="状态"><StatusTag :status="detail.status" /></DescriptionsItem>
          <DescriptionsItem label="通道">{{ detail.transport_used || detail.transport || '—' }}</DescriptionsItem>
          <DescriptionsItem label="文件数">{{ detail.file_count ?? 0 }}</DescriptionsItem>
          <DescriptionsItem label="总体积">{{ humanSize(detail.total_bytes) }}</DescriptionsItem>
          <DescriptionsItem :span="2" label="消息">{{ detail.message || '—' }}</DescriptionsItem>
        </Descriptions>
        <div class="mb-2 mt-4 flex items-center">
          <span class="text-sm font-medium">文件清单</span>
          <Button class="ml-auto" size="small" type="primary" @click="downloadJob(detail)">下载归档</Button>
        </div>
        <Table :columns="fileColumns" :data-source="detail.files ?? []" :pagination="false" row-key="path" size="small">
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'size'">{{ humanSize(record.size) }}</template>
            <template v-else-if="column.dataIndex === 'actions'">
              <Button size="small" type="link" @click="previewFile(record.path)">预览</Button>
            </template>
          </template>
        </Table>
      </template>
    </Drawer>
    <Modal v-model:open="previewOpen" :title="previewPath" width="1000px" :footer="null">
      <Spin :spinning="previewLoading">
        <pre class="max-h-[65vh] min-h-48 overflow-auto rounded-md bg-[#0f172a] p-3 text-xs leading-5 text-[#d4d4d4]">{{ previewText || '暂无日志内容' }}</pre>
      </Spin>
    </Modal>
  </component>
</template>
