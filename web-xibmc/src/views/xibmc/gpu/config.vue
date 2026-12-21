<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { useRoute, useRouter } from 'vue-router';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Checkbox,
  Descriptions,
  DescriptionsItem,
  Drawer,
  Empty,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Space,
  Tag,
  message,
} from 'ant-design-vue';

import { usePolling } from '#/composables/usePolling';
import { useLogStream } from '#/composables/useLogStream';

import { confirmDialog } from '../shared/confirm';

import {
  createGpuCredentialApi,
  deleteGpuCredentialApi,
  getGpuCredentialApi,
  getGpuStatusApi,
  gpuInstallApi,
  gpuProbeApi,
  gpuRunStepApi,
  gpuSshTestApi,
  listGpuCredentialsApi,
  listGpuDriversApi,
  listGpuStepsApi,
  type GpuOsFamily,
} from '#/api';

defineOptions({ name: 'XibmcGpu' });
const props = defineProps<{ embedded?: boolean }>();

const steps = ref<{ key: string; label: string }[]>([]);
const osFamilies = ref<{ value: string; label: string }[]>([]);
const drivers = ref<{ name: string; size_mb: number }[]>([]);
const driverDir = ref('');

const host = ref({
  host: '',
  port: 22,
  username: 'root',
  password: '',
  os_family: 'auto' as GpuOsFamily,
});
const driverPath = ref('');
const savePassword = ref(false);
const credAlias = ref('');
const credentials = ref<any[]>([]);
const credId = ref('');

const probe = ref<Record<string, any> | null>(null);
const busy = ref(false);
const installing = ref(false);
const skipped = ref<string[]>([]);

const { entries, append, clear } = useLogStream();
const route = useRoute();
const router = useRouter();
const probeOpen = ref(false);
const logsOpen = ref(false);

const osFamilyOptions = computed(() => [
  { label: 'auto（自动探测）', value: 'auto' },
  ...osFamilies.value.map((f) => ({ label: f.label, value: f.value })),
]);

const driverOptions = computed(() => [
  ...drivers.value.map((d) => ({ label: `${d.name}（${d.size_mb} MB）`, value: `${driverDir.value}/${d.name}` })),
]);

function payload(extra: Record<string, any> = {}): Record<string, any> {
  return {
    host: host.value.host,
    port: host.value.port,
    username: host.value.username,
    password: host.value.password,
    os_family: host.value.os_family,
    ...extra,
  };
}

function logResult(title: string, res: any) {
  append({ source: 'gpu', text: `${title} ${res?.ok ? '✅' : '❌'}`, level: res?.ok ? 'ok' : 'err' });
  for (const line of res?.logs ?? []) {
    append({ source: 'gpu', text: String(line), level: res?.ok ? 'info' : 'err' });
  }
  if (res?.output) {
    append({ source: 'gpu', text: '输出', level: 'info', detail: res.output });
  }
  if (res?.error) {
    append({ source: 'gpu', text: `错误：${res.error}`, level: 'err' });
  }
}

async function loadMeta() {
  try {
    const [stepRes, driverRes, creds] = await Promise.all([
      listGpuStepsApi(),
      listGpuDriversApi(),
      listGpuCredentialsApi(),
    ]);
    steps.value = stepRes.steps ?? [];
    osFamilies.value = stepRes.os_families ?? [];
    drivers.value = driverRes.drivers ?? [];
    driverDir.value = driverRes.dir ?? '';
    credentials.value = creds.credentials ?? creds.items ?? [];
  } catch {
    /* 拦截器已提示 */
  }
}

async function sshTest() {
  if (!host.value.host) {
    message.warning('请先填写目标主机 IP');
    return;
  }
  busy.value = true;
  try {
    const res = await gpuSshTestApi(payload());
    logResult('SSH 连接测试', res);
  } finally {
    busy.value = false;
  }
}

async function doProbe() {
  if (!host.value.host) {
    message.warning('请先填写目标主机 IP');
    return;
  }
  busy.value = true;
  probe.value = null;
  try {
    const res = await gpuProbeApi(payload());
    logResult('系统探测', res);
    if (res?.info) {
      probe.value = res.info;
      if (res.os_family && res.os_family !== 'auto') {
        host.value.os_family = res.os_family as GpuOsFamily;
      }
    }
  } finally {
    busy.value = false;
  }
}

async function runStep(step: string) {
  if (!host.value.host) {
    message.warning('请先填写目标主机 IP');
    return;
  }
  busy.value = true;
  try {
    const res = await gpuRunStepApi(payload({ step, driver_path: driverPath.value || undefined }));
    logResult(`执行步骤 ${step}`, res);
  } finally {
    busy.value = false;
  }
}

async function install() {
  if (!host.value.host) {
    message.warning('请先填写目标主机 IP');
    return;
  }
  const ok = await confirmDialog({
    title: '一键安装 NVIDIA 驱动',
    content: '将在目标主机上安装内核模块并重启依赖服务，确认继续？',
    danger: true,
  });
  if (!ok) return;
  installing.value = true;
  clear();
  try {
    const res = await gpuInstallApi(
      payload({ driver_path: driverPath.value || undefined, skip: skipped.value }),
    );
    append({ source: 'gpu', text: res?.message ?? '安装已启动', level: res?.ok ? 'ok' : 'err' });
    if (savePassword.value && credAlias.value) {
      await createGpuCredentialApi({
        name: credAlias.value,
        host: host.value.host,
        port: host.value.port,
        username: host.value.username,
        password: host.value.password,
        os_family: host.value.os_family,
      });
      message.success('凭据已保存');
      await loadMeta();
    }
  } finally {
    installing.value = false;
  }
}

async function stopInstall() {
  try {
    await gpuRunStepApi(payload({ step: '__stop__' }));
    message.success('已请求停止');
  } catch {
    /* 后端没有专门的停止端点，忽略 */
  }
}

async function saveCredential() {
  if (!credAlias.value || !host.value.host) {
    message.warning('请填写凭据别名与目标主机');
    return;
  }
  await createGpuCredentialApi({
    name: credAlias.value,
    host: host.value.host,
    port: host.value.port,
    username: host.value.username,
    password: host.value.password,
    os_family: host.value.os_family,
  });
  message.success('凭据已保存');
  await loadMeta();
}

async function applyCredential(id: string) {
  try {
    const res = await getGpuCredentialApi(id);
    const cred = res.credential ?? res;
    host.value = {
      host: cred.host ?? '',
      port: Number(cred.port ?? 22),
      username: cred.username ?? 'root',
      password: cred.password ?? '',
      os_family: (cred.os_family ?? 'auto') as GpuOsFamily,
    };
    message.success('已回填表单');
  } catch {
    /* 拦截器已提示 */
  }
}

async function removeCredential(id: string) {
  const ok = await confirmDialog({
    title: '删除凭据',
    content: '确认删除该 SSH 凭据？',
    danger: true,
  });
  if (!ok) return;
  await deleteGpuCredentialApi(id);
  message.success('已删除');
  await loadMeta();
}

const PROBE_FIELDS: [string, string][] = [
  ['os_family', 'OS 家族'],
  ['package_manager', '包管理器'],
  ['kernel', '内核版本'],
  ['arch', '架构'],
  ['gpu_detected', 'GPU 检测'],
  ['gpu_info', 'GPU 信息'],
  ['nouveau_loaded', 'nouveau 已加载'],
  ['nvidia_loaded', 'nvidia 模块已加载'],
  ['nvidia_smi', 'nvidia-smi'],
  ['current_driver', '当前驱动'],
  ['gcc', 'gcc'],
  ['make', 'make'],
  ['dkms', 'dkms'],
  ['default_target', '默认启动目标'],
  ['root_disk', '根分区磁盘'],
];

// 旧版：一键安装启动后 2s 轮询 /gpu/status
usePolling(
  async () => {
    const res = await getGpuStatusApi();
    if (res?.finished) {
      installing.value = false;
      for (const line of res.logs ?? []) {
        append({ source: 'gpu', text: String(line), level: 'info' });
      }
      append({ source: 'gpu', text: '安装结束', level: 'ok', detail: res.results });
    } else {
      for (const line of res.logs ?? []) {
        append({ source: 'gpu', text: String(line), level: 'info' });
      }
    }
  },
  { interval: 2000, enabled: computed(() => installing.value) },
);

onMounted(async () => {
  await loadMeta();
  if (route.query.credential) await applyCredential(String(route.query.credential));
});
</script>

<template>
  <component
    :is="props.embedded ? 'div' : Page"
    description="通过 SSH 在 Linux 主机上探测系统与 GPU，并分步/一键安装 NVIDIA 驱动。破坏性步骤会明确标注。"
    title="GPU 驱动"
  >
    <div class="mb-3 flex flex-wrap gap-2">
      <Button size="small" @click="probeOpen = true">探测结果</Button>
      <Button size="small" @click="logsOpen = true">执行日志</Button>
      <Button size="small" @click="router.push({ path: '/xibmc/gpu', query: { tab: 'domestic', view: 'list' } })">配置列表</Button>
    </div>
    <div class="grid grid-cols-1 gap-4 xl:grid-cols-[1fr_1.2fr]">
      <div class="flex flex-col gap-4">
        <!-- 目标主机 -->
        <Card size="small" title="目标主机">
          <div class="grid grid-cols-2 gap-3">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">IP 地址</span>
              <Input v-model:value="host.host" placeholder="192.168.10.11" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">SSH 端口</span>
              <InputNumber v-model:value="host.port" :min="1" :max="65535" class="!w-full" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">用户名</span>
              <Input v-model:value="host.username" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">密码</span>
              <Input v-model:value="host.password" type="password" />
            </div>
            <div class="col-span-2 flex flex-col gap-1">
              <span class="text-xs text-gray-500">系统家族</span>
              <Select v-model:value="host.os_family" :options="osFamilyOptions" />
            </div>
          </div>

          <div class="mt-3 flex flex-wrap items-center gap-2">
            <Select
              v-model:value="credId"
              :options="[
                { label: '（选择已存凭据）', value: '' },
                ...credentials.map((c) => ({ label: `${c.name}（${c.host}）`, value: c.id })),
              ]"
              class="!w-64"
              @change="(v: any) => v && applyCredential(String(v))"
            />
            <Popconfirm
              title="确认删除该凭据？"
              @confirm="credId && removeCredential(credId)"
            >
              <Button :disabled="!credId" danger size="small">删除</Button>
            </Popconfirm>
          </div>

          <div class="mt-3 flex flex-wrap items-center gap-2">
            <Button :loading="busy" @click="sshTest">SSH 连接测试</Button>
            <Button :loading="busy" type="primary" @click="doProbe">系统探测</Button>
          </div>
          <div class="mt-3 flex flex-wrap items-center gap-2 border-t pt-3">
            <Checkbox v-model:checked="savePassword">保存密码（加密存储）</Checkbox>
            <Input v-model:value="credAlias" class="!w-40" placeholder="凭据别名" size="small" />
            <Button size="small" @click="saveCredential">保存凭据</Button>
          </div>
        </Card>

        <!-- 探测结果 -->
        <Drawer v-model:open="probeOpen" title="系统探测结果" width="860px">
          <Card size="small" title="探测结果">
          <Empty v-if="!probe" description="点击「系统探测」后展示" />
          <Descriptions v-else bordered :column="2" size="small">
            <DescriptionsItem v-for="[key, label] in PROBE_FIELDS" :key="key" :label="label">
              <template v-if="probe[key] === undefined || probe[key] === null || probe[key] === ''">
                —
              </template>
              <template v-else-if="typeof probe[key] === 'boolean'">
                <Tag :color="probe[key] ? 'green' : 'default'">
                  {{ probe[key] ? '是' : '否' }}
                </Tag>
              </template>
              <template v-else-if="typeof probe[key] === 'object'">
                {{ JSON.stringify(probe[key]) }}
              </template>
              <template v-else>{{ probe[key] }}</template>
            </DescriptionsItem>
          </Descriptions>
          </Card>
        </Drawer>
      </div>

      <div class="flex flex-col gap-4">
        <!-- 驱动文件 -->
        <Card size="small" title="驱动文件">
          <div class="flex flex-col gap-3">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">驱动目录：{{ driverDir || '—' }}</span>
              <Select
                v-model:value="driverPath"
                :options="[{ label: '（使用默认驱动）', value: '' }, ...driverOptions]"
                show-search
              />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">或手动输入驱动路径</span>
              <Input v-model:value="driverPath" placeholder="/data/gpu_drivers/NVIDIA-Linux-x86_64-xxx.run" />
            </div>
            <div>
              <Button size="small" @click="loadMeta">刷新列表</Button>
            </div>
          </div>
        </Card>

        <!-- 安装步骤 -->
        <Card size="small" title="安装步骤">
          <template #extra>
            <Space>
              <Button :loading="busy" type="primary" @click="install">一键安装</Button>
              <Button :disabled="!installing" danger @click="stopInstall">停止</Button>
            </Space>
          </template>
          <Alert
            class="mb-3"
            message="安装会卸载 nouveau、编译并加载内核模块，执行后需要重启才能完全生效。"
            type="warning"
            show-icon
          />
          <div class="flex flex-wrap gap-2">
            <span v-for="s in steps" :key="s.key" class="flex items-center gap-1">
              <Button :disabled="busy || installing" size="small" @click="runStep(s.key)">
                {{ s.label }}
              </Button>
              <Checkbox
                :checked="skipped.includes(s.key)"
                @change="(e) => {
                  const on = (e.target as HTMLInputElement).checked;
                  skipped = on ? [...skipped, s.key] : skipped.filter((k) => k !== s.key);
                }"
              />
              <span class="text-xs text-gray-400">跳过</span>
            </span>
          </div>
          <div v-if="!steps.length" class="py-4">
            <Empty description="暂无步骤定义" />
          </div>
        </Card>

        <!-- 执行日志 -->
        <Drawer v-model:open="logsOpen" title="GPU 驱动执行日志" width="960px">
          <Card size="small" title="执行日志">
          <template #extra>
            <Button size="small" @click="clear">清空</Button>
          </template>
          <div
            class="max-h-96 overflow-auto rounded-md bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"
          >
            <div v-for="line in entries" :key="line.id">
              <span class="text-[#6a9955]">{{ line.time }}</span>
              <span
                :class="
                  line.level === 'err'
                    ? 'text-[#f48771]'
                    : line.level === 'ok'
                      ? 'text-[#4ec9b0]'
                      : ''
                "
              >
                {{ line.text }}
              </span>
              <pre v-if="line.detail" class="text-[#9cdcfe]">{{ line.detail }}</pre>
            </div>
            <div v-if="!entries.length" class="text-gray-500">暂无日志</div>
          </div>
          </Card>
        </Drawer>
      </div>
    </div>
  </component>
</template>
