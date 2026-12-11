<script setup lang="ts">
import { ref } from 'vue';

import { IconifyIcon } from '@vben/icons';
import { TypographyLink, message } from 'ant-design-vue';

/**
 * 可复制文本。
 * 旧版 PXE 页面大量「复制地址」按钮（kernel/initrd 地址、安装源地址、
 * 应答文件地址、推送上传地址），这里收成一个组件。
 */
interface Props {
  text: string;
  /** 链接文案，缺省直接显示 text */
  label?: string;
  /** 超长时截断显示 */
  ellipsis?: boolean;
}

const props = withDefaults(defineProps<Props>(), { ellipsis: false });
const copied = ref(false);

async function copy() {
  if (!props.text) return;
  try {
    await navigator.clipboard.writeText(props.text);
    copied.value = true;
    setTimeout(() => (copied.value = false), 1500);
  } catch {
    // 剪贴板不可用（非 HTTPS / 权限被拒）时退回选中，让用户手动复制
    message.error('剪贴板不可用，请手动选中复制');
  }
}
</script>

<template>
  <TypographyLink class="!px-0" @click.stop="copy">
    <template #icon>
      <IconifyIcon v-if="copied" class="text-green-500" icon="lucide:check" />
      <IconifyIcon v-else icon="lucide:copy" />
    </template>
    <span :class="ellipsis ? 'inline-block max-w-60 align-bottom truncate' : ''">
      {{ label ?? text ?? '—' }}
    </span>
  </TypographyLink>
</template>
