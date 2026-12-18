<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Button, Card, Empty, Form, Input, Modal, Popconfirm, Select, Table, Tag, message } from 'ant-design-vue';

import { createImageEntryApi, deleteImageEntryApi, deleteIsoApi, importIsoFolderApi, listImageEntriesApi, updateImageEntryApi, updateIsoApi, type ImageListEntry } from '#/api';

defineOptions({ name: 'XibmcImages' });

const entries = ref<ImageListEntry[]>([]);
const loading = ref(false);
const modalOpen = ref(false);
const saving = ref(false);
const editingId = ref('');
const importing = ref(false);
const importDirectory = ref('');
const fileEditOpen = ref(false);
const fileEdit = ref({ id: 0, filename: '', note: '' });
const form = ref({ name: '', note: '', os_family: 'ubuntu', version: '', arch: 'x86_64' });

const systemOptions = [
  { label: 'Ubuntu', value: 'ubuntu' },
  { label: 'Debian', value: 'debian' },
  { label: 'Rocky Linux', value: 'rocky' },
  { label: 'AlmaLinux', value: 'alma' },
  { label: 'openEuler', value: 'openeuler' },
  { label: 'Kylin', value: 'kylin' },
  { label: 'Windows', value: 'windows' },
  { label: 'VMware ESXi', value: 'esxi' },
  { label: '通用 Linux', value: 'generic' },
];
const archOptions = [
  { label: 'x86_64 / amd64', value: 'x86_64' },
  { label: 'aarch64 / arm64', value: 'aarch64' },
];
const statusMeta: Record<string, { label: string; color: string }> = {
  configured: { label: '已配置', color: 'blue' },
  ready: { label: '就绪', color: 'green' },
  pending: { label: '处理中', color: 'orange' },
  unregistered: { label: '未登记', color: 'default' },
  error: { label: '失败', color: 'red' },
};
const columns = [
  { title: '镜像名称', dataIndex: 'name', key: 'name', width: 280, ellipsis: true },
  { title: '系统版本', dataIndex: 'version', key: 'version', width: 120 },
  { title: '镜像系列', dataIndex: 'os_family', key: 'series', width: 130 },
  { title: '系统架构', dataIndex: 'arch', key: 'arch', width: 120 },
  { title: '大小', dataIndex: 'size', key: 'size', width: 100 },
  { title: '备注', dataIndex: 'note', key: 'note', width: 180, ellipsis: true },
  { title: '操作', dataIndex: 'actions', key: 'actions', width: 160, fixed: 'right' as const },
];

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

async function load() {
  loading.value = true;
  try {
    entries.value = (await listImageEntriesApi()).items ?? [];
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

function openNew() {
  editingId.value = '';
  form.value = { name: '', note: '', os_family: 'ubuntu', version: '', arch: 'x86_64' };
  modalOpen.value = true;
}

async function save() {
  if (!editingId.value && !form.value.version.trim()) {
    message.warning('请填写系统版本');
    return;
  }
  saving.value = true;
  try {
    if (editingId.value) {
      await updateImageEntryApi(editingId.value, { name: form.value.name, note: form.value.note });
    } else {
      await createImageEntryApi({ ...form.value, version: form.value.version.trim() });
    }
    message.success('镜像已保存');
    modalOpen.value = false;
    await load();
  } finally {
    saving.value = false;
  }
}

function edit(record: ImageListEntry) {
  if (record.source === 'file' && record.iso_id) {
    fileEdit.value = { id: record.iso_id, filename: record.name, note: record.note || '' };
    fileEditOpen.value = true;
    return;
  }
  editingId.value = record.id;
  form.value = { name: record.name, note: record.note || '', os_family: record.os_family, version: record.version, arch: record.arch };
  modalOpen.value = true;
}

async function importFolder() {
  if (!importDirectory.value.trim()) return message.warning('请选择本地 ISO 文件夹');
  importing.value = true;
  try {
    const result = await importIsoFolderApi(importDirectory.value.trim());
    message.success(`导入完成：新增 ${result.imported?.length || 0} 个，跳过 ${result.skipped?.length || 0} 个${result.errors?.length ? `，失败 ${result.errors.length} 个` : ''}`);
    await load();
  } finally {
    importing.value = false;
  }
}

async function saveFileEdit(record: ImageListEntry, filename: string, note: string) {
  await updateIsoApi(String(record.iso_id), { filename, note });
  message.success('镜像已更新');
  await load();
}

async function saveLocalFile() {
  if (!fileEdit.value.filename.trim()) return message.warning('请填写文件名');
  await saveFileEdit({ iso_id: fileEdit.value.id } as ImageListEntry, fileEdit.value.filename.trim(), fileEdit.value.note);
  fileEditOpen.value = false;
}

async function removeManual(record: ImageListEntry) {
  await deleteImageEntryApi(record.id);
  message.success('镜像已删除');
  await load();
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

onMounted(load);
</script>

<template>
  <Page title="镜像库">
    <Card size="small" title="镜像列表">
      <template #extra>
        <Button type="primary" @click="openNew">镜像新增</Button>
      </template>
      <Empty v-if="!entries.length && !loading" description="暂无镜像，请点击镜像新增" />
      <Table
        v-else
        :columns="columns"
        :data-source="entries"
        :loading="loading"
        :pagination="{ pageSize: 10, size: 'small', hideOnSinglePage: true }"
        row-key="id"
        size="small"
        :scroll="{ x: 950 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'name'">
            <div class="truncate font-medium" :title="record.name">{{ record.name }}</div>
            <div class="text-xs text-gray-400">{{ record.source === 'manual' ? '手动配置' : '本地文件' }}</div>
          </template>
          <template v-else-if="column.dataIndex === 'size'">{{ humanSize(record.size) }}</template>
          <template v-else-if="column.dataIndex === 'status'">
            <Tag :color="(statusMeta[record.status] ?? { color: 'default' }).color">
              {{ (statusMeta[record.status] ?? { label: record.status }).label }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Button size="small" type="link" @click="edit(record as ImageListEntry)">编辑</Button>
            <Popconfirm
              v-if="record.source === 'manual' || record.iso_id"
              title="确认删除该镜像记录？"
              @confirm="record.source === 'manual' ? removeManual(record as ImageListEntry) : remove(record as ImageListEntry)"
            >
              <Button danger size="small" type="link">删除</Button>
            </Popconfirm>
          </template>
        </template>
      </Table>
    </Card>

    <Card class="mt-4" size="small" title="导入本地 ISO">
      <div class="flex flex-wrap items-center gap-2">
        <Input v-model:value="importDirectory" class="max-w-xl" placeholder="选择或输入本地 ISO 文件夹路径" />
        <Button :loading="importing" type="primary" @click="importFolder">导入文件夹</Button>
        <span class="text-xs text-gray-400">递归扫描文件夹，自动识别镜像系列、版本，并复制到镜像目录</span>
      </div>
    </Card>

    <Modal v-model:open="fileEditOpen" title="编辑本地镜像" :confirm-loading="saving" @ok="saveLocalFile">
      <Form layout="vertical">
        <Form.Item label="文件名" required><Input v-model:value="fileEdit.filename" placeholder="修改后同步重命名本地文件" /></Form.Item>
        <Form.Item label="备注"><Input v-model:value="fileEdit.note" /></Form.Item>
      </Form>
    </Modal>

    <Modal v-model:open="modalOpen" :title="editingId ? '编辑镜像' : '镜像新增'" :confirm-loading="saving" width="560px" @ok="save">
      <Form layout="vertical">
        <Form.Item label="镜像名称"><Input v-model:value="form.name" placeholder="留空自动生成" /></Form.Item>
        <Form.Item label="系统类型" required>
          <Select v-model:value="form.os_family" :options="systemOptions" />
        </Form.Item>
        <Form.Item label="系统版本" required>
          <Input v-model:value="form.version" placeholder="例如：22.04、9.6、V10 SP3" />
        </Form.Item>
        <Form.Item label="系统架构" required>
          <Select v-model:value="form.arch" :options="archOptions" />
        </Form.Item>
        <Form.Item label="备注"><Input v-model:value="form.note" placeholder="镜像用途、来源等" /></Form.Item>
      </Form>
    </Modal>
  </Page>
</template>
