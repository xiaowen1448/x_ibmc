<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { useRouter } from 'vue-router';

import {
  Alert,
  Button,
  Card,
  Input,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  listExtractedImagesApi,
  listInstallPlansApi,
  listIsosApi,
  savePlanBindingsApi,
  saveProvisionDefaultsApi,
  type InstallPlan,
  type PxeIsoItem,
  type PxeImageVersion,
} from '#/api';

defineOptions({ name: 'XibmcImagePlanCard' });

/**
 * 安装镜像方案。
 *
 * 分区定义 / 用户密码 / 安装脚本预览 / RAID %pre 预览已移到「配置 → 装机方案」，
 * 按系统镜像版本组织；本页只负责「每个镜像版本用哪套方案」。
 */

const router = useRouter();

const isos = ref<PxeIsoItem[]>([]);
const images = ref<PxeImageVersion[]>([]);
const plans = ref<InstallPlan[]>([]);
const bindings = ref<Record<string, number>>({});
const saving = ref(false);
/** 列表加载失败时的常驻提示；空表格会被误读成「没有绑定」，必须可区分 */
const loadError = ref('');

// ---- 镜像版本选择 ----
const versionRows = ref<{ os_type: string; version: string; custom: string }[]>([]);

const versionOptions = computed(() => {
  const byOs = new Map<string, Set<string>>();
  for (const img of images.value) {
    if (!byOs.has(img.os_type)) byOs.set(img.os_type, new Set());
    if (img.version) byOs.get(img.os_type)!.add(img.version);
  }
  return byOs;
});

function optionsFor(osType: string) {
  const versions = [...(versionOptions.value.get(osType) ?? [])];
  return [
    { label: '自动', value: '' },
    ...versions.map((v) => ({ label: v, value: v })),
    { label: '自定义版本…', value: '__custom__' },
  ];
}

function planOptionsFor(osType: string) {
  const list = plans.value.filter((p) => p.os_type === osType);
  const others = plans.value.filter((p) => p.os_type !== osType);
  const toOption = (p: InstallPlan) => ({
    label: p.version ? `${p.name}（${p.version}）` : p.name,
    value: p.id,
  });
  const groups: { label: string; options: ReturnType<typeof toOption>[] }[] = [];
  if (list.length) {
    groups.push({ label: `${osType} 专用`, options: list.map(toOption) });
  }
  if (others.length) {
    groups.push({ label: '其它系统', options: others.map(toOption) });
  }
  return [
    { label: '（按版本自动匹配）', value: 0 },
    ...groups.flatMap((g) => [{ label: `— ${g.label} —`, value: `__g_${g.label}`, disabled: true }, ...g.options]),
  ];
}

const columns = [
  { dataIndex: 'os_type', title: '操作系统', width: 150 },
  { dataIndex: 'version', title: '可用版本', width: 220 },
  { dataIndex: 'custom', title: '自定义版本', width: 180 },
  { dataIndex: 'plan', title: '配置方案', width: 260 },
];

async function load() {
  loadError.value = '';
  try {
    const [isoRes, imageRes, planRes] = await Promise.all([
      listIsosApi(),
      listExtractedImagesApi(),
      listInstallPlansApi(),
    ]);
    isos.value = (isoRes.items ?? []) as PxeIsoItem[];
    images.value = (imageRes.images ?? []) as PxeImageVersion[];
    plans.value = planRes.items ?? [];
    bindings.value = planRes.bindings ?? {};

    const byOs = new Map<string, { version: string; custom: string }>();
    for (const img of images.value) {
      byOs.set(img.os_type, { version: '', custom: '' });
    }
    const selected = versionRows.value.reduce<Record<string, string>>((acc, r) => {
      acc[r.os_type] = r.version;
      return acc;
    }, {});
    versionRows.value = [...byOs.keys()].map((os_type) => ({
      os_type,
      version: selected[os_type] ?? '',
      custom: '',
    }));
  } catch {
    // 拦截器的 toast 6 秒后会消失，之后只剩空表格，会被读成「绑定没保存」。
    // 这里留一条常驻错误，让「加载失败」和「确实没有绑定」可区分。
    loadError.value =
      '镜像版本与方案绑定加载失败（服务端未就绪、端口不通，或前端与服务端版本不匹配）。点页面刷新重试；若刚更新过代码，请重启服务后再试。';
  }
}

async function save() {
  saving.value = true;
  try {
    const menuVersions: Record<string, string> = {};
    for (const r of versionRows.value) {
      if (r.version && r.version !== '__custom__') menuVersions[r.os_type] = r.version;
      else if (r.version === '__custom__' && r.custom.trim()) {
        menuVersions[r.os_type] = r.custom.trim();
      }
    }
    const planBindings: Record<string, number> = {};
    for (const r of versionRows.value) {
      const planId = bindings.value[r.os_type];
      if (planId) planBindings[r.os_type] = planId;
    }

    await saveProvisionDefaultsApi({
      install_timeout_minutes: 45,
      bmc_network_enabled: true,
      menu_versions: menuVersions,
    });
    await savePlanBindingsApi(planBindings);
    message.success('镜像版本与配置方案已保存');
    await load();
  } catch {
    /* 拦截器已提示 */
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <Card size="small" title="安装镜像方案">
    <template #extra>
      <Space>
        <Button :loading="saving" type="primary" @click="save">保存镜像版本与方案绑定</Button>
      </Space>
    </template>

    <Alert
      class="mb-3"
      type="info"
      show-icon
      message="分区定义 / 用户密码 / 安装脚本预览 / RAID %pre 预览已移到「配置 → 装机方案」，按系统镜像版本维护。"
    >
      <template #description>
        <span>
          这里只决定「每个镜像版本用哪套方案」。留空时后端按
          <b>版本精确匹配 → 该系统通用方案 → 默认方案 → 全局默认值</b>
          的顺序自动选。装机时分区、IP、密码都来自最终选中的方案。
        </span>
        <Button class="ml-2" size="small" type="link" @click="router.push('/xibmc/config')">
          去配置页维护方案
        </Button>
      </template>
    </Alert>

    <Alert
      v-if="loadError"
      class="mb-3"
      type="error"
      show-icon
      message="镜像版本与方案绑定加载失败"
      :description="loadError"
    />

    <div class="mb-2 text-sm font-medium">镜像版本选择</div>
    <Table
      :columns="columns"
      :data-source="versionRows"
      :pagination="{ pageSize: 10, size: 'small', hideOnSinglePage: true }"
      row-key="os_type"
      size="small"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'version'">
          <Select
            v-model:value="record.version"
            :options="optionsFor(record.os_type)"
            class="!w-full"
            size="small"
          />
        </template>
        <template v-else-if="column.dataIndex === 'custom'">
          <Input
            v-model:value="record.custom"
            :disabled="record.version !== '__custom__'"
            placeholder="自定义版本号"
            size="small"
          />
        </template>
        <template v-else-if="column.dataIndex === 'plan'">
          <Select
            :value="bindings[record.os_type] ?? 0"
            :options="planOptionsFor(record.os_type)"
            class="!w-full"
            size="small"
            @update:value="(v: any) => {
              const id = Number(v) || 0;
              if (id) bindings[record.os_type] = id;
              else delete bindings[record.os_type];
            }"
          >
            <template #option="{ label, value }">
              <span v-if="String(value).startsWith('__g_')" class="text-xs text-gray-400">
                {{ label }}
              </span>
              <span v-else>{{ label }}</span>
            </template>
          </Select>
        </template>
      </template>
    </Table>

    <div class="mt-3 text-xs text-gray-400">
      已登记 ISO {{ isos.length }} 条 / 已解压镜像 {{ images.length }} 个
      <Tag v-for="img in images.slice(0, 8)" :key="img.image_key" class="ml-1" size="small">
        {{ img.os_type }} {{ img.version }}
      </Tag>
    </div>
  </Card>
</template>
