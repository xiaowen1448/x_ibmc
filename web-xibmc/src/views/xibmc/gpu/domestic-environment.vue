<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';

import { Alert, Button, Card, Form, Input, Modal, Popconfirm, Select, Spin, Table, Tag, message } from 'ant-design-vue';

import { deleteDomesticGpuProfileApi, downloadDomesticGpuPackageApi, getAscendRunfileCatalogApi, getAscendRunfileUpdateStatusApi, listDomesticGpuPackageJobsApi, listDomesticGpuProfilesApi, listGpuPackagesApi, pauseDomesticGpuPackageApi, resumeDomesticGpuPackageApi, saveDomesticGpuProfileApi, startAscendRunfileUpdateApi, type DomesticGpuPackageJob, type DomesticGpuProfile, type GpuPackage } from '#/api';

import { bundledCannCatalog, bundledFirmwareCatalog, getCannToolkitVersions, getDefaultRunfileDriver, getRunfileCannVersions, getRunfileDrivers, getRunfileHardwareOptions, resolveRunfileTexts, type CannRunfileCatalog, type FirmwareRunfileCatalog, type RunfileDriver } from './ascendRunfileCatalog';

defineOptions({ name: 'XibmcDomesticGpuEnvironment' });

const profiles = ref<DomesticGpuProfile[]>([]);
const packages = ref<GpuPackage[]>([]);
const packageDirectories = ref<string[]>([]);
const packageJobs = ref<DomesticGpuPackageJob[]>([]);
const downloading = ref('');
let packageTimer: ReturnType<typeof setInterval> | undefined;
const loading = ref(false);
const catalogLoading = ref(false);
const resolving = ref(false);
const updatePolling = ref(false);
const officialUpdatedAt = ref(0);
const keyword = ref('');
const modalOpen = ref(false);
const saving = ref(false);
const nameManuallyEdited = ref(false);
const editingId = ref('');
const firmwareCannVersionId = ref('');
const cannVersionId = ref('');
const firmwareCannVersions = ref<ReturnType<typeof getRunfileCannVersions>>([]);
const cannVersions = ref<ReturnType<typeof getCannToolkitVersions>>([]);
const driverList = ref<RunfileDriver[]>([]);
const archOptions = ref<{ label: string; value: 'x86_64' | 'aarch64' }[]>([]);
const firmwareCatalog = ref<FirmwareRunfileCatalog>(bundledFirmwareCatalog);
const cannCatalog = ref<CannRunfileCatalog>(bundledCannCatalog);
const hardwareId = ref('');
const arch = ref<'x86_64' | 'aarch64'>('x86_64');
const form = ref<{ name: string; gpu_models: string[]; systems: string[]; arch: 'x86_64' | 'aarch64'; driver_version: string; cann_version: string; driver_url: string; firmware_url: string; cann_url: string; cann_ops_url: string; firmware_text: string; cann_text: string; hardware_id: string; os_id: string; cann_version_id: string; firmware_cann_version_id: string; firmware_cann_version: string; ascend_user: string; ascend_group: string; driver_id: string; driver_source: string }>({
  name: '', gpu_models: [], systems: [], arch: 'x86_64', driver_version: '', cann_version: '', driver_url: '', firmware_url: '', cann_url: '', cann_ops_url: '', firmware_text: '', cann_text: '',
  hardware_id: '', os_id: '', cann_version_id: '', firmware_cann_version_id: '', firmware_cann_version: '', ascend_user: 'HwHiAiUser', ascend_group: 'HwHiAiUser', driver_id: '', driver_source: '',
});

interface DomesticGpuProfileRow extends DomesticGpuProfile {
  driverPackage?: GpuPackage;
  firmwarePackage?: GpuPackage;
  cannPackage?: GpuPackage;
  localValid: boolean;
}

const components = ['driver', 'firmware', 'cann'] as const;
const columns = [
  { title: '驱动 / CANN 组合', dataIndex: 'name', key: 'name', width: 250 },
  { title: '适配 GPU 种类和型号', dataIndex: 'gpu_models', key: 'gpu_models', width: 300 },
  { title: '系统架构', dataIndex: 'arch', key: 'arch', width: 140 },
  { title: '本地环境', dataIndex: 'localValid', key: 'localValid', width: 300 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 160 },
];

function packageName(url: string) {
  return decodeURIComponent(url.split('/').pop() || '');
}

function localPackagePath() {
  return packageDirectories.value[0] || 'data/gpu_packages';
}

const rows = computed<DomesticGpuProfileRow[]>(() => profiles.value.map((item) => {
  const driverPackage = packages.value.find((pkg) => pkg.name === packageName(item.driver_url));
  const firmwarePackage = packages.value.find((pkg) => pkg.name === packageName(item.firmware_url || ''));
  const cannPackage = packages.value.find((pkg) => pkg.name === packageName(item.cann_url));
  return { ...item, driverPackage, firmwarePackage, cannPackage, localValid: Boolean(driverPackage?.valid && firmwarePackage?.valid && cannPackage?.valid) };
}));
const availableArchitectures = computed(() => [...new Set(profiles.value.map((item) => item.arch).filter(Boolean))]);

const filteredRows = computed(() => {
  const query = keyword.value.trim().toLowerCase();
  if (!query) return rows.value;
  return rows.value.filter((item) => [item.name, item.driver_version, item.cann_version, item.arch, ...item.gpu_models, ...item.systems].join(' ').toLowerCase().includes(query));
});
const driverOptions = computed(() => driverList.value.map((item) => ({ label: item.name, value: item.id })));
const hardwareOptions = computed(() => getRunfileHardwareOptions(firmwareCatalog.value));
function filterHardwareOption(input: string, option?: { label?: unknown; value?: unknown }) {
  const query = input.trim().toLowerCase();
  return !query || `${String(option?.label ?? '')} ${String(option?.value ?? '')}`.toLowerCase().includes(query);
}

function plainLinks(value: string) {
  return value.split('\n').map((line) => line.trim().replace(/^wget\s+/, '')).filter(Boolean).join('\n');
}

function syncGeneratedName() {
  if (nameManuallyEdited.value || !form.value.driver_version || !form.value.cann_version) return;
  const hardwareName = hardwareOptions.value.find((item) => item.value === hardwareId.value)?.label || form.value.hardware_id || hardwareId.value;
  form.value.name = `${hardwareName} + 驱动 ${form.value.driver_version} + CANN ${form.value.cann_version} (${arch.value})`;
}
function componentPackage(profile: DomesticGpuProfileRow, component: typeof components[number]) {
  return component === 'driver' ? profile.driverPackage : component === 'firmware' ? profile.firmwarePackage : profile.cannPackage;
}

function componentVersion(profile: DomesticGpuProfileRow, component: typeof components[number]) {
  if (component === 'driver') return profile.driver_version;
  if (component === 'cann') return profile.cann_version;
  return profile.firmware_url?.match(/npu-firmware[_-]([0-9][0-9._-]+?)\.run/i)?.[1] || '固件';
}

function latestPackageJob(profileId: string, component: typeof components[number]) {
  return packageJobs.value.find((job) => job.profile_id === profileId && job.component === component);
}

function downloadIconState(profile: DomesticGpuProfileRow, component: typeof components[number]) {
  if (['running', 'pausing', 'paused'].includes(latestPackageJob(profile.id, component)?.status || '')) return 'pause';
  if (componentPackage(profile, component)?.valid) return 'done';
  if (latestPackageJob(profile.id, component)?.status === 'error') return 'retry';
  return 'download';
}

function downloadActionText(profile: DomesticGpuProfileRow, component: typeof components[number]) {
  const state = downloadIconState(profile, component);
  if (state === 'pause') {
    const job = latestPackageJob(profile.id, component);
    return `${job?.status === 'paused' ? '继续下载' : '暂停下载'} ${job?.progress || 0}%`;
  }
  return state === 'done' ? '重新下载' : state === 'retry' ? '重试下载' : '下载';
}

async function toggleDownload(profile: DomesticGpuProfileRow, component: typeof components[number]) {
  downloading.value = `${profile.id}:${component}`;
  try {
    const job = latestPackageJob(profile.id, component);
    if (job?.status === 'paused') {
      await resumeDomesticGpuPackageApi(job.id);
    } else if (job?.status === 'running' || job?.status === 'pausing') {
      await pauseDomesticGpuPackageApi(job.id);
    } else {
      await downloadDomesticGpuPackageApi(profile.id, component);
    }
    await loadPackages();
    if (packageTimer) clearInterval(packageTimer);
    packageTimer = setInterval(async () => {
      await loadPackages();
      if (!packageJobs.value.some((job) => job.status === 'running')) {
        if (packageTimer) clearInterval(packageTimer);
        packageTimer = undefined;
      }
    }, 2000);
  } catch (error: any) {
    message.error(error?.message || '下载失败');
  } finally {
    downloading.value = '';
  }
}

async function loadPackages() {
  const [packageResult, jobResult] = await Promise.all([listGpuPackagesApi(), listDomesticGpuPackageJobsApi()]);
  packages.value = packageResult.packages ?? [];
  packageDirectories.value = packageResult.directories ?? [];
  packageJobs.value = jobResult.jobs ?? [];
}

async function load() {
  loading.value = true;
  try {
    const [profileResult, packageResult, jobResult] = await Promise.all([listDomesticGpuProfilesApi(), listGpuPackagesApi(), listDomesticGpuPackageJobsApi()]);
    profiles.value = profileResult.profiles ?? [];
    packages.value = packageResult.packages ?? [];
    packageDirectories.value = packageResult.directories ?? [];
    packageJobs.value = jobResult.jobs ?? [];
  } finally {
    loading.value = false;
  }
}

async function loadCatalog() {
  catalogLoading.value = true;
  try {
    try {
      const result = await getAscendRunfileCatalogApi();
      firmwareCatalog.value = result.firmware;
      cannCatalog.value = result.cann;
      officialUpdatedAt.value = result.generated_at ? Math.floor(Date.parse(result.generated_at) / 1000) : 0;
    } catch {
      firmwareCatalog.value = bundledFirmwareCatalog;
      cannCatalog.value = bundledCannCatalog;
    }
    const status = await getAscendRunfileUpdateStatusApi().catch(() => null);
    if (status?.job?.status === 'running') {
      catalogLoading.value = true;
      void pollAscendUpdate();
    }
    if (!hardwareId.value) hardwareId.value = hardwareOptions.value.find((item) => item.value === 'd802')?.value || hardwareOptions.value[0]?.value || '';
    await loadOptions();
  } catch (error: any) {
    message.error(error?.message ?? '获取昇腾官方目录失败');
  } finally {
    catalogLoading.value = false;
  }
}

async function updateOfficialData() {
  catalogLoading.value = true;
  try {
    const result = await startAscendRunfileUpdateApi();
    await pollAscendUpdate(result.job.id);
  } catch (error: any) {
    message.error(error?.message ?? '联网更新失败');
    catalogLoading.value = false;
  }
}

async function pollAscendUpdate(jobId = '') {
  if (updatePolling.value) return;
  updatePolling.value = true;
  catalogLoading.value = true;
  try {
    while (true) {
      const status = await getAscendRunfileUpdateStatusApi();
      const job = status.job;
      if (!job || (jobId && job.id !== jobId)) break;
      if (job.status === 'success') {
        const catalog = await getAscendRunfileCatalogApi();
        firmwareCatalog.value = catalog.firmware;
        cannCatalog.value = catalog.cann;
        officialUpdatedAt.value = catalog.generated_at ? Math.floor(Date.parse(catalog.generated_at) / 1000) : 0;
        if (firmwareCannVersionId.value || cannVersionId.value) await loadOptions();
        message.success('官方 Runfile 数据已更新并保存到 JSON');
        break;
      }
      if (job.status === 'error') {
        message.error(job.message || '官方数据更新失败');
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
  } catch (error: any) {
    message.error(error?.message ?? '查询更新状态失败');
  } finally {
    updatePolling.value = false;
    catalogLoading.value = false;
  }
}

function officialUpdateTime() {
  return officialUpdatedAt.value
    ? new Date(officialUpdatedAt.value * 1000).toLocaleString('zh-CN', { hour12: false })
    : '尚未更新';
}

async function loadOptions() {
  if (!hardwareId.value) return;
  catalogLoading.value = true;
  try {
    firmwareCannVersions.value = getRunfileCannVersions(hardwareId.value, firmwareCatalog.value);
    cannVersions.value = getCannToolkitVersions(hardwareId.value, cannCatalog.value);
    if (!firmwareCannVersions.value.some((item) => item.id === firmwareCannVersionId.value)) firmwareCannVersionId.value = firmwareCannVersions.value[0]?.id || '';
    if (!cannVersions.value.some((item) => item.id === cannVersionId.value)) cannVersionId.value = cannVersions.value[0]?.id || '';
    const allDrivers = getRunfileDrivers(hardwareId.value, firmwareCannVersionId.value, firmwareCatalog.value);
    const toolkitVersion = cannVersions.value.find((item) => item.id === cannVersionId.value);
    const toolkitArchs = new Set((toolkitVersion?.architectures || []).map((item) => item.name.toLowerCase()));
    const driverArchs = new Set(allDrivers.flatMap((item) => item.architectures.map((architecture) => architecture.name.toLowerCase())));
    const availableArchs = new Set([...toolkitArchs].filter((item) => driverArchs.has(item)));
    archOptions.value = [
      { label: 'AArch64', value: 'aarch64' as const },
      { label: 'X86_64', value: 'x86_64' as const },
    ].filter((item) => availableArchs.has(item.value));
    if (!archOptions.value.some((item) => item.value === arch.value)) arch.value = archOptions.value[0]?.value || arch.value;
    driverList.value = allDrivers.filter((item) => item.architectures.some((architecture) => architecture.name.toLowerCase() === arch.value.toLowerCase()));
    const defaultDriver = getDefaultRunfileDriver(hardwareId.value, firmwareCannVersionId.value, firmwareCatalog.value);
    const driver = driverList.value.find((item) => item.id === form.value.driver_id) || driverList.value.find((item) => item.id === defaultDriver?.id) || driverList.value[0];
    form.value.driver_id = driver?.id || '';
    form.value.driver_version = driver?.name || '';
    form.value.firmware_cann_version_id = firmwareCannVersionId.value;
    form.value.firmware_cann_version = firmwareCannVersions.value.find((item) => item.id === firmwareCannVersionId.value)?.name || '';
    form.value.cann_version_id = cannVersionId.value;
    form.value.cann_version = cannVersions.value.find((item) => item.id === cannVersionId.value)?.name || '';
    syncGeneratedName();
    if (!form.value.systems.length) form.value.systems = ['openeuler2203sp3'];
    if (driver) void resolveDownloads();
  } catch (error: any) {
    message.error(error?.message ?? '获取兼容选项失败');
  } finally {
    catalogLoading.value = false;
  }
}

async function changeFirmwareCannVersion(value: string) {
  nameManuallyEdited.value = false;
  firmwareCannVersionId.value = value;
  form.value.driver_url = '';
  form.value.firmware_url = '';
  form.value.firmware_text = '';
  form.value.driver_id = '';
  await loadOptions();
}

async function changeCannVersion(value: string) {
  nameManuallyEdited.value = false;
  cannVersionId.value = value;
  form.value.driver_url = '';
  form.value.firmware_url = '';
  form.value.cann_url = '';
  form.value.cann_ops_url = '';
  form.value.firmware_text = '';
  form.value.cann_text = '';
  await loadOptions();
}

async function changeHardware(value: string) {
  nameManuallyEdited.value = false;
  hardwareId.value = value;
  firmwareCannVersionId.value = '';
  cannVersionId.value = '';
  form.value.driver_url = '';
  form.value.firmware_url = '';
  form.value.cann_url = '';
  form.value.cann_ops_url = '';
  form.value.firmware_text = '';
  form.value.cann_text = '';
  form.value.driver_id = '';
  await loadOptions();
}

async function changeArch(value: 'x86_64' | 'aarch64') {
  nameManuallyEdited.value = false;
  arch.value = value;
  form.value.driver_url = '';
  form.value.firmware_url = '';
  form.value.cann_url = '';
  form.value.cann_ops_url = '';
  form.value.firmware_text = '';
  form.value.cann_text = '';
  form.value.driver_id = '';
  await loadOptions();
  syncGeneratedName();
}

function selectDriver(value: string) {
  nameManuallyEdited.value = false;
  const driver = driverList.value.find((item) => item.id === value);
  if (!driver) return;
  form.value.driver_id = driver.id;
  form.value.driver_version = driver.name;
  syncGeneratedName();
  void resolveDownloads();
}

async function resolveDownloads() {
  if (!firmwareCannVersionId.value || !cannVersionId.value || !hardwareId.value || !form.value.driver_id) return;
  resolving.value = true;
  try {
    const result = resolveRunfileTexts(hardwareId.value, firmwareCannVersionId.value, cannVersionId.value, form.value.driver_id, arch.value, firmwareCatalog.value, cannCatalog.value);
    form.value.driver_url = result.driver_url;
    form.value.firmware_url = result.firmware_url;
    form.value.cann_url = result.cann_url;
    form.value.cann_ops_url = result.cann_ops_url;
    form.value.firmware_text = result.firmware_text;
    form.value.cann_text = result.cann_text;
    form.value.driver_version = result.driver_version;
    form.value.cann_version = result.cann_version;
    form.value.hardware_id = result.hardware_id;
    form.value.gpu_models = [hardwareOptions.value.find((item) => item.value === hardwareId.value)?.label || result.hardware_name];
    form.value.cann_version_id = cannVersionId.value;
    form.value.firmware_cann_version_id = firmwareCannVersionId.value;
    form.value.firmware_cann_version = result.firmware_cann_version;
    form.value.driver_id = result.driver_id;
    form.value.driver_source = '';
    syncGeneratedName();
  } catch (error: any) {
    message.error(error?.message ?? '官方下载地址解析失败');
  } finally {
    resolving.value = false;
  }
}

function openNew() {
  nameManuallyEdited.value = false;
  editingId.value = '';
  firmwareCannVersionId.value = '';
  cannVersionId.value = '';
  hardwareId.value = '';
  arch.value = 'x86_64';
  form.value = { name: '', gpu_models: [], systems: [], arch: 'x86_64', driver_version: '', cann_version: '', driver_url: '', firmware_url: '', cann_url: '', cann_ops_url: '', firmware_text: '', cann_text: '', hardware_id: '', os_id: '', cann_version_id: '', firmware_cann_version_id: '', firmware_cann_version: '', ascend_user: 'HwHiAiUser', ascend_group: 'HwHiAiUser', driver_id: '', driver_source: '' };
  modalOpen.value = true;
  void loadCatalog();
}

function openEdit(record: DomesticGpuProfile) {
  nameManuallyEdited.value = true;
  editingId.value = record.id;
  firmwareCannVersionId.value = record.firmware_cann_version_id || record.cann_version_id || '';
  cannVersionId.value = record.cann_version_id || '';
  hardwareId.value = record.hardware_id || '';
  arch.value = record.arch;
  form.value = { name: record.name, gpu_models: [...record.gpu_models], systems: [...record.systems], arch: record.arch, driver_version: record.driver_version, cann_version: record.cann_version, driver_url: record.driver_url, firmware_url: record.firmware_url || '', cann_url: record.cann_url, cann_ops_url: record.cann_ops_url || '', firmware_text: plainLinks(record.firmware_text || ''), cann_text: plainLinks(record.cann_text || ''), hardware_id: record.hardware_id || '', os_id: record.os_id || '', cann_version_id: record.cann_version_id || '', firmware_cann_version_id: record.firmware_cann_version_id || record.cann_version_id || '', firmware_cann_version: record.firmware_cann_version || record.cann_version, ascend_user: record.ascend_user || 'HwHiAiUser', ascend_group: record.ascend_group || 'HwHiAiUser', driver_id: record.driver_id || '', driver_source: record.driver_source || '' };
  firmwareCannVersions.value = getRunfileCannVersions(hardwareId.value, firmwareCatalog.value);
  cannVersions.value = getCannToolkitVersions(hardwareId.value, cannCatalog.value);
  driverList.value = getRunfileDrivers(hardwareId.value, firmwareCannVersionId.value, firmwareCatalog.value).filter((item) => item.architectures.some((architecture) => architecture.name.toLowerCase() === arch.value));
  modalOpen.value = true;
  if (!firmwareCannVersionId.value || !cannVersionId.value) void loadCatalog();
}

async function save() {
  form.value.arch = arch.value;
  if (!form.value.systems.length) form.value.systems = ['openeuler2203sp3'];
  if (!form.value.gpu_models.length && hardwareId.value) form.value.gpu_models = [hardwareOptions.value.find((item) => item.value === hardwareId.value)?.label || hardwareId.value];
  if (!form.value.os_id) form.value.os_id = 'h0601';
  form.value.firmware_cann_version_id = firmwareCannVersionId.value;
  form.value.cann_version_id = cannVersionId.value;
  if (!form.value.name.trim() || !form.value.driver_version || !form.value.firmware_cann_version || !form.value.cann_version) return message.warning('请填写组合名称、固件驱动版本和 CANN 版本');
  if (!form.value.gpu_models.length) return message.warning('请选择硬件型号');
  if (!form.value.driver_url.includes('.run') || !form.value.firmware_url.includes('.run') || !form.value.cann_url.includes('.run')) return message.warning('请先获取官方真实驱动、固件和 CANN Runfile 下载地址');
  if (!/^[a-z_][a-z0-9_-]*[$]?$/i.test(form.value.ascend_user) || !/^[a-z_][a-z0-9_-]*[$]?$/i.test(form.value.ascend_group)) return message.warning('昇腾用户和用户属组名称不合法');
  saving.value = true;
  try {
    await saveDomesticGpuProfileApi(form.value, editingId.value);
    modalOpen.value = false;
    message.success('昇腾 GPU 驱动配置已保存');
    await load();
  } catch (error: any) {
    message.error(error?.message ?? '保存失败');
  } finally {
    saving.value = false;
  }
}

async function remove(record: DomesticGpuProfile) {
  try {
    await deleteDomesticGpuProfileApi(record.id);
    message.success('配置已删除');
    await load();
  } catch (error: any) {
    message.error(error?.message ?? '删除失败');
  }
}

onMounted(load);
onUnmounted(() => {
  if (packageTimer) clearInterval(packageTimer);
});
</script>

<template>
  <Card size="small">
    <template #title>
      <div class="flex items-center gap-2">
        <span>昇腾GPU驱动管理</span>
        <Tag v-for="architecture in availableArchitectures" :key="architecture" color="purple">{{ architecture }}</Tag>
      </div>
    </template>
    <template #extra>
      <div class="ml-auto flex items-center gap-2">
        <Input v-model:value="keyword" class="w-80" allow-clear placeholder="搜索名称、驱动、CANN、系统或型号" />
        <Button type="primary" @click="openNew">新建昇腾显卡驱动</Button>
      </div>
    </template>
    <Table :columns="columns" :data-source="filteredRows" :loading="loading" row-key="id" size="small" :pagination="false">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'name'">
          <div class="font-medium">{{ record.name }}</div>
          <div class="mt-1 text-xs text-gray-500">固件驱动 {{ record.firmware_cann_version || record.cann_version }} · CANN {{ record.cann_version }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'gpu_models'"><Tag v-for="model in record.gpu_models" :key="model" color="blue">{{ model }}</Tag></template>
        <template v-else-if="column.dataIndex === 'arch'">
          <Tag color="purple">{{ record.arch }}</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'localValid'">
          <div class="space-y-1">
            <div v-for="component in components" :key="component" class="flex items-center gap-1">
              <button
                type="button"
                class="flex h-5 w-5 shrink-0 items-center justify-center rounded text-gray-500 hover:bg-gray-100 hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="downloading === `${record.id}:${component}`"
                :title="downloadActionText(record as DomesticGpuProfileRow, component)"
                :aria-label="downloadActionText(record as DomesticGpuProfileRow, component)"
                @click="toggleDownload(record as DomesticGpuProfileRow, component)"
              >
                <svg v-if="downloadIconState(record as DomesticGpuProfileRow, component) === 'done'" class="h-4 w-4 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" />
                </svg>
                <svg v-else-if="downloadIconState(record as DomesticGpuProfileRow, component) === 'pause'" class="h-4 w-4 text-blue-600" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" />
                </svg>
                <svg v-else-if="downloadIconState(record as DomesticGpuProfileRow, component) === 'retry'" class="h-4 w-4 text-red-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path d="M20 4v6h-6" /><path d="M20 10a8 8 0 1 0-2.3 5.7" />
                </svg>
                <svg v-else class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14" />
                </svg>
              </button>
              <span class="mr-1 text-xs font-medium">{{ component === 'driver' ? '驱动' : component === 'firmware' ? '固件' : 'CANN' }} {{ componentVersion(record as DomesticGpuProfileRow, component) }}</span>
              <span v-if="['running', 'pausing'].includes(latestPackageJob(record.id, component)?.status || '')" class="text-xs text-blue-600">下载中 {{ latestPackageJob(record.id, component)?.progress || 0 }}%</span>
              <span v-else-if="latestPackageJob(record.id, component)?.status === 'paused'" class="text-xs text-orange-500">已暂停 {{ latestPackageJob(record.id, component)?.progress || 0 }}%</span>
              <span v-else class="text-xs" :class="downloadIconState(record as DomesticGpuProfileRow, component) === 'done' ? 'text-green-600' : downloadIconState(record as DomesticGpuProfileRow, component) === 'retry' ? 'text-red-600' : 'text-gray-400'">{{ downloadIconState(record as DomesticGpuProfileRow, component) === 'done' ? '已下载' : downloadIconState(record as DomesticGpuProfileRow, component) === 'retry' ? '下载失败' : '本地缺失' }}</span>
            </div>
            <div class="max-w-80 truncate font-mono text-xs text-gray-400" :title="localPackagePath()">{{ localPackagePath() }}</div>
          </div>
        </template>
        <template v-else-if="column.dataIndex === 'action'">
          <Button size="small" type="link" @click="openEdit(record as DomesticGpuProfile)">编辑</Button>
          <Popconfirm title="确认删除该配置？" @confirm="remove(record as DomesticGpuProfile)"><Button danger size="small" type="link">删除</Button></Popconfirm>
        </template>
      </template>
    </Table>
  </Card>

  <Modal v-model:open="modalOpen" :title="editingId ? '编辑昇腾 GPU 驱动配置' : '新建昇腾显卡驱动版本'" width="900px" :confirm-loading="saving" @ok="save">
    <Spin :spinning="catalogLoading || resolving">
      <Form layout="vertical">
        <div class="mb-4 flex flex-wrap items-center gap-3">
          <Button :loading="catalogLoading" @click="updateOfficialData">{{ catalogLoading ? '正在更新...' : '联网更新官方版本' }}</Button>
          <span class="text-xs text-gray-500">更新时间：{{ officialUpdateTime() }}</span>
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Form.Item label="硬件型号"><Select v-model:value="hardwareId" :options="hardwareOptions" :loading="catalogLoading" show-search option-filter-prop="label" :filter-option="filterHardwareOption" :popup-match-select-width="false" popup-class-name="w-[560px] max-w-[90vw]" placeholder="输入型号进行模糊搜索" @change="(value: any) => changeHardware(String(value))" /></Form.Item>
          <Form.Item label="固件驱动 CANN 版本"><Select v-model:value="firmwareCannVersionId" :options="firmwareCannVersions.map((item) => ({ label: item.name, value: item.id }))" :loading="catalogLoading" @change="(value: any) => changeFirmwareCannVersion(String(value))" /></Form.Item>
          <Form.Item label="CANN Toolkit 版本"><Select v-model:value="cannVersionId" :options="cannVersions.map((item) => ({ label: item.name, value: item.id }))" :loading="catalogLoading" @change="(value: any) => changeCannVersion(String(value))" /></Form.Item>
          <Form.Item label="CPU 架构"><Select v-model:value="arch" :options="archOptions" @change="(value: any) => changeArch(value === 'aarch64' ? 'aarch64' : 'x86_64')" /></Form.Item>
          <Form.Item label="驱动版本"><Select v-model:value="form.driver_id" :options="driverOptions" :loading="catalogLoading" @change="(value: any) => selectDriver(String(value))" /></Form.Item>
          <Form.Item label="昇腾运行用户"><Input v-model:value="form.ascend_user" placeholder="HwHiAiUser" /></Form.Item>
          <Form.Item label="昇腾用户属组"><Input v-model:value="form.ascend_group" placeholder="HwHiAiUser" /></Form.Item>
          <Form.Item label="组合名称" class="sm:col-span-2"><Input v-model:value="form.name" placeholder="例如：A2 系列产品 + CANN 9.2.5" @input="nameManuallyEdited = true" /></Form.Item>
        </div>
        <Form.Item label="获取固件与驱动链接" class="mt-3"><Input.TextArea v-model:value="form.firmware_text" readonly :rows="4" placeholder="选择产品系列、固件驱动 CANN 版本和 CPU 架构后自动解析" /></Form.Item>
        <Form.Item label="安装 Toolkit+算子包链接" class="mt-3"><Input.TextArea v-model:value="form.cann_text" readonly :rows="4" placeholder="选择 CANN 版本和 CPU 架构后自动解析" /></Form.Item>
      </Form>
    </Spin>
    <Alert class="mt-3" type="info" show-icon message="安装顺序：创建用户属组 → 驱动 → 验证 → 固件 → 验证 → CANN Toolkit/算子包 → 验证。" />
  </Modal>
</template>
