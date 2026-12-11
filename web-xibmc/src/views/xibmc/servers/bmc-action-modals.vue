<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import type { VbenFormSchema } from '#/adapter/form';
import { useVbenForm } from '#/adapter/form';

import { Modal, message } from 'ant-design-vue';

import {
  batchBiosApi,
  batchFirmwareApi,
  batchMediaApi,
  batchRaidApi,
  firmwareBmcApi,
  listBmcsApi,
  listImagesApi,
  mediaBmcApi,
  raidBmcApi,
  setBiosApi,
  type BmcItem,
} from '#/api';

/**
 * 单台 / 批量的四个破坏性动作弹窗：虚拟媒体、RAID、BIOS、固件。
 * 旧版用原生 prompt() 链式输入，这里改为结构化表单。
 */
defineOptions({ name: 'XibmcBmcActionModals' });

const kind = defineModel<'bios' | 'firmware' | 'media' | 'raid' | ''>('kind', {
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
};

const images = ref<string[]>([]);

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
      case 'media': {
        const payload = { iso_url: values.iso_url, eject: Boolean(values.eject) };
        if (isSingle.value) await mediaBmcApi(ids[0]!, payload);
        else await batchMediaApi(ids, values.iso_url, Boolean(values.eject));
        break;
      }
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
      return [
        {
          component: 'Select',
          fieldName: 'iso_name',
          label: 'ISO 镜像',
          componentProps: {
            options: [
              ...images.value.map((name) => ({ label: name, value: name })),
              { label: '手动输入 URL', value: '__manual__' },
            ],
            onChange: (value: string) => {
              if (value && value !== '__manual__') {
                formApi.setValues({ iso_url: `/media/iso/${value}` });
              }
            },
          },
        },
        {
          component: 'Input',
          fieldName: 'iso_url',
          label: 'ISO URL',
          rules: 'required',
          componentProps: { placeholder: 'http://host/media/iso/xxx.iso' },
        },
        { component: 'Switch', fieldName: 'eject', label: '卸载（而非挂载）' },
      ];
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
  try {
    const [imageRes] = await Promise.all([listImagesApi(), listBmcsApi()]);
    images.value = (imageRes.images ?? []).map((i) => i.name);
  } catch {
    /* 忽略 */
  }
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
    <Form />
  </Modal>
</template>
