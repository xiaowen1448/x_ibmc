<script setup lang="ts">
import { computed, ref } from 'vue';

import {
  Alert,
  Button,
  Form as AForm,
  FormItem,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Switch,
  message,
} from 'ant-design-vue';

import {
  listLocalNicsApi,
  scanDiscoveryBatchApi,
  type DiscoveredHost,
} from '#/api';

defineOptions({ name: 'XibmcScanModal' });

const open = defineModel<boolean>('open', { default: false });
const emit = defineEmits<{ scanned: [hosts: DiscoveredHost[]] }>();

interface Nic {
  name: string;
  ip: string;
  cidr: string;
  virtual: boolean;
}

/** 一行扫描目标：网卡快捷填充 / CIDR / IP 范围，任选其一 */
interface Target {
  key: number;
  mode: 'cidr' | 'range';
  cidr: string;
  start: string;
  end: string;
}

const nics = ref<Nic[]>([]);
const scanning = ref(false);
const targets = ref<Target[]>([]);
const deep = ref(true);
const collectInventory = ref(false);
const timeout = ref(1.0);

let seq = 0;

function addTarget() {
  seq += 1;
  targets.value.push({ key: seq, mode: 'cidr', cidr: '', start: '', end: '' });
}

function removeTarget(key: number) {
  targets.value = targets.value.filter((t) => t.key !== key);
  if (!targets.value.length) addTarget();
}

/** 点左侧网卡：把它的网段填进最近一行空目标，没有空行就新起一行 */
function applyNic(nic: Nic) {
  const blank = targets.value.find((t) => !t.cidr && !t.start);
  if (blank) {
    blank.mode = 'cidr';
    blank.cidr = nic.cidr;
    return;
  }
  seq += 1;
  targets.value.push({ key: seq, mode: 'cidr', cidr: nic.cidr, start: '', end: '' });
}

const nicOptions = computed(() =>
  nics.value
    .filter((n) => !n.virtual)
    .map((n) => ({ label: `${n.name} · ${n.ip} · ${n.cidr}`, value: n.name })),
);

function onNicChange(name: any) {
  const nic = nics.value.find((n) => n.name === name);
  if (nic) applyNic(nic);
}

const targetCount = computed(
  () =>
    targets.value.filter((t) => (t.mode === 'cidr' ? t.cidr : t.start && t.end)).length,
);

const MODE_OPTIONS = [
  { label: 'CIDR 网段', value: 'cidr' },
  { label: 'IP 范围', value: 'range' },
];

async function loadMeta() {
  try {
    const res = await listLocalNicsApi();
    nics.value = (res.nics ?? []).filter((n) => !n.virtual);
  } catch {
    /* 忽略：退化为手工输入 */
  }
}

function onSubmit() {
  void doScan();
}

async function doScan() {
  const payload = targets.value
    .filter((t) => (t.mode === 'cidr' ? t.cidr.trim() : t.start.trim() && t.end.trim()))
    .map((t) =>
      t.mode === 'cidr'
        ? { mode: 'cidr', cidr: t.cidr.trim() }
        : { mode: 'range', start: t.start.trim(), end: t.end.trim() },
    );
  if (!payload.length) {
    message.warning('请至少填写一个网段或 IP 范围');
    return;
  }
  scanning.value = true;
  try {
    const res = await scanDiscoveryBatchApi({
      targets: payload,
      timeout: timeout.value,
      deep: deep.value,
      collect_inventory: collectInventory.value,
    } as any);
    const hosts: DiscoveredHost[] = res?.hosts ?? [];
    if (!hosts.length) {
      message.warning('未发现可确认的 iBMC 设备');
      return;
    }
    const logged = hosts.filter((h: any) => h.login_ok).length;
    message.success(
      `扫描完成：发现 ${hosts.length} 台，${logged} 台已登录，耗时 ${res?.elapsed_seconds ?? 0} 秒`,
    );
    emit('scanned', hosts);
    open.value = false;
  } catch (error: any) {
    message.error(error?.message ?? '扫描失败');
  } finally {
    scanning.value = false;
  }
}

loadMeta();
addTarget();
</script>

<template>
  <Modal
    v-model:open="open"
    :footer="null"
    :confirm-loading="scanning"
    destroy-on-close
    title="iBMC 批量扫描"
    width="860px"
    @cancel="open = false"
  >
    <Alert
      class="mb-3"
      message="按接口文档自动识别各厂商 iBMC（浪潮 / 超聚变 / 华为 / 通用 Redfish）；命中后用「默认密码」页的厂商默认凭据自动登录匹配，并抓取电源/健康状态与机型配置摘要。密码一律不留存在前端。"
      type="info"
      show-icon
    />

    <div class="mb-3">
      <div class="mb-2 text-sm font-medium">扫描目标（可多个网段 / IP 范围一起扫）</div>
      <AForm layout="vertical">
        <div v-for="(t, index) in targets" :key="t.key" class="mb-2">
          <Space align="start" wrap>
            <FormItem label="方式" class="!mb-0">
              <Select v-model:value="t.mode" :options="MODE_OPTIONS" class="!w-28" size="small" />
            </FormItem>
            <FormItem v-if="t.mode === 'cidr'" label="网段 / 单个 IP" class="!mb-0">
              <Input
                v-model:value="t.cidr"
                class="!w-56"
                placeholder="192.168.10.0/24 或 https://192.168.10.44/"
                size="small"
              />
            </FormItem>
            <template v-else>
              <FormItem label="起始 IP" class="!mb-0">
                <Input v-model:value="t.start" class="!w-40" placeholder="192.168.10.1" size="small" />
              </FormItem>
              <FormItem label="结束 IP" class="!mb-0">
                <Input v-model:value="t.end" class="!w-40" placeholder="192.168.10.60" size="small" />
              </FormItem>
            </template>
            <Button
              danger
              size="small"
              type="link"
              :disabled="targets.length === 1"
              @click="removeTarget(t.key)"
            >
              删除
            </Button>
            <span v-if="index === 0" class="text-xs text-gray-400">
              可直接粘贴 BMC 网址或单个 IP（https://192.168.10.44/）；单个目标不超过 4096 台，合计也不超过
            </span>
          </Space>
        </div>
      </AForm>
      <Button size="small" @click="addTarget">＋ 添加目标</Button>
    </div>

    <div class="mb-3 flex flex-wrap items-end gap-6">
      <FormItem class="!mb-0" label="本机网卡（点一下自动填网段）">
        <Select
          :options="nicOptions"
          class="!w-72"
          placeholder="选择网卡"
          size="small"
          @change="onNicChange"
        />
      </FormItem>
      <FormItem class="!mb-0" label="TCP 探测超时（秒）">
        <InputNumber v-model:value="timeout" :max="10" :min="0.2" :step="0.5" class="!w-28" size="small" />
      </FormItem>
      <FormItem class="!mb-0" label="深度探测">
        <Space direction="vertical" :size="2">
          <Switch v-model:checked="deep" size="small" />
          <span class="text-xs text-gray-400">自动登录 + 抓状态与配置摘要</span>
        </Space>
      </FormItem>
      <FormItem class="!mb-0" label="完整硬件采集">
        <Space direction="vertical" :size="2">
          <Switch v-model:checked="collectInventory" :disabled="!deep" size="small" />
          <span class="text-xs text-gray-400">默认关闭，仅采状态与型号</span>
        </Space>
      </FormItem>
    </div>

    <div class="flex items-center gap-3 border-t pt-3">
      <Button :loading="scanning" type="primary" @click="onSubmit">
        开始扫描（{{ targetCount }} 个目标）
      </Button>
      <Button :disabled="scanning" @click="open = false">取消</Button>
      <span class="text-xs text-gray-400">
        只返回 Redfish 指纹确认的设备；地址探测与设备采集分开并发，慢设备不会阻塞后续扫描
      </span>
    </div>
  </Modal>
</template>
