<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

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
  Tag,
  message,
} from 'ant-design-vue';

import { useLogStream } from '#/composables/useLogStream';

import {
  getCredentialsApi,
  getTestPxeStatusApi,
  listBmcsApi,
  listImagesApi,
  testBiosApi,
  testBootApi,
  testBootOrderApi,
  testBootOrderSetApi,
  testConnectApi,
  testConsoleApi,
  testFirmwareApi,
  testInventoryApi,
  testMountIsoApi,
  testPowerApi,
  testScreenshotApi,
  testStorageApi,
  testUnmountIsoApi,
  type BmcItem,
  type CredentialItem,
} from '#/api';

defineOptions({ name: 'XibmcApitest' });

const VENDOR_ORDER = ['inspur', 'huawei', 'xfusion', 'generic', 'mock'];

interface Group {
  title: string;
  items: { label: string; danger?: boolean; run: () => Promise<any> }[];
}

const bmcs = ref<BmcItem[]>([]);
const credentials = ref<CredentialItem[]>([]);
const images = ref<string[]>([]);
const vendor = ref('');
const deviceId = ref('');
const isoName = ref('');
const isoUrl = ref('');
const busy = ref(false);
const screenshot = ref('');
const pxeStatus = ref<Record<string, any> | null>(null);

const { entries, append, clear } = useLogStream();

const devices = computed(() =>
  bmcs.value.filter((b) => !vendor.value || b.vendor === vendor.value),
);

const target = computed<BmcItem | null>(
  () => bmcs.value.find((b) => b.id === deviceId.value) ?? null,
);

const vendorOptions = computed(() => {
  const present = new Set(bmcs.value.map((b) => b.vendor));
  const ordered = VENDOR_ORDER.filter((v) => present.has(v));
  const extra = [...present].filter((v) => !VENDOR_ORDER.includes(v)).sort();
  return [...ordered, ...extra].map((v) => {
    const count = bmcs.value.filter((b) => b.vendor === v).length;
    const label = credentials.value.find((c) => c.vendor === v)?.label ?? v;
    return { label: `${label}（${count} 台）`, value: v };
  });
});

const targetInfo = computed(() => {
  const bmc = target.value;
  if (!bmc) return null;
  const cred = credentials.value.find((c) => c.vendor === bmc.vendor);
  return {
    host: bmc.host,
    vendor: bmc.vendor,
    model: (bmc as any).model ?? '',
    username: bmc.username || cred?.username || '',
    passwordMask: cred?.password_mask ?? '',
    customized: cred?.customized ?? false,
  };
});

/** 所有测试请求都带空密码：由后端按厂商默认凭据依次回退解析。 */
function payload(extra: Record<string, any> = {}): Record<string, any> {
  const bmc = target.value;
  if (!bmc) throw new Error('请先选择目标设备');
  return {
    host: bmc.host,
    vendor: bmc.vendor,
    username: bmc.username || '',
    password: '',
    ...extra,
  };
}

async function run(label: string, fn: () => Promise<any>) {
  if (busy.value) return;
  if (!target.value) {
    message.warning('请先选择目标设备');
    return;
  }
  busy.value = true;
  append({ source: target.value.vendor, text: label, level: 'info' });
  try {
    const res = await fn();
    append({
      source: target.value.vendor,
      text: `${label} ✅`,
      level: 'ok',
      detail: res,
    });
    return res;
  } catch (error: any) {
    append({
      source: target.value.vendor,
      text: `${label} ❌ — ${error?.message ?? '失败'}`,
      level: 'err',
    });
    return null;
  } finally {
    busy.value = false;
  }
}

const groups = computed<Group[]>(() => [
  {
    title: '信息',
    items: [
      { label: '连接测试', run: () => run('连接测试', () => testConnectApi(payload())) },
      { label: '库存采集', run: () => run('库存采集', () => testInventoryApi(payload())) },
    ],
  },
  {
    title: '电源',
    items: [
      { label: '上电', run: () => run('上电', () => testPowerApi(payload({ action: 'on' }))) },
      { label: '下电', danger: true, run: () => run('下电', () => testPowerApi(payload({ action: 'off' }))) },
      { label: '重启', run: () => run('重启', () => testPowerApi(payload({ action: 'reset' }))) },
      { label: '电源循环', danger: true, run: () => run('电源循环', () => testPowerApi(payload({ action: 'cycle' }))) },
    ],
  },
  {
    title: '启动项（一次性）',
    items: [
      { label: 'PXE', run: () => run('启动到 PXE', () => testBootApi(payload({ device: 'pxe' }))) },
      { label: '光驱', run: () => run('启动到光驱', () => testBootApi(payload({ device: 'cd' }))) },
      { label: '硬盘', run: () => run('启动到硬盘', () => testBootApi(payload({ device: 'hdd' }))) },
      { label: '清除', run: () => run('清除一次性启动项', () => testBootApi(payload({ device: 'none' }))) },
    ],
  },
  {
    title: 'BIOS 引导顺序',
    items: [
      { label: '读取顺序', run: () => run('读取引导顺序', () => testBootOrderApi(payload())) },
      {
        label: '设为 PXE→光驱→硬盘',
        run: () =>
          run('设置引导顺序 PXE→光驱→硬盘', () =>
            testBootOrderSetApi(payload({ order: ['Pxe', 'Cd', 'Hdd'] })),
          ),
      },
      {
        label: '设为 硬盘→PXE→光驱',
        run: () =>
          run('设置引导顺序 硬盘→PXE→光驱', () =>
            testBootOrderSetApi(payload({ order: ['Hdd', 'Pxe', 'Cd'] })),
          ),
      },
    ],
  },
  {
    title: '虚拟媒体 / PXE',
    items: [
      {
        label: '挂载 ISO',
        run: async () => {
          const url = isoUrl.value || (isoName.value ? `/media/iso/${isoName.value}` : '');
          if (!url) {
            message.warning('请选择或输入 ISO');
            return null;
          }
          return run('挂载 ISO', () =>
            testMountIsoApi(payload({ iso_url: url, iso_name: isoName.value || undefined })),
          );
        },
      },
      { label: '卸载', run: () => run('卸载虚拟媒体', () => testUnmountIsoApi(payload())) },
      {
        label: 'PXE 服务状态',
        run: async () => {
          const res = await run('读取 PXE 服务状态', () => getTestPxeStatusApi());
          if (res) pxeStatus.value = res;
          return res;
        },
      },
    ],
  },
  {
    title: 'BIOS / 存储 / 控制台',
    items: [
      { label: '读取 BIOS', run: () => run('读取 BIOS 属性', () => testBiosApi(payload())) },
      { label: 'RAID 列表', run: () => run('读取 RAID 控制器', () => testStorageApi(payload())) },
      { label: 'KVM 地址', run: () => run('读取 KVM 地址', () => testConsoleApi(payload())) },
      {
        label: '引导画面截图',
        run: async () => {
          const res = await run('截取引导画面', () => testScreenshotApi(payload()));
          if (res?.screenshot) screenshot.value = res.screenshot;
          return res;
        },
      },
      {
        label: '固件升级',
        danger: true,
        run: () => run('固件升级', () => testFirmwareApi(payload({ url: isoUrl.value }))),
      },
    ],
  },
]);

async function load() {
  try {
    const [list, creds, img] = await Promise.all([
      listBmcsApi(),
      getCredentialsApi(),
      listImagesApi(),
    ]);
    bmcs.value = list;
    credentials.value = creds;
    images.value = (img.images ?? []).map((i) => i.name);
    if (list.length && !deviceId.value) {
      deviceId.value = list[0]!.id;
      vendor.value = list[0]!.vendor;
    }
  } catch {
    /* 拦截器已提示 */
  }
}

onMounted(load);
</script>

<template>
  <Page
    description="直连目标设备做只读/一次性操作验证，不写入任务队列、不影响「任务」页。密码一律不下发，由后端按厂商默认凭据解析。"
    title="接口配置"
  >
    <Card class="mb-4" size="small" title="测试目标">
      <template #extra>
        <Button :loading="busy" @click="load">刷新服务器列表</Button>
      </template>
      <div class="flex flex-wrap items-end gap-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">厂商</span>
          <Select
            v-model:value="vendor"
            :options="vendorOptions"
            class="!w-56"
            @change="deviceId = devices[0]?.id ?? ''"
          />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">目标设备</span>
          <Select
            v-model:value="deviceId"
            :options="devices.map((d) => ({ label: `${d.name}（${d.host}）`, value: d.id }))"
            class="!w-72"
            show-search
          />
        </div>
      </div>

      <div v-if="targetInfo" class="mt-3">
        <Descriptions bordered :column="4" size="small">
          <DescriptionsItem label="地址">{{ targetInfo.host }}</DescriptionsItem>
          <DescriptionsItem label="厂商">{{ targetInfo.vendor }}</DescriptionsItem>
          <DescriptionsItem label="机型">{{ targetInfo.model || '—' }}</DescriptionsItem>
          <DescriptionsItem label="账号">{{ targetInfo.username || '—' }}</DescriptionsItem>
          <DescriptionsItem label="密码">
            {{ targetInfo.passwordMask || '未设置' }}
            <Tag class="ml-1" :color="targetInfo.customized ? 'orange' : 'default'" size="small">
              {{ targetInfo.customized ? '已自定义' : '出厂默认' }}
            </Tag>
          </DescriptionsItem>
        </Descriptions>
      </div>
      <Empty v-else description="暂无服务器，请先在「总览」页添加" />
    </Card>

    <div class="grid grid-cols-1 gap-4 xl:grid-cols-[1.3fr_1fr]">
      <Card size="small" title="接口配置">
        <div class="flex flex-col gap-4">
          <div v-for="g in groups" :key="g.title">
            <div class="mb-2 text-sm font-medium">{{ g.title }}</div>
            <Space wrap>
              <Button
                v-for="item in g.items"
                :key="item.label"
                :danger="item.danger"
                :disabled="busy || !target"
                size="small"
                @click="item.run()"
              >
                {{ item.label }}
              </Button>
            </Space>
          </div>

          <div class="border-t pt-3">
            <div class="mb-2 text-sm font-medium">ISO 选择（虚拟媒体 / 固件升级用）</div>
            <div class="flex flex-wrap items-end gap-3">
              <div class="flex flex-col gap-1">
                <span class="text-xs text-gray-500">ISO 镜像</span>
                <Select
                  v-model:value="isoName"
                  :options="[
                    ...images.map((n) => ({ label: n, value: n })),
                    { label: '手动输入 URL', value: '__manual__' },
                  ]"
                  class="!w-72"
                  show-search
                  @change="(v: any) => { if (v && v !== '__manual__') isoUrl = `/media/iso/${v}`; }"
                />
              </div>
              <div class="flex flex-col gap-1">
                <span class="text-xs text-gray-500">或 ISO URL</span>
                <Input v-model:value="isoUrl" class="!w-72" placeholder="http://host/media/iso/xxx.iso" />
              </div>
            </div>
          </div>
        </div>
      </Card>

      <div class="flex flex-col gap-4">
        <Card v-if="screenshot" size="small" title="引导画面截图">
          <template #extra>
            <Button size="small" @click="screenshot = ''">关闭</Button>
          </template>
          <div class="flex justify-center rounded bg-black p-2">
            <Image :src="`data:image/png;base64,${screenshot}`" :preview="false" class="max-h-96" />
          </div>
        </Card>

        <Card v-if="pxeStatus" size="small" title="PXE 服务状态">
          <Descriptions bordered :column="1" size="small">
            <DescriptionsItem v-for="(value, key) in pxeStatus" :key="key" :label="String(key)">
              {{ typeof value === 'object' ? JSON.stringify(value) : value }}
            </DescriptionsItem>
          </Descriptions>
        </Card>

        <Card size="small" title="测试日志">
          <template #extra>
            <Button size="small" @click="clear">清空</Button>
          </template>
          <div
            class="max-h-96 overflow-auto rounded-md bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"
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
      </div>
    </div>

    <Alert
      class="mt-4"
      message="破坏性操作（下电、电源循环、固件升级）会立即在目标设备上生效，请确认已与业务方沟通。"
      type="warning"
      show-icon
    />
  </Page>
</template>
