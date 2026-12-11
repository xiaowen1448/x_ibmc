<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Alert, Button, Card, Space, Table, Tag, message } from 'ant-design-vue';

import {
  downloadBootFileApi,
  downloadPxeSoftFileApi,
  getNetbootxyzStatusApi,
  getPxeLocalConfigApi,
  listBootFilesApi,
  listPxeSoftFilesApi,
  savePxeLocalConfigApi,
  type PxeBootFile,
} from '#/api';
import { downloadFile } from '#/api/download';

defineOptions({ name: 'XibmcBootFilesCard' });

const items = ref<PxeBootFile[]>([]);
const tftpRoot = ref('');
const loading = ref(false);
const downloading = ref('');

/** 分发角色（soft）下的引导辅助文件：wimboot 之类，缺了 Windows 条目起不来 */
const softItems = ref<any[]>([]);
const softDownloading = ref('');

/** netboot.xyz 产物状态 + 菜单形态 / 上游菜单配置
 *  产物由 tools_pxe/fetch_netbootxyz.py 落到 data/pxe/netbootxyz/：
 *  上游菜单集（menus/，含 live 镜像与工具盘入口）与 netboot.xyz 自家固件。 */
const nbxStatus = ref<any>({});
const nbxSaving = ref(false);

async function loadNbx() {
  try {
    nbxStatus.value = await getNetbootxyzStatusApi();
  } catch {
    /* 拦截器已提示 */
  }
}

/** 把上游菜单指向本地版（内网没有外网出口时用） */
async function useLocalUpstream() {
  const url = String(nbxStatus.value?.local_menu_url ?? '');
  if (!url) return;
  nbxSaving.value = true;
  try {
    const cfg = await getPxeLocalConfigApi();
    await savePxeLocalConfigApi({ ...cfg, upstream_menu_url: url });
    message.success('已切换到本地 netboot.xyz 菜单');
    await loadNbx();
  } catch {
    /* 拦截器已提示 */
  } finally {
    nbxSaving.value = false;
  }
}

/** 切回官方上游菜单（需要客户机网段能访问外网） */
async function useOfficialUpstream() {
  nbxSaving.value = true;
  try {
    const cfg = await getPxeLocalConfigApi();
    await savePxeLocalConfigApi({
      ...cfg,
      upstream_menu_url: 'https://boot.netboot.xyz/menu.ipxe',
    });
    message.success('已切换到官方上游 netboot.xyz 菜单');
    await loadNbx();
  } catch {
    /* 拦截器已提示 */
  } finally {
    nbxSaving.value = false;
  }
}

const ARCH_OPTIONS = [
  { label: 'BIOS 固件', value: 'bios' },
  { label: 'UEFI x64 固件', value: 'efi64' },
  { label: 'UEFI IA32 固件', value: 'efi32' },
  { label: 'UEFI ARM64 固件', value: 'efiarm64' },
  { label: 'UEFI ARM32 固件', value: 'efiarm32' },
];

const columns = [
  { dataIndex: 'arch', title: '固件类型', width: 140 },
  { dataIndex: 'file', title: '生效文件' },
  { dataIndex: 'size', title: '体积', width: 110 },
  { dataIndex: 'candidates', title: '可接受的文件名' },
  { dataIndex: 'status', title: '状态', width: 110 },
  { dataIndex: 'actions', title: '操作', width: 160, fixed: 'right' as const },
];

async function load() {
  loading.value = true;
  try {
    const res = await listBootFilesApi();
    tftpRoot.value = res.tftp_root ?? '';
    items.value = (res.items ?? []) as PxeBootFile[];
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

async function download(arch: string) {
  downloading.value = arch;
  try {
    const res = await downloadBootFileApi(arch);
    message.success(res?.message ?? '下载完成');
    await load();
  } catch {
    /* 拦截器已提示 */
  } finally {
    downloading.value = '';
  }
}

async function loadSoft() {
  try {
    const res = await listPxeSoftFilesApi();
    softItems.value = (res.items ?? []) as any[];
  } catch {
    /* 拦截器已提示 */
  }
}

async function downloadSoft(key: string) {
  softDownloading.value = key;
  try {
    const res = await downloadPxeSoftFileApi(key);
    message.success(res?.message ?? '下载完成');
    await loadSoft();
  } catch {
    /* 拦截器已提示 */
  } finally {
    softDownloading.value = '';
  }
}

async function downloadFileDirect(item: any) {
  try {
    await downloadFile(`/pxe/tftp/${item.file}`, { filename: item.file });
  } catch (error) {
    message.error((error as Error).message);
  }
}

onMounted(() => {
  load();
  loadSoft();
  loadNbx();
});
</script>

<template>
  <Card size="small" title="引导文件（固件）">
    <template #extra>
      <Space>
        <Button :loading="loading" @click="load">刷新检测</Button>
        <Button
          v-for="a in ARCH_OPTIONS.filter((x) => x.value === 'bios' || x.value === 'efi64')"
          :key="a.value"
          :loading="downloading === a.value"
          type="primary"
          @click="download(a.value)"
        >
          下载{{ a.label }}
        </Button>
      </Space>
    </template>
    <div v-if="tftpRoot" class="mb-2 text-xs text-gray-500">TFTP 根目录：{{ tftpRoot }}</div>

    <div class="mb-3 flex flex-wrap items-center gap-3">
      <span class="text-xs text-gray-500">菜单形态</span>
      <Tag color="green">{{ nbxStatus.menu_style === 'classic' ? '经典扁平菜单' : 'netboot.xyz 风格层级菜单' }}</Tag>
      <span class="text-xs text-gray-500">上游菜单</span>
      <span class="text-xs">{{ nbxStatus.upstream_menu_url || '未配置（仅本地安装条目）' }}</span>
      <Button size="small" :loading="nbxSaving" @click="useLocalUpstream">
        用本地 netboot.xyz 菜单
      </Button>
      <Button size="small" :loading="nbxSaving" @click="useOfficialUpstream">
        用官方上游菜单
      </Button>
      <Button size="small" :loading="nbxSaving" @click="loadNbx">刷新</Button>
    </div>
    <Alert
      v-if="!nbxStatus.menus_ready"
      class="mb-3"
      message="netboot.xyz 上游菜单集还没落地：live 镜像 / 工具盘 / Windows / ESXi 条目不可用。执行 python tools_pxe/fetch_netbootxyz.py 获取（也可只用本地安装条目）。"
      size="small"
      type="info"
      show-icon
    />
    <div v-else class="mb-3 text-xs text-gray-500">
      netboot.xyz 产物目录：{{ nbxStatus.root }}（菜单 {{ nbxStatus.menu_count }} 个 ·
      固件 {{ (nbxStatus.files ?? []).filter((f: any) => f.ready).length }}/
      {{ (nbxStatus.files ?? []).length }} 就绪）
    </div>
    <Table
      :columns="columns"
      :data-source="items"
      :loading="loading"
      :pagination="{ pageSize: 10, size: 'small', hideOnSinglePage: true }"
      row-key="arch"
      size="small"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'candidates'">
          <span class="text-xs">{{ (record.candidates ?? []).join('、') }}</span>
        </template>
        <template v-else-if="column.dataIndex === 'status'">
          <Tag :color="record.ready ? 'green' : record.required ? 'red' : 'default'">
            {{
              record.ready
                ? '已就绪'
                : record.required
                  ? '缺失（必需）'
                  : '缺失（可选）'
            }}
          </Tag>
        </template>
        <template v-else-if="column.dataIndex === 'actions'">
          <Space :size="4">
            <Button
              v-if="record.ready"
              size="small"
              type="link"
              @click="downloadFileDirect(record)"
            >
              下载
            </Button>
            <Button
              v-else
              size="small"
              type="link"
              :loading="downloading === record.arch"
              @click="download(record.arch)"
            >
              下载固件
            </Button>
          </Space>
        </template>
      </template>
    </Table>

    <div class="mt-4">
      <div class="mb-2 text-xs text-gray-500">
        引导辅助文件（放在 data/pxe/images/soft/ 目录，Windows 安装条目必需）
      </div>
      <Table
        :columns="[
          { dataIndex: 'label', title: '文件' },
          { dataIndex: 'name', title: '文件名', width: 140 },
          { dataIndex: 'size', title: '体积', width: 110 },
          { dataIndex: 'note', title: '说明' },
          { dataIndex: 'status', title: '状态', width: 110 },
          { dataIndex: 'actions', title: '操作', width: 140 },
        ]"
        :data-source="softItems"
        :pagination="false"
        row-key="key"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'size'">
            {{ record.size ? `${(record.size / 1024).toFixed(1)} KB` : '—' }}
          </template>
          <template v-else-if="column.dataIndex === 'note'">
            <span class="text-xs text-gray-500">{{ record.note }}</span>
          </template>
          <template v-else-if="column.dataIndex === 'status'">
            <Tag :color="record.ready ? 'green' : 'red'">
              {{ record.ready ? '已就绪' : '缺失' }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Button
              v-if="!record.ready"
              size="small"
              type="link"
              :loading="softDownloading === record.key"
              @click="downloadSoft(record.key)"
            >
              下载
            </Button>
            <span v-else class="text-xs text-gray-400">已就绪</span>
          </template>
        </template>
      </Table>
    </div>
  </Card>
</template>
