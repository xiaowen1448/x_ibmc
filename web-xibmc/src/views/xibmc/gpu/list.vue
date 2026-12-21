<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { useRouter } from 'vue-router';

import { Page } from '@vben/common-ui';

import { Button, Card, Descriptions, Drawer, Form, Input, InputNumber, Popconfirm, Select, Table, Tag, message } from 'ant-design-vue';

import { createGpuCredentialApi, deleteGpuCredentialApi, getGpuCredentialApi, listGpuCredentialsApi, updateGpuCredentialApi } from '#/api';

defineOptions({ name: 'XibmcGpuList' });
const props = defineProps<{ embedded?: boolean }>();

const router = useRouter();
const credentials = ref<any[]>([]);
const loading = ref(false);
const detailOpen = ref(false);
const detail = ref<any>(null);
const editOpen = ref(false);
const saving = ref(false);
const editId = ref('');
const editForm = ref({ name: '', host: '', port: 22, username: 'root', password: '', os_family: 'auto' });
const columns = [
  { title: '配置名称', dataIndex: 'name', key: 'name', width: 160 },
  { title: 'IP 地址 / 主机名', dataIndex: 'host', key: 'host', width: 200 },
  { title: '端口', dataIndex: 'port', key: 'port', width: 90 },
  { title: '用户名', dataIndex: 'username', key: 'username', width: 120 },
  { title: '系统', dataIndex: 'os_family', key: 'os_family', width: 120 },
  { title: '操作', key: 'action', width: 240 },
];

const preview = computed(() => JSON.stringify({
  name: editForm.value.name,
  host: editForm.value.host,
  port: editForm.value.port,
  username: editForm.value.username,
  password: editForm.value.password ? '******' : '',
  os_family: editForm.value.os_family,
}, null, 2));

async function load() {
  loading.value = true;
  try {
    const result = await listGpuCredentialsApi();
    credentials.value = result.credentials ?? result.items ?? [];
  } finally {
    loading.value = false;
  }
}

async function remove(id: string) {
  await deleteGpuCredentialApi(id);
  message.success('配置已删除');
  await load();
}

async function openDetail(record: any) {
  detail.value = record;
  detailOpen.value = true;
}

async function openEdit(record?: any) {
  editId.value = record?.id ?? '';
  editForm.value = { name: '', host: '', port: 22, username: 'root', password: '', os_family: 'auto' };
  if (record) {
    const result = await getGpuCredentialApi(record.id);
    const credential = result.credential ?? result;
    editForm.value = {
      name: credential.name ?? '',
      host: credential.host ?? '',
      port: Number(credential.port ?? 22),
      username: credential.username ?? 'root',
      password: credential.password ?? '',
      os_family: credential.os_family ?? 'auto',
    };
  }
  editOpen.value = true;
}

async function save() {
  if (!editForm.value.host || !editForm.value.username) {
    message.warning('请填写主机地址和用户名');
    return;
  }
  saving.value = true;
  try {
    if (editId.value) await updateGpuCredentialApi(editId.value, editForm.value);
    else await createGpuCredentialApi(editForm.value as any);
    editOpen.value = false;
    message.success('配置已保存');
    await load();
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <component :is="props.embedded ? 'div' : Page" description="GPU 驱动安装连接配置列表，密码已加密保存且不在页面回显。" title="GPU 驱动 · 配置列表">
    <div class="mb-3">
      <Button type="primary" @click="openEdit()">新建主机</Button>
    </div>
    <Card size="small">
      <Table
        :columns="columns"
        :data-source="credentials"
        :loading="loading"
        :pagination="{ pageSize: 20, showSizeChanger: true }"
        row-key="id"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'os_family'">
            <Tag color="blue">{{ record.os_family || 'auto' }}</Tag>
          </template>
          <template v-else-if="column.key === 'action'">
            <Button size="small" type="link" @click="openDetail(record)">详情</Button>
            <Button size="small" type="link" @click="openEdit(record)">编辑</Button>
            <Button size="small" type="link" @click="router.push({ path: '/xibmc/gpu', query: { tab: 'domestic', view: 'config', credential: record.id } })">安装</Button>
            <Popconfirm title="确认删除该配置？" @confirm="remove(record.id)">
              <Button danger size="small" type="link">删除</Button>
            </Popconfirm>
          </template>
        </template>
      </Table>
    </Card>

    <Drawer :open="detailOpen" title="GPU 驱动配置详情" width="720px" @close="detailOpen = false">
      <Card v-if="detail" size="small">
        <Descriptions bordered :column="2">
          <Descriptions.Item label="配置名称">{{ detail.name }}</Descriptions.Item>
          <Descriptions.Item label="系统">{{ detail.os_family || 'auto' }}</Descriptions.Item>
          <Descriptions.Item label="主机地址">{{ detail.host }}</Descriptions.Item>
          <Descriptions.Item label="端口">{{ detail.port }}</Descriptions.Item>
          <Descriptions.Item label="用户名">{{ detail.username }}</Descriptions.Item>
          <Descriptions.Item label="密码">******</Descriptions.Item>
        </Descriptions>
      </Card>
    </Drawer>

    <Drawer :open="editOpen" :title="editId ? '编辑主机配置' : '新建主机配置'" width="720px" @close="editOpen = false">
      <Form layout="vertical">
        <div class="grid grid-cols-2 gap-3">
          <Form.Item label="配置名称"><Input v-model:value="editForm.name" /></Form.Item>
          <Form.Item label="系统家族"><Select v-model:value="editForm.os_family" :options="['auto', 'rhel', 'debian', 'suse', 'domestic', 'generic'].map((value) => ({ label: value, value }))" /></Form.Item>
          <Form.Item label="IP 地址 / 主机名"><Input v-model:value="editForm.host" /></Form.Item>
          <Form.Item label="SSH 端口"><InputNumber v-model:value="editForm.port" :min="1" :max="65535" class="!w-full" /></Form.Item>
          <Form.Item label="用户名"><Input v-model:value="editForm.username" /></Form.Item>
          <Form.Item label="密码"><Input.Password v-model:value="editForm.password" /></Form.Item>
        </div>
        <Card class="mb-3" size="small" title="配置预览">
          <pre class="rounded bg-gray-50 p-3 text-xs">{{ preview }}</pre>
        </Card>
        <Button :loading="saving" type="primary" @click="save">保存配置</Button>
      </Form>
    </Drawer>
  </component>
</template>
