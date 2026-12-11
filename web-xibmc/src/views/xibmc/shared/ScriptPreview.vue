<script setup lang="ts">
import { ref } from 'vue';

import { Button, Select, Space, message } from 'ant-design-vue';

import { previewPlanScriptApi, saveInstallScriptApi } from '#/api';
import { downloadFile } from '#/api/download';

/**
 * 安装脚本预览 / 写入 unattended 目录 / 下载（装机方案用）。
 * 分区、密码、用户、时区、DNS 全部由后端按方案取，前端只选目标镜像。
 */

interface Props {
  /** 方案 id；0 表示方案还没保存，无法预览 */
  planId: number;
  /** 方案里存的 script_os_id（目标镜像） */
  osId?: string;
  /** 可选：直接指定 ISO 条目，优先级高于 osId */
  isoId?: number;
  /** 可选：临时覆盖网络（不落库） */
  network?: Record<string, any> | null;
  osOptions?: { label: string; value: string }[];
}

const props = withDefaults(defineProps<Props>(), {
  osId: '',
  isoId: 0,
  network: null,
  osOptions: () => [],
});

const scriptOs = ref('');
const preview = ref('');
const filename = ref('');
const previewOpen = ref(false);
const loading = ref(false);

function buildBody(): {
  plan_id: number;
  iso_id?: number;
  os_id?: string;
  network?: Record<string, any> | null;
} {
  const body: {
    plan_id: number;
    iso_id?: number;
    os_id?: string;
    network?: Record<string, any> | null;
  } = { plan_id: props.planId };
  if (props.isoId) body.iso_id = props.isoId;
  else if (scriptOs.value || props.osId) body.os_id = scriptOs.value || props.osId;
  if (props.network) body.network = props.network;
  return body;
}

async function run(action: 'preview' | 'save') {
  if (!props.planId) {
    message.warning('请先保存方案再预览脚本');
    return;
  }
  loading.value = true;
  try {
    if (action === 'preview') {
      const res = await previewPlanScriptApi(buildBody());
      preview.value = res.content ?? '';
      filename.value = res.filename ?? '';
      previewOpen.value = true;
      if (res.warnings?.length) message.warning(res.warnings.join('；'));
      return;
    }
    const res = await saveInstallScriptApi(buildBody());
    message.success(res.message ?? `已写入 ${res.filename ?? ''}`);
    await downloadFile(`/pxe/unattended/${res.filename}`, {
      filename: res.filename ?? 'install-script.txt',
    });
  } catch (error) {
    message.error((error as Error).message);
  } finally {
    loading.value = false;
  }
}

/** 下载：预览态没有落盘，用前端本地生成 */
async function download() {
  if (!props.planId) {
    message.warning('请先保存方案再下载脚本');
    return;
  }
  loading.value = true;
  try {
    const res = await previewPlanScriptApi(buildBody());
    const blob = new Blob([res.content ?? ''], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = res.filename ?? 'install-script.txt';
    link.click();
    URL.revokeObjectURL(url);
  } catch (error) {
    message.error((error as Error).message);
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-end gap-3">
      <div class="flex flex-col gap-1">
        <span class="text-xs text-gray-500">目标镜像（覆盖方案默认）</span>
        <Select
          v-model:value="scriptOs"
          :options="[{ label: '按方案默认', value: '' }, ...osOptions]"
          class="!w-56"
          placeholder="按方案默认"
          show-search
        />
      </div>
      <Space>
        <Button :loading="loading" @click="run('preview')">预览脚本</Button>
        <Button :loading="loading" type="primary" @click="run('save')">
          写入 unattended 目录
        </Button>
        <Button :loading="loading" @click="download">下载</Button>
      </Space>
    </div>

    <div v-if="previewOpen">
      <div class="mb-1 flex items-center">
        <span class="text-xs text-gray-500">渲染结果{{ filename ? `（${filename}）` : '' }}</span>
        <Button class="ml-auto" size="small" type="link" @click="previewOpen = false">关闭</Button>
      </div>
      <pre
        class="max-h-96 overflow-auto rounded-md bg-[#0f172a] p-3 text-xs leading-5 text-[#d4d4d4]"
      >{{ preview }}</pre>
    </div>
  </div>
</template>
