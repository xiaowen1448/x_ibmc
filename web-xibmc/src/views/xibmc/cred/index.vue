<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Button,
  Card,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  message,
} from 'ant-design-vue';

import {
  createAccountApi,
  deleteAccountApi,
  listAccountsApi,
  resetCredentialsApi,
  resolveAccountApi,
  resolveVendorCredentialsApi,
  saveCredentialsApi,
  updateAccountApi,
} from '#/api';

import { confirmDialog } from '../shared/confirm';

defineOptions({ name: 'XibmcCred' });
const props = withDefaults(defineProps<{ embedded?: boolean }>(), { embedded: false });

interface PasswordRow {
  id: string;
  username: string;
  system_type: 'linux' | 'windows' | 'bmc';
  distro: string;
  note: string;
  source: 'system' | 'vendor';
  vendor?: string;
  vendorLabel?: string;
}

const activeTab = ref('system');
const systemRows = ref<PasswordRow[]>([]);
const vendorRows = ref<PasswordRow[]>([]);
const passwords = ref<Record<string, string>>({});
const loading = ref(false);
const modalOpen = ref(false);
const saving = ref(false);
const editingId = ref('');
const editingVendor = ref('');
const editingScope = ref<'os' | 'ibmc'>('os');
const form = ref({
  username: '',
  password: '',
  note: '',
  systemType: 'linux' as 'linux' | 'windows',
  distro: 'generic',
  vendor: '',
});

const systemOptions = [
  { label: 'Linux', value: 'linux' },
  { label: 'Windows', value: 'windows' },
];
const distroOptions = [
  { label: '通用 Linux', value: 'generic' },
  { label: 'Ubuntu', value: 'ubuntu' },
  { label: 'CentOS', value: 'centos' },
  { label: 'Red Hat', value: 'redhat' },
  { label: 'openEuler', value: 'openeuler' },
  { label: 'Kylin', value: 'kylin' },
];
const distroLabels: Record<string, string> = {
  generic: '通用',
  ubuntu: 'Ubuntu',
  centos: 'CentOS',
  redhat: 'Red Hat',
  openeuler: 'openEuler',
  kylin: 'Kylin',
  windows: 'Windows Server',
};
const columns = [
  { dataIndex: 'username', title: '用户名', width: 180 },
  { dataIndex: 'system_type', title: '系统类别', width: 130 },
  { dataIndex: 'distro', title: '系统版本', width: 150 },
  { dataIndex: 'note', title: '备注', width: 220, ellipsis: true },
  { dataIndex: 'password', title: '密码', width: 220 },
  { dataIndex: 'action', title: '操作', width: 160 },
];

const currentRows = computed(() => activeTab.value === 'system' ? systemRows.value : vendorRows.value);
const editingVendorLabel = computed(() => vendorRows.value.find((item) => item.vendor === editingVendor.value)?.vendorLabel ?? editingVendor.value);
const modalTitle = computed(() => `${editingId.value ? '编辑' : '新增'}${editingVendor.value || editingScope.value === 'ibmc' ? '带外用户密码' : '系统用户密码'}`);

async function load() {
  loading.value = true;
  try {
    const [accounts, vendors] = await Promise.all([listAccountsApi(), resolveVendorCredentialsApi()]);
    const systemAccounts = accounts.filter((item) => item.scope === 'os');
    const ibmcAccounts = accounts.filter((item) => item.scope === 'ibmc');
    const resolved = await Promise.all(accounts.map(async (item) => {
      try {
        return [item.id, (await resolveAccountApi(item.id)).password] as const;
      } catch {
        return [item.id, ''] as const;
      }
    }));
    systemRows.value = systemAccounts.map((item) => ({
      id: item.id,
      username: item.username,
      system_type: item.system_type || 'linux',
      distro: item.distro || 'generic',
      note: item.note,
      source: 'system',
    }));
    vendorRows.value = [
      ...ibmcAccounts.map((item) => ({
        id: item.id,
        username: item.username,
        system_type: 'bmc' as const,
        distro: item.vendor || 'generic',
        note: item.note,
        source: 'vendor' as const,
        vendor: item.vendor,
        vendorLabel: vendors.find((vendor) => vendor.vendor === item.vendor)?.label || item.vendor || '通用带外',
      })),
      ...vendors.map((item) => ({
      id: `vendor:${item.vendor}`,
      username: item.username,
        system_type: 'bmc' as const,
      distro: item.vendor,
      note: '厂商默认带外凭据',
        source: 'vendor' as const,
      vendor: item.vendor,
      vendorLabel: item.label,
      })),
    ];
    passwords.value = {
      ...Object.fromEntries(resolved),
      ...Object.fromEntries(vendors.map((item) => [`vendor:${item.vendor}`, item.password])),
    };
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

function openNew() {
  editingId.value = '';
  editingVendor.value = '';
  editingScope.value = activeTab.value === 'vendor' ? 'ibmc' : 'os';
  form.value = { username: '', password: '', note: '', systemType: 'linux', distro: 'generic', vendor: '' };
  modalOpen.value = true;
}

function edit(row: PasswordRow) {
  editingId.value = row.id;
  editingVendor.value = row.source === 'vendor' && row.id.startsWith('vendor:') ? row.vendor ?? '' : '';
  editingScope.value = row.system_type === 'bmc' ? 'ibmc' : 'os';
  form.value = {
    username: row.username,
    password: '',
    note: row.note,
    systemType: row.system_type === 'windows' ? 'windows' : 'linux',
    distro: row.distro || 'generic',
    vendor: row.vendor || '',
  };
  modalOpen.value = true;
}

async function save() {
  if (!form.value.username || (!editingId.value && !form.value.password)) {
    message.warning(editingId.value ? '请填写用户名' : '请填写用户名和密码');
    return;
  }
  saving.value = true;
  try {
    if (editingVendor.value) {
      await saveCredentialsApi({
        credentials: {
          [editingVendor.value]: {
            username: form.value.username,
            password: form.value.password || null,
          },
        },
        bios_passwords: {},
      });
    } else {
      if (editingScope.value === 'ibmc' && !form.value.vendor) {
        message.warning('请选择带外厂商');
        return;
      }
      const payload = {
        username: form.value.username,
        password: form.value.password || null,
        scope: editingScope.value,
        vendor: editingScope.value === 'ibmc' ? form.value.vendor : undefined,
        system_type: editingScope.value === 'os' ? form.value.systemType : undefined,
        distro: editingScope.value === 'os' ? form.value.distro : undefined,
        note: form.value.note,
      };
      if (editingId.value) await updateAccountApi(editingId.value, payload);
      else await createAccountApi({ ...payload, password: form.value.password });
    }
    modalOpen.value = false;
    message.success('密码配置已保存');
    await load();
  } finally {
    saving.value = false;
  }
}

async function remove(row: PasswordRow) {
  if (row.source === 'vendor') {
    const ok = await confirmDialog({
      title: '恢复厂商默认密码',
      content: `确认恢复 ${row.vendorLabel} 的出厂默认带外凭据？`,
      danger: true,
    });
    if (!ok) return;
    await resetCredentialsApi([row.vendor!]);
  } else {
    const ok = await confirmDialog({
      title: '删除系统账户',
      content: `确认删除 ${row.username} 的密码配置？`,
      danger: true,
    });
    if (!ok) return;
    await deleteAccountApi(row.id);
  }
  message.success('操作已完成');
  await load();
}

onMounted(load);
</script>

<template>
  <component :is="props.embedded ? 'div' : Page" :description="props.embedded ? undefined : '系统用户密码与厂商带外用户密码统一管理，可通过上方页签切换。'" :title="props.embedded ? undefined : '默认密码'">
    <template v-if="!props.embedded" #extra>
      <Space>
        <Button :loading="loading" @click="load">刷新</Button>
        <Button type="primary" @click="openNew">{{ activeTab === 'system' ? '新增系统账户' : '新增带外账户' }}</Button>
      </Space>
    </template>

    <Card size="small">
      <template #extra><Button type="primary" @click="openNew">{{ activeTab === 'system' ? '新增系统账户' : '新增带外账户' }}</Button></template>
      <Tabs v-model:active-key="activeTab" class="mb-3">
        <Tabs.TabPane key="system" tab="系统用户密码" />
        <Tabs.TabPane key="vendor" tab="带外用户密码" />
      </Tabs>
      <Table
        :columns="columns"
        :data-source="currentRows"
        :loading="loading"
        :pagination="{ pageSize: 20, showSizeChanger: true }"
        row-key="id"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'system_type'">
            <Tag v-if="record.system_type === 'bmc'" color="orange">带外 / BMC</Tag>
            <Tag v-else :color="record.system_type === 'windows' ? 'purple' : 'blue'">
              {{ record.system_type === 'windows' ? 'Windows' : 'Linux' }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'distro'">
            {{ record.source === 'vendor' ? record.vendorLabel : distroLabels[record.distro] || record.distro || '通用' }}
          </template>
          <template v-else-if="column.dataIndex === 'password'">
            <Input.Password :value="passwords[record.id] || ''" readonly placeholder="未读取到密码" />
          </template>
          <template v-else-if="column.dataIndex === 'action'">
            <Button size="small" type="link" @click="edit(record as PasswordRow)">编辑</Button>
            <Button danger size="small" type="link" @click="remove(record as PasswordRow)">
              {{ record.source === 'vendor' ? '恢复默认' : '删除' }}
            </Button>
          </template>
        </template>
      </Table>
    </Card>

    <Modal v-model:open="modalOpen" :title="modalTitle" :confirm-loading="saving" @ok="save">
      <Form layout="vertical">
        <template v-if="!editingVendor">
          <Form.Item label="类别">
            <Select v-model:value="editingScope" :options="[{ label: '系统', value: 'os' }, { label: '带外', value: 'ibmc' }]" @change="form.vendor = ''" />
          </Form.Item>
        </template>
        <template v-if="editingVendor">
          <Form.Item label="厂商 / 带外管理点">
            <Input :value="editingVendorLabel" disabled />
          </Form.Item>
        </template>
        <template v-else-if="editingScope === 'os'">
          <div class="grid grid-cols-2 gap-3">
            <Form.Item label="系统类别">
              <Select v-model:value="form.systemType" :options="systemOptions" />
            </Form.Item>
            <Form.Item label="系统版本">
              <Select
                v-model:value="form.distro"
                :options="form.systemType === 'windows'
                  ? [{ label: 'Windows Server', value: 'windows' }, { label: 'Windows 通用', value: 'generic' }]
                  : distroOptions"
              />
            </Form.Item>
          </div>
        </template>
        <template v-else>
          <Form.Item label="带外厂商">
            <Select v-model:value="form.vendor" :options="vendorRows.map((item) => ({ label: item.vendorLabel, value: item.vendor })).filter((item, index, items) => item.value && items.findIndex((other) => other.value === item.value) === index)" placeholder="选择带外管理点厂商" />
          </Form.Item>
        </template>
        <Form.Item label="用户名">
          <Input v-model:value="form.username" :placeholder="editingVendor ? '带外管理账户' : 'root 或管理员账户'" />
        </Form.Item>
        <Form.Item label="密码">
          <Input.Password v-model:value="form.password" :placeholder="editingId ? '留空表示不修改密码' : ''" />
        </Form.Item>
        <Form.Item label="备注">
          <Input v-model:value="form.note" placeholder="例如：GPU 测试机 root" />
        </Form.Item>
      </Form>
    </Modal>
  </component>
</template>
