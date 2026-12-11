<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { useRouter } from 'vue-router';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Descriptions,
  DescriptionsItem,
  Drawer,
  Empty,
  Input,
  InputNumber,
  Select,
  Space,
  Tag,
  message,
} from 'ant-design-vue';

import {
  createGpuCredentialApi,
  getOpenGaussMetaApi,
  getOpenGaussTaskApi,
  getGpuCredentialApi,
  installOpenGaussApi,
  listGpuCredentialsApi,
  probeOpenGaussApi,
  testOpenGaussSshApi,
  type OpenGaussTask,
  type OpenGaussVersion,
} from '#/api';
import { useLogStream } from '#/composables/useLogStream';
import { usePolling } from '#/composables/usePolling';

import { confirmDialog } from '../shared/confirm';

defineOptions({ name: 'XibmcDatabase' });
const props = defineProps<{ embedded?: boolean }>();

const versions = ref<OpenGaussVersion[]>([]);
const requirements = ref<Record<string, any>>({});
const credentials = ref<any[]>([]);

const form = ref({
  host: '',
  port: 22,
  username: 'root',
  password: '',
  credentialId: '',
  version: '6.0.2(LTS)',
  hostname: '',
  dbPassword: '',
});

const probe = ref<Record<string, any> | null>(null);
const busy = ref(false);
const installing = ref(false);
const activeTaskId = ref('');
const currentTask = ref<OpenGaussTask | null>(null);
const logCount = ref(0);
const { entries, append, appendMany, clear } = useLogStream({ limit: 2000 });
const router = useRouter();
const probeOpen = ref(false);
const logsOpen = ref(false);

const versionOptions = computed(() =>
  versions.value.map((item) => ({
    label: `${item.label}${item.recommended ? '（推荐）' : ''} - ${item.description}`,
    value: item.value,
  })),
);

const credentialOptions = computed(() => [
  { label: '手动填写 SSH 凭据', value: '' },
  ...credentials.value.map((item) => ({
    label: `${item.name}（${item.username}@${item.host}:${item.port}）`,
    value: item.id,
  })),
]);

function payload() {
  return {
    host: form.value.host,
    port: form.value.port,
    username: form.value.username,
    password: form.value.password,
    credential_id: form.value.credentialId,
  };
}

async function loadMeta() {
  const [metaRes, credentialRes] = await Promise.all([
    getOpenGaussMetaApi(),
    listGpuCredentialsApi(),
  ]);
  versions.value = metaRes.versions ?? [];
  requirements.value = metaRes.requirements ?? {};
  credentials.value = credentialRes.credentials ?? credentialRes.items ?? [];
  if (versions.value.length && !versions.value.some((item) => item.value === form.value.version)) {
    form.value.version = versions.value.find((item) => item.recommended)?.value ?? versions.value[0]!.value;
  }
}

async function applyCredential(id: string) {
  if (!id) return;
  try {
    const res = await getGpuCredentialApi(id);
    const credential = res.credential ?? res;
    form.value.host = credential.host ?? '';
    form.value.port = Number(credential.port ?? 22);
    form.value.username = credential.username ?? 'root';
    form.value.password = credential.password ?? '';
    probe.value = null;
    message.success('已回填 SSH 凭据');
  } catch {
    /* 拦截器已提示 */
  }
}

async function saveCredential() {
  if (!form.value.host) {
    message.warning('请先填写目标主机');
    return;
  }
  await createGpuCredentialApi({
    name: form.value.host,
    host: form.value.host,
    port: form.value.port,
    username: form.value.username,
    password: form.value.password,
    os_family: 'rhel',
  });
  message.success('SSH 凭据已加密保存');
  await loadMeta();
}

async function sshTest() {
  busy.value = true;
  try {
    const res = await testOpenGaussSshApi(payload());
    append({
      source: 'ssh',
      text: res.ok ? `SSH 连接成功：${res.hostname || form.value.host}` : `SSH 连接失败：${res.error || '未知错误'}`,
      level: res.ok ? 'ok' : 'err',
    });
  } finally {
    busy.value = false;
  }
}

async function doProbe() {
  busy.value = true;
  probe.value = null;
  try {
    const res = await probeOpenGaussApi(payload());
    probe.value = res;
    append({
      source: 'probe',
      text: res.supported ? '目标系统满足 openGauss 安装条件' : `探测失败：${res.error || '系统不受支持'}`,
      level: res.supported ? 'ok' : 'err',
    });
  } finally {
    busy.value = false;
  }
}

async function install() {
  if (!form.value.host && !form.value.credentialId) {
    message.warning('请填写目标主机或选择 SSH 凭据');
    return;
  }
  if (!form.value.dbPassword) {
    message.warning('请设置 omm 用户与数据库密码');
    return;
  }
  const ok = await confirmDialog({
    title: `安装 openGauss ${form.value.version}`,
    content: '将在目标主机安装系统依赖、创建 omm 用户并部署数据库。确认目标系统和磁盘后继续。',
    danger: true,
  });
  if (!ok) return;

  clear();
  logCount.value = 0;
  installing.value = true;
  currentTask.value = null;
  try {
    const res = await installOpenGaussApi({
      ...payload(),
      version: form.value.version,
      hostname: form.value.hostname,
      db_password: form.value.dbPassword,
    });
    activeTaskId.value = res.task.id;
    currentTask.value = res.task;
    append({ source: 'task', text: `安装任务已创建：${res.task.id}`, level: 'ok' });
  } catch (error) {
    installing.value = false;
    append({ source: 'task', text: (error as Error).message, level: 'err' });
  }
}

async function pollTask() {
  if (!activeTaskId.value) return;
  const res = await getOpenGaussTaskApi(activeTaskId.value);
  currentTask.value = res.task;
  const newLines = res.logs.slice(logCount.value);
  if (newLines.length) appendMany(newLines, 'install');
  logCount.value = res.logs.length;
  if (!res.running && ['success', 'failed', 'stopped'].includes(res.task.status)) {
    installing.value = false;
    append({
      source: 'task',
      text: res.task.message || (res.task.status === 'success' ? '安装完成' : '安装失败'),
      level: res.task.status === 'success' ? 'ok' : 'err',
    });
    if (res.task.status === 'success') message.success('openGauss 安装完成');
    else message.error(res.task.message || 'openGauss 安装失败');
  }
}

usePolling(pollTask, {
  interval: 2000,
  enabled: computed(() => installing.value && Boolean(activeTaskId.value)),
});

onMounted(async () => {
  await loadMeta();
});
</script>

<template>
  <component
    :is="props.embedded ? 'div' : Page"
    description="基于 GaussInstaller 流程，通过 SSH 在 openEuler 主机上自动安装 openGauss，支持版本选择、系统探测、实时日志与任务记录。"
    title="数据库安装"
  >
    <div class="flex flex-wrap gap-2">
      <Button size="small" @click="probeOpen = true">目标探测</Button>
      <Button size="small" @click="logsOpen = true">安装日志</Button>
      <Button size="small" @click="router.push({ path: '/xibmc/database', query: { tab: 'list' } })">安装列表</Button>
    </div>

    <Alert
      class="mb-4"
      :message="`支持 ${requirements.os || 'openEuler 20.03 / 22.03'}，架构 ${(requirements.arch || ['x86_64', 'aarch64']).join(' / ')}`"
      :description="`建议内存 ≥ ${requirements.memory_mb || 8192} MB、可用磁盘 ≥ ${requirements.disk_gb || 50} GB。安装会创建 omm 用户并写入 /opt/huawei，请确认目标主机无重要数据。`"
      show-icon
      type="warning"
    />

    <div class="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(360px,0.9fr)_minmax(0,1.1fr)]">
      <Card size="small" title="安装配置">
        <div class="flex flex-col gap-3">
          <div class="flex flex-col gap-1">
            <span class="text-xs text-gray-500">SSH 凭据</span>
            <Select
              v-model:value="form.credentialId"
              :options="credentialOptions"
              @change="(value: any) => applyCredential(String(value || ''))"
            />
          </div>

          <div class="grid grid-cols-2 gap-3">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">目标 IP / 主机名</span>
              <Input v-model:value="form.host" placeholder="192.168.10.11" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">SSH 端口</span>
              <InputNumber v-model:value="form.port" :min="1" :max="65535" class="!w-full" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">SSH 用户名</span>
              <Input v-model:value="form.username" placeholder="root" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">SSH 密码</span>
              <Input v-model:value="form.password" placeholder="root 密码" type="password" />
            </div>
          </div>

          <div class="flex flex-col gap-1">
            <span class="text-xs text-gray-500">openGauss 版本</span>
            <Select v-model:value="form.version" :options="versionOptions" />
          </div>

          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">数据库主机名</span>
              <Input v-model:value="form.hostname" placeholder="留空保持当前主机名" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">omm / 数据库密码</span>
              <Input v-model:value="form.dbPassword" placeholder="8-64 位字母数字或 @ . _ -" type="password" />
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <Button :loading="busy" @click="sshTest">SSH 连接测试</Button>
            <Button :loading="busy" @click="doProbe">系统探测</Button>
            <Button size="small" type="link" @click="saveCredential">保存 SSH 凭据</Button>
          </div>

          <Button
            :disabled="installing"
            :loading="installing"
            block
            size="large"
            type="primary"
            @click="install"
          >
            开始安装 openGauss
          </Button>
        </div>
      </Card>

      <div class="flex min-w-0 flex-col gap-4">
        <Drawer v-model:open="probeOpen" title="openGauss 目标探测" width="860px">
          <Card size="small" title="目标探测">
          <Empty v-if="!probe" description="点击「系统探测」检查操作系统、架构、内存和磁盘" />
          <Descriptions v-else bordered :column="2" size="small">
            <DescriptionsItem label="系统">
              {{ probe.os_name || '—' }} {{ probe.os_version || '' }}
            </DescriptionsItem>
            <DescriptionsItem label="架构">{{ probe.arch || '—' }}</DescriptionsItem>
            <DescriptionsItem label="主机名">{{ probe.hostname || '—' }}</DescriptionsItem>
            <DescriptionsItem label="业务 IP">{{ probe.local_ip || '—' }}</DescriptionsItem>
            <DescriptionsItem label="内存">{{ probe.memory_mb ? `${probe.memory_mb} MB` : '—' }}</DescriptionsItem>
            <DescriptionsItem label="磁盘可用">{{ probe.disk_free_gb ? `${probe.disk_free_gb} GB` : '—' }}</DescriptionsItem>
            <DescriptionsItem label="openGauss">
              <Tag :color="probe.opengauss_installed ? 'orange' : 'default'">
                {{ probe.opengauss_installed ? '已检测到' : '未安装' }}
              </Tag>
            </DescriptionsItem>
            <DescriptionsItem label="15400 端口">
              <Tag :color="probe.port_15400_listening ? 'green' : 'default'">
                {{ probe.port_15400_listening ? '监听中' : '未监听' }}
              </Tag>
            </DescriptionsItem>
          </Descriptions>
          </Card>
        </Drawer>

        <Drawer v-model:open="logsOpen" title="openGauss 安装日志" width="960px">
          <Card size="small" title="安装日志">
          <template #extra>
            <Space :size="4">
              <Tag v-if="currentTask" :color="installing ? 'processing' : currentTask.status === 'success' ? 'success' : 'error'">
                {{ currentTask.message || currentTask.status }}
              </Tag>
              <Button size="small" type="text" @click="clear">清空</Button>
            </Space>
          </template>
          <div class="h-[420px] overflow-auto rounded-md bg-[#18181b] p-3 font-mono text-xs leading-5 text-[#d4d4d4]">
            <div v-for="entry in entries" :key="entry.id">
              <span class="text-[#6a9955]">{{ entry.time }}</span>
              <span class="text-[#569cd6]"> [{{ entry.source }}]</span>
              <span :class="entry.level === 'err' ? 'text-[#f48771]' : entry.level === 'ok' ? 'text-[#4ec9b0]' : ''">
                {{ entry.text }}
              </span>
            </div>
            <div v-if="!entries.length" class="text-gray-500">暂无日志</div>
          </div>
          </Card>
        </Drawer>
      </div>
    </div>

  </component>
</template>
