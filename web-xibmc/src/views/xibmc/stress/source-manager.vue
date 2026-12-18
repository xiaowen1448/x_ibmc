<script setup lang="ts">
import { ref } from 'vue';

import { Button, Card, Form, Input, Modal, Popconfirm, Select, Table, Tag, message } from 'ant-design-vue';

import { deleteStressSourceApi, importStressSourceApi, updateStressSourceTypesApi, type StressSource } from '#/api';

defineOptions({ name: 'XibmcStressSourceManager' });
const emit = defineEmits<{ refresh: [] }>();
const props = defineProps<{ sources: StressSource[] }>();
const importing = ref(false);
const modalOpen = ref(false);
const editOpen = ref(false);
const savingTypes = ref(false);
const editingSource = ref<StressSource | null>(null);
const editKinds = ref<StressSource['kinds']>([]);
const form = ref<{ name: string; type: string; location: string; kinds: StressSource['kinds'] }>({
  name: '',
  type: 'local',
  location: '',
  kinds: [],
});
const kindOptions = [
  { label: 'CPU', value: 'x86cpu' },
  { label: '内存', value: 'memory' },
  { label: '硬盘', value: 'disk' },
  { label: 'GPU', value: 'gpu' },
] as const;
const columns = [
  { title: '源代码名称', dataIndex: 'name', key: 'name', width: 170 },
  { title: '导入方式', dataIndex: 'type', key: 'type', width: 120 },
  { title: '来源', dataIndex: 'location', key: 'location' },
  { title: '测试类型', dataIndex: 'kinds', key: 'kinds', width: 180 },
  { title: '依赖', dataIndex: 'dependency_status', key: 'dependency_status', width: 280 },
  { title: '文件数', dataIndex: 'file_count', key: 'file_count', width: 90 },
  { title: '大小', dataIndex: 'size_bytes', key: 'size_bytes', width: 110 },
  { title: '预编译文件', dataIndex: 'precompiled', key: 'precompiled', width: 300 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 130 },
];

function formatSize(value = 0) {
  if (!value) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB'];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return `${(value / 1024 ** index).toFixed(1)} ${units[index]}`;
}

function kindLabel(kind: string) {
  if (kind === 'x86cpu' || kind === 'armcpu') return 'CPU';
  return kind.toUpperCase();
}

function displayKinds(kinds: string[]) {
  return [...new Set(kinds.map(kindLabel))];
}

function formatLocation(source: StressSource) {
  const location = (source.location || '').trim();
  if (source.type === 'git' || /^https?:\/\//i.test(location)) return location.replace(/\\/g, '/');
  return location.replace(/\//g, '\\').replace(/\\{2,}/g, '\\').replace(/\\$/, '');
}

function inferKinds(name: string) {
  const lowered = name.toLowerCase();
  if (lowered.includes('stress-ng')) return ['x86cpu', 'memory', 'disk'] as StressSource['kinds'];
  if (lowered.includes('gpu-burn') || lowered.includes('gpu_burn')) return ['gpu'] as StressSource['kinds'];
  return [] as StressSource['kinds'];
}

function openNew() {
  form.value = { name: '', type: 'local', location: '', kinds: [] };
  modalOpen.value = true;
}

function openEdit(source: StressSource) {
  editingSource.value = source;
  editKinds.value = [...source.kinds];
  editOpen.value = true;
}

async function saveTypes() {
  if (!editingSource.value) return;
  savingTypes.value = true;
  try {
    await updateStressSourceTypesApi(editingSource.value.id, editKinds.value);
    message.success('源代码测试类型已更新');
    editOpen.value = false;
    emit('refresh');
  } finally {
    savingTypes.value = false;
  }
}

async function importSource() {
  if (!form.value.name.trim() || !form.value.location.trim()) {
    message.warning('请填写源代码名称和来源');
    return;
  }
  if (!form.value.kinds.length) {
    message.warning('请选择源代码支持的测试类型');
    return;
  }
  importing.value = true;
  try {
    await importStressSourceApi(form.value);
    message.success('源代码导入成功');
    modalOpen.value = false;
    emit('refresh');
  } finally {
    importing.value = false;
  }
}

async function remove(source: StressSource) {
  await deleteStressSourceApi(source.id);
  message.success('源代码已删除');
  emit('refresh');
}
</script>

<template>
  <Card size="small" title="源代码管理">
    <template #extra><Button type="primary" @click="openNew">新建源代码</Button></template>
    <Table :columns="columns" :data-source="props.sources" :pagination="{ pageSize: 10 }" row-key="id" size="small">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'type'">
          <Tag :color="record.type === 'git' ? 'purple' : record.type === 'archive' ? 'blue' : 'green'">
            {{ record.type === 'git' ? 'Git 仓库' : record.type === 'archive' ? '本地压缩包' : '本地文件夹' }}
          </Tag>
        </template>
        <template v-else-if="column.dataIndex === 'size_bytes'">{{ formatSize(record.size_bytes) }}</template>
        <template v-else-if="column.dataIndex === 'precompiled'">
          <div v-if="!record.precompiled?.length" class="text-xs text-gray-400">暂无预编译文件</div>
          <div v-for="item in record.precompiled" :key="`${item.os_family}-${item.os_version}-${item.arch}-${item.binary_name}`" class="text-xs">
            <div class="font-mono">{{ item.binary_name }} · {{ formatSize(item.size_bytes) }}</div>
            <div class="text-gray-400">{{ item.os_family }} {{ item.os_version }} · {{ item.arch }}</div>
          </div>
        </template>
        <template v-else-if="column.dataIndex === 'location'"><span class="block truncate font-mono text-xs" :title="formatLocation(record as StressSource)">{{ formatLocation(record as StressSource) }}</span></template>
        <template v-else-if="column.dataIndex === 'kinds'">
          <Tag v-for="kind in displayKinds(record.kinds)" :key="kind" color="blue">{{ kind }}</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'dependency_status'">
          <template v-if="record.dependency_status?.length">
            <Tag v-for="dependency in record.dependency_status" :key="dependency.name" :color="dependency.configured === false ? 'error' : dependency.configured === true ? 'success' : 'default'" :title="dependency.detail">{{ dependency.name }} · {{ dependency.configured === false ? '缺失' : dependency.configured === true ? '已配置' : '待检测' }}</Tag>
            <div v-if="record.dependency_status.some((dependency: { configured: boolean | null }) => dependency.configured === false)" class="mt-1 text-xs text-red-500">依赖缺失</div>
          </template>
          <Tag v-else color="error">依赖缺失（未配置依赖）</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'action'">
          <Button size="small" type="link" @click="openEdit(record as StressSource)">编辑</Button>
          <Popconfirm title="确认删除该源代码？" @confirm="remove(record as StressSource)"><Button danger size="small" type="link">删除</Button></Popconfirm>
        </template>
      </template>
    </Table>

    <Modal v-model:open="modalOpen" title="新建源代码" :confirm-loading="importing" width="760px" @ok="importSource">
      <Form layout="vertical">
        <Form.Item label="源代码名称"><Input v-model:value="form.name" placeholder="stress-ng / gpu-burn" @change="form.kinds = inferKinds(form.name)" /></Form.Item>
        <Form.Item label="导入方式">
          <Select
            v-model:value="form.type"
            :options="[{ label: '本地压缩包', value: 'archive' }, { label: '本地文件夹', value: 'local' }, { label: 'Git 仓库地址', value: 'git' }]"
          />
        </Form.Item>
        <Form.Item label="来源">
          <Input
            v-model:value="form.location"
            :placeholder="form.type === 'archive' ? 'D:\\downloads\\stress-ng.tar.gz' : form.type === 'git' ? 'https://github.com/ColinIanKing/stress-ng.git' : 'D:\\github代码库\\stress-ng'"
          />
        </Form.Item>
        <Form.Item label="测试类型">
          <Select v-model:value="form.kinds" mode="multiple" :options="kindOptions.map((item) => ({ ...item }))" placeholder="选择源码支持的测试类型" />
        </Form.Item>
      </Form>
    </Modal>

    <Modal v-model:open="editOpen" title="编辑源代码测试类型" :confirm-loading="savingTypes" width="640px" @ok="saveTypes">
      <Form layout="vertical">
        <Form.Item label="源代码名称"><Input :value="editingSource?.name" disabled /></Form.Item>
        <Form.Item label="来源"><Input :value="editingSource ? formatLocation(editingSource) : ''" disabled /></Form.Item>
        <Form.Item label="测试类型">
          <Select v-model:value="editKinds" mode="multiple" :options="kindOptions.map((item) => ({ ...item }))" />
        </Form.Item>
      </Form>
    </Modal>
  </Card>
</template>
