<script setup lang="ts">
import { onMounted, ref } from 'vue';

import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Modal,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  listStressSourcesApi,
  listStressToolConfigsApi,
  updateStressToolScriptsApi,
  type StressSource,
  type StressTool,
} from '#/api';

defineOptions({ name: 'XibmcStressToolConfig' });

const rows = ref<StressTool[]>([]);
const sources = ref<StressSource[]>([]);
const loading = ref(false);
const saving = ref(false);
const editingId = ref('');
const modalOpen = ref(false);
const form = ref({ installScript: '', uninstallScript: '', installTimeout: 1800, uninstallTimeout: 300 });

const columns = [
  { title: '源码工具', dataIndex: 'name', key: 'name', width: 220 },
  { title: '测试类型', dataIndex: 'kinds', key: 'kinds', width: 140 },
  { title: '安装脚本', dataIndex: 'install_script', key: 'install_script', width: 260 },
  { title: '卸载脚本', dataIndex: 'uninstall_script', key: 'uninstall_script', width: 260 },
  { title: '超时（秒）', dataIndex: 'timeout', key: 'timeout', width: 120 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 80 },
];

async function load() {
  loading.value = true;
  try {
    const [toolResult, sourceResult] = await Promise.all([listStressToolConfigsApi(), listStressSourcesApi()]);
    rows.value = toolResult.tools ?? [];
    sources.value = sourceResult.sources ?? [];
  } finally {
    loading.value = false;
  }
}

function edit(row: StressTool) {
  editingId.value = row.id;
  form.value = {
    installScript: row.install_script ?? '',
    uninstallScript: row.uninstall_script ?? '',
    installTimeout: row.install_timeout ?? 1800,
    uninstallTimeout: row.uninstall_timeout ?? 300,
  };
  modalOpen.value = true;
}

async function save() {
  if (!editingId.value) return;
  saving.value = true;
  try {
    await updateStressToolScriptsApi(editingId.value, {
      install_script: form.value.installScript,
      uninstall_script: form.value.uninstallScript,
      install_timeout: form.value.installTimeout,
      uninstall_timeout: form.value.uninstallTimeout,
    });
    modalOpen.value = false;
    message.success('工具安装/卸载脚本配置已保存');
    await load();
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <Card size="small" title="工具配置">
    <template #extra>
      <Button :loading="loading" @click="load">刷新</Button>
    </template>
    <Alert
      class="mb-3"
      type="info"
      show-icon
      message="安装脚本在源码编译完成后、发布命令前执行；卸载脚本在删除默认文件前执行。留空时使用系统默认安装和卸载流程。"
    />
    <Table :columns="columns" :data-source="rows" :loading="loading" :pagination="{ pageSize: 20 }" row-key="id" size="small" table-layout="fixed">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'name'">
          <div>{{ record.name }}</div>
          <div class="text-xs text-gray-400">{{ sources.find((item) => item.id === record.source_id)?.name || '未关联源码' }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'kinds'">
          <Tag v-for="kind in record.kinds" :key="kind" color="blue">{{ kind.toUpperCase() }}</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'install_script' || column.dataIndex === 'uninstall_script'">
          <div class="truncate font-mono text-xs" :title="record[column.dataIndex]">{{ record[column.dataIndex] || '默认流程' }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'timeout'">
          {{ record.install_timeout }} / {{ record.uninstall_timeout }}
        </template>
        <template v-else-if="column.dataIndex === 'action'">
          <Button size="small" type="link" @click="edit(record as StressTool)">配置脚本</Button>
        </template>
      </template>
    </Table>

    <Modal v-model:open="modalOpen" :title="`工具配置 · ${rows.find((item) => item.id === editingId)?.name ?? ''}`" :confirm-loading="saving" width="900px" @ok="save">
      <Form layout="vertical">
        <Alert
          class="mb-3"
          type="info"
          show-icon
          message="安装脚本可用占位符：{source}、{source_dir}、{tool}、{tool_id}、{source_id}；卸载脚本额外支持 {paths}。脚本按远程 Linux Shell 执行，可使用 sudo 或系统包管理器。"
        />
        <Form.Item label="安装脚本">
          <Input.TextArea v-model:value="form.installScript" :rows="10" class="font-mono text-xs" placeholder="例如：install -m 0755 {tool} /usr/local/bin/stress-ng" />
        </Form.Item>
        <Form.Item label="安装超时（秒）">
          <InputNumber v-model:value="form.installTimeout" :min="1" :max="86400" class="!w-48" />
        </Form.Item>
        <Form.Item label="卸载脚本">
          <Input.TextArea v-model:value="form.uninstallScript" :rows="8" class="font-mono text-xs" placeholder="例如：rm -f {tool}" />
        </Form.Item>
        <Form.Item label="卸载超时（秒）">
          <InputNumber v-model:value="form.uninstallTimeout" :min="1" :max="86400" class="!w-48" />
        </Form.Item>
      </Form>
    </Modal>
  </Card>
</template>
