<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Descriptions,
  DescriptionsItem,
  Drawer,
  Empty,
  Form,
  FormItem,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  createImplementationRecordApi,
  deleteImplementationRecordApi,
  listImplementationRecordsApi,
  previewImplementationExcelApi,
  previewImplementationRecordApi,
  saveImplementationExcelApi,
  updateImplementationRecordApi,
  uploadImplementationFileApi,
  type ImplementationPayload,
  type ImplementationRecord,
  type HardwareImport,
} from '#/api';
import { openDownload } from '#/api/download';

import { confirmDialog } from '../shared/confirm';

defineOptions({ name: 'XibmcImplementation' });

const emptyForm = (): ImplementationPayload => ({
  project_name: '',
  customer_name: '',
  device_model: '',
  serial_number: '',
  os_version: '',
  implementation_type: '',
  status: '实施中',
  owner: '',
  implemented_at: '',
  notes: '',
});

const records = ref<ImplementationRecord[]>([]);
const keyword = ref('');
const loading = ref(false);
const editOpen = ref(false);
const editingId = ref('');
const saving = ref(false);
const pendingWord = ref<File | null>(null);
const pendingExcel = ref<File | null>(null);
const form = reactive<ImplementationPayload>(emptyForm());

const importOpen = ref(false);
const importHeaders = ref<string[]>([]);
const importItems = ref<ImplementationPayload[]>([]);
const importHardware = ref<{
  format: string;
  summary: HardwareImport['summary'];
  sheets: { name: string; count: number }[];
} | null>(null);
const importColumns = [
  { title: '项目名称', dataIndex: 'project_name', width: 150 },
  { title: '客户名称', dataIndex: 'customer_name', width: 150 },
  { title: '设备型号', dataIndex: 'device_model', width: 160 },
  { title: '序列号', dataIndex: 'serial_number', width: 160 },
  { title: '操作系统', dataIndex: 'os_version', width: 130 },
  { title: '状态', dataIndex: 'status', width: 100 },
  { title: '负责人', dataIndex: 'owner', width: 110 },
  { title: '硬件信息', dataIndex: 'hardware', width: 180 },
];

const previewOpen = ref(false);
const previewRecord = ref<ImplementationRecord | null>(null);
const previewWord = ref('');
const previewExcel = ref<{ name: string; rows: any[][]; total_rows: number }[]>([]);
const previewLoading = ref(false);

const columns = [
  { title: '项目名称', dataIndex: 'project_name', width: 160 },
  { title: '客户名称', dataIndex: 'customer_name', width: 150 },
  { title: '设备型号', dataIndex: 'device_model', width: 170 },
  { title: '序列号', dataIndex: 'serial_number', width: 170 },
  { title: '操作系统', dataIndex: 'os_version', width: 130 },
  { title: '实施类型', dataIndex: 'implementation_type', width: 120 },
  { title: '状态', dataIndex: 'status', width: 100 },
  { title: '负责人', dataIndex: 'owner', width: 110 },
  { title: '实施日期', dataIndex: 'implemented_at', width: 120 },
  { title: '附件', dataIndex: 'attachments', width: 100 },
  { title: '硬件信息', dataIndex: 'hardware', width: 150 },
  { title: '操作', dataIndex: 'actions', width: 210, fixed: 'right' as const },
];

async function loadRecords() {
  loading.value = true;
  try {
    records.value = await listImplementationRecordsApi(keyword.value.trim());
  } finally {
    loading.value = false;
  }
}

function openEdit(record?: ImplementationRecord) {
  editingId.value = record?.id ?? '';
  Object.assign(form, record ? {
    project_name: record.project_name,
    customer_name: record.customer_name,
    device_model: record.device_model,
    serial_number: record.serial_number,
    os_version: record.os_version,
    implementation_type: record.implementation_type,
    status: record.status,
    owner: record.owner,
    implemented_at: record.implemented_at,
    notes: record.notes,
  } : emptyForm());
  pendingWord.value = null;
  pendingExcel.value = null;
  editOpen.value = true;
}

async function save() {
  if (!form.project_name.trim() && !form.device_model.trim() && !form.serial_number.trim()) {
    message.warning('请至少填写项目名称、设备型号或序列号');
    return;
  }
  saving.value = true;
  try {
    const record = editingId.value
      ? await updateImplementationRecordApi(editingId.value, { ...form })
      : await createImplementationRecordApi({ ...form });
    if (pendingWord.value) await uploadImplementationFileApi(record.id, 'word', pendingWord.value);
    if (pendingExcel.value) await uploadImplementationFileApi(record.id, 'excel', pendingExcel.value);
    message.success('实施信息已保存');
    editOpen.value = false;
    await loadRecords();
  } finally {
    saving.value = false;
  }
}

async function remove(record: ImplementationRecord) {
  const ok = await confirmDialog({
    title: '删除实施记录',
    content: `确认删除「${record.project_name || record.device_model || record.id}」？`,
    danger: true,
  });
  if (!ok) return;
  await deleteImplementationRecordApi(record.id);
  message.success('已删除');
  await loadRecords();
}

async function previewExcelFile(file: File) {
  const res = await previewImplementationExcelApi(file);
  importHeaders.value = res.headers ?? [];
  importItems.value = res.items ?? [];
  importHardware.value = res.hardware ?? null;
  importOpen.value = true;
}

async function saveImport() {
  const res = await saveImplementationExcelApi(importItems.value);
  message.success(`已导入 ${res.count} 条实施信息`);
  importOpen.value = false;
  await loadRecords();
}

async function preview(record: ImplementationRecord) {
  previewRecord.value = record;
  previewOpen.value = true;
  previewLoading.value = true;
  previewWord.value = '';
  previewExcel.value = [];
  try {
    const res = await previewImplementationRecordApi(record.id);
    previewWord.value = res.word;
    previewExcel.value = res.excel ?? [];
  } finally {
    previewLoading.value = false;
  }
}

onMounted(loadRecords);
</script>

<template>
  <Page
    description="实施信息台账：支持 Excel 批量导入、Word/Excel 附件、在线预览、编辑保存与导出。"
    title="实施信息表"
  >
    <template #extra>
      <Space wrap>
        <Button :loading="loading" @click="loadRecords">刷新</Button>
        <Button @click="openDownload('/implementation/export.xlsx')">导出 Excel</Button>
        <Button type="primary" @click="openEdit()">新增记录</Button>
      </Space>
    </template>

    <Card class="mb-4" size="small" title="Excel 批量导入">
      <Alert
        class="mb-3"
        message="首行使用中文表头：项目名称、客户名称、设备型号、序列号、操作系统、实施类型、状态、负责人、实施日期、备注。"
        type="info"
        show-icon
      />
      <input
        accept=".xlsx,.xls"
        type="file"
        @change="(e) => {
          const file = (e.target as HTMLInputElement).files?.[0];
          if (file) previewExcelFile(file);
        }"
      />
    </Card>

    <Card size="small" title="实施记录">
      <template #extra>
        <Input.Search
          v-model:value="keyword"
          allow-clear
          class="!w-64"
          placeholder="项目 / 客户 / 型号 / 序列号"
          @search="loadRecords"
        />
      </template>
      <Table
        :columns="columns"
        :data-source="records"
        :loading="loading"
        :pagination="{ pageSize: 10, showSizeChanger: false }"
        row-key="id"
        size="small"
        :scroll="{ x: 1400 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'status'">
            <Tag :color="record.status === '已完成' ? 'green' : record.status === '异常' ? 'red' : 'blue'">
              {{ record.status || '—' }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'attachments'">
            <Space :size="4">
              <Tag v-if="record.attachments?.word" color="blue">Word</Tag>
              <Tag v-if="record.attachments?.excel" color="green">Excel</Tag>
              <span v-if="!record.attachments?.word && !record.attachments?.excel">—</span>
            </Space>
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Space :size="4" wrap>
              <Button size="small" type="link" @click="preview(record as ImplementationRecord)">预览</Button>
              <Button size="small" type="link" @click="openEdit(record as ImplementationRecord)">编辑</Button>
              <Button danger size="small" type="link" @click="remove(record as ImplementationRecord)">删除</Button>
            </Space>
          </template>
        </template>
      </Table>
      <Empty v-if="!records.length" description="暂无实施信息" />
    </Card>

    <Drawer v-model:open="editOpen" :title="editingId ? '编辑实施信息' : '新增实施信息'" placement="right" width="720px">
      <Form layout="vertical">
        <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
          <FormItem label="项目名称"><Input v-model:value="form.project_name" /></FormItem>
          <FormItem label="客户名称"><Input v-model:value="form.customer_name" /></FormItem>
          <FormItem label="设备型号"><Input v-model:value="form.device_model" /></FormItem>
          <FormItem label="序列号"><Input v-model:value="form.serial_number" /></FormItem>
          <FormItem label="操作系统"><Input v-model:value="form.os_version" /></FormItem>
          <FormItem label="实施类型"><Input v-model:value="form.implementation_type" placeholder="数据库安装 / 系统实施 / 巡检" /></FormItem>
          <FormItem label="状态">
            <Select v-model:value="form.status" :options="['待实施', '实施中', '已完成', '异常'].map((value) => ({ label: value, value }))" />
          </FormItem>
          <FormItem label="负责人"><Input v-model:value="form.owner" /></FormItem>
          <FormItem label="实施日期"><Input v-model:value="form.implemented_at" placeholder="2026-12-01" /></FormItem>
        </div>
        <FormItem label="备注"><Input.TextArea v-model:value="form.notes" :rows="4" /></FormItem>
        <FormItem label="Word 附件">
          <input
            accept=".doc,.docx"
            type="file"
            @change="(e) => pendingWord = (e.target as HTMLInputElement).files?.[0] ?? null"
          />
        </FormItem>
        <FormItem label="Excel 附件">
          <input
            accept=".xlsx,.xls"
            type="file"
            @change="(e) => pendingExcel = (e.target as HTMLInputElement).files?.[0] ?? null"
          />
        </FormItem>
        <Space>
          <Button :loading="saving" type="primary" @click="save">保存</Button>
          <Button @click="editOpen = false">取消</Button>
        </Space>
      </Form>
    </Drawer>

    <Modal v-model:open="importOpen" title="Excel 导入预览" :width="importHardware ? 1400 : 1100" :footer="null">
      <Alert class="mb-3" :message="importHardware ? `识别到硬件详情：${importHardware.summary.model || '未知型号'} / ${importHardware.summary.serial || '未知序列号'}，共 ${importHardware.sheets.length || Object.keys(importHardware.summary.counts).length} 类明细` : '共解析 ' + importItems.length + ' 条，表头：' + importHeaders.join(' / ')" type="info" show-icon />
      <Space v-if="importHardware" class="mb-3" wrap>
        <Tag v-for="sheet in importHardware.sheets" :key="sheet.name" color="blue">{{ sheet.name }} · {{ sheet.count }}</Tag>
      </Space>
      <Table :columns="importColumns" :data-source="importItems" :pagination="false" row-key="serial_number" size="small" :scroll="{ x: 1100 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'hardware'">
            <Tag v-if="record.hardware" color="blue">已解析 {{ Object.keys(record.hardware.summary?.counts ?? {}).length }} 类明细</Tag>
            <span v-else>—</span>
          </template>
        </template>
      </Table>
      <div class="mt-4 flex justify-end gap-2">
        <Button @click="importOpen = false">取消</Button>
        <Button type="primary" @click="saveImport">保存导入</Button>
      </div>
    </Modal>

    <Drawer v-model:open="previewOpen" :title="`实施信息预览 · ${previewRecord?.project_name || ''}`" placement="right" width="960px">
      <div v-if="previewLoading" class="py-10 text-center text-gray-500">正在解析附件…</div>
      <template v-else-if="previewRecord">
        <Descriptions bordered :column="2" size="small" class="mb-4">
          <DescriptionsItem label="项目">{{ previewRecord.project_name || '—' }}</DescriptionsItem>
          <DescriptionsItem label="客户">{{ previewRecord.customer_name || '—' }}</DescriptionsItem>
          <DescriptionsItem label="设备型号">{{ previewRecord.device_model || '—' }}</DescriptionsItem>
          <DescriptionsItem label="序列号">{{ previewRecord.serial_number || '—' }}</DescriptionsItem>
          <DescriptionsItem label="操作系统">{{ previewRecord.os_version || '—' }}</DescriptionsItem>
          <DescriptionsItem label="负责人">{{ previewRecord.owner || '—' }}</DescriptionsItem>
          <DescriptionsItem label="状态">{{ previewRecord.status || '—' }}</DescriptionsItem>
          <DescriptionsItem label="实施日期">{{ previewRecord.implemented_at || '—' }}</DescriptionsItem>
          <DescriptionsItem :span="2" label="备注">{{ previewRecord.notes || '—' }}</DescriptionsItem>
        </Descriptions>

        <Card v-if="previewRecord.hardware" size="small" title="硬件信息" class="mb-4">
          <Descriptions bordered :column="2" size="small" class="mb-3">
            <DescriptionsItem label="设备型号">{{ previewRecord.hardware.summary?.model || '—' }}</DescriptionsItem>
            <DescriptionsItem label="序列号">{{ previewRecord.hardware.summary?.serial || '—' }}</DescriptionsItem>
            <DescriptionsItem label="CPU">{{ previewRecord.hardware.summary?.cpu_count ?? '—' }}</DescriptionsItem>
            <DescriptionsItem label="内存(GB)">{{ previewRecord.hardware.summary?.memory_gb ?? '—' }}</DescriptionsItem>
            <DescriptionsItem label="硬盘">{{ previewRecord.hardware.summary?.disk_count ?? '—' }}</DescriptionsItem>
            <DescriptionsItem label="GPU">{{ previewRecord.hardware.summary?.gpu_count ?? '—' }}</DescriptionsItem>
          </Descriptions>
          <Card v-for="sheet in previewRecord.hardware.sheets" :key="sheet.name" size="small" :title="`${sheet.name}（${sheet.rows.length} 条）`" class="mb-3">
            <Table :columns="sheet.headers.map((header, index) => ({ title: header, dataIndex: String(index) }))" :data-source="sheet.rows.slice(0, 50).map((row) => Object.fromEntries(sheet.headers.map((header, index) => [String(index), row[header]])))" :pagination="false" size="small" :scroll="{ x: 900 }" />
            <div v-if="sheet.rows.length > 50" class="mt-2 text-xs text-gray-400">仅展示前 50 条，完整数据已保存。</div>
          </Card>
        </Card>

        <Card v-if="previewRecord.attachments?.word" size="small" title="Word 预览" class="mb-4">
          <template #extra>
            <Button size="small" type="link" @click="openDownload(previewRecord.attachments.word.url)">下载 Word</Button>
          </template>
          <pre class="max-h-96 overflow-auto whitespace-pre-wrap rounded-md bg-slate-50 p-3 text-xs leading-6 dark:bg-slate-900">{{ previewWord || '（无可提取文本）' }}</pre>
        </Card>

        <Card
          v-for="sheet in previewExcel"
          v-if="previewExcel.length"
          :key="sheet.name"
          size="small"
          :title="`Excel 预览 · ${sheet.name}`"
          class="mb-4"
        >
          <Table :columns="sheet.rows[0]?.map((_: any, index: number) => ({ title: String(sheet.rows[0]?.[index] ?? index + 1), dataIndex: index })) ?? []" :data-source="sheet.rows.slice(1).map((row) => Object.fromEntries(row.map((value, index) => [index, value])))" :pagination="false" size="small" :scroll="{ x: 900 }" />
        </Card>
        <Empty v-if="!previewRecord.attachments?.word && !previewExcel.length" description="暂无 Word / Excel 附件" />
      </template>
    </Drawer>
  </Page>
</template>
