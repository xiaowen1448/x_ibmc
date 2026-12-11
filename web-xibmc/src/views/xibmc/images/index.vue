<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Empty,
  Input,
  Popconfirm,
  Progress,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  cancelImageDownloadApi,
  copyLocalImageApi,
  deleteIsoApi,
  getImageDownloadApi,
  getImageLibDirApi,
  importIsoApi,
  listImageSourcesApi,
  reimportIsoApi,
  saveImageLibDirApi,
  scanIsosApi,
  startImageDownloadApi,
  type ImageLibFile,
  type ImageSource,
} from '#/api';
import { uploadPxeFile } from '#/api/upload';

import { confirmDialog } from '../shared/confirm';
import CopyText from '../shared/CopyText.vue';

defineOptions({ name: 'XibmcImages' });

// ---------------- 本地目录 ----------------

const dir = ref('');
const defaultDir = ref('');
const mediaBaseUrl = ref('');
const files = ref<ImageLibFile[]>([]);
const dirInput = ref('');
const loading = ref(false);
const savingDir = ref(false);
const scanning = ref(false);

const STATUS_META: Record<string, { label: string; color: string }> = {
  unregistered: { label: '未登记', color: 'default' },
  pending: { label: '待处理', color: 'orange' },
  ready: { label: '就绪', color: 'green' },
  error: { label: '失败', color: 'red' },
};

function statusMeta(status: string) {
  return STATUS_META[status] ?? { label: status, color: 'default' };
}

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

function humanTime(seconds?: number): string {
  if (!seconds) return '';
  return new Date(seconds * 1000).toLocaleString();
}

async function loadDir() {
  loading.value = true;
  try {
    const res = await getImageLibDirApi();
    dir.value = res.dir ?? '';
    defaultDir.value = res.default_dir ?? '';
    mediaBaseUrl.value = res.media_base_url ?? '';
    dirInput.value = res.dir ?? '';
    files.value = (res.files ?? []) as ImageLibFile[];
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

async function saveDir() {
  savingDir.value = true;
  try {
    const res = await saveImageLibDirApi(dirInput.value.trim());
    message.success(res?.message ?? '目录已保存');
    await loadDir();
    await scan();
  } catch {
    /* 拦截器已提示 */
  } finally {
    savingDir.value = false;
  }
}

async function scan() {
  scanning.value = true;
  try {
    const res = await scanIsosApi();
    message.success(`扫描完成，新增 ${res.added ?? 0} 条登记`);
    await loadDir();
  } catch {
    /* 拦截器已提示 */
  } finally {
    scanning.value = false;
  }
}

// ---------------- 可用镜像 ----------------

const busy = ref(false);

async function importOne(item: ImageLibFile) {
  busy.value = true;
  try {
    if (item.registered && item.iso_id) {
      await reimportIsoApi(String(item.iso_id));
      message.success('已重新导入');
    } else {
      await importIsoApi({ filename: item.name });
      message.success('已登记并导入');
    }
    await loadDir();
  } catch {
    /* 拦截器已提示 */
  } finally {
    busy.value = false;
  }
}

async function remove(item: ImageLibFile) {
  const ok = await confirmDialog({
    title: '删除镜像',
    content: `确认删除「${item.name}」文件？（登记记录保留，可重新扫描登记）`,
    danger: true,
  });
  if (!ok) return;
  if (item.iso_id) {
    await deleteIsoApi(String(item.iso_id), true);
  } else {
    // 未登记：只删文件（复用上传通道的删除能力没有单独接口，走 copy-local 的镜像目录）
    message.warning('该文件未登记，请在服务器上手动删除');
    return;
  }
  message.success('已删除');
  await loadDir();
}

const fileColumns = [
  { dataIndex: 'name', title: '镜像文件', width: 300, ellipsis: true },
  { dataIndex: 'os', title: 'OS / 版本 / 架构', width: 170 },
  { dataIndex: 'size', title: '体积', width: 100 },
  { dataIndex: 'modified', title: '修改时间', width: 170 },
  { dataIndex: 'status', title: '登记状态', width: 110 },
  { dataIndex: 'strategy', title: '引导策略', width: 120 },
  { dataIndex: 'actions', title: '操作', width: 200, fixed: 'right' as const },
];

// ---------------- 联网下载 ----------------

const sources = ref<ImageSource[]>([]);
const dlUrl = ref('');
const dlName = ref('');
const dl = ref({ busy: false, status: 'idle', filename: '', received: 0, total: 0, percent: 0, speed: 0, error: '' });
let dlTimer: ReturnType<typeof setInterval> | undefined;

const readyCount = computed(() => files.value.filter((f) => f.status === 'ready').length);
const unregisteredCount = computed(
  () => files.value.filter((f) => f.status === 'unregistered').length,
);

async function loadSources() {
  try {
    const res = await listImageSourcesApi();
    sources.value = (res.sources ?? []) as ImageSource[];
  } catch {
    /* 拦截器已提示 */
  }
}

async function refreshDownload() {
  try {
    const res = await getImageDownloadApi();
    const before = dl.value.status;
    dl.value = {
      busy: res.busy, status: res.status, filename: res.filename,
      received: res.received, total: res.total, percent: res.percent,
      speed: res.speed, error: res.error,
    };
    if (before === 'downloading' && (res.status === 'done' || res.status === 'error')) {
      await loadDir();
      if (res.status === 'done') message.success(`${res.filename} 下载完成，已重新扫描目录`);
    }
  } catch {
    /* 忽略轮询失败 */
  }
}

function watchDownload() {
  if (dlTimer) return;
  dlTimer = setInterval(() => void refreshDownload(), 1000);
}

async function startDownload(url: string, filename = '') {
  if (!url.trim()) {
    message.warning('请填写下载地址');
    return;
  }
  try {
    const res = await startImageDownloadApi({ url: url.trim(), filename: filename.trim() });
    dl.value = { ...dl.value, busy: true, status: 'downloading', error: '' };
    message.success(res?.message ?? '已开始下载');
    watchDownload();
    await refreshDownload();
  } catch (error) {
    message.error((error as Error).message);
  }
}

async function cancelDownload() {
  await cancelImageDownloadApi();
  message.info('已取消下载');
  await refreshDownload();
}

// ---------------- 手动下载 ----------------

const localPath = ref('');
const uploadPercent = ref(-1);
const copying = ref(false);

async function uploadIso(file: File) {
  uploadPercent.value = 0;
  try {
    await uploadPxeFile('images', file, (p) => {
      uploadPercent.value = p;
    });
    message.success('上传完成');
    await loadDir();
    await scan();
  } catch (error) {
    message.error((error as Error).message);
  } finally {
    setTimeout(() => {
      uploadPercent.value = -1;
    }, 1500);
  }
}

async function copyLocal() {
  if (!localPath.value.trim()) {
    message.warning('请填写服务器上的 ISO 路径');
    return;
  }
  copying.value = true;
  try {
    const res = await copyLocalImageApi(localPath.value.trim());
    message.success(res?.message ?? '已复制进镜像目录');
    localPath.value = '';
    await loadDir();
    await scan();
  } catch {
    /* 拦截器已提示 */
  } finally {
    copying.value = false;
  }
}

onMounted(async () => {
  await Promise.all([loadDir(), loadSources()]);
  await refreshDownload();
  watchDownload();
});

onUnmounted(() => {
  if (dlTimer) clearInterval(dlTimer);
});
</script>

<template>
  <Page
    description="镜像库：配置本地镜像目录、查看可用镜像、联网下载官方系统镜像，或手动上传 / 复制已有 ISO。"
    title="镜像库"
  >
    <!-- 本地目录 -->
    <Card size="small" title="本地镜像目录" class="mb-4">
      <template #extra>
        <Space wrap>
          <Button :loading="loading" @click="loadDir">刷新</Button>
          <Button :loading="scanning" @click="scan">扫描并登记</Button>
          <Button :loading="savingDir" type="primary" @click="saveDir">保存并读取</Button>
        </Space>
      </template>

      <Alert
        class="mb-3"
        type="info"
        show-icon
        message="镜像目录与「PXE 服务 → 镜像分发配置」共用同一项配置。新文件先「扫描并登记」或行内「登记并导入」——直启架构下登记即就绪，内核与安装源由 eiso 按需读，不需要解包。"
      />

      <div class="mb-3 flex flex-wrap items-center gap-3 text-xs text-gray-500">
        <span>当前目录：<b class="text-gray-700">{{ dir || '—' }}</b></span>
        <span>文件 {{ files.length }} 个（就绪 {{ readyCount }} / 未登记 {{ unregisteredCount }}）</span>
        <span v-if="mediaBaseUrl">访问基址：{{ mediaBaseUrl }}</span>
        <span v-if="defaultDir">默认目录：{{ defaultDir }}</span>
      </div>

      <div class="flex flex-wrap items-end gap-2">
        <div class="flex min-w-[24rem] flex-1 flex-col gap-1">
          <span class="text-xs text-gray-500">镜像目录（服务器上的绝对路径，留空恢复默认）</span>
          <Input v-model:value="dirInput" placeholder="D:\iso 或 /data/iso" />
        </div>
      </div>
    </Card>

    <!-- 可用镜像 -->
    <Card size="small" title="可用镜像" class="mb-4">
      <Empty v-if="!files.length && !loading" description="目录里还没有镜像，去下面下载或上传" />
      <Table
        v-else
        :columns="fileColumns"
        :data-source="files"
        :loading="loading"
        :pagination="{ pageSize: 10, size: 'small', hideOnSinglePage: true }"
        row-key="name"
        size="small"
        :scroll="{ x: 1300 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'">
            <div class="truncate font-medium" :title="record.name">{{ record.name }}</div>
            <div class="truncate text-xs text-gray-400" :title="record.name">
              {{ mediaBaseUrl }}/media/iso/{{ record.name }}
            </div>
          </template>
          <template v-else-if="column.dataIndex === 'os'">
            {{ record.os_family || '—' }} {{ record.version || '' }} {{ record.arch || '' }}
          </template>
          <template v-else-if="column.dataIndex === 'size'">
            {{ humanSize(record.size) }}
          </template>
          <template v-else-if="column.dataIndex === 'modified'">
            {{ humanTime(record.modified) }}
          </template>
          <template v-else-if="column.dataIndex === 'status'">
            <Tag :color="statusMeta(record.status).color">
              {{ statusMeta(record.status).label }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'strategy'">
            {{ record.boot_strategy || '—' }}
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Space :size="4" wrap>
              <Button
                :loading="busy"
                size="small"
                type="link"
                @click="importOne(record as ImageLibFile)"
              >
                {{ record.registered ? '重新导入' : '登记并导入' }}
              </Button>
              <Popconfirm
                v-if="record.iso_id"
                title="确认删除该镜像文件？（不动登记记录，可重新扫描登记）"
                ok-text="删除"
                cancel-text="取消"
                @confirm="remove(record as ImageLibFile)"
              >
                <Button danger size="small" type="link">删除</Button>
              </Popconfirm>
            </Space>
          </template>
        </template>
      </Table>
    </Card>

    <!-- 联网下载 -->
    <Card size="small" title="联网下载" class="mb-4">
      <template #extra>
        <span class="text-xs text-gray-400">地址以各官网为准，取不到时用自定义 URL</span>
      </template>

      <div v-if="dl.busy || dl.status === 'downloading'" class="mb-3 rounded border border-dashed p-3">
        <div class="mb-1 flex flex-wrap items-center gap-3 text-xs text-gray-500">
          <span>正在下载：{{ dl.filename }}</span>
          <span>{{ humanSize(dl.received) }}{{ dl.total ? ` / ${humanSize(dl.total)}` : '' }}</span>
          <span v-if="dl.speed">{{ humanSize(dl.speed) }}/s</span>
          <span>{{ dl.percent }}%</span>
        </div>
        <Progress :percent="dl.percent" :status="dl.percent >= 100 ? 'success' : 'active'" />
        <div class="mt-2">
          <Button danger size="small" @click="cancelDownload">取消下载</Button>
        </div>
      </div>
      <div v-else-if="dl.status === 'error'" class="mb-3">
        <Alert type="error" show-icon :message="`下载失败：${dl.error}`" />
      </div>

      <Table
        :columns="[
          { dataIndex: 'name', title: '系统镜像', width: 280 },
          { dataIndex: 'os', title: '家族 / 版本 / 架构', width: 180 },
          { dataIndex: 'size_hint', title: '体积', width: 100 },
          { dataIndex: 'note', title: '说明', ellipsis: true },
          { dataIndex: 'actions', title: '操作', width: 120, fixed: 'right' as const },
        ]"
        :data-source="sources"
        :pagination="false"
        row-key="key"
        size="small"
        :scroll="{ x: 900 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'">
            <div class="truncate font-medium" :title="record.name">{{ record.name }}</div>
            <div class="truncate text-xs text-gray-400" :title="record.url">
              <CopyText :text="record.url" label="复制地址" />
            </div>
          </template>
          <template v-else-if="column.dataIndex === 'os'">
            {{ record.os_family }} / {{ record.version }} / {{ record.arch }}
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Button
              :disabled="dl.busy"
              size="small"
              type="primary"
              @click="startDownload(record.url)"
            >
              下载
            </Button>
          </template>
        </template>
      </Table>

      <div class="mt-3 flex flex-wrap items-end gap-2 border-t pt-3">
        <div class="flex min-w-[22rem] flex-1 flex-col gap-1">
          <span class="text-xs text-gray-500">自定义下载地址（http/https）</span>
          <Input v-model:value="dlUrl" placeholder="https://example.com/ubuntu-24.04-live-server-amd64.iso" />
        </div>
        <div class="flex w-64 flex-col gap-1">
          <span class="text-xs text-gray-500">保存文件名（留空按地址推断）</span>
          <Input v-model:value="dlName" placeholder="ubuntu-24.04-live-server-amd64.iso" />
        </div>
        <Button :disabled="dl.busy" type="primary" @click="startDownload(dlUrl, dlName)">
          开始下载
        </Button>
      </div>
    </Card>

    <!-- 手动下载 -->
    <Card size="small" title="手动下载">
      <Alert
        class="mb-3"
        type="info"
        show-icon
        message="两条离线路径：从本机浏览器上传 ISO，或把服务器上已下载好的 ISO 复制进镜像目录。"
      />

      <div v-if="uploadPercent >= 0" class="mb-3">
        <div class="mb-1 text-xs text-gray-500">上传中 {{ uploadPercent }}%</div>
        <Progress :percent="uploadPercent" />
      </div>

      <div class="flex flex-wrap items-end gap-2">
        <div class="flex w-64 flex-col gap-1">
          <span class="text-xs text-gray-500">从本机上传（.iso / .img）</span>
          <input
            accept=".iso,.img"
            type="file"
            @change="(e) => { const f = (e.target as HTMLInputElement).files?.[0]; if (f) uploadIso(f); }"
          />
        </div>
        <div class="flex min-w-[22rem] flex-1 flex-col gap-1">
          <span class="text-xs text-gray-500">服务器本地路径（复制进镜像目录）</span>
          <Input v-model:value="localPath" placeholder="D:\Downloads\ubuntu-24.04-live-server-amd64.iso" />
        </div>
        <Button :loading="copying" type="primary" @click="copyLocal">复制进目录</Button>
      </div>
    </Card>
  </Page>
</template>
