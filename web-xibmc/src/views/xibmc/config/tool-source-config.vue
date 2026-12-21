<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Alert, Button, Card, Checkbox, Input, Select, Space, Tag, message } from 'ant-design-vue';

import { detectDismClientApi, detectIpmiClientApi, getDismClientApi, getIpmiClientApi, importDismSourceApi, importIpmiSourceApi, saveDismClientApi, saveIpmiClientApi } from '#/api';

defineOptions({ name: 'XibmcToolSourceConfig' });

const props = withDefaults(defineProps<{ tool?: 'ipmi' | 'dism' }>(), { tool: undefined });
const emit = defineEmits<{ saved: [] }>();

const ipmiSettings = ref<any>(null);
const ipmiStatus = ref<any>(null);
const ipmiSaving = ref(false);
const ipmiImporting = ref(false);
const ipmiDetecting = ref(false);
const dismSettings = ref<any>(null);
const dismStatus = ref<any>(null);
const dismSaving = ref(false);
const dismImporting = ref(false);
const dismDetecting = ref(false);

async function loadIpmiClient() {
  try {
    const result = await getIpmiClientApi();
    ipmiSettings.value = result.settings;
    ipmiStatus.value = result.status;
  } catch {
    /* 保留页面其他配置可用 */
  }
}

async function saveIpmiClient() {
  ipmiSaving.value = true;
  try {
    await saveIpmiClientApi(ipmiSettings.value);
    message.success('通用 IPMI 客户端配置已保存');
    await loadIpmiClient();
    emit('saved');
  } finally {
    ipmiSaving.value = false;
  }
}

async function detectIpmiClient() {
  ipmiDetecting.value = true;
  try {
    ipmiStatus.value = await detectIpmiClientApi();
    message.success(ipmiStatus.value.available ? '已检测到可用 IPMI 客户端' : '未检测到可用 IPMI 客户端');
    emit('saved');
  } finally {
    ipmiDetecting.value = false;
  }
}

async function importIpmiSource() {
  ipmiImporting.value = true;
  try {
    ipmiStatus.value = await importIpmiSourceApi();
    message.success('ipmitool 客户端源码已导入');
    emit('saved');
  } finally {
    ipmiImporting.value = false;
  }
}

async function loadDismClient() {
  try {
    const result = await getDismClientApi();
    dismSettings.value = result.settings;
    dismStatus.value = result.status;
  } catch {
    /* 保留页面其他配置可用 */
  }
}

async function saveDismClient() {
  dismSaving.value = true;
  try {
    await saveDismClientApi(dismSettings.value);
    message.success('DISM 工具配置已保存');
    await loadDismClient();
    emit('saved');
  } finally {
    dismSaving.value = false;
  }
}

async function detectDismClient() {
  dismDetecting.value = true;
  try {
    dismStatus.value = await detectDismClientApi();
    message.success(dismStatus.value.available ? '已检测到可用 DISM 工具' : '未检测到可用 DISM 工具');
    emit('saved');
  } finally {
    dismDetecting.value = false;
  }
}

async function importDismSource() {
  dismImporting.value = true;
  try {
    dismStatus.value = await importDismSourceApi();
    message.success('DISM 客户端源码已导入');
    emit('saved');
  } finally {
    dismImporting.value = false;
  }
}

onMounted(() => Promise.all([loadIpmiClient(), loadDismClient()]));
</script>

<template>
  <div class="space-y-3">
    <Card v-if="(!props.tool || props.tool === 'ipmi') && ipmiSettings" size="small" title="通用 IPMI 客户端（ipmitool）">
      <Alert class="mb-3" type="info" show-icon message="源码来源：https://github.com/ipmitool/ipmitool" />
      <Space class="mb-3" wrap>
        <Tag :color="ipmiSettings.enabled ? 'success' : 'default'">{{ ipmiSettings.enabled ? '已启用' : '已停用' }}</Tag>
        <Tag :color="ipmiStatus?.available ? 'success' : 'error'">{{ ipmiStatus?.available ? '客户端可用' : '依赖缺失' }}</Tag>
        <Tag v-if="ipmiStatus?.source_imported" color="blue">源码已导入</Tag>
        <span v-if="ipmiStatus?.version" class="text-xs text-gray-500">{{ ipmiStatus.version }}</span>
      </Space>
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div><div class="mb-1 text-xs text-gray-500">启用客户端</div><Checkbox v-model:checked="ipmiSettings.enabled">启用通用 IPMI 客户端</Checkbox></div>
        <div><div class="mb-1 text-xs text-gray-500">源码分支</div><Input v-model:value="ipmiSettings.branch" placeholder="master" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">客户端源码地址</div><Input v-model:value="ipmiSettings.source_url" placeholder="https://github.com/ipmitool/ipmitool" /></div>
        <div><div class="mb-1 text-xs text-gray-500">本地二进制路径</div><Input v-model:value="ipmiSettings.binary_path" placeholder="留空自动检测 PATH 中的 ipmitool" /></div>
        <div><div class="mb-1 text-xs text-gray-500">远端安装路径</div><Input v-model:value="ipmiSettings.install_path" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">构建依赖</div><Input v-model:value="ipmiSettings.dependencies" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">配置命令</div><Input v-model:value="ipmiSettings.configure_command" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">编译命令</div><Input v-model:value="ipmiSettings.build_command" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">安装命令</div><Input v-model:value="ipmiSettings.install_command" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">验证命令</div><Input v-model:value="ipmiSettings.verify_command" /></div>
      </div>
      <Alert v-if="ipmiStatus?.error" class="mt-3" type="warning" show-icon :message="ipmiStatus.error" />
      <div class="mt-4 flex flex-wrap gap-2">
        <Button :loading="ipmiSaving" type="primary" @click="saveIpmiClient">保存配置</Button>
        <Button :loading="ipmiDetecting" @click="detectIpmiClient">检测本地客户端</Button>
        <Button :loading="ipmiImporting" @click="importIpmiSource">导入客户端源码</Button>
        <Button @click="loadIpmiClient">刷新状态</Button>
      </div>
    </Card>

    <Card v-if="(!props.tool || props.tool === 'dism') && dismSettings" size="small" title="DISM 工具（Dism-Multi-language）">
      <Alert class="mb-3" type="info" show-icon message="源码来源：https://github.com/Chuyu-Team/Dism-Multi-language" />
      <Space class="mb-3" wrap>
        <Tag :color="dismSettings.enabled ? 'success' : 'default'">{{ dismSettings.enabled ? '已启用' : '已停用' }}</Tag>
        <Tag :color="dismStatus?.available ? 'success' : 'error'">{{ dismStatus?.available ? '工具可用' : '依赖缺失' }}</Tag>
        <Tag v-if="dismStatus?.source_imported" color="blue">源码已导入</Tag>
        <span v-if="dismStatus?.version" class="text-xs text-gray-500">{{ dismStatus.version }}</span>
      </Space>
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div><div class="mb-1 text-xs text-gray-500">启用工具</div><Checkbox v-model:checked="dismSettings.enabled">启用 DISM 工具</Checkbox></div>
        <div><div class="mb-1 text-xs text-gray-500">源码分支</div><Input v-model:value="dismSettings.branch" placeholder="master" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">源码地址</div><Input v-model:value="dismSettings.source_url" placeholder="https://github.com/Chuyu-Team/Dism-Multi-language" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">本地程序路径</div><Input v-model:value="dismSettings.binary_path" placeholder="留空自动检测 PATH 或 Windows System32" /></div>
        <div><div class="mb-1 text-xs text-gray-500">程序架构</div><Select v-model:value="dismSettings.architecture" :options="[{ label: 'x64', value: 'x64' }, { label: 'x86', value: 'x86' }, { label: 'ARM64', value: 'arm64' }]" /></div>
        <div><div class="mb-1 text-xs text-gray-500">工作目录</div><Input v-model:value="dismSettings.working_directory" placeholder="留空使用程序所在目录" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">日志路径</div><Input v-model:value="dismSettings.log_path" placeholder="可选，例如 C:\Logs\dism.log" /></div>
        <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">验证命令参数</div><Input v-model:value="dismSettings.verify_command" placeholder="/?" /></div>
      </div>
      <Alert v-if="dismStatus?.error" class="mt-3" type="warning" show-icon :message="dismStatus.error" />
      <div class="mt-4 flex flex-wrap gap-2">
        <Button :loading="dismSaving" type="primary" @click="saveDismClient">保存配置</Button>
        <Button :loading="dismDetecting" @click="detectDismClient">检测本地工具</Button>
        <Button :loading="dismImporting" @click="importDismSource">导入客户端源码</Button>
        <Button @click="loadDismClient">刷新状态</Button>
      </div>
    </Card>
  </div>
</template>
