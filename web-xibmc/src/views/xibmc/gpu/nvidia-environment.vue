<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';

import { Alert, AutoComplete, Button, Card, Cascader, Form, Input, Modal, Popconfirm, Select, Space, Spin, Table, Tag, message } from 'ant-design-vue';

import { checkGpuCompatibilityApi, cleanGpuDownloadApi, deleteGpuProfileApi, downloadGpuPackageApi, getOfficialGpuCacheApi, getOfficialGpuUpdateStatusApi, listGpuJobsApi, listGpuPackagesApi, listGpuProfilesApi, listOfficialGpuVersionsApi, pauseGpuDownloadApi, resolveOfficialGpuUrlsApi, resumeGpuDownloadApi, saveGpuProfileApi, startOfficialGpuUpdateApi, updateGpuProfileApi, type GpuJob, type GpuPackage, type GpuProfile } from '#/api';

defineOptions({ name: 'XibmcNvidiaGpuEnvironment' });

const systemCategories = ref<{ id: string; label: string; versions: { id: string; label: string; available?: boolean }[] }[]>([
  { id: 'ubuntu', label: 'Ubuntu', versions: [{ id: 'ubuntu2204', label: '22.04' }, { id: 'ubuntu2404', label: '24.04' }] },
  { id: 'rhel', label: 'RHEL', versions: [{ id: 'rhel7', label: '7' }, { id: 'rhel8', label: '8' }, { id: 'rhel9', label: '9' }, { id: 'rhel10', label: '10' }] },
  { id: 'openeuler', label: 'openEuler', versions: [{ id: 'openeuler2203', label: '22.03 LTS' }, { id: 'openeuler2203sp3', label: '22.03 SP3' }, { id: 'openeuler2203sp4', label: '22.03 SP4' }, { id: 'openeuler2403', label: '24.03 LTS' }] },
  { id: 'kylin', label: 'Kylin', versions: [{ id: 'kylin-v10', label: 'V10 SP3' }, { id: 'kylin-v11', label: 'V11' }] },
]);

interface GpuProfileRow extends GpuProfile {
  driver?: GpuPackage;
  cuda?: GpuPackage;
  supported: boolean;
}

const profiles = ref<GpuProfile[]>([]);
const packages = ref<GpuPackage[]>([]);
const jobs = ref<GpuJob[]>([]);
const packageDirectories = ref<string[]>([]);
const systemVersion = ref('ubuntu2204');
const loading = ref(false);
const downloading = ref('');
const profileModalOpen = ref(false);
const editingProfileId = ref('');
const profileSaving = ref(false);
const officialLoading = ref(false);
const updatePolling = ref(false);
const profileFormRef = ref<any>();
const officialDrivers = ref<string[]>([]);
const officialCudaVersions = ref<string[]>([]);
const officialUpdatedAt = ref(0);
const nameManuallyEdited = ref(false);
const compatibilityChecking = ref(false);
const compatibilityResult = ref<{ compatible: boolean; verified: boolean; minimum_driver: string; message: string } | null>(null);
const keyword = ref('');
const profileForm = ref({
  system_category: 'ubuntu', target_system: 'ubuntu2204', name: '', driver_version: '', cuda_version: '', arch: 'x86_64',
  driver_url: '', cuda_url: '', systems: ['ubuntu2204', 'kylin-v10', 'rhel9', 'generic'], gpu_models: [] as string[],
});
const commonGpuModels = ['NVIDIA L20', 'NVIDIA L40', 'NVIDIA H20', 'NVIDIA H100', 'NVIDIA H200', 'NVIDIA A100', 'NVIDIA A800', 'NVIDIA V100', 'NVIDIA T4', 'NVIDIA RTX 4090', 'NVIDIA RTX 4080', 'NVIDIA B200', 'NVIDIA GB200'];
const components = ['driver', 'cuda'] as const;
let timer: ReturnType<typeof setInterval> | undefined;
let compatibilityTimer: ReturnType<typeof setTimeout> | undefined;

const hasRunningJob = computed(() => jobs.value.some((item) => item.status === 'running'
  || Object.values(item.component_progress ?? {}).some((state) => state.status === 'downloading')));
function systemMatches(systems: string[], target: string) {
  if (systems.includes(target)) return true;
  return target.startsWith('openeuler2203') && systems.some((system) => system.startsWith('openeuler2203'));
}
const latestDownloadJob = (profileId: string, component: 'driver' | 'cuda') => jobs.value.find((item) => {
  if (item.kind !== 'download' || item.profile?.id !== profileId) return false;
  if (item.components?.length && item.components.length !== 1) return false;
  const jobComponents = item.components?.length
    ? item.components
    : item.component_progress
      ? Object.keys(item.component_progress)
      : item.package
        ? [item.package.kind]
        : [];
  return jobComponents.includes(component);
});
const canSave = computed(() => Boolean(profileForm.value.gpu_models.length && compatibilityResult.value?.compatible && !compatibilityChecking.value));
const rows = computed(() => profiles.value.map((item) => {
  const driver = packages.value.find((pkg) => pkg.kind === 'driver' && pkg.version === item.driver_version && pkg.directory.endsWith(item.name))
    || packages.value.find((pkg) => pkg.kind === 'driver' && pkg.version === item.driver_version);
  const cuda = packages.value.find((pkg) => pkg.kind === 'cuda' && pkg.version === item.cuda_version && pkg.directory.endsWith(item.name))
    || packages.value.find((pkg) => pkg.kind === 'cuda' && pkg.version === item.cuda_version);
  return {
    ...item, driver, cuda,
    localValid: Boolean(driver?.valid && cuda?.valid),
    supported: systemMatches(item.systems, systemVersion.value),
  };
}));
const filteredRows = computed(() => {
  const query = keyword.value.trim().toLowerCase();
  if (!query) return rows.value;
  return rows.value.filter((item) => [
    item.name,
    item.driver_version,
    item.cuda_version,
    ...item.systems.map((system) => systemVersionLabel(system)),
  ].join(' ').toLowerCase().includes(query));
});
const matchingProfiles = computed(() => profiles.value.filter((item) => {
  const matchesSystem = systemMatches(item.systems, profileForm.value.target_system);
  const selectedModels = profileForm.value.gpu_models;
  const gpuMatches = !selectedModels.length || selectedModels.some((model) => item.gpu_models.includes(model));
  return matchesSystem && gpuMatches;
}));
const gpuModelOptions = computed(() => [...new Set([
  ...commonGpuModels,
  ...profiles.value.filter((item) => systemMatches(item.systems, profileForm.value.target_system)).flatMap((item) => item.gpu_models),
])].map((value) => ({ label: value, value })));
const driverVersionOptions = computed(() => [...new Set([
  ...(officialDrivers.value.length ? matchingProfiles.value.filter((item) => officialDrivers.value.includes(item.driver_version)).map((item) => item.driver_version) : matchingProfiles.value.map((item) => item.driver_version)),
  ...officialDrivers.value,
])].map((value) => ({ value })));
const cudaVersionOptions = computed(() => [...new Set([
  ...(officialCudaVersions.value.length ? matchingProfiles.value.filter((item) => officialCudaVersions.value.includes(item.cuda_version)).map((item) => item.cuda_version) : matchingProfiles.value.map((item) => item.cuda_version)),
  ...officialCudaVersions.value,
])].map((value) => ({ value })));
const systemCascadeOptions = computed(() => systemCategories.value.map((category) => ({
  label: category.label,
  value: category.id,
  children: category.versions.map((version) => ({ label: version.label, value: version.id, disabled: version.available === false })),
})));
const selectedSystemPaths = ref<string[][]>([]);

function syncSelectedSystemPaths() {
  selectedSystemPaths.value = profileForm.value.systems.map((systemId) => {
    const category = systemCategories.value.find((item) => item.versions.some((version) => version.id === systemId));
    return [category?.id || systemId, systemId];
  });
}

watch(selectedSystemPaths, (paths) => {
  const selected = paths.filter((path) => Array.isArray(path) && path.length);
  profileForm.value.systems = selected.map((path) => String(path.at(-1) || '')).filter(Boolean);
  profileForm.value.system_category = selected.length ? String(selected[0]?.[0] || '') : '';
  profileForm.value.target_system = profileForm.value.systems[0] || '';
});

function mergeSystemCategories(primary: { id: string; label: string; versions: { id: string; label: string }[] }[], fallback: { id: string; label: string; versions: { id: string; label: string }[] }[]) {
  const allowed = new Set(['ubuntu', 'rhel', 'openeuler', 'kylin']);
  const result = primary.map((category) => ({
    ...category,
    versions: [...new Map(category.versions.map((version) => [version.id, version])).values()],
  }));
  for (const category of fallback) {
    const existing = result.find((item) => item.id === category.id);
    if (!existing) {
      result.push(category);
      continue;
    }
    existing.versions = [...new Map([...existing.versions, ...category.versions].map((version) => [version.id, version])).values()];
  }
  return result.filter((item) => allowed.has(item.id));
}

const columns = [
  { title: 'NVIDIA 驱动 / CUDA 组合', dataIndex: 'name', key: 'name', width: 250 },
  { title: '适配 GPU 种类和型号', dataIndex: 'gpu_models', key: 'gpu_models', width: 300 },
  { title: '系统版本', dataIndex: 'supported', key: 'supported', width: 220 },
  { title: '本地环境', dataIndex: 'localValid', key: 'localValid', width: 240 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 160 },
];

function systemVersionLabel(systemId: string) {
  for (const category of systemCategories.value) {
    const version = category.versions.find((item) => item.id === systemId);
    if (version) return `${category.label} ${version.label}`;
  }
  return systemId;
}

function profileSystemVersions(profile: GpuProfile) {
  return `${profile.systems.map(systemVersionLabel).join('、')}${profile.arch ? ` · ${profile.arch}` : ''}`;
}

async function load() {
  loading.value = true;
  try {
    const [profileResult, packageResult, jobResult] = await Promise.all([
      listGpuProfilesApi(), listGpuPackagesApi(), listGpuJobsApi(),
    ]);
    profiles.value = profileResult.profiles ?? [];
    packages.value = packageResult.packages ?? [];
    packageDirectories.value = packageResult.directories ?? [];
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

watch(
  () => [profileForm.value.driver_version, profileForm.value.cuda_version, profileForm.value.arch],
  () => {
    syncGeneratedName();
    compatibilityResult.value = null;
    if (compatibilityTimer) clearTimeout(compatibilityTimer);
    if (!profileForm.value.driver_version || !profileForm.value.cuda_version) return;
    compatibilityChecking.value = true;
    compatibilityTimer = setTimeout(async () => {
      try {
        compatibilityResult.value = await checkGpuCompatibilityApi(profileForm.value.driver_version, profileForm.value.cuda_version);
      } catch (error: any) {
        compatibilityResult.value = { compatible: false, verified: false, minimum_driver: '', message: error?.message || '兼容性校验失败' };
      } finally {
        compatibilityChecking.value = false;
      }
    }, 300);
  },
);

async function toggleDownload(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  downloading.value = `${profileValue.id}:${component}`;
  try {
    const existing = latestDownloadJob(profileValue.id, component);
    if (isComponentDownloading(profileValue, component)) {
      await pauseDownload(profileValue, component);
      return;
    } else if (existing && ['paused', 'stopped'].includes(existing.status)) {
      await resumeGpuDownloadApi(existing.id);
      message.success('下载已继续');
    } else {
      if (existing?.status === 'done') {
        await cleanGpuDownloadApi(existing.id);
        message.success('已清理旧任务文件，开始重新下载');
      }
      await downloadGpuPackageApi(profileValue.id, component, profileValue.systems[0] || 'generic');
      message.success(`${component === 'driver' ? 'NVIDIA 驱动' : 'CUDA'} 下载任务已启动`);
    }
    await refreshJobs();
  } finally {
    downloading.value = '';
  }
}

async function pauseDownload(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  const existing = latestDownloadJob(profileValue.id, component);
  if (!existing || !isComponentDownloading(profileValue, component)) return;
  await pauseGpuDownloadApi(existing.id);
  message.success('下载已暂停');
  await refreshJobs();
}

function componentPackage(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  return component === 'driver' ? profileValue.driver : profileValue.cuda;
}

function componentVersion(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  return component === 'driver' ? profileValue.driver_version : profileValue.cuda_version;
}

function componentProgress(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  return latestDownloadJob(profileValue.id, component)?.component_progress?.[component];
}

function isComponentDownloading(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  const job = latestDownloadJob(profileValue.id, component);
  return job?.status === 'running' || componentProgress(profileValue, component)?.status === 'downloading';
}

function downloadIconState(profileValue: GpuProfileRow, component: 'driver' | 'cuda'): 'download' | 'pause' | 'done' | 'retry' {
  const job = latestDownloadJob(profileValue.id, component);
  if (isComponentDownloading(profileValue, component)) {
    const state = componentProgress(profileValue, component);
    return state?.status === 'done' && state.package?.valid ? 'done' : 'pause';
  }
  if (job?.status === 'failed') return 'retry';
  return componentPackage(profileValue, component)?.valid ? 'done' : 'download';
}

function downloadStatusText(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  const job = latestDownloadJob(profileValue.id, component);
  const state = componentProgress(profileValue, component);
  const packageInfo = componentPackage(profileValue, component);
  if (isComponentDownloading(profileValue, component)) {
    if (state?.status === 'done' && state.package?.valid) return `已完成 · ${componentVersion(profileValue, component)}`;
    return `${state?.percent || 0}% 下载中`;
  }
  if (job?.status === 'paused') return `已暂停 ${state?.percent || 0}%`;
  if (job?.status === 'stopped') return '已停止';
  if (packageInfo?.valid) return `已完成 · ${componentVersion(profileValue, component)}`;
  if (job?.status === 'failed') return '下载失败';
  return packageInfo ? '本地损坏' : '本地缺失';
}

function downloadStatusClass(profileValue: GpuProfileRow, component: 'driver' | 'cuda') {
  if (downloadIconState(profileValue, component) === 'done') return 'text-green-600';
  if (isComponentDownloading(profileValue, component)) return 'text-blue-600';
  if (latestDownloadJob(profileValue.id, component)?.status === 'failed') return 'text-red-600';
  return 'text-gray-500';
}

function openProfileModal() {
  editingProfileId.value = '';
  nameManuallyEdited.value = false;
  const category = systemCategories.value.find((item) => item.versions.some((version) => version.id === systemVersion.value));
  profileForm.value = {
    system_category: category?.id || 'ubuntu', target_system: systemVersion.value, name: '', driver_version: '', cuda_version: '', arch: 'x86_64',
    driver_url: '', cuda_url: '', systems: [systemVersion.value], gpu_models: [],
  };
  syncSelectedSystemPaths();
  profileModalOpen.value = true;
  void loadOfficialVersions(false);
}

function openEditProfile(profileValue: GpuProfile) {
  editingProfileId.value = profileValue.id;
  nameManuallyEdited.value = true;
  const category = systemCategories.value.find((item) => item.versions.some((version) => version.id === profileValue.systems[0]));
  profileForm.value = {
    system_category: category?.id || 'ubuntu',
    target_system: profileValue.systems[0] || 'ubuntu2204',
    name: profileValue.name,
    driver_version: profileValue.driver_version,
    cuda_version: profileValue.cuda_version,
    arch: profileValue.arch,
    driver_url: profileValue.driver_url,
    cuda_url: profileValue.cuda_url,
    systems: [...profileValue.systems],
    gpu_models: [...profileValue.gpu_models],
  };
  syncSelectedSystemPaths();
  profileModalOpen.value = true;
  void loadOfficialVersions(false);
}

function applyOfficialCatalog(catalog: any) {
  officialDrivers.value = catalog?.driver_versions || [];
  officialCudaVersions.value = catalog?.cuda_versions || [];
  systemCategories.value = mergeSystemCategories(catalog?.systems || [], [
    { id: 'ubuntu', label: 'Ubuntu', versions: [{ id: 'ubuntu2204', label: '22.04' }, { id: 'ubuntu2404', label: '24.04' }] },
    { id: 'rhel', label: 'RHEL', versions: [{ id: 'rhel7', label: '7' }, { id: 'rhel8', label: '8' }, { id: 'rhel9', label: '9' }, { id: 'rhel10', label: '10' }] },
    { id: 'openeuler', label: 'openEuler', versions: [{ id: 'openeuler2203', label: '22.03 LTS' }, { id: 'openeuler2203sp3', label: '22.03 SP3' }, { id: 'openeuler2203sp4', label: '22.03 SP4' }, { id: 'openeuler2403', label: '24.03 LTS' }] },
    { id: 'kylin', label: 'Kylin', versions: [{ id: 'kylin-v10', label: 'V10 SP3' }, { id: 'kylin-v11', label: 'V11' }] },
  ]);
  officialUpdatedAt.value = catalog?.updated_at || 0;
}

async function loadOfficialVersions(refresh: boolean, resolveDefaults = false) {
  officialLoading.value = true;
  try {
    const updateStatus = await getOfficialGpuUpdateStatusApi().catch(() => null);
    if (updateStatus?.job?.status === 'running') {
      void pollOfficialUpdate();
      return;
    }
    const catalog = refresh
      ? await listOfficialGpuVersionsApi(true, profileForm.value.arch)
      : await getOfficialGpuCacheApi();
    applyOfficialCatalog(catalog);
    if (resolveDefaults) {
      if (!profileForm.value.driver_version) profileForm.value.driver_version = catalog.driver_versions?.[0] || '';
      if (!profileForm.value.cuda_version) profileForm.value.cuda_version = catalog.cuda_versions?.[0] || '';
      syncGeneratedName();
      try {
        await resolveOfficial();
      } catch (error: any) {
        message.warning(error?.message || '官方下载地址解析失败，可手动填写');
      }
    }
    message.success(refresh ? '官方版本和系统支持目录已更新并保存到本地缓存' : '已读取本地官方版本缓存');
  } finally {
    officialLoading.value = false;
  }
}

async function updateOfficialVersions() {
  officialLoading.value = true;
  try {
    const result = await startOfficialGpuUpdateApi();
    await pollOfficialUpdate(result.job.id);
  } catch (error: any) {
    message.error(error?.message || '联网更新失败');
    officialLoading.value = false;
  }
}

async function pollOfficialUpdate(jobId = '') {
  if (updatePolling.value) return;
  updatePolling.value = true;
  officialLoading.value = true;
  try {
    while (true) {
      const status = await getOfficialGpuUpdateStatusApi();
      const job = status.job;
      if (!job || (jobId && job.id !== jobId)) break;
      if (job.status === 'success') {
        await loadOfficialVersions(false, true);
        message.success('NVIDIA 官方数据已更新并保存到 JSON 和本地缓存');
        break;
      }
      if (job.status === 'error') {
        message.error(job.message || 'NVIDIA 官方数据更新失败');
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
  } catch (error: any) {
    message.error(error?.message || '查询 NVIDIA 更新状态失败');
  } finally {
    updatePolling.value = false;
    officialLoading.value = false;
  }
}

function officialUpdateTime() {
  return officialUpdatedAt.value
    ? new Date(officialUpdatedAt.value * 1000).toLocaleString('zh-CN', { hour12: false })
    : '尚未更新';
}

async function resolveOfficial() {
  if (!profileForm.value.driver_version || !profileForm.value.cuda_version) return;
  const urls = await resolveOfficialGpuUrlsApi(profileForm.value.driver_version, profileForm.value.cuda_version, profileForm.value.arch);
  profileForm.value.driver_url = urls.driver_url;
  profileForm.value.cuda_url = urls.cuda_url;
  syncGeneratedName();
}

function syncGeneratedName() {
  if (nameManuallyEdited.value) return;
  if (!profileForm.value.driver_version || !profileForm.value.cuda_version) return;
  profileForm.value.name = `NVIDIA ${profileForm.value.driver_version} + CUDA ${profileForm.value.cuda_version} (${profileForm.value.arch})`;
}

function validateProfileName(_rule: unknown, value: string) {
  if (!value) return Promise.resolve();
  const duplicate = profiles.value.some((item) => item.id !== editingProfileId.value && item.name.trim().toLowerCase() === value.trim().toLowerCase());
  return duplicate ? Promise.reject(new Error('组合名称已存在，请更换名称')) : Promise.resolve();
}

function minimumDriverForCuda(version: string) {
  return compatibilityResult.value?.minimum_driver || ({ '12.4': '550.54.15', '12.8': '525.60.13', '13.0': '580.65.06' } as Record<string, string>)[version] || profileForm.value.driver_version;
}

async function saveProfile() {
  if (!canSave.value) {
    message.warning(compatibilityResult.value?.message || '请等待驱动和 CUDA 兼容性校验完成');
    return;
  }
  const values = await profileFormRef.value.validate();
  profileSaving.value = true;
  try {
    const payload = {
      ...values,
      minimum_driver: minimumDriverForCuda(profileForm.value.cuda_version),
      reference: '',
      systems: profileForm.value.systems,
      gpu_models: profileForm.value.gpu_models,
    };
    if (editingProfileId.value) await updateGpuProfileApi(editingProfileId.value, payload);
    else await saveGpuProfileApi(payload);
    profileModalOpen.value = false;
    message.success('NVIDIA 驱动 / CUDA 组合已保存');
    await load();
  } finally {
    profileSaving.value = false;
  }
}

async function deleteProfile(profileValue: GpuProfile) {
  await deleteGpuProfileApi(profileValue.id);
  message.success('组合配置已删除');
  await load();
}

onMounted(load);
onUnmounted(() => {
  if (timer) clearInterval(timer);
  if (compatibilityTimer) clearTimeout(compatibilityTimer);
});
</script>

<template>
  <Spin :spinning="loading">
    <Card size="small">
      <template #title>
        <div class="flex items-center gap-2">
          <span>NVIDIA GPU驱动管理</span>
        </div>
      </template>
      <template #extra>
        <div class="ml-auto flex items-center gap-2">
          <Input v-model:value="keyword" class="w-80" allow-clear placeholder="搜索名称、驱动、CUDA 或系统版本" />
          <Button type="primary" @click="openProfileModal">添加 NVIDIA 驱动 / CUDA 组合</Button>
        </div>
      </template>
      <Table :columns="columns" :data-source="filteredRows" row-key="id" size="small" :pagination="false">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'">
            <strong>{{ record.name }}</strong>
            <div class="mt-1 text-xs text-gray-500">最低驱动 {{ record.minimum_driver }} · {{ record.arch }}</div>
          </template>
          <template v-else-if="column.dataIndex === 'gpu_models'">
            <Tag v-for="model in record.gpu_models" :key="model" color="blue">{{ model }}</Tag>
          </template>
          <template v-else-if="column.dataIndex === 'supported'">
            <span class="text-xs">{{ profileSystemVersions(record as GpuProfile) }}</span>
          </template>
          <template v-else-if="column.dataIndex === 'localValid'">
            <div class="space-y-2">
              <div v-for="component in components" :key="component" class="flex items-center gap-1">
                <button
                  type="button"
                  class="flex h-5 w-5 shrink-0 items-center justify-center rounded text-gray-500 hover:bg-gray-100 hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-50"
                  :disabled="downloading === `${record.id}:${component}`"
                  :title="downloadIconState(record as GpuProfileRow, component) === 'pause' ? '暂停下载' : downloadIconState(record as GpuProfileRow, component) === 'done' ? '重新下载' : downloadIconState(record as GpuProfileRow, component) === 'retry' ? '重试下载' : '下载'"
                  :aria-label="downloadIconState(record as GpuProfileRow, component) === 'pause' ? '暂停下载' : downloadIconState(record as GpuProfileRow, component) === 'done' ? '重新下载' : downloadIconState(record as GpuProfileRow, component) === 'retry' ? '重试下载' : '下载'"
                  @click="toggleDownload(record as GpuProfileRow, component)"
                >
                  <svg v-if="downloadIconState(record as GpuProfileRow, component) === 'done'" class="h-4 w-4 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                    <circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" />
                  </svg>
                  <svg v-else-if="downloadIconState(record as GpuProfileRow, component) === 'pause'" class="h-4 w-4 text-blue-600" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                    <rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" />
                  </svg>
                  <svg v-else-if="downloadIconState(record as GpuProfileRow, component) === 'retry'" class="h-4 w-4 text-red-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                    <path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" />
                  </svg>
                  <svg v-else class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                    <path d="M12 3v12m0 0 4-4m-4 4-4-4M5 19h14" />
                  </svg>
                </button>
                <div class="min-w-0 text-xs">
                  <span class="mr-1 font-medium">{{ component === 'driver' ? '驱动' : 'CUDA' }}</span>
                  <span :class="downloadStatusClass(record as GpuProfileRow, component)">{{ downloadStatusText(record as GpuProfileRow, component) }}</span>
                </div>
              </div>
            </div>
            <div v-if="record.driver?.integrity_error || record.cuda?.integrity_error" class="mt-1 text-xs text-red-500">{{ record.driver?.integrity_error || record.cuda?.integrity_error }}</div>
            <div class="mt-1 max-w-full truncate font-mono text-xs text-gray-400" :title="record.driver?.directory || packageDirectories[0]">{{ record.driver?.directory || packageDirectories[0] || 'data/gpu_packages' }}</div>
          </template>
          <template v-else-if="column.dataIndex === 'action'">
            <Space wrap :size="4">
              <Button size="small" type="link" @click="openEditProfile(record as GpuProfile)">编辑</Button>
              <Popconfirm title="确认删除该组合配置？" @confirm="deleteProfile(record as GpuProfile)"><Button danger size="small" type="link">删除</Button></Popconfirm>
            </Space>
          </template>
        </template>
      </Table>
    </Card>
    <Modal v-model:open="profileModalOpen" :title="editingProfileId ? '编辑 NVIDIA 驱动 / CUDA 组合' : '添加 NVIDIA 驱动 / CUDA 组合'" width="860px" :footer="null" destroy-on-close>
      <Form ref="profileFormRef" :model="profileForm" layout="vertical">
        <div class="mb-4 flex flex-wrap items-center gap-3">
          <Button :loading="officialLoading" @click="updateOfficialVersions">{{ officialLoading ? '正在更新...' : '联网更新官方版本' }}</Button>
          <span class="text-xs text-gray-500">更新时间：{{ officialUpdateTime() }}</span>
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Form.Item label="系统版本" name="systems" :rules="[{ required: true, type: 'array', min: 1, message: '请选择系统版本' }]"><Cascader v-model:value="selectedSystemPaths" :options="systemCascadeOptions" multiple :show-checked-strategy="Cascader.SHOW_CHILD" placeholder="请选择系统类别和版本（可多选）" /></Form.Item>
          <Form.Item label="系统架构" name="arch"><Select v-model:value="profileForm.arch" :options="[{ label: 'x86_64', value: 'x86_64' }, { label: 'aarch64', value: 'aarch64' }]" @change="loadOfficialVersions(false)" /></Form.Item>
          <Form.Item label="适配 GPU 型号" name="gpu_models" :rules="[{ required: true, type: 'array', min: 1, message: '请选择适配 GPU 型号' }]"><Select v-model:value="profileForm.gpu_models" mode="multiple" :options="gpuModelOptions" show-search option-filter-prop="label" placeholder="选择或输入 GPU 型号" /></Form.Item>
          <template v-if="profileForm.gpu_models.length">
            <Form.Item label="NVIDIA 驱动版本" name="driver_version" :rules="[{ required: true }]">
              <AutoComplete v-model:value="profileForm.driver_version" :options="driverVersionOptions" placeholder="选择或手动输入驱动版本" @select="resolveOfficial" />
            </Form.Item>
            <Form.Item label="CUDA 版本" name="cuda_version" :rules="[{ required: true }]">
              <AutoComplete v-model:value="profileForm.cuda_version" :options="cudaVersionOptions" placeholder="选择或手动输入 CUDA 版本" @select="resolveOfficial" />
            </Form.Item>
          </template>
          <Form.Item label="组合名称" name="name" class="sm:col-span-2" :rules="[{ required: true }, { validator: validateProfileName, trigger: 'blur' }]"><Input v-model:value="profileForm.name" placeholder="NVIDIA 570 + CUDA 12.8" @input="nameManuallyEdited = true" /></Form.Item>
        </div>
        <Alert
          v-if="compatibilityResult && (!compatibilityResult.compatible || !compatibilityResult.verified)"
          class="mb-3"
          :type="compatibilityResult.compatible ? 'warning' : 'error'"
          show-icon
          :message="compatibilityResult.message"
        />
        <Alert v-else-if="compatibilityChecking" class="mb-3" type="info" show-icon message="正在校验 NVIDIA 驱动与 CUDA 兼容性..." />
        <Form.Item label="NVIDIA 驱动下载地址" name="driver_url" :rules="[{ required: true }]"><Input v-model:value="profileForm.driver_url" placeholder="https://download.nvidia.com/..." /></Form.Item>
        <Form.Item label="CUDA 下载地址" name="cuda_url" :rules="[{ required: true }]"><Input v-model:value="profileForm.cuda_url" placeholder="https://developer.download.nvidia.com/..." /></Form.Item>
      </Form>
      <div class="flex flex-wrap justify-end gap-2 border-t pt-3">
        <Button @click="profileModalOpen = false">取消</Button>
        <Button :loading="profileSaving" :disabled="!canSave" type="primary" @click="saveProfile()">保存配置</Button>
      </div>
    </Modal>
  </Spin>
</template>
