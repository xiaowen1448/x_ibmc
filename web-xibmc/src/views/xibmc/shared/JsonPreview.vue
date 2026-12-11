<script setup lang="ts">
import { computed, ref } from 'vue';

import { IconifyIcon } from '@vben/icons';
import { Button, message } from 'ant-design-vue';

/**
 * JSON / 长文本预览。
 *
 * 旧版的 `#task-detail`、`#lp-preview`、`#lp-preview-body` 都是
 * 「pre 块 + 展开/收起」，这里统一成带行数统计与一键复制的组件。
 */
interface Props {
  data: unknown;
  /** 标题，缺省显示「详情」 */
  title?: string;
  /** 超过多少行才允许折叠，默认 20 */
  collapseAfter?: number;
  maxHeight?: string;
}

const props = withDefaults(defineProps<Props>(), {
  title: '详情',
  collapseAfter: 20,
  maxHeight: '420px',
});

const text = computed(() => {
  if (props.data === null || props.data === undefined) return '';
  if (typeof props.data === 'string') return props.data;
  try {
    return JSON.stringify(props.data, null, 2);
  } catch {
    return String(props.data);
  }
});

const lines = computed(() => (text.value ? text.value.split('\n') : []));
const collapsible = computed(() => lines.value.length > props.collapseAfter);
const expanded = ref(false);
const shown = computed(() =>
  collapsible.value && !expanded.value
    ? lines.value.slice(0, props.collapseAfter)
    : lines.value,
);

async function copy() {
  try {
    await navigator.clipboard.writeText(text.value);
    message.success('已复制');
  } catch {
    message.error('复制失败');
  }
}
</script>

<template>
  <div v-if="text" class="json-preview">
    <div class="mb-2 flex items-center gap-2">
      <span class="text-xs text-gray-500">{{ title }}（{{ lines.length }} 行）</span>
      <div class="ml-auto flex gap-1">
        <Button v-if="collapsible" size="small" type="link" @click="expanded = !expanded">
          <template #icon>
            <IconifyIcon v-if="!expanded" icon="lucide:chevron-down" />
            <IconifyIcon v-else icon="lucide:chevron-up" />
          </template>
          {{ expanded ? '收起' : '展开全部' }}
        </Button>
        <Button size="small" type="link" @click="copy">复制</Button>
      </div>
    </div>
    <pre
      class="overflow-auto rounded-md bg-[#0f172a] p-3 text-xs leading-5 text-[#d4d4d4]"
      :style="{ maxHeight }"
    >{{ shown.join('\n') }}</pre>
  </div>
</template>
