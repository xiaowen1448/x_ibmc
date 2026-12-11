<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import { useVbenForm } from '#/adapter/form';

import { Alert, Modal, message } from 'ant-design-vue';

import {
  batchProvisionApi,
  getImageLibDirApi,
  listOsCatalogApi,
  type TaskItem,
} from '#/api';

/**
 * IBMC 装机：从镜像库选 ISO → 虚拟媒体挂载 → 一次性光驱引导 → 自动上电/重启。
 * 后端动作在 orchestrator._op_provision（cd 引导分支），逐台结果写入任务
 * result.per_bmc，页面「装机状态」列按 bmc_id 取用。
 */
defineOptions({ name: 'XibmcInstallModal' });

const open = defineModel<boolean>('open', { default: false });
const props = defineProps<{ selectedIds: string[] }>();
const emit = defineEmits<{ started: [task: TaskItem] }>();

interface IsoOption {
  label: string;
  value: string;
  size?: number;
}

const isos = ref<IsoOption[]>([]);
const osGroups = ref<{ label: string; options: { label: string; value: string }[] }[]>([]);
const submitting = ref(false);

const targetsText = computed(() => `已勾选 ${props.selectedIds.length} 台`);

function humanSize(bytes?: number): string {
  if (!bytes) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}

const [Form, formApi] = useVbenForm({
  commonConfig: { componentProps: { class: 'w-full' } },
  layout: 'vertical',
  schema: [
    {
      component: 'Select',
      fieldName: 'iso_name',
      label: 'ISO 镜像（镜像库）',
      rules: 'required',
      componentProps: {
        options: computed(() => isos.value),
        placeholder: '从镜像库选择 ISO',
        showSearch: true,
        optionFilterProp: 'label',
      },
    },
    {
      component: 'Select',
      fieldName: 'boot_method',
      label: '引导方式',
      defaultValue: 'cd',
      componentProps: {
        options: [
          { label: '虚拟光驱（CD）', value: 'cd' },
          { label: '网络引导（PXE）', value: 'pxe' },
        ],
      },
    },
    {
      component: 'Select',
      fieldName: 'os_id',
      label: '操作系统',
      componentProps: {
        options: computed(() => osGroups.value),
        placeholder: '可选，用于生成无人值守配置',
        showSearch: true,
        allowClear: true,
      },
    },
    {
      component: 'Input',
      fieldName: 'hostname',
      label: '主机名',
      componentProps: { placeholder: '可选，填写后按操作系统生成无人值守应答文件' },
    },
    {
      component: 'Switch',
      fieldName: 'auto_cleanup',
      label: '装完自动卸载 ISO 并重启',
      defaultValue: true,
      componentProps: {
        checkedChildren: '开',
        unCheckedChildren: '关',
      },
    },
    {
      component: 'InputNumber',
      fieldName: 'cleanup_delay_min',
      label: '卸载等待（分钟）',
      defaultValue: 30,
      componentProps: { min: 5, max: 240, step: 5, class: '!w-full' },
      dependencies: {
        show: (values: Record<string, any>) => Boolean(values.auto_cleanup),
        triggerFields: ['auto_cleanup'],
      },
    },
  ],
  handleSubmit: async (values) => {
    if (!props.selectedIds.length) {
      message.warning('请先勾选服务器');
      return;
    }
    submitting.value = true;
    try {
      const task = await batchProvisionApi({
        bmc_ids: props.selectedIds,
        iso_name: values.iso_name,
        os_id: values.os_id ?? '',
        hostname: values.hostname || undefined,
        boot_method: values.boot_method || 'cd',
        auto_cleanup: Boolean(values.auto_cleanup),
        cleanup_delay: Math.max(300, Number(values.cleanup_delay_min || 30) * 60),
      });
      message.success('装机任务已启动，进度见「装机状态」列与「任务」页');
      emit('started', task as TaskItem);
      open.value = false;
    } catch {
      /* 拦截器已提示 */
    } finally {
      submitting.value = false;
    }
  },
});

watch(open, async (value) => {
  if (!value) return;
  formApi.resetForm();
  formApi.setValues({ boot_method: 'cd' });
  try {
    const [dirRes, catalog] = await Promise.all([
      getImageLibDirApi(),
      listOsCatalogApi(),
    ]);
    isos.value = (dirRes.files ?? []).map((f: any) => ({
      label: `${f.name}${f.size ? `（${humanSize(f.size)}）` : ''}`,
      value: f.name,
      size: f.size,
    }));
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
  } catch {
    /* 忽略：退化为空下拉 */
  }
});
</script>

<template>
  <Modal
    v-model:open="open"
    :footer="null"
    :confirm-loading="submitting"
    destroy-on-close
    title="IBMC 装机"
    width="600px"
    @cancel="open = false"
  >
    <Alert
      class="mb-3"
      message="流程：从镜像库挂载 ISO 到虚拟媒体 → 修改一次性引导项（默认光驱优先）→ 自动上电 / 重启。ISO 由本机 HTTP 服务提供，BMC 需能从带外网访问本机地址。"
      type="info"
      show-icon
    />
    <Alert
      class="mb-3"
      message="Ubuntu Server 从虚拟光驱装完后，casper 卸载 /cdrom 会失败并停在「Please remove the installation medium, then press ENTER」（ISO 还挂着、机器上没有键盘）。保持「装完自动卸载 ISO 并重启」开启即可自动脱控：到时间后卸载 ISO、恢复硬盘启动并重启，机器直接进已装好的系统。卸载等待时间要大于实际装机耗时。"
      type="warning"
      show-icon
    />
    <div class="mb-3 text-xs text-gray-500">目标：{{ targetsText }}</div>
    <Form />
  </Modal>
</template>
