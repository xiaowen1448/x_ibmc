<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Button, Card, Descriptions, DescriptionsItem, Empty, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Table, Tag, message } from 'ant-design-vue';

import { deleteModelApi, getModelApi, listModelsApi, saveModelApi, type ServerModelSummary } from '#/api';

defineOptions({ name: 'XibmcModelManager' });

const models = ref<ServerModelSummary[]>([]);
const loading = ref(false);
const detailOpen = ref(false);
const detail = ref<Record<string, any> | null>(null);
const formOpen = ref(false);
const saving = ref(false);
const emptyForm = () => ({
  key: '', name: '', vendor: 'huawei', form_factor: '', match: '',
  cpu_sockets: 2, cpu_platform: '', cpu_max_cores: 0,
  memory_slots: 0, memory_type: '', memory_max_gb: 0,
  storage_bays: '', storage_nvme: '', raid_controllers: '', raid_out_of_band: false,
  network_onboard: '', network_optional: '', os_support: '', notes: '',
});
const form = ref(emptyForm());
const columns = [
  { title: '机型名称', dataIndex: 'name', key: 'name', width: '28%' },
  { title: '厂商', dataIndex: 'vendor', key: 'vendor', width: '14%' },
  { title: '形态', dataIndex: 'form_factor', key: 'form_factor', width: '20%' },
  { title: '来源', dataIndex: 'custom', key: 'custom', width: '10%' },
  { title: '操作', dataIndex: 'action', key: 'action', width: '18%' },
];

const splitList = (value: string) => value.split(/[,，\n]/).map((item) => item.trim()).filter(Boolean);

async function load() {
  loading.value = true;
  try {
    models.value = await listModelsApi();
  } finally {
    loading.value = false;
  }
}

async function showDetail(key: string) {
  detail.value = await getModelApi(key);
  detailOpen.value = true;
}

function openCreate() {
  form.value = emptyForm();
  formOpen.value = true;
}

async function save() {
  saving.value = true;
  try {
    await saveModelApi({
      ...form.value,
      match: splitList(form.value.match),
      raid_controllers: splitList(form.value.raid_controllers),
      network_optional: splitList(form.value.network_optional),
      os_support: splitList(form.value.os_support),
    });
    formOpen.value = false;
    message.success('机型已新增');
    await load();
  } finally {
    saving.value = false;
  }
}

async function remove(key: string) {
  await deleteModelApi(key);
  message.success('机型已删除');
  await load();
}

onMounted(load);
</script>

<template>
  <Card size="small" title="机型配置获取">
    <template #extra><Button type="primary" @click="openCreate">新增机型</Button></template>
    <Table :columns="columns" :data-source="models" :loading="loading" :pagination="{ pageSize: 10 }" row-key="key" size="small">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'vendor'"><Tag color="blue">{{ record.vendor }}</Tag></template>
        <template v-else-if="column.dataIndex === 'custom'"><Tag :color="record.custom ? 'purple' : 'default'">{{ record.custom ? '自定义' : '内置' }}</Tag></template>
        <template v-else-if="column.dataIndex === 'action'">
          <Space :size="4">
            <Button size="small" type="link" @click="showDetail(record.key)">详情</Button>
            <Popconfirm v-if="record.custom" title="确认删除该机型？" @confirm="remove(record.key)"><Button danger size="small" type="link">删除</Button></Popconfirm>
          </Space>
        </template>
      </template>
    </Table>
    <Empty v-if="!loading && !models.length" description="暂无机型配置" />

    <Modal v-model:open="detailOpen" title="机型详细配置" width="820px" :footer="null">
      <Descriptions v-if="detail" bordered :column="2" size="small">
        <DescriptionsItem label="机型标识">{{ detail.key }}</DescriptionsItem>
        <DescriptionsItem label="名称">{{ detail.name }}</DescriptionsItem>
        <DescriptionsItem label="厂商">{{ detail.vendor }}</DescriptionsItem>
        <DescriptionsItem label="形态">{{ detail.form_factor || '—' }}</DescriptionsItem>
        <DescriptionsItem v-if="detail.cpu" label="CPU" :span="2">{{ detail.cpu.sockets }} 路 / {{ detail.cpu.platform }} / 单颗最大 {{ detail.cpu.max_cores_per_cpu || '—' }} 核</DescriptionsItem>
        <DescriptionsItem v-if="detail.memory" label="内存" :span="2">{{ detail.memory.slots }} 槽 / {{ detail.memory.type }} / 最大 {{ detail.memory.max_gb }} GB</DescriptionsItem>
        <DescriptionsItem v-if="detail.storage" label="盘位" :span="2">{{ detail.storage.bays || '—' }} / NVMe：{{ detail.storage.nvme || '—' }}</DescriptionsItem>
        <DescriptionsItem v-if="detail.raid" label="RAID 卡" :span="2">{{ detail.raid.controllers?.join('、') || '—' }} / 带外：{{ detail.raid.out_of_band ? '支持' : '不支持' }}</DescriptionsItem>
        <DescriptionsItem v-if="detail.network" label="板载网卡" :span="2">{{ detail.network.onboard || '—' }}</DescriptionsItem>
        <DescriptionsItem v-if="detail.network?.optional?.length" label="可选网卡" :span="2">{{ detail.network.optional.join('、') }}</DescriptionsItem>
        <DescriptionsItem v-if="detail.os_support?.length" label="支持系统" :span="2">{{ detail.os_support.join('；') }}</DescriptionsItem>
        <DescriptionsItem v-if="detail.notes" label="注意" :span="2">{{ detail.notes }}</DescriptionsItem>
      </Descriptions>
    </Modal>

    <Modal v-model:open="formOpen" title="新增机型" width="860px" :confirm-loading="saving" @ok="save">
      <Form layout="vertical">
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Form.Item label="机型标识" required><Input v-model:value="form.key" placeholder="例如 huawei-2288h-v8" /></Form.Item>
          <Form.Item label="机型名称" required><Input v-model:value="form.name" placeholder="例如 FusionServer 2288H V8" /></Form.Item>
          <Form.Item label="厂商" required><Select v-model:value="form.vendor" :options="['huawei', 'inspur', 'xfusion', 'lenovo', 'h3c', 'dell', 'generic'].map((value) => ({ label: value, value }))" /></Form.Item>
          <Form.Item label="形态"><Input v-model:value="form.form_factor" placeholder="例如 2U 机架" /></Form.Item>
          <Form.Item label="匹配关键词" class="sm:col-span-2"><Input v-model:value="form.match" placeholder="逗号分隔，例如 2288h v8,2288hv8" /></Form.Item>
        </div>
        <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Form.Item label="CPU 路数"><InputNumber v-model:value="form.cpu_sockets" :min="0" class="!w-full" /></Form.Item>
          <Form.Item label="CPU 平台" class="sm:col-span-2"><Input v-model:value="form.cpu_platform" /></Form.Item>
          <Form.Item label="单颗最大核心"><InputNumber v-model:value="form.cpu_max_cores" :min="0" class="!w-full" /></Form.Item>
          <Form.Item label="内存槽位"><InputNumber v-model:value="form.memory_slots" :min="0" class="!w-full" /></Form.Item>
          <Form.Item label="内存类型"><Input v-model:value="form.memory_type" /></Form.Item>
          <Form.Item label="最大内存 GB"><InputNumber v-model:value="form.memory_max_gb" :min="0" class="!w-full" /></Form.Item>
        </div>
        <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Form.Item label="存储盘位"><Input v-model:value="form.storage_bays" /></Form.Item>
          <Form.Item label="NVMe 支持"><Input v-model:value="form.storage_nvme" /></Form.Item>
          <Form.Item label="RAID 控制器"><Input v-model:value="form.raid_controllers" placeholder="逗号分隔" /></Form.Item>
          <Form.Item label="板载网卡"><Input v-model:value="form.network_onboard" /></Form.Item>
          <Form.Item label="可选网卡" class="sm:col-span-2"><Input v-model:value="form.network_optional" placeholder="逗号分隔" /></Form.Item>
          <Form.Item label="支持系统" class="sm:col-span-2"><Input v-model:value="form.os_support" placeholder="逗号或换行分隔" /></Form.Item>
          <Form.Item label="注意事项" class="sm:col-span-2"><Input.TextArea v-model:value="form.notes" :rows="3" /></Form.Item>
        </div>
      </Form>
    </Modal>
  </Card>
</template>
