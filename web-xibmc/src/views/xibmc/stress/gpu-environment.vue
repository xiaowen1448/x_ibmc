<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';

import { Button, Card, Select, Space, Spin, Table, Tag, message } from 'ant-design-vue';

import { downloadGpuPackageApi, listGpuJobsApi, listGpuPackagesApi, listGpuProfilesApi, type GpuJob, type GpuPackage, type GpuProfile } from '#/api';

defineOptions({ name: 'XibmcStressGpuEnvironment' });

const systems = [
  { label: 'Ubuntu 22.04', value: 'ubuntu2204' },
  { label: 'Ubuntu 24.04', value: 'ubuntu2404' },
  { label: 'Kylin V10 SP3', value: 'kylin-v10' },
  { label: 'RHEL / Rocky / AlmaLinux 9', value: 'rhel9' },
  { label: '通用 Linux x86_64', value: 'generic' },
];

interface GpuProfileRow extends GpuProfile {
  driver?: GpuPackage;
  cuda?: GpuPackage;
  supported: boolean;
}

const profiles = ref<GpuProfile[]>([]);
const packages = ref<GpuPackage[]>([]);
const jobs = ref<GpuJob[]>([]);
const systemVersion = ref('ubuntu2204');
const loading = ref(false);
const downloading = ref('');
let timer: ReturnType<typeof setInterval> | undefined;

const hasRunningJob = computed(() => jobs.value.some((item) => item.status === 'running'));
const rows = computed(() => profiles.value.filter((item) => item.systems.includes(systemVersion.value)).map((item) => {
  const driver = packages.value.find((pkg) => pkg.kind === 'driver' && pkg.version === item.driver_version);
  const cuda = packages.value.find((pkg) => pkg.kind === 'cuda' && pkg.version === item.cuda_version);
  return { ...item, driver, cuda, supported: item.systems.includes(systemVersion.value) };
}));

const columns = [
  { title: 'NVIDIA 驱动 / CUDA 组合', dataIndex: 'name', key: 'name', width: 250 },
  { title: '适配 GPU 种类和型号', dataIndex: 'gpu_models', key: 'gpu_models', width: 300 },
  { title: '系统适配', dataIndex: 'supported', key: 'supported', width: 120 },
  { title: '驱动本地环境', dataIndex: 'driver', key: 'driver', width: 170 },
  { title: 'CUDA 本地环境', dataIndex: 'cuda', key: 'cuda', width: 170 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 220 },
];

function size(value = 0) {
  if (!value) return '0 B';
  const units = ['B', 'MiB', 'GiB'];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), 2);
  return `${(value / 1024 ** index).toFixed(1)} ${units[index]}`;
}

async function load() {
  loading.value = true;
  try {
    const [profileResult, packageResult, jobResult] = await Promise.all([
      listGpuProfilesApi(), listGpuPackagesApi(), listGpuJobsApi(),
    ]);
    profiles.value = profileResult.profiles ?? [];
    packages.value = packageResult.packages ?? [];
    jobs.value = jobResult.jobs ?? [];
  } finally {
    loading.value = false;
  }
}

async function refreshJobs() {
  const previous = new Map(jobs.value.map((item) => [item.id, item.status]));
  const nextJobs = (await listGpuJobsApi()).jobs ?? [];
  const finished = nextJobs.some((item) => previous.get(item.id) === 'running' && item.status !== 'running');
  jobs.value = nextJobs;
  if (finished) await load();
}

watch(hasRunningJob, (running) => {
  if (timer) clearInterval(timer);
  timer = running ? setInterval(() => { void refreshJobs(); }, 2000) : undefined;
});

async function download(profileValue: GpuProfile, component: 'driver' | 'cuda') {
  downloading.value = `${profileValue.id}:${component}`;
  try {
    await downloadGpuPackageApi(profileValue.id, component, systemVersion.value);
    message.success('下载任务已启动，完成后自动检测本地安装包');
    await refreshJobs();
  } finally {
    downloading.value = '';
  }
}

onMounted(load);
onUnmounted(() => {
  if (timer) clearInterval(timer);
});
</script>

<template>
  <Spin :spinning="loading">
    <Card size="small" title="NVIDIA GPU 驱动与 CUDA 开发环境">
      <template #extra>
        <Space wrap>
          <Select v-model:value="systemVersion" class="!w-56" :options="systems" @change="load" />
        </Space>
      </template>
      <Table :columns="columns" :data-source="rows" row-key="id" size="small" :pagination="false">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'">
            <strong>{{ record.name }}</strong>
            <div class="mt-1 text-xs text-gray-500">最低驱动 {{ record.minimum_driver }} · {{ record.arch }}</div>
          </template>
          <template v-else-if="column.dataIndex === 'gpu_models'">
            <Tag v-for="model in record.gpu_models" :key="model" color="blue">{{ model }}</Tag>
          </template>
          <template v-else-if="column.dataIndex === 'supported'">
            <Tag :color="record.supported ? 'success' : 'default'">{{ record.supported ? '已适配' : '未标注' }}</Tag>
          </template>
          <template v-else-if="column.dataIndex === 'driver' || column.dataIndex === 'cuda'">
            <template v-if="record[column.dataIndex]">
              <Tag color="success">本地已检测</Tag>
              <div class="mt-1 text-xs">{{ record[column.dataIndex].version }} · {{ size(record[column.dataIndex].size_bytes) }}</div>
            </template>
            <Tag v-else color="warning">本地缺失</Tag>
          </template>
          <template v-else-if="column.dataIndex === 'action'">
            <Space wrap :size="4">
              <Button size="small" :disabled="!record.supported || hasRunningJob" :loading="downloading === `${record.id}:driver`" @click="download(record as GpuProfileRow, 'driver')">下载驱动</Button>
              <Button size="small" :disabled="!record.supported || hasRunningJob" :loading="downloading === `${record.id}:cuda`" @click="download(record as GpuProfileRow, 'cuda')">下载 CUDA</Button>
            </Space>
          </template>
        </template>
      </Table>
    </Card>
  </Spin>
</template>
