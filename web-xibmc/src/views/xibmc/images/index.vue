<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Button, Card, Empty, Form, Input, Modal, Popconfirm, Select, Table, Tag, message } from 'ant-design-vue';

import { createImageEntryApi, deleteImageEntryApi, deleteIsoApi, listImageEntriesApi, type ImageListEntry } from '#/api';

defineOptions({ name: 'XibmcImages' });

const entries = ref<ImageListEntry[]>([]);
const loading = ref(false);
const modalOpen = ref(false);
const saving = ref(false);
const form = ref({ os_family: 'ubuntu', version: '', arch: 'x86_64' });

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
  { title: '系统类型', dataIndex: 'os_family', key: 'os_family', width: 140 },
  { title: '系统版本', dataIndex: 'version', key: 'version', width: 120 },
  { title: '系统架构', dataIndex: 'arch', key: 'arch', width: 120 },
  { title: '大小', dataIndex: 'size', key: 'size', width: 100 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 100 },
  { title: '操作', dataIndex: 'actions', key: 'actions', width: 90, fixed: 'right' as const },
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
  form.value = { os_family: 'ubuntu', version: '', arch: 'x86_64' };
  modalOpen.value = true;
}

async function save() {
  if (!form.value.version.trim()) {
    message.warning('请填写系统版本');
    return;
  }
  saving.value = true;
  try {
    await createImageEntryApi({ ...form.value, version: form.value.version.trim() });
    message.success('镜像已新增');
    modalOpen.value = false;
    await load();
  } finally {
    saving.value = false;
  }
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
            <Popconfirm
              v-if="record.source === 'manual' || record.iso_id"
              title="确认删除该镜像记录？"
              @confirm="remove(record as ImageListEntry)"
            >
              <Button danger size="small" type="link">删除</Button>
            </Popconfirm>
          </template>
        </template>
      </Table>
    </Card>

    <Modal v-model:open="modalOpen" title="镜像新增" :confirm-loading="saving" width="560px" @ok="save">
      <Form layout="vertical">
        <Form.Item label="系统类型" required>
          <Select v-model:value="form.os_family" :options="systemOptions" />
        </Form.Item>
        <Form.Item label="系统版本" required>
          <Input v-model:value="form.version" placeholder="例如：22.04、9.6、V10 SP3" />
        </Form.Item>
        <Form.Item label="系统架构" required>
          <Select v-model:value="form.arch" :options="archOptions" />
        </Form.Item>
      </Form>
    </Modal>
  </Page>
</template>
