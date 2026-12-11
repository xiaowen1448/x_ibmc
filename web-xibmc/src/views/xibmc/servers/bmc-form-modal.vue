<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import { useVbenForm } from '#/adapter/form';

import { Modal, message } from 'ant-design-vue';

import { createBmcApi, listVendorsApi } from '#/api';

defineOptions({ name: 'XibmcBmcFormModal' });

const open = defineModel<boolean>('open', { default: false });
const emit = defineEmits<{ added: [] }>();

const vendors = ref<Record<string, { label: string; default_username: string }>>({});

const vendorOptions = computed(() =>
  Object.entries(vendors.value).map(([key, info]) => ({
    label: `${info.label}（${key}）`,
    value: key,
  })),
);

const [Form, formApi] = useVbenForm({
  commonConfig: { componentProps: { class: 'w-full' } },
  layout: 'vertical',
  schema: [
    {
      component: 'Input',
      fieldName: 'name',
      label: '名称',
      rules: 'required',
      componentProps: { placeholder: 'bmc-01' },
    },
    {
      component: 'Input',
      fieldName: 'host',
      label: '地址',
      rules: 'required',
      componentProps: { placeholder: '192.168.0.10' },
    },
    {
      component: 'Select',
      fieldName: 'vendor',
      label: '厂商',
      rules: 'required',
      componentProps: {
        options: vendorOptions,
        onChange: (value: string) => {
          const info = vendors.value[value];
          if (info?.default_username) {
            formApi.setValues({ username: info.default_username });
          }
        },
      },
    },
    { component: 'Input', fieldName: 'username', label: '用户名', componentProps: { placeholder: '留空按厂商默认' } },
    {
      component: 'InputPassword',
      fieldName: 'password',
      label: '密码',
      componentProps: { placeholder: '留空按厂商默认凭据解析' },
    },
  ],
  handleSubmit: async (values) => {
    await createBmcApi({
      name: values.name,
      host: values.host,
      vendor: values.vendor,
      username: values.username,
      password: values.password,
    });
    message.success('已添加');
    open.value = false;
    emit('added');
  },
});

watch(
  open,
  async (value) => {
    if (!value) return;
    formApi.resetForm();
    if (Object.keys(vendors.value).length) return;
    try {
      vendors.value = await listVendorsApi();
    } catch {
      /* 忽略 */
    }
  },
  { immediate: true },
);
</script>

<template>
  <Modal
    v-model:open="open"
    :footer="null"
    destroy-on-close
    title="新增 BMC"
    width="520px"
    @cancel="open = false"
  >
    <Form />
  </Modal>
</template>
