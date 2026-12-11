<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Empty,
  Input,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  getPxeMenuApi,
  listIsosApi,
  previewPxeMenuApi,
  savePxeMenuApi,
  type PxeIsoItem,
} from '#/api';

import CopyText from '../../shared/CopyText.vue';

defineOptions({ name: 'XibmcPxeMenu' });

const menu = ref('');
const menuUrl = ref('');
const menuSource = ref('');
const isos = ref<PxeIsoItem[]>([]);
const keyword = ref('');
const loading = ref(false);
const saving = ref(false);
const editorOpen = ref(false);

const filteredIsos = computed(() => {
  const query = keyword.value.trim().toLowerCase();
  return isos.value.filter((iso) =>
    !query || iso.filename.toLowerCase().includes(query),
  );
});

const isoColumns = [
  { title: '引导名称', dataIndex: 'filename', minWidth: 280 },
  { title: '系统', dataIndex: 'os_family', width: 130 },
  { title: '版本', dataIndex: 'version', width: 110 },
  { title: '架构', dataIndex: 'arch', width: 100 },
  { title: '状态', dataIndex: 'status', width: 100 },
];

async function loadMenu() {
  loading.value = true;
  try {
    const [menuRes, isoRes] = await Promise.all([getPxeMenuApi(), listIsosApi()]);
    menu.value = menuRes.menu ?? '';
    menuUrl.value = menuRes.url ?? '';
    menuSource.value = menuRes.source ?? '';
    isos.value = isoRes.items ?? isoRes.isos ?? [];
  } finally {
    loading.value = false;
  }
}

async function preview() {
  const res = await previewPxeMenuApi();
  menu.value = res.menu ?? '';
  message.success('已生成默认 ISO 引导菜单');
}

async function save() {
  saving.value = true;
  try {
    await savePxeMenuApi(menu.value);
    message.success('菜单已保存');
    editorOpen.value = false;
    await loadMenu();
  } finally {
    saving.value = false;
  }
}

async function restoreDefault() {
  await savePxeMenuApi('');
  message.success('已恢复为 ISO 文件名自动生成菜单');
  await loadMenu();
}

onMounted(loadMenu);
</script>

<template>
  <Page
    description="PXE 只负责引导：菜单名称与镜像库 ISO 文件名一致，客户端通过 HTTP 直接挂载完整 ISO，不解包、不生成无人值守脚本。"
    title="iPXE 启动菜单"
  >
    <template #extra>
      <Space wrap>
        <Button :loading="loading" @click="loadMenu">刷新</Button>
        <Button @click="preview">生成默认菜单</Button>
        <Button type="primary" @click="editorOpen = true">查看 / 编辑脚本</Button>
      </Space>
    </template>

    <Alert
      class="mb-4"
      message="完整 ISO 网络挂载"
      description="菜单使用 sanboot 通过 HTTP 挂载 ISO。适合 Live、PE、工具盘及支持 ISO 直启的系统；普通安装盘是否可引导取决于镜像自身是否支持网络/虚拟块设备启动。"
      show-icon
      type="info"
    />

    <Card class="mb-4" size="small" title="菜单状态">
      <div class="flex flex-wrap items-center gap-3">
        <Tag color="blue">{{ menuSource || '自动生成' }}</Tag>
        <span class="text-xs text-gray-500">共 {{ isos.length }} 个 ISO 引导项</span>
        <div v-if="menuUrl" class="ml-auto flex items-center gap-2">
          <CopyText :text="menuUrl" />
        </div>
      </div>
    </Card>

    <Card size="small" title="ISO 引导项">
      <template #extra>
        <Input.Search
          v-model:value="keyword"
          allow-clear
          class="!w-64"
          placeholder="按 ISO 文件名搜索"
        />
      </template>
      <Table
        :columns="isoColumns"
        :data-source="filteredIsos"
        :loading="loading"
        :pagination="false"
        row-key="id"
        size="small"
        :scroll="{ x: 720 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'status'">
            <Tag :color="record.status === 'ready' ? 'green' : 'default'">
              {{ record.status === 'ready' ? '可引导' : record.status }}
            </Tag>
          </template>
        </template>
      </Table>
      <Empty v-if="!filteredIsos.length" description="暂无 ISO，请先在镜像库或 PXE 服务页导入" />
    </Card>

    <Card class="mt-4" size="small" title="脚本维护">
      <Space>
        <Button @click="editorOpen = true">编辑 iPXE 脚本</Button>
        <Button danger @click="restoreDefault">恢复自动生成</Button>
      </Space>
    </Card>

    <Input.TextArea
      v-if="editorOpen"
      v-model:value="menu"
      class="mt-4 font-mono"
      :rows="22"
      placeholder="#!ipxe"
    />
    <div v-if="editorOpen" class="mt-3 flex justify-end gap-2">
      <Button @click="editorOpen = false">取消</Button>
      <Button :loading="saving" type="primary" @click="save">保存菜单</Button>
    </div>
  </Page>
</template>
