<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Alert, Button, Card, Checkbox, Descriptions, Form, Input, InputNumber, Modal, Popconfirm, Table, Tag, message } from 'ant-design-vue';

import { listButtonScriptsApi, resetButtonScriptApi, saveButtonScriptApi, type ButtonScriptConfig } from '#/api';

defineOptions({ name: 'XibmcStressButtonFunctionConfig' });

const rows = ref<ButtonScriptConfig[]>([]);
const loading = ref(false);
const saving = ref(false);
const modalOpen = ref(false);
const editing = ref<ButtonScriptConfig | null>(null);
const form = ref({ enabled: false, script: '', timeout: 120 });

const columns = [
  { title: '主机按钮', dataIndex: 'label', key: 'label', width: 110 },
  { title: '作用对象', dataIndex: 'target', key: 'target', width: 190 },
  { title: '执行方式', dataIndex: 'mode', key: 'mode', width: 200 },
  { title: '状态', dataIndex: 'enabled', key: 'enabled', width: 110 },
  { title: '超时', dataIndex: 'timeout', key: 'timeout', width: 90 },
  { title: '配置状态', dataIndex: 'customized', key: 'customized', width: 110 },
  { title: '操作', dataIndex: 'action', key: 'action', width: 190 },
];

async function load() {
  loading.value = true;
  try {
    rows.value = (await listButtonScriptsApi()).configs ?? [];
  } finally {
    loading.value = false;
  }
}

function edit(row: ButtonScriptConfig) {
  editing.value = row;
  form.value = { enabled: row.enabled, script: row.script, timeout: row.timeout };
  modalOpen.value = true;
}

async function save() {
  if (!editing.value) return;
  saving.value = true;
  try {
    await saveButtonScriptApi(editing.value.action, form.value);
    modalOpen.value = false;
    message.success(`${editing.value.label}按钮功能脚本已保存`);
    await load();
  } finally {
    saving.value = false;
  }
}

async function reset(row: ButtonScriptConfig) {
  await resetButtonScriptApi(row.action);
  message.success(`${row.label}按钮已恢复默认配置`);
  await load();
}

onMounted(load);
</script>

<template>
  <Card size="small" title="按钮功能配置">
    <template #extra><Button :loading="loading" @click="load">刷新</Button></template>
    <Alert class="mb-3" type="info" show-icon message="这里配置测试主机页面按钮的实际执行逻辑">
      <template #description>安装、卸载、检测可替换内置流程；启动和停止在内置流程前增加检查或清理。所有自定义脚本默认关闭，启用后立即对后续按钮操作生效。</template>
    </Alert>
    <Table :columns="columns" :data-source="rows" :loading="loading" :pagination="false" row-key="action" size="small">
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'label'">
          <strong>{{ record.label }}</strong>
          <div class="mt-1 max-w-56 truncate text-xs text-gray-400" :title="record.description">{{ record.description }}</div>
        </template>
        <template v-else-if="column.dataIndex === 'enabled'"><Tag :color="record.enabled ? 'success' : 'default'">{{ record.enabled ? '自定义脚本生效' : '内置流程' }}</Tag></template>
        <template v-else-if="column.dataIndex === 'customized'">{{ record.customized ? '已修改' : '默认配置' }}</template>
        <template v-else-if="column.dataIndex === 'action'">
          <Space :size="4">
            <Button size="small" type="link" @click="edit(record as ButtonScriptConfig)">查看 / 编辑</Button>
            <Popconfirm :title="`恢复${record.label}按钮的默认脚本？`" @confirm="reset(record as ButtonScriptConfig)"><Button size="small" type="link">恢复默认</Button></Popconfirm>
          </Space>
        </template>
      </template>
    </Table>

    <Modal v-model:open="modalOpen" :title="`按钮功能配置 · ${editing?.label ?? ''}`" :confirm-loading="saving" width="960px" @ok="save">
      <Descriptions v-if="editing" bordered size="small" :column="1" class="mb-4">
        <Descriptions.Item label="作用对象">{{ editing.target }}</Descriptions.Item>
        <Descriptions.Item label="执行方式">{{ editing.mode }}</Descriptions.Item>
        <Descriptions.Item label="功能说明">{{ editing.description }}</Descriptions.Item>
        <Descriptions.Item label="可用占位符"><span class="font-mono text-xs">{{ editing.placeholders }}</span></Descriptions.Item>
      </Descriptions>
      <Form layout="vertical">
        <Form.Item>
          <Checkbox v-model:checked="form.enabled">启用自定义脚本（关闭时使用内置流程）</Checkbox>
        </Form.Item>
        <Form.Item label="实现脚本" extra="脚本以远程 Linux Bash 执行，自动使用 root 或 sudo；占位符在传递前按 Shell 参数转义。">
          <Input.TextArea v-model:value="form.script" :rows="18" class="font-mono text-xs" spellcheck="false" />
        </Form.Item>
        <Form.Item label="执行超时（秒）">
          <InputNumber v-model:value="form.timeout" :min="1" :max="86400" class="!w-48" />
        </Form.Item>
      </Form>
    </Modal>
  </Card>
</template>
