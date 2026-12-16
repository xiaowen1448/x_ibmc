<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Alert, Button, Card, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, message } from 'ant-design-vue';

import {
  createPlatformUserApi,
  deletePlatformUserApi,
  listPlatformUsersApi,
  resetPlatformUserPasswordApi,
  revealPlatformUserPasswordApi,
  updatePlatformUserApi,
  type PlatformUser,
} from '#/api';

defineOptions({ name: 'XibmcUsers' });

const users = ref<PlatformUser[]>([]);
const loading = ref(false);
const keyword = ref('');
const modalOpen = ref(false);
const editingId = ref('');
const saving = ref(false);
const passwordOpen = ref(false);
const passwordUser = ref<PlatformUser | null>(null);
const passwordValue = ref('');
const passwordSaving = ref(false);
const revealOpen = ref(false);
const revealUser = ref<PlatformUser | null>(null);
const revealValue = ref('');
const revealLoading = ref(false);
const form = ref({ username: '', real_name: '', email: '', phone: '', role: 'viewer' as PlatformUser['role'], status: 'enabled' as PlatformUser['status'], password: '' });

const roleLabels: Record<string, string> = { admin: '管理员', operator: '操作员', viewer: '只读用户' };
const roleColors: Record<string, string> = { admin: 'red', operator: 'blue', viewer: 'default' };
const filteredUsers = computed(() => {
  const text = keyword.value.trim().toLowerCase();
  if (!text) return users.value;
  return users.value.filter((item) => `${item.username} ${item.real_name} ${item.email} ${item.phone}`.toLowerCase().includes(text));
});
const columns = [
  { title: '用户名', dataIndex: 'username', key: 'username', width: 140 },
  { title: '姓名', dataIndex: 'real_name', key: 'real_name', width: 130 },
  { title: '邮箱', dataIndex: 'email', key: 'email', width: 200 },
  { title: '手机号', dataIndex: 'phone', key: 'phone', width: 140 },
  { title: '角色', dataIndex: 'role', key: 'role', width: 120 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 100 },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
  { title: '最近登录', dataIndex: 'last_login_at', key: 'last_login_at', width: 180 },
  { title: '操作', key: 'action', width: 300 },
];

function formatTime(value?: number) {
  return value ? new Date(value * 1000).toLocaleString('zh-CN', { hour12: false }) : '从未登录';
}

async function load() {
  loading.value = true;
  try {
    users.value = (await listPlatformUsersApi()).users ?? [];
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingId.value = '';
  form.value = { username: '', real_name: '', email: '', phone: '', role: 'viewer', status: 'enabled', password: '' };
  modalOpen.value = true;
}

function openEdit(user: PlatformUser) {
  editingId.value = user.id;
  form.value = { username: user.username, real_name: user.real_name, email: user.email, phone: user.phone, role: user.role, status: user.status, password: '' };
  modalOpen.value = true;
}

async function save() {
  if (!form.value.username.trim()) return message.warning('请输入用户名');
  if (!editingId.value && form.value.password.length < 6) return message.warning('密码至少 6 位');
  saving.value = true;
  try {
    const payload = { ...form.value, username: form.value.username.trim(), password: form.value.password || undefined };
    if (editingId.value) await updatePlatformUserApi(editingId.value, payload);
    else await createPlatformUserApi(payload);
    modalOpen.value = false;
    message.success(editingId.value ? '用户已更新' : '用户已创建');
    await load();
  } finally {
    saving.value = false;
  }
}

async function toggleStatus(user: PlatformUser) {
  await updatePlatformUserApi(user.id, { status: user.status === 'enabled' ? 'disabled' : 'enabled' });
  message.success('用户状态已更新');
  await load();
}

function openPassword(user: PlatformUser) {
  passwordUser.value = user;
  passwordValue.value = '';
  passwordOpen.value = true;
}

async function savePassword() {
  if (!passwordUser.value || passwordValue.value.length < 6) return message.warning('密码至少 6 位');
  passwordSaving.value = true;
  try {
    await resetPlatformUserPasswordApi(passwordUser.value.id, passwordValue.value);
    passwordOpen.value = false;
    message.success('密码已重置');
  } finally {
    passwordSaving.value = false;
  }
}

function openReveal(user: PlatformUser) {
  revealUser.value = user;
  revealValue.value = '';
  revealOpen.value = true;
}

async function revealPassword() {
  if (!revealUser.value) return;
  revealLoading.value = true;
  try {
    revealValue.value = (await revealPlatformUserPasswordApi(revealUser.value.id)).password;
  } finally {
    revealLoading.value = false;
  }
}

async function removeUser(user: PlatformUser) {
  await deletePlatformUserApi(user.id);
  message.success('用户已删除');
  await load();
}

onMounted(load);
</script>

<template>
  <Page description="平台用户、角色、状态和密码统一管理。" title="用户管理">
    <template #extra>
      <Space wrap>
        <Input v-model:value="keyword" allow-clear placeholder="搜索用户名、姓名、邮箱或手机号" class="!w-72" />
        <Button type="primary" @click="openCreate">新建用户</Button>
        <Button :loading="loading" @click="load">刷新</Button>
      </Space>
    </template>

    <Card size="small" :title="`用户列表（${filteredUsers.length}）`">
      <Table :columns="columns" :data-source="filteredUsers" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 20 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'role'"><Tag :color="roleColors[record.role]">{{ roleLabels[record.role] || record.role }}</Tag></template>
          <template v-else-if="column.dataIndex === 'status'"><Tag :color="record.status === 'enabled' ? 'success' : 'default'">{{ record.status === 'enabled' ? '启用' : '禁用' }}</Tag></template>
          <template v-else-if="column.dataIndex === 'created_at'">{{ formatTime(record.created_at) }}</template>
          <template v-else-if="column.dataIndex === 'last_login_at'">{{ formatTime(record.last_login_at) }}</template>
          <template v-else-if="column.key === 'action'">
            <Space :size="4" wrap>
              <Button size="small" type="link" @click="openEdit(record as PlatformUser)">编辑</Button>
              <Button size="small" type="link" @click="openPassword(record as PlatformUser)">修改密码</Button>
              <Button size="small" type="link" @click="openReveal(record as PlatformUser)">查看密码</Button>
              <Button size="small" type="link" @click="toggleStatus(record as PlatformUser)">{{ record.status === 'enabled' ? '禁用' : '启用' }}</Button>
              <Popconfirm title="确认删除该用户？" @confirm="removeUser(record as PlatformUser)"><Button danger size="small" type="link">删除</Button></Popconfirm>
            </Space>
          </template>
        </template>
      </Table>
    </Card>

    <Modal v-model:open="modalOpen" :title="editingId ? '编辑用户' : '新建用户'" width="720px" :confirm-loading="saving" @ok="save">
      <Form layout="vertical">
        <div class="grid grid-cols-2 gap-3">
          <Form.Item label="用户名" required><Input v-model:value="form.username" :disabled="Boolean(editingId)" placeholder="3-32 位字母、数字或下划线" /></Form.Item>
          <Form.Item label="姓名"><Input v-model:value="form.real_name" /></Form.Item>
          <Form.Item label="邮箱"><Input v-model:value="form.email" /></Form.Item>
          <Form.Item label="手机号"><Input v-model:value="form.phone" /></Form.Item>
          <Form.Item label="角色"><Select v-model:value="form.role" :options="Object.entries(roleLabels).map(([value, label]) => ({ label, value }))" /></Form.Item>
          <Form.Item label="状态"><Select v-model:value="form.status" :options="[{ label: '启用', value: 'enabled' }, { label: '禁用', value: 'disabled' }]" /></Form.Item>
        </div>
        <Form.Item :label="editingId ? '重置密码（留空不修改）' : '登录密码'" :required="!editingId"><Input.Password v-model:value="form.password" placeholder="至少 6 位" /></Form.Item>
      </Form>
    </Modal>

    <Modal v-model:open="passwordOpen" title="修改密码" :confirm-loading="passwordSaving" @ok="savePassword">
      <Form layout="vertical">
        <Form.Item label="用户"><Input :value="`${passwordUser?.username}（${passwordUser?.real_name || '未填写姓名'}）`" disabled /></Form.Item>
        <Form.Item label="新密码" required><Input.Password v-model:value="passwordValue" placeholder="至少 6 位" /></Form.Item>
      </Form>
    </Modal>

    <Modal v-model:open="revealOpen" title="查看用户密码" :footer="null">
      <Alert class="mb-3" type="warning" show-icon message="密码查看操作会写入审计日志，请妥善保管。" />
      <Form layout="vertical">
        <Form.Item label="用户"><Input :value="`${revealUser?.username}（${revealUser?.real_name || '未填写姓名'}）`" disabled /></Form.Item>
        <Form.Item label="密码"><Input.Password :value="revealValue" disabled placeholder="点击下方按钮获取密码" /></Form.Item>
      </Form>
      <div class="text-right"><Button type="primary" :loading="revealLoading" @click="revealPassword">获取密码</Button></div>
    </Modal>
  </Page>
</template>
