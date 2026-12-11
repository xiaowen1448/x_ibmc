<script setup lang="ts">
import { computed, ref } from 'vue';

import {
  Alert,
  Button,
  Card,
  Descriptions,
  DescriptionsItem,
  Empty,
  Image,
  Input,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import { useLogStream } from '#/composables/useLogStream';
import { downloadFile } from '#/api/download';

import {
  createBmcApi,
  getCredentialsApi,
  listImagesApi,
  testBiosApi,
  testBootApi,
  testBootOrderApi,
  testBootOrderSetApi,
  testConnectApi,
  testConsoleApi,
  testFirmwareApi,
  testHardwareApi,
  testInventoryApi,
  testMountIsoApi,
  testPowerApi,
  testScreenshotApi,
  testStorageApi,
  testUnmountIsoApi,
  type CredentialItem,
  type DiscoveredHost,
} from '#/api';

import HardwareInfoTabs from './hardware-info-tabs.vue';

defineOptions({
  name: 'XibmcScanResultPanel',
});

const props = defineProps<{ hosts: DiscoveredHost[] }>();
const emit = defineEmits<{
  imported: [];
  cleared: [];
}>();

const { entries, append, clear } = useLogStream();

const credentials = ref<CredentialItem[]>([]);
const images = ref<string[]>([]);
const busy = ref(false);
const screenshot = ref('');
const detail = ref<DiscoveredHost | null>(null);
const hardware = ref<Record<string, any> | null>(null);
const hardwareLoading = ref(false);
const hardwareError = ref('');
const isoName = ref('');
const isoUrl = ref('');

/** 当前操作目标：就是第二窗口（详情弹窗）里那台——功能按钮已全部集中到弹窗。 */
const target = computed<DiscoveredHost | null>(() => detail.value ?? null);

const VENDOR_LABELS: Record<string, string> = {
  huawei: '华为',
  inspur: '浪潮',
  xfusion: '超聚变',
  generic: '通用/未知',
  mock: 'Mock',
};

function vendorLabel(v: string): string {
  return (
    credentials.value.find((c) => c.vendor === v)?.label ?? VENDOR_LABELS[v] ?? v
  );
}

function powerText(h: DiscoveredHost): string {
  return h.status?.power_state || '—';
}

function healthText(h: DiscoveredHost): string {
  const sensors = h.status?.sensors;
  if (!sensors) return h.status?.health || '—';
  return sensors.abnormal ? `异常 ${sensors.abnormal}/${sensors.total}` : '正常';
}

function healthColor(h: DiscoveredHost): string {
  const sensors = h.status?.sensors;
  if (sensors) return sensors.abnormal ? 'red' : 'green';
  return h.status?.health ? 'blue' : 'default';
}

function loginText(h: DiscoveredHost): string {  if (h.login_ok) return h.login?.username || '已登录';
  return h.login?.error ? '未登录' : '—';
}
const columns = [
  { dataIndex: 'host', title: '地址', minWidth: 130 },
  { dataIndex: 'vendor', title: '厂商', minWidth: 90 },
  { dataIndex: 'model', title: '机型', minWidth: 150 },
  { dataIndex: 'serial', title: '序列号', minWidth: 130 },
  { dataIndex: 'power', title: '电源', minWidth: 80 },
  { dataIndex: 'health', title: '健康', minWidth: 90 },
  { dataIndex: 'config', title: '配置摘要', minWidth: 240 },
  { dataIndex: 'login', title: '默认密码登录', minWidth: 120 },
  {
    dataIndex: 'action',
    title: '操作',
    minWidth: 120,
  },
];

async function loadMeta() {
  try {
    const [creds, img] = await Promise.all([getCredentialsApi(), listImagesApi()]);
    credentials.value = creds;
    images.value = (img.images ?? []).map((i: any) => i.name);
  } catch {
    /* 忽略 */
  }
}

loadMeta();

// ---------------- 目标选择 ----------------

/** 点表格行 = 打开第二窗口（配置信息 + 功能按钮都在这一个弹窗里） */
async function openDetail(host: DiscoveredHost) {
  detail.value = host;
  await loadHardware();
}

async function loadHardware() {
  const host = detail.value;
  if (!host) return;
  hardware.value = null;
  hardwareError.value = '';
  hardwareLoading.value = true;
  try {
    const res = await testHardwareApi(payload());
    if (detail.value?.host !== host.host) return;
    hardware.value = res.hardware || null;
    if (res.info) {
      detail.value = {
        ...host,
        config: {
          ...host.config,
          model: res.info.model || host.config?.model,
          serial: res.info.serial || host.config?.serial,
          manufacturer: res.info.manufacturer || host.config?.manufacturer,
          bmc_firmware: res.info.bmc_firmware || res.info.bmc_version || host.config?.bmc_firmware,
          bios_version: res.info.bios_version || host.config?.bios_version,
          part_number: res.info.part_number || host.config?.part_number,
          uuid: res.info.uuid || host.config?.uuid,
        },
      };
    }
  } catch (error: any) {
    if (detail.value?.host === host.host)
      hardwareError.value = error?.message || '硬件信息采集失败';
  } finally {
    if (detail.value?.host === host.host) hardwareLoading.value = false;
  }
}

async function exportHardware() {
  if (!detail.value) return;
  try {
    await downloadFile('/test/hardware/export', {
      method: 'POST',
      data: payload(),
    });
  } catch (error: any) {
    message.error(error?.message || '导出失败');
  }
}

// ---------------- 接口测试按钮（与「接口配置」页同一套 /api/test/*） ----------------

function payload(extra: Record<string, any> = {}): Record<string, any> {
  const h = target.value;
  if (!h) throw new Error('请先点一台设备');
  return {
    host: h.host,
    vendor: h.suggested?.vendor || h.vendor,
    username: h.login?.username || h.suggested?.username || '',
    password: '',
    port: h.suggested?.port ?? (h as any).redfish?.port,
    ...extra,
  };
}

async function run(label: string, fn: () => Promise<any>) {
  if (busy.value) return;
  const h = target.value;
  if (!h) {
    message.warning('请先点一台设备');
    return null;
  }
  busy.value = true;
  append({ source: h.vendor, text: `${label} → ${h.host}`, level: 'info' });
  try {
    const res = await fn();
    append({ source: h.vendor, text: `${label} ✅`, level: 'ok', detail: res });
    return res;
  } catch (error: any) {
    append({
      source: h.vendor,
      text: `${label} ❌ — ${error?.message ?? '失败'}`,
      level: 'err',
    });
    return null;
  } finally {
    busy.value = false;
  }
}

async function doConnect() {
  await run('连接测试', () => testConnectApi(payload()));
}

async function doInventory() {
  const res = await run('库存采集', () => testInventoryApi(payload()));
  if (res && detail.value) detail.value = { ...detail.value };
}

async function doPower(action: string) {
  await run(`电源 ${action}`, () => testPowerApi(payload({ action })));
}

async function doBoot(device: string) {
  const label: Record<string, string> = {
    pxe: '启动到 PXE',
    cd: '启动到光驱',
    hdd: '启动到硬盘',
    none: '清除一次性启动项',
  };
  await run(label[device] ?? device, () => testBootApi(payload({ device })));
}

async function doMount() {
  const url = isoUrl.value || (isoName.value ? `/media/iso/${isoName.value}` : '');
  if (!url) {
    message.warning('请先选择或输入 ISO');
    return;
  }
  await run('挂载 ISO', () =>
    testMountIsoApi(payload({ iso_url: url, iso_name: isoName.value || undefined })),
  );
}

async function doUnmount() {
  await run('卸载虚拟媒体', () => testUnmountIsoApi(payload()));
}

async function doBios() {
  await run('读取 BIOS', () => testBiosApi(payload()));
}

async function doStorage() {
  await run('RAID 列表', () => testStorageApi(payload()));
}

async function doBootOrder() {
  await run('读取引导顺序', () => testBootOrderApi(payload()));
}

async function doBootOrderSet() {
  await run('设置引导顺序 PXE→光驱→硬盘', () =>
    testBootOrderSetApi(payload({ order: ['Pxe', 'Cd', 'Hdd'] })),
  );
}

async function doConsole() {
  await run('读取 KVM 地址', () => testConsoleApi(payload()));
}

async function doScreenshot() {
  const res = await run('截取引导画面', () => testScreenshotApi(payload()));
  if (res?.screenshot) screenshot.value = res.screenshot;
}

async function doFirmware() {
  await run('固件升级', () => testFirmwareApi(payload({ url: isoUrl.value })));
}

// ---------------- 入库 ----------------

const importing = ref(false);

/** 详情弹窗的 open：由 detail 是否为空派生，关闭时清掉。 */
const detailOpen = computed({
  get: () => detail.value !== null,
  set: (v: boolean) => {
    if (!v) detail.value = null;
  },
});

async function importOne(host: DiscoveredHost) {
  importing.value = true;
  try {
    await createBmcApi({
      name: host.suggested?.serial || host.host,
      host: host.host,
      vendor: host.suggested?.vendor || host.vendor,
      username: host.suggested?.username,
      port: host.suggested?.port,
    });
    message.success(`${host.host} 已入库`);
    emit('imported');
  } catch {
    /* 同地址已入库时后端报错，跳过 */
  } finally {
    importing.value = false;
  }
}

async function importAll() {
  importing.value = true;
  let added = 0;
  try {
    for (const host of props.hosts) {
      try {
        await createBmcApi({
          name: host.suggested?.serial || host.host,
          host: host.host,
          vendor: host.suggested?.vendor || host.vendor,
          username: host.suggested?.username,
          port: host.suggested?.port,
        });
        added += 1;
      } catch {
        /* 同地址已入库时后端报错，跳过 */
      }
    }
    message.success(`已入库 ${added} 台`);
    emit('imported');
  } finally {
    importing.value = false;
  }
}
</script>

<template>
  <Card class="mb-4" size="small" :title="`扫描结果（${hosts.length}）`">
    <template #extra>
      <Space :size="8" wrap>
        <span class="text-xs text-gray-500">密码一律不下发，由后端按厂商默认凭据解析</span>
        <Button :loading="importing" type="primary" @click="importAll">全部入库</Button>
        <Button :disabled="importing" @click="emit('cleared')">清空</Button>
      </Space>
    </template>

    <Table
      :columns="columns"
      :data-source="hosts"
      :pagination="false"
      row-key="host"
      size="small"
      :row-class-name="(record: any) => (detail && detail.host === record.host ? 'ant-table-row-selected' : '')"
      @row-click="(record: any) => openDetail(record as DiscoveredHost)"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'vendor'">
          <Tag>{{ vendorLabel((record as DiscoveredHost).vendor) }}</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'model'">
          {{ (record as DiscoveredHost).config?.model || (record as DiscoveredHost).suggested?.model || '—' }}
        </template>
        <template v-else-if="column.dataIndex === 'serial'">
          {{ (record as DiscoveredHost).config?.serial || (record as DiscoveredHost).suggested?.serial || '—' }}
        </template>
        <template v-else-if="column.dataIndex === 'power'">
          <Tag :color="(record as DiscoveredHost).status?.power_state === 'On' ? 'green' : 'default'">
            {{ powerText(record as DiscoveredHost) }}
          </Tag>
        </template>
        <template v-else-if="column.dataIndex === 'health'">
          <Tag :color="healthColor(record as DiscoveredHost)">
            {{ healthText(record as DiscoveredHost) }}
          </Tag>
        </template>
        <template v-else-if="column.dataIndex === 'login'">
          <Tag :color="(record as DiscoveredHost).login_ok ? 'green' : 'orange'">
            {{ loginText(record as DiscoveredHost) }}
          </Tag>
        </template>
        <template v-else-if="column.dataIndex === 'action'">
          <Space :size="4" wrap>
            <Button size="small" type="link" @click.stop="importOne(record as DiscoveredHost)">
              入库
            </Button>
            <Button size="small" type="link" @click.stop="openDetail(record as DiscoveredHost)">
              详情
            </Button>
          </Space>
        </template>
      </template>
    </Table>

    <Card size="small" class="mt-4" title="操作日志">
      <template #extra>
        <Button size="small" @click="clear">清空</Button>
      </template>
      <div
        class="max-h-72 overflow-auto rounded-md bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"
      >
        <div v-for="line in entries" :key="line.id">
          <span class="text-[#6a9955]">{{ line.time }}</span>
          <span class="text-[#569cd6]"> [{{ line.source }}]</span>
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

    <Empty v-if="!hosts.length" description="暂无扫描结果" />
  </Card>

  <!-- 第二窗口：机器配置信息 + 全部功能按钮 -->
  <Modal
    v-model:open="detailOpen"
    :footer="null"
    :title="detail ? `设备详情 — ${detail.host}` : '设备详情'"
    width="1100px"
    @cancel="detail = null"
  >
    <Descriptions v-if="detail" bordered :column="2" size="small">
      <DescriptionsItem label="地址">{{ detail.host }}</DescriptionsItem>
      <DescriptionsItem label="开放端口">
        <Tag v-for="p in detail.ports" :key="p">{{ p }}</Tag>
      </DescriptionsItem>
      <DescriptionsItem label="厂商">{{ vendorLabel(detail.vendor) }}</DescriptionsItem>
      <DescriptionsItem label="机型">{{ detail.config?.model || '—' }}</DescriptionsItem>
      <DescriptionsItem label="序列号">{{ detail.config?.serial || '—' }}</DescriptionsItem>
      <DescriptionsItem label="制造商">{{ detail.config?.manufacturer || '—' }}</DescriptionsItem>
      <DescriptionsItem label="BMC 固件">{{ detail.config?.bmc_firmware || '—' }}</DescriptionsItem>
      <DescriptionsItem label="BIOS 版本">{{ detail.config?.bios_version || '—' }}</DescriptionsItem>
      <DescriptionsItem label="电源">{{ powerText(detail) }}</DescriptionsItem>
      <DescriptionsItem label="健康">{{ healthText(detail) }}</DescriptionsItem>
      <DescriptionsItem label="CPU">
        {{ detail.config?.cpu_count ?? '—' }} × {{ detail.config?.cpu_model || '—' }}
        <template v-if="detail.config?.cpu_cores">
          （{{ detail.config.cpu_cores }} 核 / {{ detail.config.cpu_threads }} 线程）
        </template>
      </DescriptionsItem>
      <DescriptionsItem label="内存">
        {{ detail.config?.memory_gb ?? '—' }} GB
        <template v-if="detail.config?.dimm_count"> / {{ detail.config.dimm_count }} 条</template>
      </DescriptionsItem>
      <DescriptionsItem label="磁盘">
        {{ detail.config?.disk_count ?? '—' }} 块
        <template v-if="detail.config?.disk_total_gb"> / {{ detail.config.disk_total_gb }} GB</template>
      </DescriptionsItem>
      <DescriptionsItem label="网卡 / 电源 / RAID 卡">
        {{ detail.config?.nic_count ?? '—' }} / {{ detail.config?.psu_count ?? '—' }} /
        {{ detail.config?.raid_controllers ?? '—' }}
      </DescriptionsItem>
      <DescriptionsItem v-if="detail.config?.firmware_summary" label="固件版本">
        {{ detail.config.firmware_summary }}
      </DescriptionsItem>
      <DescriptionsItem v-if="detail.config?.part_number" label="部件号">
        {{ detail.config.part_number }}
      </DescriptionsItem>
      <DescriptionsItem v-if="detail.config?.uuid" label="UUID">
        {{ detail.config.uuid }}
      </DescriptionsItem>
      <DescriptionsItem label="默认密码登录" :span="2">
        <Tag :color="detail.login_ok ? 'green' : 'orange'">
          {{ detail.login_ok ? `已登录（${detail.login?.username}）` : '未登录' }}
        </Tag>
        <span v-if="!detail.login_ok && detail.login?.error" class="ml-2 text-xs text-gray-500">
          {{ detail.login.error }}
        </span>
      </DescriptionsItem>
      <DescriptionsItem v-if="detail.status?.sensors?.abnormal" label="异常传感器" :span="2">
        <div v-for="s in detail.status.sensors.abnormal_items" :key="s.name">
          {{ s.name }}：{{ s.reading }}{{ s.unit || '' }}（{{ s.status }}）
        </div>
      </DescriptionsItem>
      <DescriptionsItem v-if="detail.warnings?.length" label="采集告警" :span="2">
        <div v-for="(w, i) in detail.warnings" :key="i" class="text-xs">
          {{ w }}
        </div>
      </DescriptionsItem>
    </Descriptions>

    <HardwareInfoTabs
      class="mt-4"
      :hardware="hardware"
      :loading="hardwareLoading"
      :error="hardwareError"
    />

    <!-- 功能按钮：全部集中在第二窗口，随弹窗打开/关闭 -->
    <div v-if="detail" class="mt-4 border-t pt-3">
      <div class="mb-2 flex flex-wrap items-center gap-2">
        <span class="text-sm font-medium">接口测试</span>
        <Tag color="blue">当前目标：{{ detail.host }}</Tag>
      </div>

      <div class="flex flex-wrap items-end gap-2">
        <Select
          v-model:value="isoName"
          :options="[
            ...images.map((n) => ({ label: n, value: n })),
            { label: '手动输入 URL', value: '__manual__' },
          ]"
          class="!w-64"
          placeholder="ISO（虚拟媒体 / 固件升级用）"
          size="small"
          @change="(v: any) => { if (v && v !== '__manual__') isoUrl = `/media/iso/${v}`; }"
        />
        <Input
          v-model:value="isoUrl"
          class="!w-64"
          placeholder="或 ISO URL"
          size="small"
        />
      </div>

      <div class="mt-2 flex flex-col gap-2">
        <div class="flex flex-wrap items-center gap-2">
          <span class="w-20 text-xs text-gray-500">信息</span>
          <Button :disabled="busy || !target" size="small" @click="doConnect">连接测试</Button>
          <Button :disabled="busy || !target" size="small" @click="doInventory">库存采集</Button>
          <Button :disabled="busy || !target || hardwareLoading" size="small" @click="loadHardware">
            刷新硬件详情
          </Button>
          <Button :disabled="busy || !target || hardwareLoading" size="small" @click="exportHardware">
            导出详细配置
          </Button>
          <Button :disabled="busy || !target" size="small" @click="doConsole">KVM 地址</Button>
          <Button :disabled="busy || !target" size="small" @click="doScreenshot">引导画面截图</Button>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <span class="w-20 text-xs text-gray-500">电源</span>
          <Button :disabled="busy || !target" size="small" @click="doPower('on')">上电</Button>
          <Button :disabled="busy || !target" danger size="small" @click="doPower('off')">下电</Button>
          <Button :disabled="busy || !target" size="small" @click="doPower('reset')">重启</Button>
          <Button :disabled="busy || !target" danger size="small" @click="doPower('cycle')">电源循环</Button>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <span class="w-20 text-xs text-gray-500">启动项</span>
          <Button :disabled="busy || !target" size="small" @click="doBoot('pxe')">PXE</Button>
          <Button :disabled="busy || !target" size="small" @click="doBoot('cd')">光驱</Button>
          <Button :disabled="busy || !target" size="small" @click="doBoot('hdd')">硬盘</Button>
          <Button :disabled="busy || !target" size="small" @click="doBoot('none')">清除</Button>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <span class="w-20 text-xs text-gray-500">引导顺序</span>
          <Button :disabled="busy || !target" size="small" @click="doBootOrder">读取</Button>
          <Button :disabled="busy || !target" size="small" @click="doBootOrderSet">设为 PXE→光驱→硬盘</Button>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <span class="w-20 text-xs text-gray-500">媒体 / 配置</span>
          <Button :disabled="busy || !target" size="small" @click="doMount">挂载 ISO</Button>
          <Button :disabled="busy || !target" size="small" @click="doUnmount">卸载</Button>
          <Button :disabled="busy || !target" size="small" @click="doBios">读取 BIOS</Button>
          <Button :disabled="busy || !target" size="small" @click="doStorage">RAID 列表</Button>
          <Button :disabled="busy || !target" danger size="small" @click="doFirmware">固件升级</Button>
        </div>
      </div>

      <Alert
        class="mt-3"
        message="破坏性操作（下电、电源循环、固件升级）会立即在目标设备上生效，请确认已与业务方沟通。"
        type="warning"
        show-icon
      />

      <Card v-if="screenshot" class="mt-3" size="small" title="引导画面截图">
        <template #extra>
          <Button size="small" @click="screenshot = ''">关闭</Button>
        </template>
        <div class="flex justify-center rounded bg-black p-2">
          <Image :src="`data:image/png;base64,${screenshot}`" :preview="false" class="max-h-80" />
        </div>
      </Card>
    </div>
  </Modal>
</template>
