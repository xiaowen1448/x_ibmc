<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue';

import { Page } from '@vben/common-ui';
import { pauseIsoUpload, resumeIsoUpload, uploadIsoResumable } from '#/api/upload';

import {
  Button,
  Card,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Progress,
  Select,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  analyzeIsosApi,
  createImageEntryApi,
  deleteImageEntryApi,
  deleteIsoApi,
  listImageEntriesApi,
  pauseImageDownloadApi,
  registerIsosApi,
  resumeImageDownloadApi,
  startImageDownloadApi,
  updateImageEntryApi,
  updateIsoApi,
  validateIsoApi,
  type ImageListEntry,
} from '#/api';

defineOptions({ name: 'XibmcImages' });

type ImportType = 'files' | 'folder' | 'url';

const entries = ref<ImageListEntry[]>([]);
const loading = ref(false);
const modalOpen = ref(false);
const saving = ref(false);
const editingId = ref('');
const editingSource = ref<'manual' | 'file'>('manual');
const editingIsoId = ref('');
const importType = ref<ImportType>('files');
const selectedFiles = ref<File[]>([]);
const selectedFolderFiles = ref<File[]>([]);
const importUrl = ref('');
const urlError = ref('');
const importForm = ref({
  name: '',
  os_family: 'generic',
  version: '',
  arch: 'x86_64',
  note: '',
});
const activeFiles = new Map<number, File>();
const fileInput = ref<HTMLInputElement>();
const folderInput = ref<HTMLInputElement>();
const form = ref({
  name: '',
  note: '',
  os_family: 'ubuntu',
  version: '',
  arch: 'x86_64',
  filename: '',
  source_url: '',
});

const systemOptions = [
  { label: 'Ubuntu', value: 'ubuntu' },
  { label: 'Debian', value: 'debian' },
  { label: 'CentOS', value: 'centos' },
  { label: 'Rocky Linux', value: 'rocky' },
  { label: 'AlmaLinux', value: 'alma' },
  { label: 'Fedora', value: 'fedora' },
  { label: 'openEuler', value: 'openeuler' },
  { label: 'Kylin', value: 'kylin' },
  { label: 'Windows', value: 'windows' },
  { label: 'VMware ESXi', value: 'esxi' },
  { label: '通用 Linux', value: 'generic' },
];
const archOptions = [
  { label: 'x86_64 / amd64', value: 'x86_64' },
  { label: 'aarch64 / arm64', value: 'aarch64' },
  { label: 'i386 / x86', value: 'i386' },
];
const columns = [
  { title: '镜像名称', dataIndex: 'name', key: 'name', width: 280, ellipsis: true },
  { title: '系统版本', dataIndex: 'version', key: 'version', width: 120 },
  { title: '系统架构', dataIndex: 'arch', key: 'arch', width: 140 },
  { title: '备注', dataIndex: 'note', key: 'note', width: 200, ellipsis: true },
  { title: '状态', dataIndex: 'status', key: 'status', width: 240 },
  { title: '操作', dataIndex: 'actions', key: 'actions', width: 170, fixed: 'right' as const },
];

const generatedName = computed(() => buildName(form.value.os_family, form.value.version, form.value.arch));
const isMultiImport = computed(() => importType.value === 'folder' ? selectedFolderFiles.value.length > 1 : selectedFiles.value.length > 1);
const importGeneratedName = computed(() => isMultiImport.value
  ? '自识别（按每个 ISO 文件名生成）'
  : buildName(importForm.value.os_family, importForm.value.version, importForm.value.arch));
const importSystemOptions = computed(() => [{ label: '自识别', value: 'auto' }, ...systemOptions]);
const importArchOptions = computed(() => [{ label: '自识别', value: 'auto' }, ...archOptions]);

function familyValue(value: string) {
  const aliases: Record<string, string> = {
    'ubuntu-desktop': 'ubuntu',
    'ubuntu-server': 'ubuntu',
    'centos-desktop': 'centos',
    'rocky-desktop': 'rocky',
    'alma-desktop': 'alma',
    'debian-desktop': 'debian',
    'windows-desktop': 'windows',
    'windows-server': 'windows',
  };
  return aliases[value] || value || 'generic';
}

function buildName(osFamily: string, version: string, arch: string) {
  const label = systemOptions.find((item) => item.value === familyValue(osFamily))?.label || 'Linux';
  return [label, version.trim(), arch].filter(Boolean).join(' ');
}

function humanSize(bytes?: number) {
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

function formatSpeed(bytesPerSecond?: number) {
  if (!bytesPerSecond || bytesPerSecond <= 0) return '—';
  return `${humanSize(bytesPerSecond)}/s`;
}

function formatEta(upload?: ImageListEntry['upload']) {
  const total = upload?.total || upload?.size || 0;
  const received = upload?.received ?? upload?.offset ?? 0;
  const speed = upload?.speed || 0;
  if (!total || total <= received || speed <= 0) return '—';
  const seconds = Math.ceil((total - received) / speed);
  if (seconds < 60) return `${seconds} 秒`;
  if (seconds < 3600) return `${Math.ceil(seconds / 60)} 分钟`;
  return `${(seconds / 3600).toFixed(1)} 小时`;
}

async function load() {
  loading.value = true;
  try {
    entries.value = (await listImageEntriesApi()).items ?? [];
  } finally {
    loading.value = false;
  }
}

let statusTimer: number | undefined;

function startStatusPolling() {
  stopStatusPolling();
  statusTimer = window.setInterval(() => {
    if (entries.value.some((item) => item.upload?.status === 'uploading' || item.upload?.status === 'error' || item.validation === 'pending')) {
      void load();
    }
  }, 2000);
}

function stopStatusPolling() {
  if (statusTimer) window.clearInterval(statusTimer);
  statusTimer = undefined;
}

function openNew() {
  editingId.value = '';
  editingIsoId.value = '';
  importType.value = 'files';
  selectedFiles.value = [];
  selectedFolderFiles.value = [];
  importUrl.value = '';
  urlError.value = '';
  importForm.value = { name: '', os_family: 'generic', version: '', arch: 'x86_64', note: '' };
  modalOpen.value = true;
}

function isIso(file: File) {
  return /\.(iso|img)$/i.test(file.name);
}

function inferFilename(filename: string) {
  const text = filename.toLowerCase();
  let osFamily = 'generic';
  if (text.includes('ubuntu')) osFamily = 'ubuntu';
  else if (text.includes('kylin')) osFamily = 'kylin';
  else if (text.includes('openeuler')) osFamily = 'openeuler';
  else if (text.includes('windows')) osFamily = 'windows';
  else if (text.includes('esxi') || text.includes('vmware')) osFamily = 'esxi';
  else if (text.includes('centos')) osFamily = 'centos';
  else if (text.includes('rocky')) osFamily = 'rocky';
  else if (text.includes('alma')) osFamily = 'alma';
  else if (text.includes('debian')) osFamily = 'debian';
  else if (text.includes('fedora')) osFamily = 'fedora';

  const kylin = /v(\d+)(?:[\s_-]*(sp\d+))?/i.exec(filename);
  const windows = /windows[\s_-]*server[\s_-]*(\d{4})/i.exec(filename);
  const numeric = /(\d+\.\d+(?:\.\d+)?)/.exec(filename);
  let version = '';
  if (kylin) version = `V${kylin[1]}${kylin[2] ? ` ${kylin[2].toUpperCase()}` : ''}`;
  else if (windows) version = windows[1]!;
  else if (numeric) version = numeric[1]!;

  let arch = 'x86_64';
  if (text.includes('aarch64') || text.includes('arm64')) arch = 'aarch64';
  else if (text.includes('i386') || text.includes('i686')) arch = 'i386';
  return { os_family: osFamily, version, arch };
}

function applyInferredFilename(filename: string) {
  const inferred = inferFilename(filename);
  importForm.value = {
    ...importForm.value,
    os_family: inferred.os_family,
    version: inferred.version,
    arch: inferred.arch,
    name: buildName(inferred.os_family, inferred.version, inferred.arch),
  };
}

function syncImportMetadata() {
  if (isMultiImport.value) {
    importForm.value = {
      ...importForm.value,
      name: '',
      os_family: 'auto',
      version: '自识别',
      arch: 'auto',
    };
    return;
  }
  const first = importType.value === 'folder' ? selectedFolderFiles.value[0] : selectedFiles.value[0];
  if (first) applyInferredFilename(first.name);
}

function selectFiles(value: FileList | null, target: 'files' | 'folder') {
  const selected = Array.from(value || []).filter(isIso);
  if (target === 'files') selectedFiles.value = selected;
  else selectedFolderFiles.value = selected;
  if (!selected.length) {
    message.warning('未读取到 .iso 或 .img 文件');
    return;
  }
  syncImportMetadata();
}

async function resetFileInput() {
  await nextTick();
  if (fileInput.value) fileInput.value.value = '';
  if (folderInput.value) folderInput.value.value = '';
}

function urlFilename(url: string) {
  try {
    return decodeURIComponent(new URL(url).pathname.split('/').pop() || '');
  } catch {
    return '';
  }
}

function validateImportUrl() {
  urlError.value = '';
  const url = importUrl.value.trim();
  if (!url) return false;
  try {
    const parsed = new URL(url);
    if (!['http:', 'https:'].includes(parsed.protocol) || !/\.(iso|img)$/i.test(parsed.pathname)) {
      throw new Error();
    }
    return true;
  } catch {
    urlError.value = 'URL无效：请输入 .iso 或 .img 直链';
    return false;
  }
}

function startImport() {
  if (importType.value === 'url') {
    if (!importUrl.value.trim()) {
      message.warning('请输入 ISO URL 地址');
      return;
    }
    if (!validateImportUrl()) {
      message.error(urlError.value);
      return;
    }
    const url = importUrl.value.trim();
    modalOpen.value = false;
    message.success('已开始后台导入');
    void importFromUrl(url, { ...importForm.value });
    return;
  }
  const files = importType.value === 'folder' ? [...selectedFolderFiles.value] : [...selectedFiles.value];
  if (!files.length) {
    message.warning('请选择文件或文件夹');
    return;
  }
  modalOpen.value = false;
  message.success(`已开始后台导入 ${files.length} 个 ISO`);
  void importFiles(files, { ...importForm.value });
}

async function createPendingRecord(file: File, metadata?: typeof importForm.value, filename = file.name) {
  const inferred = inferFilename(file.name);
  const values: typeof importForm.value = metadata || { ...inferred, name: '', note: '' };
  const result = await registerIsosApi([{
    filename,
    size: file.size,
    os_family: values.os_family || inferred.os_family,
    version: values.version || inferred.version,
    arch: values.arch || inferred.arch,
    display_name: values.name || buildName(values.os_family || inferred.os_family, values.version || inferred.version, values.arch || inferred.arch),
    storage_mode: 'copy',
    pending_upload: true,
    note: values.note || '',
  }]);
  const record = result.items[0];
  if (!record) throw new Error(result.errors[0]?.error || '创建导入记录失败');
  return record;
}

async function uploadAndAnalyze(file: File, isoId: number, manual?: typeof importForm.value) {
  const uploaded = await uploadIsoResumable(file, undefined, isoId);
  if (uploaded.status === 'paused') return false;
  const result = await analyzeIsosApi({ paths: [uploaded.path || ''] });
  const metadata = result.items[0];
  if (!metadata) throw new Error('上传完成但未读取到 ISO 元数据');
  const version = manual?.version || metadata.version || '';
  const arch = manual?.arch || metadata.arch || 'x86_64';
  const osFamily = familyValue(manual?.os_family || metadata.os_family);
  await updateIsoApi(String(isoId), {
    os_family: osFamily,
    version,
    arch,
    display_name: manual?.name || buildName(osFamily, version, arch),
  });
  if (manual?.note) await updateIsoApi(String(isoId), { note: manual.note });
  return true;
}

async function importFiles(files: File[], sharedForm: typeof importForm.value) {
  const pending: Array<{ file: File; record: Awaited<ReturnType<typeof createPendingRecord>>; manual?: typeof importForm.value }> = [];
  const usedNames = new Set<string>();
  for (const file of files) {
    try {
      const manual = files.length === 1 ? sharedForm : undefined;
      let filename = file.name;
      let counter = 1;
      while (usedNames.has(filename.toLowerCase())) {
        const dot = file.name.lastIndexOf('.');
        filename = `${file.name.slice(0, dot)}_${counter}${file.name.slice(dot)}`;
        counter += 1;
      }
      usedNames.add(filename.toLowerCase());
      const record = await createPendingRecord(file, manual, filename);
      pending.push({ file, record, manual });
    } catch (error: any) {
      message.error(`${file.name}：${error?.message || '创建导入记录失败'}`);
    }
  }
  await load();
  for (const item of pending) {
    const { file, record, manual } = item;
    activeFiles.set(record.id, file);
    try {
      const completed = await uploadAndAnalyze(file, record.id, manual);
      if (completed) activeFiles.delete(record.id);
    } catch (error: any) {
      message.error(`${file.name}：${error?.message || '导入失败，可重新选择同一文件续传'}`);
    } finally {
      await load();
    }
  }
}

async function pauseUpload(record: ImageListEntry) {
  if (!record.upload?.id) return;
  if (record.upload.id === 'download') await pauseImageDownloadApi();
  else await pauseIsoUpload(record.upload.id);
  message.success('导入已暂停');
  await load();
}

async function continueUpload(record: ImageListEntry) {
  if (!record.iso_id || !record.upload?.id) return;
  if (record.upload.id === 'download') {
    try {
      await resumeImageDownloadApi();
    } catch {
      if (!record.source_url) {
        message.error('下载任务已失效，请重新选择原 URL');
        return;
      }
      await startQueuedUpload(record);
      return;
    }
    await load();
    return;
  }
  const file = activeFiles.get(record.iso_id);
  if (!file) {
    message.warning('请重新选择原 ISO 文件以继续上传');
    return;
  }
  await resumeIsoUpload(record.upload.id);
  try {
    await uploadAndAnalyze(file, record.iso_id);
    activeFiles.delete(record.iso_id);
  } catch (error: any) {
    message.error(error?.message || '继续导入失败');
  } finally {
    await load();
  }
}

async function startQueuedUpload(record: ImageListEntry) {
  if (!record.iso_id) return;
  if (record.source_url) {
    try {
      await startImageDownloadApi({
        url: record.source_url,
        filename: record.filename,
        iso_id: record.iso_id,
      });
      message.success('已从原始 URL 继续导入');
    } catch (error: any) {
      message.error(error?.message || '继续导入失败');
    } finally {
      await load();
    }
    return;
  }
  const file = activeFiles.get(record.iso_id);
  if (!file) {
    message.warning('请重新选择原 ISO 文件以开始上传');
    return;
  }
  try {
    const completed = await uploadAndAnalyze(file, record.iso_id);
    if (completed) activeFiles.delete(record.iso_id);
  } catch (error: any) {
    message.error(error?.message || '上传失败');
  } finally {
    await load();
  }
}

async function importFromUrl(url: string, metadata: typeof importForm.value) {
  const filename = urlFilename(url);
  let isoId = 0;
  try {
    const result = await registerIsosApi([{
      filename,
      size: 0,
      os_family: metadata.os_family || 'generic',
      version: metadata.version || '',
      arch: metadata.arch || 'x86_64',
      display_name: metadata.name || filename,
      storage_mode: 'copy',
      pending_upload: true,
      note: metadata.note || '',
      source_url: url,
    }]);
    const record = result.items[0];
    if (!record) throw new Error(result.errors[0]?.error || '创建下载记录失败');
    isoId = record.id;
    await load();
    await startImageDownloadApi({ url, filename: record.filename, iso_id: record.id });
  } catch (error: any) {
    if (isoId) await deleteIsoApi(String(isoId), false).catch(() => {});
    message.error(error?.message || 'URL 导入失败');
  } finally {
    await load();
  }
}

async function save() {
  if (!form.value.version.trim()) {
    message.warning('请填写系统版本');
    return;
  }
  saving.value = true;
  try {
    const name = form.value.name.trim() || generatedName.value;
    if (editingSource.value === 'file' && editingIsoId.value) {
      await updateIsoApi(editingIsoId.value, {
        filename: form.value.filename || undefined,
        os_family: form.value.os_family,
        version: form.value.version.trim(),
        arch: form.value.arch,
        display_name: name,
        note: form.value.note,
      });
    } else if (editingId.value) {
      await updateImageEntryApi(editingId.value, {
        name,
        os_family: form.value.os_family,
        version: form.value.version.trim(),
        arch: form.value.arch,
        note: form.value.note,
      });
    } else {
      await createImageEntryApi({
        name,
        os_family: form.value.os_family,
        version: form.value.version.trim(),
        arch: form.value.arch,
        note: form.value.note,
      });
    }
    message.success('镜像已保存');
    modalOpen.value = false;
    await load();
  } finally {
    saving.value = false;
  }
}

function edit(record: ImageListEntry) {
  const inferred = inferFilename(record.filename || record.name);
  const osFamily = record.os_family && record.os_family !== 'generic' ? familyValue(record.os_family) : inferred.os_family;
  const version = record.version || inferred.version;
  const arch = record.arch === 'amd64' ? 'x86_64' : record.arch || inferred.arch;
  const generated = buildName(osFamily, version, arch);
  editingSource.value = record.source;
  editingId.value = record.source === 'manual' ? record.id : '';
  editingIsoId.value = record.iso_id ? String(record.iso_id) : '';
  form.value = {
    name: !record.name || record.name === record.filename ? generated : record.name,
    filename: record.source === 'file' ? record.filename || record.name : '',
    source_url: record.source_url || '',
    os_family: osFamily,
    version,
    arch,
    note: record.note || '',
  };
  modalOpen.value = true;
}

async function remove(record: ImageListEntry) {
  if (record.source === 'manual') {
    await deleteImageEntryApi(record.id);
  } else if (record.iso_id) {
    await deleteIsoApi(String(record.iso_id), true);
  } else {
    return;
  }
  message.success('镜像已删除');
  await load();
}

async function revalidate(record: ImageListEntry) {
  if (!record.iso_id) return;
  await validateIsoApi(String(record.iso_id));
  message.success('已开始后台校验');
  await load();
  startStatusPolling();
}

onMounted(() => {
  void load();
  startStatusPolling();
});
onUnmounted(stopStatusPolling);
</script>

<template>
  <Page title="镜像库">
    <input
      ref="fileInput"
      class="hidden"
      type="file"
      accept=".iso,.img"
      multiple
      @change="selectFiles(($event.target as HTMLInputElement).files, 'files'); resetFileInput()"
    />
    <input
      ref="folderInput"
      class="hidden"
      type="file"
      webkitdirectory=""
      directory=""
      multiple
      @change="selectFiles(($event.target as HTMLInputElement).files, 'folder'); resetFileInput()"
    />

    <Card size="small" title="镜像列表">
      <template #extra>
        <Button type="primary" @click="openNew">新增镜像</Button>
      </template>
      <Empty v-if="!entries.length && !loading" description="暂无镜像，请点击新增镜像" />
      <Table
        v-else
        :columns="columns"
        :data-source="entries"
        :loading="loading"
        :pagination="{ pageSize: 10, size: 'small', hideOnSinglePage: true }"
        row-key="id"
        size="small"
        :scroll="{ x: 1150 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'">
            <div class="truncate font-medium" :title="record.name">{{ record.name }}</div>
            <div v-if="record.local_path" class="truncate text-xs text-gray-400" :title="record.local_path">
              本地路径：{{ record.local_path }}
            </div>
            <div class="text-xs text-gray-400">
              {{ record.source === 'manual' ? '手动配置' : record.filename || '本地文件' }}
              <span v-if="record.size"> · {{ humanSize(record.size) }}</span>
            </div>
          </template>
          <template v-else-if="column.dataIndex === 'status'">
            <template v-if="record.source === 'manual'">
              <Tag color="blue">已配置</Tag>
              <div class="mt-1 text-xs text-gray-500">是否可引导：—</div>
            </template>
            <template v-else-if="record.upload?.status === 'error'">
              <Tag color="error">导入失败</Tag>
              <div class="mt-1 text-xs text-red-500">{{ record.upload.error || record.validation_message || '请重试' }}</div>
            </template>
            <template v-else-if="record.status === 'uploading' && !record.upload">
              <div class="flex items-center gap-1 text-gray-500">
                <Tag color="default">等待上传</Tag>
                <Button size="small" type="link" title="继续上传" @click="startQueuedUpload(record as ImageListEntry)">
                  <svg class="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="m8 5 11 7-11 7V5Z" /></svg>
                </Button>
              </div>
              <div class="mt-1 text-xs text-gray-500">已加入导入队列</div>
            </template>
            <template v-else-if="record.upload?.status === 'paused'">
              <div class="flex items-center gap-1 text-orange-600">
                <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path d="M12 3v12m0 0 4-4m-4 4-4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
                </svg>
                <span class="text-xs">已暂停</span>
                <Button size="small" type="link" title="继续导入" @click="continueUpload(record as ImageListEntry)">
                  <svg class="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="m8 5 11 7-11 7V5Z" /></svg>
                </Button>
              </div>
              <Progress :percent="record.upload?.percent ?? 0" size="small" class="mt-1 !w-1/2" />
            </template>
            <template v-else-if="record.upload?.status === 'uploading'">
              <div class="flex items-center gap-1 text-blue-600">
                <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path d="M12 3v12m0 0 4-4m-4 4-4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
                </svg>
                <span class="text-xs">导入中</span>
                <Button size="small" type="link" title="暂停导入" @click="pauseUpload(record as ImageListEntry)">
                  <svg class="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 5h4v14H6V5Zm8 0h4v14h-4V5Z" /></svg>
                </Button>
              </div>
              <Progress :percent="record.upload?.percent ?? 0" size="small" class="mt-1 !w-1/2" />
              <div class="mt-1 text-xs text-gray-500">
                网速：{{ formatSpeed(record.upload?.speed) }} · 预计完成：{{ formatEta(record.upload) }}
              </div>
            </template>
            <template v-else>
              <Tag :color="record.validation === 'valid' ? 'success' : record.validation === 'invalid' || record.validation === 'missing' ? 'error' : record.validation === 'pending' ? 'processing' : 'default'">
                {{ record.validation === 'valid' ? '正常' : record.validation === 'invalid' ? '校验异常' : record.validation === 'missing' ? '源文件缺失' : record.validation === 'pending' ? '校验中' : '待校验' }}
              </Tag>
              <div class="mt-1 text-xs text-gray-500">是否可引导：{{ record.bootable === true ? '是' : record.bootable === false ? '否' : '—' }}</div>
              <div v-if="record.validation_message" class="text-xs text-gray-400" :title="record.validation_message">{{ record.validation_message }}</div>
            </template>
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Button size="small" type="link" @click="edit(record as ImageListEntry)">编辑</Button>
            <Button v-if="record.iso_id" size="small" type="link" @click="revalidate(record as ImageListEntry)">校验</Button>
            <Popconfirm
              v-if="record.source === 'manual' || record.iso_id"
              :title="record.storage_mode === 'reference' ? '确认删除镜像引用？不会删除源 ISO 文件。' : '确认删除镜像及本地副本？'"
              @confirm="remove(record as ImageListEntry)"
            >
              <Button danger size="small" type="link">删除</Button>
            </Popconfirm>
          </template>
        </template>
      </Table>
    </Card>

    <Modal
      v-model:open="modalOpen"
      :title="editingId || editingIsoId ? '编辑镜像' : '新增镜像'"
      :confirm-loading="saving"
      :width="editingId || editingIsoId ? 560 : 640"
      :mask-closable="false"
      @ok="editingId || editingIsoId ? save() : startImport()"
    >
      <Form v-if="editingId || editingIsoId" layout="vertical">
        <Form.Item label="镜像名称" required>
          <Input v-model:value="form.name" :placeholder="generatedName" />
          <div class="text-xs text-gray-400">留空自动生成：{{ generatedName }}</div>
        </Form.Item>
        <Form.Item v-if="editingSource === 'file' && !form.source_url" label="本地文件名" required>
          <Input v-model:value="form.filename" placeholder="仅修改文件名，不包含路径" />
        </Form.Item>
        <Form.Item v-if="form.source_url" label="原始 URL 地址">
          <Input :value="form.source_url" disabled />
        </Form.Item>
        <Form.Item label="系统类型" required>
          <Select v-model:value="form.os_family" :options="systemOptions" @change="form.name = ''" />
        </Form.Item>
        <Form.Item label="系统版本" required>
          <Input v-model:value="form.version" placeholder="例如：24.04、9.6、V10 SP3" @change="form.name = ''" />
        </Form.Item>
        <Form.Item label="系统架构" required>
          <Select v-model:value="form.arch" :options="archOptions" @change="form.name = ''" />
        </Form.Item>
        <Form.Item label="备注">
          <Input.TextArea v-model:value="form.note" :rows="3" placeholder="镜像用途、来源等" />
        </Form.Item>
      </Form>

      <Form v-else layout="vertical">
        <Form.Item label="导入模式" required>
          <Select
            v-model:value="importType"
            @change="syncImportMetadata"
            :options="[
              { label: '上传文件', value: 'files' },
              { label: '上传文件夹', value: 'folder' },
              { label: 'URL 地址', value: 'url' },
            ]"
          />
        </Form.Item>
        <Form.Item v-if="importType === 'files'" label="ISO 文件">
          <Button @click="fileInput?.click()">选择文件</Button>
          <div class="mt-2 text-xs text-gray-500">已选择 {{ selectedFiles.length }} 个文件</div>
          <div v-for="file in selectedFiles" :key="`${file.name}-${file.size}`" class="max-h-40 overflow-y-auto font-mono text-xs text-gray-600">
            {{ file.name }}
          </div>
        </Form.Item>
        <Form.Item v-else-if="importType === 'folder'" label="ISO 文件夹">
          <Button @click="folderInput?.click()">选择文件夹</Button>
          <div class="mt-2 text-xs text-gray-500">已选择 {{ selectedFolderFiles.length }} 个 ISO 文件</div>
          <div v-for="file in selectedFolderFiles" :key="`${file.name}-${file.size}`" class="max-h-40 overflow-y-auto font-mono text-xs text-gray-600">
            {{ (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name }}
          </div>
        </Form.Item>
        <Form.Item v-else label="URL 地址" required>
          <Input
            v-model:value="importUrl"
            placeholder="https://example.com/ubuntu-24.04-live-server-amd64.iso"
            @change="validateImportUrl(); validateImportUrl() && applyInferredFilename(urlFilename(importUrl))"
          />
          <div v-if="importUrl" class="mt-1 text-xs text-gray-500">文件名：{{ urlFilename(importUrl) }}</div>
          <div v-if="urlError" class="mt-1 text-xs text-red-500">{{ urlError }}</div>
        </Form.Item>
        <Form.Item label="镜像名称">
          <Input v-model:value="importForm.name" :placeholder="importGeneratedName" :disabled="isMultiImport" />
          <div class="text-xs text-gray-400">留空自动生成：{{ importGeneratedName || '选择文件后自动识别' }}</div>
        </Form.Item>
        <Form.Item label="系统类型">
          <Select v-model:value="importForm.os_family" :options="importSystemOptions" :disabled="isMultiImport" @change="importForm.name = ''" />
        </Form.Item>
        <Form.Item label="系统版本">
          <Input v-model:value="importForm.version" placeholder="选择文件后自动识别" :disabled="isMultiImport" @change="importForm.name = ''" />
        </Form.Item>
        <Form.Item label="系统架构">
          <Select v-model:value="importForm.arch" :options="importArchOptions" :disabled="isMultiImport" @change="importForm.name = ''" />
        </Form.Item>
        <Form.Item label="备注">
          <Input v-model:value="importForm.note" placeholder="镜像用途、来源等" />
        </Form.Item>
        <div class="text-xs text-gray-400">点击确定后在后台导入，进度展示在下方镜像列表。</div>
      </Form>
    </Modal>
  </Page>
</template>
