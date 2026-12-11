<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Button, Card, Drawer, Form, Input, InputNumber, Select, Table, message } from 'ant-design-vue';

import { getOpenGaussMetaApi, getOpenGaussTaskApi, installOpenGaussApi, listGpuCredentialsApi, listOpenGaussTasksApi, type OpenGaussTask } from '#/api';

import StatusTag from '../shared/StatusTag.vue';

defineOptions({ name: 'XibmcDatabaseList' });
const props = defineProps<{ embedded?: boolean }>();

const tasks = ref<OpenGaussTask[]>([]);
const loading = ref(false);
const detailOpen = ref(false);
const detail = ref<any>(null);
const editOpen = ref(false);
const saving = ref(false);
const versions = ref<any[]>([]);
const credentials = ref<any[]>([]);
const editForm = ref({ host: '', port: 22, username: 'root', password: '', credentialId: '', version: '', hostname: '', dbPassword: '' });
const columns = [
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170 },
  { title: '目标主机', dataIndex: 'targets', key: 'targets', width: 180 },
  { title: '版本', dataIndex: 'version', key: 'version', width: 130 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 100 },
  { title: '进度', dataIndex: 'progress', key: 'progress', width: 90 },
  { title: '操作', key: 'action', width: 220 },
];

const credentialOptions = computed(() => [
  { label: '手动填写 SSH 凭据', value: '' },
  ...credentials.value.map((item) => ({ label: `${item.name}（${item.username}@${item.host}:${item.port}）`, value: item.id })),
]);
const versionOptions = computed(() => versions.value.map((item) => ({ label: `${item.label}${item.recommended ? '（推荐）' : ''}`, value: item.value })));
const preview = computed(() => JSON.stringify({
  host: editForm.value.host,
  port: editForm.value.port,
  username: editForm.value.username,
  password: editForm.value.password ? '******' : '',
  credential_id: editForm.value.credentialId || null,
  version: editForm.value.version,
  hostname: editForm.value.hostname || null,
  db_password: editForm.value.dbPassword ? '******' : '',
}, null, 2));

async function load() {
  loading.value = true;
  try {
    const result = await listOpenGaussTasksApi(100);
    tasks.value = result.items ?? [];
  } finally {
    loading.value = false;
  }
}

async function view(task: OpenGaussTask) {
  try {
    const result = await getOpenGaussTaskApi(task.id);
    detail.value = result;
    detailOpen.value = true;
  } catch {
    message.error('任务详情加载失败');
  }
}

async function openEdit(task?: OpenGaussTask) {
  const [meta, credentialResult] = await Promise.all([getOpenGaussMetaApi(), listGpuCredentialsApi()]);
  versions.value = meta.versions ?? [];
  credentials.value = credentialResult.credentials ?? credentialResult.items ?? [];
  editForm.value = {
    host: task?.targets?.[0] ?? '',
    port: 22,
    username: 'root',
    password: '',
    credentialId: '',
    version: task?.params?.version ?? meta.versions?.find((item: any) => item.recommended)?.value ?? meta.versions?.[0]?.value ?? '',
    hostname: task?.params?.hostname ?? '',
    dbPassword: '',
  };
  editOpen.value = true;
}

async function save() {
  if (!editForm.value.host && !editForm.value.credentialId) {
    message.warning('请填写目标主机或选择 SSH 凭据');
    return;
  }
  if (!editForm.value.dbPassword) {
    message.warning('请设置 omm / 数据库密码');
    return;
  }
  saving.value = true;
  try {
    await installOpenGaussApi({
      host: editForm.value.host,
      port: editForm.value.port,
      username: editForm.value.username,
      password: editForm.value.password,
      credential_id: editForm.value.credentialId,
      version: editForm.value.version,
      hostname: editForm.value.hostname,
      db_password: editForm.value.dbPassword,
    });
    editOpen.value = false;
    message.success('安装任务已创建');
    await load();
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <component :is="props.embedded ? 'div' : Page" description="openGauss 安装任务列表，可查看每次安装的参数、状态、进度与日志。" title="数据库安装 · 安装列表">
    <div class="mb-3">
      <Button type="primary" @click="openEdit()">新建主机 / 新增安装</Button>
    </div>
    <Card size="small">
      <Table
        :columns="columns"
        :data-source="tasks"
        :loading="loading"
        :pagination="{ pageSize: 20, showSizeChanger: true }"
        row-key="id"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'targets'">{{ (record.targets || []).join('、') || '—' }}</template>
          <template v-else-if="column.key === 'version'">{{ record.params?.version || '—' }}</template>
          <template v-else-if="column.key === 'status'"><StatusTag :status="record.status" /></template>
          <template v-else-if="column.key === 'progress'">{{ record.progress || 0 }}%</template>
          <template v-else-if="column.key === 'action'">
            <Button size="small" type="link" @click="view(record as OpenGaussTask)">详情与日志</Button>
            <Button size="small" type="link" @click="openEdit(record as OpenGaussTask)">再次安装</Button>
          </template>
        </template>
      </Table>
    </Card>

    <Drawer :open="detailOpen" :title="`安装详情 ${detail?.task?.id ?? ''}`" width="860px" @close="detailOpen = false">
      <template v-if="detail">
        <Card class="mb-4" size="small" title="任务信息">
          <pre class="overflow-auto rounded bg-gray-50 p-3 text-xs">{{ JSON.stringify(detail.task, null, 2) }}</pre>
        </Card>
        <Card size="small" title="安装日志">
          <pre class="max-h-[65vh] overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs text-[#d4d4d4]"><span v-for="(line, index) in detail.logs ?? []" :key="index" class="block">{{ line }}</span></pre>
        </Card>
      </template>
    </Drawer>

    <Drawer :open="editOpen" title="新建 openGauss 安装任务" width="760px" @close="editOpen = false">
      <Form layout="vertical">
        <Form.Item label="SSH 凭据">
          <Select v-model:value="editForm.credentialId" :options="credentialOptions" />
        </Form.Item>
        <div class="grid grid-cols-2 gap-3">
          <Form.Item label="目标 IP / 主机名"><Input v-model:value="editForm.host" /></Form.Item>
          <Form.Item label="SSH 端口"><InputNumber v-model:value="editForm.port" :min="1" :max="65535" class="!w-full" /></Form.Item>
          <Form.Item label="用户名"><Input v-model:value="editForm.username" /></Form.Item>
          <Form.Item label="SSH 密码"><Input.Password v-model:value="editForm.password" /></Form.Item>
          <Form.Item label="openGauss 版本"><Select v-model:value="editForm.version" :options="versionOptions" /></Form.Item>
          <Form.Item label="数据库主机名"><Input v-model:value="editForm.hostname" placeholder="留空保持当前主机名" /></Form.Item>
        </div>
        <Form.Item label="omm / 数据库密码"><Input.Password v-model:value="editForm.dbPassword" /></Form.Item>
        <Card class="mb-3" size="small" title="安装参数预览">
          <pre class="rounded bg-gray-50 p-3 text-xs">{{ preview }}</pre>
        </Card>
        <Button :loading="saving" type="primary" @click="save">创建安装任务</Button>
      </Form>
    </Drawer>
  </component>
</template>
