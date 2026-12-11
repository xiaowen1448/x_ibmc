<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Input,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  applyCredentialsApi,
  getCredentialsApi,
  resetCredentialsApi,
  saveCredentialsApi,
  type CredentialItem,
} from '#/api';

import { confirmDialog } from '../shared/confirm';

defineOptions({ name: 'XibmcCred' });

interface Row extends CredentialItem {
  password: string;
  bios: string;
}

const rows = ref<Row[]>([]);
const loading = ref(false);
const saving = ref(false);
const applying = ref(false);
const applyResult = ref<string[]>([]);

const columns = [
  { dataIndex: 'label', title: '厂商', width: 180 },
  { dataIndex: 'username', title: '用户名', width: 200 },
  { dataIndex: 'password', title: '带外密码', width: 200 },
  { dataIndex: 'bios', title: 'BIOS 密码', width: 200 },
  { dataIndex: 'status', title: '状态', width: 260 },
];

async function load() {
  loading.value = true;
  try {
    const items = await getCredentialsApi();
    rows.value = items.map((item) => ({ ...item, password: '', bios: '' }));
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

async function save() {
  const credentials: Record<string, { username: string; password?: string }> = {};
  const biosPasswords: Record<string, string> = {};
  for (const row of rows.value) {
    credentials[row.vendor] = {
      username: row.username,
      // 留空 = 不修改；后端约定 null 表示不变、"" 表示清除
      password: row.password === '' ? null : row.password,
    } as { username: string; password?: string };
    if (row.bios !== '') biosPasswords[row.vendor] = row.bios;
  }
  saving.value = true;
  try {
    await saveCredentialsApi({ credentials, bios_passwords: biosPasswords });
    message.success('凭据配置已保存');
    await load();
  } finally {
    saving.value = false;
  }
}

async function reset() {
  const ok = await confirmDialog({
    title: '恢复出厂默认',
    content: '确认清空所有自定义凭据并恢复内置厂商默认值？',
    danger: true,
  });
  if (!ok) return;
  await resetCredentialsApi();
  message.success('已恢复出厂默认');
  await load();
}

async function apply() {
  applying.value = true;
  applyResult.value = [];
  try {
    const result = await applyCredentialsApi({
      only_missing: true,
      fix_vendor: true,
    });
    const updated = (result.updated ?? []) as { host: string; vendor: string; username: string }[];
    const skipped = (result.skipped ?? []) as unknown[];
    applyResult.value = [
      `更新 ${updated.length} 台，跳过 ${skipped.length} 台。`,
      ...updated.map((u) => `${u.host} → ${u.vendor} / ${u.username}`),
    ];
    message.success(`回填完成：更新 ${updated.length} 台`);
  } finally {
    applying.value = false;
  }
}

onMounted(load);
</script>

<template>
  <Page
    description="各厂商 iBMC 默认带外凭据与 BIOS 密码。密码框留空表示不修改；读取时仅展示掩码。"
    title="默认密码"
  >
    <Alert
      class="mb-4"
      message="带外密码与 BIOS 密码均加密存储，接口只返回掩码；留空提交表示保持原值不变。"
      type="info"
      show-icon
    />

    <Card size="small" title="厂商默认凭据">
      <template #extra>
        <Space>
          <Button :loading="loading" @click="load">重新加载</Button>
          <Button :loading="saving" type="primary" @click="save">保存凭据配置</Button>
          <Button danger @click="reset">恢复出厂默认</Button>
        </Space>
      </template>
      <Table
        :columns="columns"
        :data-source="rows"
        :loading="loading"
        :pagination="false"
        row-key="vendor"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'username'">
            <Input v-model:value="record.username" />
          </template>
          <template v-else-if="column.dataIndex === 'password'">
            <Input
              v-model:value="record.password"
              :placeholder="record.password_mask || '未设置'"
              type="password"
            />
          </template>
          <template v-else-if="column.dataIndex === 'bios'">
            <Input
              v-model:value="record.bios"
              :placeholder="record.bios_password_mask || '未设置'"
              type="password"
            />
          </template>
          <template v-else-if="column.dataIndex === 'status'">
            <Space :size="4" wrap>
              <Tag :color="record.customized ? 'orange' : 'default'">
                {{ record.customized ? '已自定义' : '出厂默认' }}
              </Tag>
              <Tag :color="record.has_password ? 'green' : 'default'">
                {{ record.has_password ? '带外密码已设' : '带外密码未设' }}
              </Tag>
              <Tag :color="record.has_bios_password ? 'green' : 'default'">
                {{ record.has_bios_password ? 'BIOS密码已设' : 'BIOS密码未设' }}
              </Tag>
            </Space>
          </template>
        </template>
      </Table>
    </Card>

    <Card class="mt-4" size="small" title="回填到已入库服务器">
      <template #extra>
        <Button :loading="applying" type="primary" @click="apply">开始回填</Button>
      </template>
      <p class="text-xs text-gray-500">
        按厂商默认凭据回填已入库 BMC 的空账号/密码，并校正厂商字段（only_missing=true,
        fix_vendor=true）。
      </p>
      <div v-if="applyResult.length" class="mt-3">
        <div class="mb-1 text-xs font-medium">{{ applyResult[0] }}</div>
        <pre
          class="max-h-60 overflow-auto rounded-md bg-[#0f172a] p-3 text-xs leading-5 text-[#d4d4d4]"
        >{{ applyResult.slice(1).join('\n') }}</pre>
      </div>
    </Card>
  </Page>
</template>
