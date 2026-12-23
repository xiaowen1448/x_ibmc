<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';

import { Button, Card, Form, Input, Modal, Popconfirm, Select, Table, Tag, message } from 'ant-design-vue';

import { deleteStressSourceApi, detectDismClientApi, detectIpmiClientApi, getDismClientApi, getIpmiClientApi, importDismSourceApi, importIpmiSourceApi, importStressSourceApi, pauseStressSourceDownloadApi, resumeStressSourceDownloadApi, updateStressSourceTypesApi, uploadStressSourceApi, validateStressSourceUrlApi, type StressSource } from '#/api';
import ToolAction from '../shared/ToolAction.vue';
import ToolSourceConfig from '../config/tool-source-config.vue';

defineOptions({ name: 'XibmcStressSourceManager' });
const emit = defineEmits<{ refresh: [] }>();
const props = defineProps<{ sources: StressSource[] }>();
const importing = ref(false);
const modalOpen = ref(false);
const editOpen = ref(false);
const savingTypes = ref(false);
const editingSource = ref<StressSource | null>(null);
const validatingUrl = ref(false);
const urlFilename = ref('');
const urlError = ref('');
const builtinModalOpen = ref(false);
const builtinTool = ref<'ipmi' | 'dism'>('ipmi');
const builtinStatus = ref<{ ipmi: any; dism: any }>({ ipmi: null, dism: null });
const builtinBusy = ref('');
let refreshTimer: ReturnType<typeof setInterval> | undefined;
let urlValidateTimer: ReturnType<typeof setTimeout> | undefined;
watch(
  () => props.sources.map((source) => source.status).join(','),
  (statuses) => {
    if (refreshTimer) clearInterval(refreshTimer);
    if (/pending|downloading|pausing/.test(statuses)) {
      refreshTimer = setInterval(() => emit('refresh'), 2000);
    }
  },
  { immediate: true },
);
onUnmounted(() => {
  if (refreshTimer) clearInterval(refreshTimer);
  if (urlValidateTimer) clearTimeout(urlValidateTimer);
});
const editKinds = ref<StressSource['kinds']>([]);
const files = ref<File[]>([]);
const folderFiles = ref<File[]>([]);
const fileInput = ref<HTMLInputElement | null>(null);
const folderInput = ref<HTMLInputElement | null>(null);
const form = ref<{ name: string; type: string; location: string; kinds: StressSource['kinds'] }>({
  name: '',
  type: 'files',
  location: '',
  kinds: [],
});
watch(
  () => [form.value.type, form.value.location],
  () => {
    urlFilename.value = '';
    urlError.value = '';
    if (urlValidateTimer) clearTimeout(urlValidateTimer);
    if (form.value.type === 'url' && form.value.location.trim()) {
      urlValidateTimer = setTimeout(() => void validateUrl(), 600);
    }
  },
);
const kindOptions = [
  { label: 'CPU', value: 'x86cpu' },
  { label: '内存', value: 'memory' },
  { label: '硬盘', value: 'disk' },
  { label: 'NVIDIA GPU', value: 'nvidia_gpu' },
  { label: '昇腾 GPU', value: 'ascend_gpu' },
] as const;
const columns = [
  { title: '工具名称', dataIndex: 'name', key: 'name', width: 170 },
  { title: '类型', dataIndex: 'artifact_type', key: 'artifact_type', width: 110 },
  { title: '来源', dataIndex: 'location', key: 'location', width: 220 },
  { title: '测试类型', dataIndex: 'kinds', key: 'kinds', width: 190 },
  { title: '依赖', dataIndex: 'dependency_status', key: 'dependency_status', width: 280 },
  { title: '文件数', dataIndex: 'file_count', key: 'file_count', width: 90 },
  { title: '大小', dataIndex: 'size_bytes', key: 'size_bytes', width: 110 },
  { title: '预编译文件', dataIndex: 'precompiled', key: 'precompiled', width: 300 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 130 },
];

const builtinRows = computed(() => {
  const ipmi = builtinStatus.value.ipmi;
  const dism = builtinStatus.value.dism;
  return [
    {
      id: 'builtin-ipmi-client',
      builtin: 'ipmi',
      name: '通用 IPMI 客户端（ipmitool）',
      artifact_type: 'system',
      type: 'git',
      location: ipmi?.settings?.source_url || 'https://github.com/ipmitool/ipmitool',
      kinds: ['system'],
      dependency_status: [{ name: '本地客户端', configured: ipmi?.status?.available ?? null, detail: ipmi?.status?.error || ipmi?.status?.version || '' }],
      file_count: ipmi?.status?.source_imported ? 1 : 0,
      size_bytes: 0,
      precompiled: [],
      status: 'success',
    },
    {
      id: 'builtin-dism-client',
      builtin: 'dism',
      name: 'DISM 工具（Dism-Multi-language）',
      artifact_type: 'system',
      type: 'git',
      location: dism?.settings?.source_url || 'https://github.com/Chuyu-Team/Dism-Multi-language',
      kinds: ['system'],
      dependency_status: [{ name: '本地程序', configured: dism?.status?.available ?? null, detail: dism?.status?.error || dism?.status?.version || '' }],
      file_count: dism?.status?.source_imported ? 1 : 0,
      size_bytes: 0,
      precompiled: [],
      status: 'success',
    },
  ];
});
const tableRows = computed(() => [...builtinRows.value, ...props.sources]);

async function loadBuiltinTools() {
  const [ipmi, dism] = await Promise.all([getIpmiClientApi().catch(() => null), getDismClientApi().catch(() => null)]);
  builtinStatus.value = { ipmi, dism };
}

async function detectBuiltin(tool: 'ipmi' | 'dism') {
  builtinBusy.value = `${tool}:detect`;
  try {
    if (tool === 'ipmi') await detectIpmiClientApi();
    else await detectDismClientApi();
    await loadBuiltinTools();
    message.success('工具检测完成');
  } finally {
    builtinBusy.value = '';
  }
}

async function importBuiltin(tool: 'ipmi' | 'dism') {
  builtinBusy.value = `${tool}:import`;
  try {
    if (tool === 'ipmi') await importIpmiSourceApi();
    else await importDismSourceApi();
    await loadBuiltinTools();
    message.success('工具源码已导入');
  } finally {
    builtinBusy.value = '';
  }
}

onMounted(loadBuiltinTools);

function formatSize(value = 0) {
  if (!value) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB'];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return `${(value / 1024 ** index).toFixed(1)} ${units[index]}`;
}

function kindLabel(kind: string) {
  if (kind === 'x86cpu' || kind === 'armcpu') return 'CPU';
  if (kind === 'nvidia_gpu') return 'NVIDIA GPU';
  if (kind === 'ascend_gpu') return '昇腾 GPU';
  return kind.toUpperCase();
}

function displayKinds(kinds: string[]) {
  return [...new Set(kinds.map(kindLabel))];
}

function sourceLabel(source: StressSource) {
  if (source.type === 'git' || source.type === 'url') return source.location || '远程仓库';
  if (source.type === 'archive' || source.artifact_type === 'archive') return '本地压缩包';
  if (source.artifact_type === 'binary') return '本地二进制文件';
  return '本地上传';
}

function sourceStatusLabel(source: StressSource) {
  if (source.status === 'downloading') return `下载中 ${source.progress || 0}%`;
  if (source.status === 'pausing') return '正在暂停';
  if (source.status === 'paused') return `已暂停 ${source.progress || 0}%`;
  if (source.status === 'error') return `下载失败：${source.error || '未知错误'}`;
  if (source.status === 'pending') return '等待下载';
  return '已完成';
}

function artifactLabel(source: StressSource) {
  if (source.artifact_type === 'binary') return '二进制';
  if (source.artifact_type === 'archive' || source.type === 'archive') return '压缩包';
  return '源码';
}

function inferKinds(name: string) {
  const lowered = name.toLowerCase();
  if (lowered.includes('stress-ng')) return ['x86cpu', 'memory', 'disk'] as StressSource['kinds'];
  if (lowered.includes('gpu-burn') || lowered.includes('gpu_burn')) return ['nvidia_gpu'] as StressSource['kinds'];
  if (lowered.includes('ascend') || lowered.includes('npu')) return ['ascend_gpu'] as StressSource['kinds'];
  return [] as StressSource['kinds'];
}

function selectedUploadCount() {
  return form.value.type === 'files' ? files.value.length : folderFiles.value.length;
}

function uploadErrorMessage(error: any) {
  const detail = error?.response?.data?.detail ?? error?.data?.detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => `${item?.loc?.filter((part: unknown) => part !== 'body').join('.') || '请求'}：${item?.msg || '参数错误'}`).join('；');
  }
  return detail || error?.message || '测试工具保存失败，请检查上传文件格式';
}

function selectFiles(value: FileList | null, target: 'files' | 'folder') {
  const selected = Array.from(value || []);
  if (target === 'files') files.value = selected;
  if (target === 'folder') folderFiles.value = selected;
  const first = selected[0];
  if (first && !form.value.name) {
    form.value.name = first.name.replace(/\.(zip|tar|gz|tgz|bz2|xz|7z|run|bin)$/i, '');
    form.value.kinds = inferKinds(form.value.name);
  }
}

function openNew() {
  form.value = { name: '', type: 'files', location: '', kinds: [] };
  urlFilename.value = '';
  urlError.value = '';
  files.value = [];
  folderFiles.value = [];
  modalOpen.value = true;
}

async function validateUrl() {
  if (form.value.type !== 'url' || !form.value.location.trim()) return;
  validatingUrl.value = true;
  try {
    const result = await validateStressSourceUrlApi(form.value.location.trim());
    urlFilename.value = result.filename;
  } catch (error: any) {
    urlFilename.value = '';
    urlError.value = error?.message || 'URL 无法访问';
  } finally {
    validatingUrl.value = false;
  }
}

async function toggleSourceDownload(source: StressSource) {
  try {
    if (source.status === 'downloading' || source.status === 'pausing') await pauseStressSourceDownloadApi(source.id);
    else await resumeStressSourceDownloadApi(source.id);
    emit('refresh');
  } catch (error: any) {
    message.error(error?.message || '下载操作失败');
  }
}

function openEdit(source: StressSource) {
  editingSource.value = source;
  editKinds.value = [...source.kinds];
  editOpen.value = true;
}

async function saveTypes() {
  if (!editingSource.value) return;
  savingTypes.value = true;
  try {
    await updateStressSourceTypesApi(editingSource.value.id, editKinds.value);
    message.success('工具类型已更新');
    editOpen.value = false;
    emit('refresh');
  } finally {
    savingTypes.value = false;
  }
}

async function importSource() {
  if (!form.value.name.trim()) {
    message.warning('请填写工具名称');
    return;
  }
  if (!form.value.kinds.length) {
    message.warning('请选择测试工具支持的测试类型');
    return;
  }
  if (form.value.type === 'git' && !form.value.location.trim()) {
    message.warning('请填写 Git 仓库地址');
    return;
  }
  if (form.value.type === 'url' && (!form.value.location.trim() || !urlFilename.value)) {
    message.warning('请先输入并校验可用的 URL');
    return;
  }
  if (!['git', 'url'].includes(form.value.type) && !selectedUploadCount()) {
    message.warning('请选择要上传的文件');
    return;
  }
  importing.value = true;
  try {
    if (form.value.type === 'git' || form.value.type === 'url') {
      await importStressSourceApi(form.value.type === 'url' ? { ...form.value, filename: urlFilename.value } : form.value);
    } else {
      const uploaded = form.value.type === 'files' ? files.value : folderFiles.value;
      const relativePaths = form.value.type === 'folder' ? uploaded.map((file) => (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name) : [];
      await uploadStressSourceApi(form.value, uploaded, relativePaths);
    }
    message.success('工具导入成功');
    modalOpen.value = false;
    emit('refresh');
  } catch (error: any) {
    message.error(uploadErrorMessage(error));
  } finally {
    importing.value = false;
  }
}

async function remove(source: StressSource) {
  await deleteStressSourceApi(source.id);
    message.success('工具已删除');
  emit('refresh');
}
</script>

<template>
  <Card size="small" title="工具配置管理">
    <template #extra><Button type="primary" @click="openNew">新建工具</Button></template>
    <Table :columns="columns" :data-source="tableRows" :pagination="{ pageSize: 10 }" row-key="id" size="small">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'name'">
          <span class="font-medium text-gray-900 dark:text-gray-100">{{ record.name }}</span>
        </template>
        <template v-else-if="column.dataIndex === 'artifact_type'">
          <Tag v-if="record.builtin" color="geekblue">系统工具</Tag>
          <template v-else>
          <Tag :color="record.available === false ? 'default' : record.artifact_type === 'binary' ? 'purple' : record.artifact_type === 'archive' || record.type === 'archive' ? 'blue' : 'green'">{{ record.available === false ? '不可用' : artifactLabel(record as StressSource) }}</Tag>
          <div v-for="architecture in record.architectures || []" :key="architecture" class="mt-1 text-xs text-gray-500">{{ architecture }}</div>
          </template>
        </template>
        <template v-else-if="column.dataIndex === 'file_count'">{{ record.builtin ? (record.file_count ? '已导入' : 0) : record.file_count }}</template>
        <template v-else-if="column.dataIndex === 'size_bytes'">{{ formatSize(record.size_bytes) }}</template>
        <template v-else-if="column.dataIndex === 'precompiled'">
          <div v-if="!record.precompiled?.length" class="text-xs text-gray-400">暂无预编译文件</div>
          <div v-for="item in record.precompiled" :key="`${item.os_family}-${item.os_version}-${item.arch}-${item.binary_name}`" class="text-xs">
            <div class="font-mono">{{ item.binary_name }} · {{ formatSize(item.size_bytes) }}</div>
            <div class="text-gray-400">{{ item.os_family }} {{ item.os_version }} · {{ item.arch }}</div>
          </div>
        </template>
        <template v-else-if="column.dataIndex === 'location'">
          <a v-if="record.builtin" :href="record.location" target="_blank" rel="noreferrer" class="block truncate text-xs text-blue-600" :title="record.location">{{ record.location }}</a>
          <div v-if="record.type === 'url'" class="space-y-1 text-xs">
            <a :href="record.location" target="_blank" rel="noreferrer" class="block truncate text-blue-600" :title="record.location">{{ record.location }}</a>
            <div class="truncate font-mono text-gray-500" :title="record.filename">{{ record.filename }}</div>
            <div :class="record.status === 'error' ? 'text-red-500' : record.status === 'success' ? 'text-green-600' : 'text-blue-600'">{{ sourceStatusLabel(record as StressSource) }}</div>
          </div>
          <span v-else class="block truncate text-xs" :title="sourceLabel(record as StressSource)">{{ sourceLabel(record as StressSource) }}</span>
        </template>
        <template v-else-if="column.dataIndex === 'kinds'">
          <Tag v-if="record.builtin" color="blue">系统工具</Tag>
          <template v-else><Tag v-for="kind in displayKinds(record.kinds)" :key="kind" color="blue">{{ kind }}</Tag></template>
        </template>
        <template v-else-if="column.dataIndex === 'dependency_status'">
          <template v-if="record.builtin">
            <Tag :color="record.dependency_status?.[0]?.configured === true ? 'success' : record.dependency_status?.[0]?.configured === false ? 'error' : 'default'">{{ record.dependency_status?.[0]?.configured === true ? '已安装' : record.dependency_status?.[0]?.configured === false ? '未安装' : '待检测' }}</Tag>
            <div v-if="record.dependency_status?.[0]?.detail" class="mt-1 max-w-64 truncate font-mono text-xs text-gray-400" :title="record.dependency_status[0].detail">{{ record.dependency_status[0].detail }}</div>
          </template>
          <template v-else-if="record.dependency_status?.length">
            <Tag v-for="dependency in record.dependency_status" :key="dependency.name" :color="dependency.configured === false ? 'error' : dependency.configured === true ? 'success' : 'default'" :title="dependency.detail">{{ dependency.name }} · {{ dependency.configured === false ? '缺失' : dependency.configured === true ? '已配置' : '待检测' }}</Tag>
            <div v-if="record.dependency_status.some((dependency: { configured: boolean | null }) => dependency.configured === false)" class="mt-1 text-xs text-red-500">依赖缺失</div>
          </template>
          <Tag v-else color="error">依赖缺失（未配置依赖）</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'action'">
          <template v-if="record.builtin">
            <Button size="small" type="link" @click="builtinTool = record.builtin; builtinModalOpen = true">配置</Button>
            <Button size="small" type="link" :loading="builtinBusy === `${record.builtin}:detect`" @click="detectBuiltin(record.builtin)">检测</Button>
            <Button size="small" type="link" :loading="builtinBusy === `${record.builtin}:import`" @click="importBuiltin(record.builtin)">导入源码</Button>
          </template>
          <ToolAction v-if="record.type === 'url' && ['downloading', 'pausing', 'paused', 'error', 'pending'].includes(record.status || '')" :icon="record.status === 'downloading' || record.status === 'pausing' ? 'stop' : 'refresh'" :label="record.status === 'downloading' || record.status === 'pausing' ? '暂停下载' : record.status === 'error' ? '重试下载' : '继续下载'" icon-only @click="toggleSourceDownload(record as StressSource)" />
          <template v-if="!record.builtin">
            <Button size="small" type="link" @click="openEdit(record as StressSource)">编辑</Button>
            <Popconfirm title="确认删除该工具？" @confirm="remove(record as StressSource)"><Button danger size="small" type="link">删除</Button></Popconfirm>
          </template>
        </template>
      </template>
    </Table>

    <Modal v-model:open="builtinModalOpen" :title="builtinTool === 'ipmi' ? '通用 IPMI 客户端配置' : 'DISM 工具配置'" width="900px" :footer="null">
      <ToolSourceConfig :tool="builtinTool" @saved="loadBuiltinTools" />
    </Modal>

    <Modal v-model:open="modalOpen" title="新建工具" :confirm-loading="importing" width="760px" @ok="importSource">
      <Form layout="vertical">
        <Form.Item label="工具名称"><Input v-model:value="form.name" placeholder="stress-ng / gpu-burn / 自定义工具" @change="form.kinds = inferKinds(form.name)" /></Form.Item>
        <Form.Item label="导入方式">
          <Select v-model:value="form.type" :options="[{ label: '本地文件', value: 'files' }, { label: '本地文件夹', value: 'folder' }, { label: 'URL 下载', value: 'url' }, { label: 'Git 仓库', value: 'git' }]" />
        </Form.Item>
        <Form.Item v-if="form.type === 'git' || form.type === 'url'" label="来源">
          <Input v-model:value="form.location" :placeholder="form.type === 'git' ? 'https://github.com/ColinIanKing/stress-ng.git' : 'https://example.com/tool.tar.gz'" />
          <div v-if="form.type === 'url' && urlFilename" class="mt-1 flex items-center gap-1 text-xs text-gray-500">
            <svg class="h-4 w-4 shrink-0 text-green-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></svg>
            <span class="break-all">{{ urlFilename }}</span>
          </div>
          <div v-if="form.type === 'url' && urlError" class="mt-1 text-xs text-red-500">{{ urlError }}</div>
          <div v-if="form.type === 'url' && validatingUrl" class="mt-1 text-xs text-gray-400">正在校验 URL...</div>
        </Form.Item>
        <Form.Item v-else-if="form.type === 'files'" label="本地文件 / 压缩包">
          <Button @click="fileInput?.click()">选择文件</Button><input ref="fileInput" style="display: none" type="file" multiple @change="selectFiles(($event.target as HTMLInputElement).files, 'files')" />
          <div class="mt-2 text-xs text-gray-500">已选择 {{ files.length }} 个文件</div>
          <div v-for="file in files" :key="`${file.name}-${file.size}`" class="max-h-40 overflow-y-auto font-mono text-xs text-gray-600">{{ file.name }}</div>
        </Form.Item>
        <Form.Item v-else-if="form.type === 'folder'" label="本地文件夹">
          <Button @click="folderInput?.click()">选择文件夹</Button><input ref="folderInput" style="display: none" type="file" webkitdirectory multiple @change="selectFiles(($event.target as HTMLInputElement).files, 'folder')" />
          <div class="mt-2 text-xs text-gray-500">已选择 {{ folderFiles.length }} 个文件</div>
          <div v-for="file in folderFiles" :key="`${file.name}-${file.size}`" class="max-h-40 overflow-y-auto font-mono text-xs text-gray-600">{{ (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name }}</div>
        </Form.Item>
        <Form.Item label="测试类型">
          <Select v-model:value="form.kinds" mode="multiple" :options="kindOptions.map((item) => ({ ...item }))" placeholder="选择测试工具支持的测试类型" />
        </Form.Item>
      </Form>
    </Modal>

    <Modal v-model:open="editOpen" title="编辑工具类型" :confirm-loading="savingTypes" width="640px" @ok="saveTypes">
      <Form layout="vertical">
        <Form.Item label="工具名称"><Input :value="editingSource?.name" disabled /></Form.Item>
        <Form.Item label="来源"><Input :value="editingSource ? sourceLabel(editingSource) : ''" disabled /></Form.Item>
        <Form.Item label="测试类型"><Select v-model:value="editKinds" mode="multiple" :options="kindOptions.map((item) => ({ ...item }))" /></Form.Item>
      </Form>
    </Modal>
  </Card>
</template>
