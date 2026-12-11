<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import type { VbenFormSchema } from '#/adapter/form';
import { useVbenForm } from '#/adapter/form';

import { Modal, message } from 'ant-design-vue';

import {
  batchProvisionApi,
  createCollectTaskApi,
  createPxeInstallTaskApi,
  createRaidTaskApi,
  listImagesApi,
  listOsCatalogApi,
  type BmcItem,
} from '#/api';

defineOptions({ name: 'XibmcTaskCreateModal' });

const open = defineModel<boolean>('open', { default: false });
const props = defineProps<{ bmcs: BmcItem[] }>();
const emit = defineEmits<{ created: [] }>();

type Kind = 'collect' | 'provision' | 'pxe_install' | 'raid';

const kind = ref<Kind>('provision');
const osGroups = ref<{ label: string; options: { label: string; value: string }[] }[]>([]);
const images = ref<string[]>([]);

const bmcOptions = computed(() =>
  props.bmcs.map((b) => ({ label: `${b.name}（${b.host}）`, value: b.id })),
);

const raidLevels = ['RAID0', 'RAID1', 'RAID5', 'RAID6', 'RAID10', 'RAID50'];

function baseSchema(): VbenFormSchema[] {
  return [
    {
      component: 'Select',
      fieldName: 'kind',
      label: '任务类型',
      rules: 'required',
      componentProps: {
        options: [
          { label: '装机 provision', value: 'provision' },
          { label: '配置 RAID raid', value: 'raid' },
          { label: '获取机器配置 collect', value: 'collect' },
          { label: 'PXE安装 pxe_install', value: 'pxe_install' },
        ],
        onChange: (value: string) => {
          kind.value = value as Kind;
          formApi.updateSchema([...baseSchema(), ...kindSchema()]);
        },
      },
    },
    {
      component: 'Select',
      fieldName: 'bmc_ids',
      label: '目标服务器',
      componentProps: {
        mode: 'multiple',
        options: bmcOptions.value,
        placeholder: '可多选',
      },
      dependencies: {
        show: () => kind.value !== 'pxe_install',
        triggerFields: ['kind'],
      },
    },
  ];
}

function kindSchema(): VbenFormSchema[] {
  switch (kind.value) {
    case 'provision':
      return [
        {
          component: 'Select',
          fieldName: 'os_id',
          label: '操作系统',
          componentProps: { options: osGroups.value, showSearch: true },
        },
        {
          component: 'Select',
          fieldName: 'iso_name',
          label: 'ISO 镜像',
          componentProps: {
            options: images.value.map((n) => ({ label: n, value: n })),
            showSearch: true,
          },
        },
        {
          component: 'Input',
          fieldName: 'hostname',
          label: '主机名前缀',
          componentProps: { placeholder: '如 node-' },
        },
      ];
    case 'raid':
      return [
        {
          component: 'Select',
          fieldName: 'level',
          label: 'RAID 级别',
          componentProps: {
            options: raidLevels.map((v) => ({ label: v, value: v.toLowerCase() })),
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
          componentProps: { placeholder: '如 1I:1:1,1I:1:2' },
        },
        {
          component: 'Input',
          fieldName: 'name',
          label: '卷名',
          componentProps: { placeholder: '留空自动命名' },
        },
      ];
    case 'collect':
      return [
        {
          component: 'Alert',
          fieldName: '_collect_hint',
          label: '说明',
          componentProps: {
            message:
              '采集所选服务器的硬件配置（CPU / 内存 / RAID / 网卡 / PCIe / 电源 / 传感器），结果写入任务详情。',
            type: 'info',
            showIcon: true,
          },
        },
      ];
    case 'pxe_install':
      return [
        {
          component: 'Select',
          fieldName: 'iso_name',
          label: 'ISO 镜像',
          componentProps: {
            options: images.value.map((n) => ({ label: n, value: n })),
            showSearch: true,
          },
        },
        { component: 'Input', fieldName: 'kernel', label: 'Kernel 路径', rules: 'required' },
        { component: 'Input', fieldName: 'initrd', label: 'Initrd 路径', rules: 'required' },
        {
          component: 'Input',
          fieldName: 'append',
          label: '内核附加参数',
          componentProps: { placeholder: 'inst.repo=…' },
        },
      ];
    default:
      return [];
  }
}

const [Form, formApi] = useVbenForm({
  commonConfig: { componentProps: { class: 'w-full' } },
  layout: 'vertical',
  schema: [...baseSchema(), ...kindSchema()],
  handleSubmit: async (values) => {
    switch (values.kind) {
      case 'provision':
        await batchProvisionApi({
          bmc_ids: values.bmc_ids ?? [],
          os_id: values.os_id,
          iso_name: values.iso_name,
          hostname: values.hostname,
        });
        break;
      case 'raid':
        await createRaidTaskApi({
          bmc_ids: values.bmc_ids ?? [],
          spec: {
            controller: values.controller || undefined,
            level: values.level,
            drives: (values.drives || '')
              .split(',')
              .map((s: string) => s.trim())
              .filter(Boolean),
            name: values.name || undefined,
          },
        });
        break;
      case 'collect':
        await createCollectTaskApi({ bmc_ids: values.bmc_ids ?? [] });
        break;
      case 'pxe_install':
        await createPxeInstallTaskApi({
          iso_name: values.iso_name,
          kernel: values.kernel,
          initrd: values.initrd,
          append: values.append ?? '',
        });
        break;
    }
    message.success('任务已创建');
    open.value = false;
    emit('created');
  },
});

watch(open, async (value) => {
  if (!value) return;
  kind.value = 'provision';
  formApi.resetForm();
  formApi.setValues({ kind: 'provision' });
  formApi.updateSchema([...baseSchema(), ...kindSchema()]);
  try {
    const [catalog, imageRes] = await Promise.all([
      listOsCatalogApi(),
      listImagesApi(),
    ]);
    const grouped = (catalog.grouped ?? {}) as Record<
      string,
      { id?: string; name: string; os_id?: string }[]
    >;
    osGroups.value = Object.entries(grouped).map(([family, items]) => ({
      label: family,
      options: items.map((item) => ({
        label: item.name,
        value: item.os_id ?? item.id ?? item.name,
      })),
    }));
    images.value = (imageRes.images ?? []).map((i) => i.name);
    formApi.updateSchema([...baseSchema(), ...kindSchema()]);
  } catch {
    /* 忽略：退化为手工输入 */
  }
});
</script>

<template>
  <Modal
    v-model:open="open"
    :footer="null"
    destroy-on-close
    title="新建任务"
    width="600px"
    @cancel="open = false"
  >
    <Form />
  </Modal>
</template>
