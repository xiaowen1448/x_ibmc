<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Alert, Button, Card, Checkbox, Form, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tag, message } from 'ant-design-vue';

import {
  deleteStressResultTemplateApi,
  listStressResultTemplatesApi,
  saveStressResultTemplateApi,
  type StressResultTemplate,
} from '#/api';

defineOptions({ name: 'XibmcStressResultTemplates' });

const rows = ref<StressResultTemplate[]>([]);
const loading = ref(false);
const modalOpen = ref(false);
const saving = ref(false);
const editingId = ref('');
const form = ref<Omit<StressResultTemplate, 'id'>>({ name: '', kind: 'cpu', kinds: ['cpu'], format: 'html', title: '', include_metadata: true, include_result: false, include_logs: false, include_raw: false, enabled: true, fields: [] });
const kindLabels: Record<string, string> = { cpu: 'CPU', memory: '内存', gpu: 'GPU', disk: '存储' };
const formatLabels: Record<string, string> = { html: 'HTML 网页', xlsx: 'Excel 报表' };
const fieldLabels: Record<string, Record<string, string>> = {
  summary: { label: '测试摘要', description: '任务、主机、状态、时间与命令' },
  cpu_model: { label: 'CPU 型号', description: '处理器型号与架构信息' },
  logical_cores: { label: '核心 / 线程', description: '逻辑核心数与线程数' },
  utilization: { label: '利用率', description: 'CPU、GPU 或设备利用率' },
  iterations: { label: '迭代次数', description: 'CPU 压测迭代统计' },
  memory_total: { label: '内存总量', description: '系统总内存容量' },
  memory_used: { label: '已用内存', description: '采集时内存使用量' },
  allocated_bytes: { label: '分配字节数', description: '内存压测实际分配容量' },
  verified_mb: { label: '校验容量', description: '内存校验数据量' },
  devices: { label: '设备列表', description: 'GPU 设备明细' },
  temperature: { label: '温度', description: 'GPU 温度' },
  power: { label: '功耗', description: 'GPU 功耗' },
  memory: { label: '显存', description: 'GPU 显存使用与总量' },
  device: { label: '存储设备', description: '型号、序列号、源设备' },
  filesystem: { label: '文件系统', description: '文件系统或裸设备类型' },
  kernel: { label: '内核版本', description: '操作系统内核' },
  fio_version: { label: 'fio 版本', description: '压测工具版本' },
  parameters: { label: '测试参数', description: '读写、块大小、队列与并发' },
  bandwidth: { label: '带宽', description: 'MiB/s' },
  read_bandwidth: { label: '读速度', description: '读取带宽 MiB/s' },
  write_bandwidth: { label: '写速度', description: '写入带宽 MiB/s' },
  read_iops: { label: '读 IOPS', description: '每秒读取次数' },
  write_iops: { label: '写 IOPS', description: '每秒写入次数' },
  read_latency: { label: '读延迟', description: '读平均延迟与 P99' },
  write_latency: { label: '写延迟', description: '写平均延迟与 P99' },
  data_volume: { label: '数据量', description: '读取 / 写入总数据量' },
  consistency: { label: '稳定性', description: '带宽与 IOPS 波动范围' },
  iops: { label: 'IOPS', description: '每秒 IO 次数' },
  latency: { label: '平均延迟', description: '毫秒' },
  p99: { label: 'P99 延迟', description: '毫秒' },
  p999: { label: 'P99.9 延迟', description: '毫秒' },
  errors: { label: '错误数', description: '测试错误统计' },
  cpu: { label: 'CPU 使用率', description: 'fio 进程 CPU 占用' },
  duration: { label: '测试时长', description: '运行时长与预热时间' },
  logs: { label: '执行日志', description: '完整执行过程' },
};
const defaultFields: Record<string, string[]> = {
  cpu: ['summary', 'cpu_model', 'logical_cores', 'utilization', 'iterations', 'errors', 'duration', 'logs'],
  memory: ['summary', 'memory_total', 'memory_used', 'allocated_bytes', 'verified_mb', 'errors', 'duration', 'logs'],
  gpu: ['summary', 'devices', 'utilization', 'temperature', 'power', 'memory', 'errors', 'duration', 'logs'],
  disk: ['summary', 'device', 'filesystem', 'kernel', 'fio_version', 'parameters', 'read_bandwidth', 'write_bandwidth', 'read_iops', 'write_iops', 'bandwidth', 'iops', 'read_latency', 'write_latency', 'latency', 'p99', 'p999', 'data_volume', 'consistency', 'errors', 'cpu', 'utilization', 'logs'],
};
const fieldGroups = computed(() => (form.value.kinds ?? [form.value.kind]).map((kind) => ({
  kind,
  label: kindLabels[kind],
  fields: defaultFields[kind] ?? [],
})));
const preview = computed(() => ({
  title: form.value.title || form.value.name || `${(form.value.kinds ?? [form.value.kind]).map((kind) => kindLabels[kind]).join(' / ')}测试报告`,
  kind: form.value.kind,
  kinds: form.value.kinds,
  fields: form.value.fields,
}));
const columns = [
  { title: '模板名称', dataIndex: 'name', key: 'name' },
  { title: '测试类型', dataIndex: 'kind', key: 'kind', width: 120 },
  { title: '导出格式', dataIndex: 'format', key: 'format', width: 120 },
  { title: '报告标题', dataIndex: 'title', key: 'title' },
  { title: '字段', dataIndex: 'fields', key: 'fields', width: 90 },
  { title: '状态', dataIndex: 'enabled', key: 'enabled', width: 100 },
  { title: '操作', key: 'action', width: 180 },
];

async function load() {
  loading.value = true;
  try {
    rows.value = (await listStressResultTemplatesApi()).templates ?? [];
  } finally {
    loading.value = false;
  }
}

function openNew() {
  editingId.value = '';
  form.value = { name: '', kind: 'cpu', kinds: ['cpu'], format: 'html', title: '', include_metadata: true, include_result: false, include_logs: false, include_raw: false, enabled: true, fields: [...(defaultFields.cpu ?? [])] };
  modalOpen.value = true;
}

function openEdit(row: StressResultTemplate) {
  editingId.value = row.id;
  form.value = {
    name: row.name,
    kind: row.kind,
    kinds: [...(row.kinds ?? [row.kind])],
    format: ['html', 'xlsx'].includes(row.format) ? row.format : 'html',
    title: row.title,
    include_metadata: row.include_metadata,
    include_result: row.include_result ?? false,
    include_logs: row.include_logs,
    include_raw: row.include_raw,
    enabled: row.enabled,
    fields: [...(row.fields?.length ? row.fields! : defaultFields[row.kind] ?? [])],
  };
  modalOpen.value = true;
}

function changeKinds(value: unknown) {
  const kinds = (Array.isArray(value) ? value : [value]) as StressResultTemplate['kind'][];
  form.value.kinds = kinds;
  form.value.kind = kinds[0] || 'cpu';
  form.value.fields = [...new Set(kinds.flatMap((kind) => defaultFields[kind] ?? []))];
}

async function save() {
  if (!form.value.name.trim()) return message.warning('请输入模板名称');
  if (!form.value.kinds?.length) return message.warning('请至少选择一种测试类型');
  form.value.kind = form.value.kinds[0] || 'cpu';
  saving.value = true;
  try {
    await saveStressResultTemplateApi(form.value, editingId.value);
    modalOpen.value = false;
    message.success('结果模板已保存');
    await load();
  } finally {
    saving.value = false;
  }
}

async function toggle(row: StressResultTemplate) {
  await saveStressResultTemplateApi({ ...row, enabled: !row.enabled }, row.id);
  await load();
}

async function remove(row: StressResultTemplate) {
  await deleteStressResultTemplateApi(row.id);
  message.success('结果模板已删除');
  await load();
}

onMounted(load);
</script>

<template>
  <Card size="small" title="测试结果模板">
    <template #extra><Button type="primary" @click="openNew">新建结果模板</Button></template>
    <Table :columns="columns" :data-source="rows" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 20 }">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'kind'"><Tag v-for="kind in (record.kinds ?? [record.kind])" :key="kind" color="blue">{{ kindLabels[kind] }}</Tag></template>
        <template v-else-if="column.dataIndex === 'format'"><Tag>{{ formatLabels[record.format] }}</Tag></template>
        <template v-else-if="column.dataIndex === 'fields'">{{ record.fields?.length || 0 }} 项</template>
        <template v-else-if="column.dataIndex === 'enabled'"><Switch :checked="record.enabled" size="small" @change="toggle(record as StressResultTemplate)" /></template>
        <template v-else-if="column.key === 'action'">
          <Space :size="4">
            <Button size="small" type="link" @click="openEdit(record as StressResultTemplate)">编辑</Button>
            <Popconfirm title="确认删除该结果模板？" @confirm="remove(record as StressResultTemplate)"><Button danger size="small" type="link">删除</Button></Popconfirm>
          </Space>
        </template>
      </template>
    </Table>
  </Card>

  <Modal v-model:open="modalOpen" :title="editingId ? '编辑结果模板' : '新建结果模板'" width="1080px" :confirm-loading="saving" @ok="save">
    <Form layout="vertical">
      <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <div>
      <div class="grid grid-cols-2 gap-3">
        <Form.Item label="模板名称" required><Input v-model:value="form.name" /></Form.Item>
        <Form.Item label="报告标题"><Input v-model:value="form.title" placeholder="默认使用模板名称" /></Form.Item>
        <Form.Item label="测试类型"><Select v-model:value="form.kinds" mode="multiple" :options="Object.entries(kindLabels).map(([value, label]) => ({ label, value }))" @change="changeKinds" /></Form.Item>
      </div>
      <div class="grid grid-cols-2 gap-3">
        <Form.Item label="启用模板"><Switch v-model:checked="form.enabled" /></Form.Item>
      </div>
      <Card size="small" title="报告字段">
        <div v-for="group in fieldGroups" :key="group.kind" class="mb-4 last:mb-0">
          <div class="mb-2 font-medium text-gray-600 dark:text-gray-300">{{ group.label }}报告字段</div>
          <Checkbox.Group v-model:value="form.fields" class="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <Checkbox v-for="field in group.fields" :key="field" :value="field">
              <div class="font-medium">{{ fieldLabels[field]?.label || field }}</div>
              <div class="text-xs text-gray-400">{{ fieldLabels[field]?.description || '' }}</div>
            </Checkbox>
          </Checkbox.Group>
        </div>
      </Card>
      </div>
      <Card size="small" title="模板预览">
        <Alert class="mb-3" type="info" show-icon message="主流测试报告通常包含关键指标与错误统计，可按导出用途自由裁剪。" />
        <pre class="max-h-[520px] overflow-auto rounded bg-[#1e1e1e] p-3 text-xs leading-5 text-[#d4d4d4]">{{ JSON.stringify(preview, null, 2) }}</pre>
      </Card>
      </div>
    </Form>
  </Modal>
</template>
