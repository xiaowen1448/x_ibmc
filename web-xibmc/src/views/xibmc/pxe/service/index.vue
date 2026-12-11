<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Input,
  InputNumber,
  Select,
  Space,
  Tag,
  message,
} from 'ant-design-vue';

import {
  getPxeLocalConfigApi,
  getPxeLocalStatusApi,
  listLocalNicsApi,
  restartPxeLocalApi,
  savePxeLocalConfigApi,
  startPxeLocalApi,
  stopPxeLocalApi,
} from '#/api';
import type { NicItem } from '#/api';

import BootFilesCard from './boot-files-card.vue';
import IsoCatalogCard from './iso-catalog-card.vue';

defineOptions({ name: 'XibmcPxeService' });

interface Status {
  running?: boolean;
  dhcp_running?: boolean;
  tftp_running?: boolean;
  boot_files_ready?: boolean;
  http_menu?: boolean;
  [k: string]: any;
}

const status = ref<Status | null>(null);
const loading = ref(false);
const acting = ref(false);
const nics = ref<NicItem[]>([]);
/** 加载配置期间不触发网卡联动，避免把已保存的值覆盖成推导值 */
let suppressNicSync = false;

const form = ref({
  mode: 'proxy',
  nic_ip: '',
  tftp_port: 69,
  dhcp_port: 4011,
  pool_start: '',
  pool_end: '',
  subnet_mask: '',
  router: '',
  dns: '',
  lease_seconds: 43200,
});
const saving = ref(false);

async function loadStatus() {
  loading.value = true;
  try {
    status.value = await getPxeLocalStatusApi();
  } catch {
    status.value = null;
  } finally {
    loading.value = false;
  }
}

async function loadConfig() {
  suppressNicSync = true;
  try {
    const cfg = await getPxeLocalConfigApi();
    form.value = {
      mode: cfg.mode ?? 'proxy',
      nic_ip: cfg.nic_ip ?? '',
      tftp_port: Number(cfg.tftp_port ?? 69),
      dhcp_port: Number(cfg.dhcp_port ?? 4011),
      pool_start: cfg.pool_start ?? '',
      pool_end: cfg.pool_end ?? '',
      subnet_mask: cfg.subnet_mask ?? '',
      router: cfg.router ?? '',
      dns: Array.isArray(cfg.dns_servers)
        ? cfg.dns_servers.join(',')
        : (cfg.dns_servers ?? ''),
      lease_seconds: Number(cfg.lease_seconds ?? 43200),
    };
  } catch {
    /* 拦截器已提示 */
  } finally {
    suppressNicSync = false;
    // 首次使用（没保存过地址池/网关）时按当前网卡推导一遍，
    // 免得使用者面对几个空输入框不知道该填什么
    if (!form.value.pool_start || !form.value.router) {
      applyNicDefaults(form.value.nic_ip);
    }
  }
}

async function loadNics() {
  try {
    const res = await listLocalNicsApi();
    nics.value = res.nics ?? [];
  } catch {
    /* 忽略 */
  }
}

/** 该网段的推测网关（探测不到时按 .1 猜，绝大多数路由器占这个位） */
function guessedGateway(nic: NicItem): string {
  const cidr = String(nic.cidr ?? '');
  const parts = cidr.split('/')[0]?.split('.') ?? [];
  if (parts.length !== 4) return '';
  return `${parts.slice(0, 3).join('.')}.1`;
}

/**
 * 监听网卡变化 → 掩码 / 地址池 / 网关 / DHCP 端口跟着这个网段走。
 *
 * 换网卡就是换网段，这四个字段不同步的话服务能起来、客户端却拿不到
 * 地址或网关。推导值仍可手改，这里只填"这个网段的合理默认值"。
 */
function applyNicDefaults(ip: string) {
  if (suppressNicSync || !ip) return;
  const nic = nics.value.find((n) => n.ip === ip);
  if (!nic) return;
  if (nic.netmask) form.value.subnet_mask = nic.netmask;
  if (nic.pool_start) form.value.pool_start = nic.pool_start;
  if (nic.pool_end) form.value.pool_end = nic.pool_end;
  const fallback = guessedGateway(nic);
  form.value.router = nic.gateway || fallback || form.value.router;
  // DHCP 端口随工作模式走：proxy 固定 4011，完整 DHCP 用 67
  form.value.dhcp_port = form.value.mode === 'proxy' ? 4011 : 67;
  nicHint.value = nic.gateway
    ? `已按 ${nic.name}（${nic.ip}，${nic.cidr}）推导掩码 / 地址池 / 网关`
    : `已按 ${nic.name}（${nic.ip}，${nic.cidr}）推导掩码 / 地址池；网关未探测到，暂按 ${fallback} 推测，请确认`;
}

const nicHint = ref('');

/**
 * 只由用户操作下拉触发（Select 的 change 事件），不用 model 的 watch：
 * watch 是异步触发的，加载配置时赋值也会迟到一步把已保存的值覆盖成推导值。
 */
function onNicChange(value: unknown) {
  applyNicDefaults(String(value ?? ''));
}

watch(
  () => form.value.mode,
  (mode) => {
    form.value.dhcp_port = mode === 'proxy' ? 4011 : 67;
  },
);

async function act(fn: () => Promise<any>, label: string) {
  acting.value = true;
  try {
    const result = await fn();
    message.success(result?.message ?? `${label}成功`);
    // NFS 是 PXE 客户机的根文件系统：重启/停止会切断正在装机的机器，
    // 服务端检测到活跃挂载时会带回 warning，必须显式告知
    if (result?.warning) {
      message.warning(result.warning);
    }
    await loadStatus();
  } catch {
    /* 拦截器已提示 */
  } finally {
    acting.value = false;
  }
}

async function save() {
  saving.value = true;
  try {
    const payload: Record<string, any> = {
      mode: form.value.mode,
      nic_ip: form.value.nic_ip,
      tftp_port: form.value.tftp_port,
      dhcp_port: form.value.dhcp_port,
      pool_start: form.value.pool_start,
      pool_end: form.value.pool_end,
      subnet_mask: form.value.subnet_mask,
      router: form.value.router,
      lease_seconds: form.value.lease_seconds,
      dns_servers: form.value.dns
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    };
    const result = await savePxeLocalConfigApi(payload);
    message.success(result?.message ?? '配置已保存');
    if (result?.needs_restart) message.warning('部分配置需要重启服务后生效');
    await loadConfig();
    await loadStatus();
  } finally {
    saving.value = false;
  }
}

const badges = [
  { key: 'dhcp', label: 'DHCP / ProxyDHCP' },
  { key: 'tftp', label: 'TFTP 引导文件服务' },
  { key: 'boot', label: '引导文件就绪' },
  { key: 'http', label: 'HTTP 菜单分发' },
];

function badgeOn(key: string): boolean {
  const s = status.value ?? {};
  switch (key) {
    case 'dhcp':
      return Boolean(s.dhcp?.running ?? s.dhcp_running ?? s.running);
    case 'tftp':
      return Boolean(s.tftp?.running ?? s.tftp_running ?? s.running);
    case 'boot': {
      const missing = s.missing_required ?? [];
      const files = s.boot_files ?? [];
      return Boolean(files.length) && !missing.length;
    }
    case 'http':
      return Boolean(s.http_menu ?? s.menu_url);
    default:
      return false;
  }
}

onMounted(async () => {
  // 网卡先加载：loadConfig 里的首次推导要按网卡信息填默认值
  await Promise.all([loadStatus(), loadNics()]);
  await loadConfig();
});
</script>

<template>
  <Page
    description="本机自包含 PXE 服务：DHCP/ProxyDHCP + TFTP + HTTP 菜单分发。切换为 Go 引擎后，网络层由 netboot 二进制承担，配置与状态仍在此页维护。"
    title="PXE 服务"
  >
    <Card class="mb-4" size="small" title="本机 PXE 服务">
      <template #extra>
        <Space>
          <Button :loading="loading" @click="loadStatus">刷新状态</Button>
          <Button
            :disabled="status?.running"
            :loading="acting"
            type="primary"
            @click="act(startPxeLocalApi, '启动')"
          >
            启动服务
          </Button>
          <Button
            :disabled="!status?.running"
            :loading="acting"
            @click="act(restartPxeLocalApi, '重启')"
          >
            重启
          </Button>
          <Button
            :disabled="!status?.running"
            :loading="acting"
            danger
            @click="act(stopPxeLocalApi, '停止')"
          >
            停止服务
          </Button>
        </Space>
      </template>

      <div class="mb-3 flex flex-wrap items-center gap-2">
        <Tag :color="status?.running ? 'green' : 'default'">
          {{ status?.running ? '运行中' : '已停止' }}
        </Tag>
        <Tag v-for="b in badges" :key="b.key" :color="badgeOn(b.key) ? 'green' : 'default'">
          {{ b.label }}：{{ badgeOn(b.key) ? '就绪' : '未就绪' }}
        </Tag>
        <span v-if="status?.menu_url" class="text-xs text-gray-500">
          菜单地址：{{ status.menu_url }}
        </span>
      </div>

      <Alert
        v-if="status && (status.dhcp?.error || status.tftp?.error || (status.missing_required ?? []).length)"
        class="mb-3"
        type="error"
        show-icon
      >
        <template #message>
          <div class="flex flex-col gap-1">
            <span v-if="status.dhcp?.error">DHCP：{{ status.dhcp.error }}</span>
            <span v-if="status.tftp?.error">TFTP：{{ status.tftp.error }}</span>
            <span v-if="(status.missing_required ?? []).length">
              缺少必需引导文件：{{ (status.missing_required ?? []).join('、') }}
            </span>
          </div>
        </template>
      </Alert>
    </Card>

    <Card class="mb-4" size="small" title="服务配置">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">工作模式</span>
          <Select
            v-model:value="form.mode"
            :options="[
              { label: 'proxy（ProxyDHCP，不干扰现有 DHCP）', value: 'proxy' },
              { label: 'dhcp（完整 DHCP）', value: 'dhcp' },
            ]"
          />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">监听网卡 IP</span>
          <Select
            v-model:value="form.nic_ip"
            :options="nics.map((n) => ({
              label: `${n.name} · ${n.ip}${n.virtual ? '（虚拟）' : ''} · ${n.cidr}`,
              value: n.ip,
            }))"
            show-search
            @change="onNicChange"
          />
          <span class="text-xs text-gray-400">
            切换网卡会自动带出该网段的子网掩码 / 地址池 / 网关
          </span>
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">TFTP 端口</span>
          <InputNumber v-model:value="form.tftp_port" :max="65535" :min="1" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">DHCP 端口</span>
          <InputNumber
            v-model:value="form.dhcp_port"
            :disabled="form.mode === 'proxy'"
            :max="65535"
            :min="1"
            class="!w-full"
          />
          <span v-if="form.mode === 'proxy'" class="text-xs text-gray-400">
            proxy 模式固定 4011
          </span>
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">地址池起始</span>
          <Input v-model:value="form.pool_start" placeholder="192.168.10.200" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">地址池结束</span>
          <Input v-model:value="form.pool_end" placeholder="192.168.10.250" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">子网掩码</span>
          <Input v-model:value="form.subnet_mask" placeholder="255.255.255.0" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">网关</span>
          <Input v-model:value="form.router" placeholder="192.168.10.1" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">DNS（逗号分隔）</span>
          <Input v-model:value="form.dns" placeholder="8.8.8.8,8.8.4.4" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">租约时长（秒）</span>
          <InputNumber
            v-model:value="form.lease_seconds"
            :min="60"
            :step="3600"
            class="!w-full"
          />
        </div>
      </div>
      <div class="mt-4">
        <Space>
          <Button :loading="saving" type="primary" @click="save">保存配置</Button>
          <Button :loading="loading" @click="loadConfig">重新加载</Button>
        </Space>
      </div>
      <Alert
        v-if="nicHint"
        class="mt-3"
        :message="nicHint"
        type="info"
        show-icon
      />
      <Alert
        class="mt-3"
        message="修改监听网卡 / 端口 / 地址池后需要重启服务才会生效。"
        type="warning"
        show-icon
      />
    </Card>

    <BootFilesCard class="mb-4" />
    <IsoCatalogCard class="mb-4" />
  </Page>
</template>
