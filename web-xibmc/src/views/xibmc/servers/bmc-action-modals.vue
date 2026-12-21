<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import type { VbenFormSchema } from '#/adapter/form';
import { useVbenForm } from '#/adapter/form';

import { Button, Modal, Select, Space, Switch, message } from 'ant-design-vue';

import {
  batchBiosApi,
  batchFirmwareApi,
  batchMediaApi,
  batchRaidApi,
  batchSetBootOrderApi,
  firmwareBmcApi,
  getBmcBootOrderApi,
  listImageEntriesApi,
  mediaBmcApi,
  raidBmcApi,
  setBmcBootOrderApi,
  setBiosApi,
  type BmcItem,
  type ImageListEntry,
} from '#/api';

/**
 * 单台 / 批量的四个破坏性动作弹窗：虚拟媒体、RAID、BIOS、固件。
 * 旧版用原生 prompt() 链式输入，这里改为结构化表单。
 */
defineOptions({ name: 'XibmcBmcActionModals' });

const kind = defineModel<'bios' | 'boot-order' | 'firmware' | 'media' | 'raid' | ''>('kind', {
  default: '',
});
const props = defineProps<{
  target: BmcItem | null;
  selectedIds: string[];
}>();
const emit = defineEmits<{ done: [] }>();

const open = computed(() => kind.value !== '');
const targets = computed(() =>
  props.target?.id ? [props.target.id] : props.selectedIds,
);
const isSingle = computed(() => Boolean(props.target?.id));

const titles: Record<string, string> = {
  media: '虚拟媒体（挂载 / 卸载 ISO）',
  raid: '配置 RAID',
  bios: '设置 BIOS 属性',
  firmware: '固件升级',
  'boot-order': 'BIOS 引导顺序',
};

const images = ref<ImageListEntry[]>([]);
const selectedIsoUrl = ref('');
const eject = ref(false);
const bootOrder = ref<string[]>([]);
const bootLoading = ref(false);
const commonBootTypes = ['Hdd', 'Pxe', 'Cd', 'Uefi', 'Bios', 'USB'];
const bootTypeOptions = computed(() => {
  const values = [...new Set([...bootOrder.value, ...commonBootTypes])];
  return values.map((value) => ({ label: value, value }));
});

async function submitMedia() {
  if (!targets.value.length) return message.warning('请先选择目标服务器');
  if (!eject.value && !selectedIsoUrl.value) return message.warning('请选择镜像库中的 ISO');
  if (isSingle.value) await mediaBmcApi(targets.value[0]!, { iso_url: selectedIsoUrl.value, eject: eject.value });
  else await batchMediaApi(targets.value, selectedIsoUrl.value, eject.value);
  finishAction();
}

async function loadBootOrder() {
  bootOrder.value = [];
  if (!isSingle.value) return;
  bootLoading.value = true;
  try {
    const result = await getBmcBootOrderApi(targets.value[0]!);
    bootOrder.value = result.order ?? [];
  } catch {
    bootOrder.value = ['Hdd', 'Pxe', 'Cd'];
  } finally {
    bootLoading.value = false;
  }
}

function addBootType() {
  bootOrder.value.push('Hdd');
}

function removeBootType(index: number) {
  bootOrder.value.splice(index, 1);
}

function moveBootType(index: number, direction: number) {
  const target = index + direction;
  if (target < 0 || target >= bootOrder.value.length) return;
  [bootOrder.value[index], bootOrder.value[target]] = [bootOrder.value[target]!, bootOrder.value[index]!];
}

async function submitBootOrder() {
  if (!targets.value.length) return message.warning('请先选择目标服务器');
  if (!bootOrder.value.length) return message.warning('请至少选择一种引导部件');
  if (isSingle.value) await setBmcBootOrderApi(targets.value[0]!, bootOrder.value);
  else await batchSetBootOrderApi(targets.value, bootOrder.value);
  finishAction();
}

function finishAction() {
  message.success('已提交，执行结果见「任务」页或操作返回信息');
  kind.value = '';
  emit('done');
}

const [Form, formApi] = useVbenForm({
  commonConfig: { componentProps: { class: 'w-full' } },
  layout: 'vertical',
  handleSubmit: async (values) => {
    const ids = targets.value;
    if (!ids.length) {
      message.warning('请先选择目标服务器');
      return;
    }
    switch (kind.value) {
      case 'raid': {
        const spec = {
          controller: values.controller || undefined,
          level: values.level,
          drives: (values.drives || '')
            .split(',')
            .map((s: string) => s.trim())
            .filter(Boolean),
          name: values.name || undefined,
        };
        if (isSingle.value) await raidBmcApi(ids[0]!, spec);
        else await batchRaidApi(ids, spec);
        break;
      }
      case 'bios': {
        let attributes: Record<string, unknown> = {};
        try {
          attributes = JSON.parse(values.attributes);
        } catch {
          message.error('BIOS 属性不是合法 JSON');
          return;
        }
        if (isSingle.value) await setBiosApi(ids[0]!, attributes);
        else await batchBiosApi(ids, attributes);
        break;
      }
      case 'firmware': {
        if (isSingle.value) await firmwareBmcApi(ids[0]!, values.url);
        else await batchFirmwareApi(ids, values.url);
        break;
      }
    }
    message.success('已提交，执行结果见「任务」页');
    kind.value = '';
    emit('done');
  },
});

function buildSchema(): VbenFormSchema[] {
  switch (kind.value) {
    case 'media':
      return [];
    case 'raid':
      return [
        {
          component: 'Select',
          fieldName: 'level',
          label: 'RAID 级别',
          rules: 'required',
          componentProps: {
            options: ['raid0', 'raid1', 'raid5', 'raid6', 'raid10', 'raid50'].map(
              (v) => ({ label: v.toUpperCase(), value: v }),
            ),
          },
        },
        {
          component: 'Input',
          fieldName: 'controller',
          label: '控制器',
          componentProps: { placeholder: '留空自动选择' },
        },
        {
          component: 'Input',
          fieldName: 'drives',
          label: '硬盘编号',
          rules: 'required',
          componentProps: { placeholder: '如 1I:1:1,1I:1:2' },
        },
        {
          component: 'Input',
          fieldName: 'name',
          label: '卷名',
          componentProps: { placeholder: '留空自动命名' },
        },
      ];
    case 'bios':
      return [
        {
          component: 'Textarea',
          fieldName: 'attributes',
          label: 'BIOS 属性（JSON）',
          rules: 'required',
          componentProps: {
            rows: 8,
            placeholder: '{\n  "BootMode": "UEFI",\n  "SRIOVEnable": "Enabled"\n}',
          },
        },
      ];
    case 'firmware':
      return [
        {
          component: 'Input',
          fieldName: 'url',
          label: '固件 URL',
          rules: 'required',
          componentProps: { placeholder: 'http://host/firmware/xxx.hpm' },
        },
      ];
    default:
      return [];
  }
}

watch(open, async (value) => {
  if (!value) return;
  formApi.resetForm();
  formApi.updateSchema(buildSchema());
  selectedIsoUrl.value = '';
  eject.value = false;
  try {
    const imageRes = await listImageEntriesApi();
    images.value = (imageRes.items ?? []).filter((item) => item.source === 'file' && item.url);
    selectedIsoUrl.value = images.value.find((item) => item.validation !== 'invalid' && item.status !== 'uploading')?.url || '';
  } catch {
    images.value = [];
  }
  if (kind.value === 'boot-order') await loadBootOrder();
});
</script>

<template>
  <Modal
    v-model:open="open"
    :footer="null"
    :title="titles[kind] ?? ''"
    destroy-on-close
    width="560px"
    @cancel="kind = ''"
  >
    <div class="mb-3 text-xs text-gray-500">
      目标：{{
        isSingle && target
          ? `${target.name}（${target.host}）`
          : `已勾选 ${selectedIds.length} 台`
      }}
    </div>
    <div v-if="kind === 'media'">
      <div class="mb-3">
        <div class="mb-1 text-sm font-medium">ISO 镜像（镜像库）</div>
        <Select
          v-model:value="selectedIsoUrl"
          class="w-full"
          show-search
          option-filter-prop="label"
          :options="images.map((item) => ({
            label: `${item.name}（${item.storage_mode === 'reference' ? '路径引用' : '本地副本'}${item.validation === 'valid' ? ' · 已校验' : ''}）`,
            value: item.url,
            disabled: item.status === 'uploading' || item.validation === 'invalid' || item.validation === 'missing',
          }))"
          placeholder="请选择 ISO"
        />
      </div>
      <div class="mb-4 flex items-center justify-between">
        <span class="text-sm">卸载虚拟媒体（而非挂载）</span>
        <Switch v-model:checked="eject" />
      </div>
      <div class="text-xs text-gray-500">挂载地址：{{ selectedIsoUrl || '未选择' }}</div>
      <div class="mt-4 text-right">
        <Button @click="kind = ''">取消</Button>
        <Button class="ml-2" type="primary" :disabled="!eject && !selectedIsoUrl" @click="submitMedia">
          {{ eject ? '卸载' : '挂载' }}
        </Button>
      </div>
    </div>

    <div v-else-if="kind === 'boot-order'">
      <div class="mb-3 text-xs text-gray-500">
        {{ isSingle ? '读取当前引导顺序后，可调整部件类型和优先级。' : '批量设置将使用下方顺序，建议先单台验证。' }}
      </div>
      <div v-for="(item, index) in bootOrder" :key="`${item}-${index}`" class="mb-2 flex items-center gap-2">
        <span class="w-8 text-sm text-gray-500">{{ index + 1 }}.</span>
        <Select v-model:value="bootOrder[index]" :options="bootTypeOptions" class="min-w-0 flex-1" />
        <Button size="small" :disabled="index === 0" @click="moveBootType(index, -1)">上移</Button>
        <Button size="small" :disabled="index === bootOrder.length - 1" @click="moveBootType(index, 1)">下移</Button>
        <Button size="small" danger @click="removeBootType(index)">移除</Button>
      </div>
      <Button v-if="!bootLoading" class="mb-4" @click="addBootType">添加引导部件</Button>
      <div v-if="bootLoading" class="mb-4 text-sm text-gray-500">正在读取当前引导顺序…</div>
      <div class="text-right">
        <Space>
          <Button @click="kind = ''">取消</Button>
          <Button type="primary" :loading="bootLoading" :disabled="!bootOrder.length" @click="submitBootOrder">保存引导顺序</Button>
        </Space>
      </div>
    </div>
    <Form v-else />
  </Modal>
</template>
