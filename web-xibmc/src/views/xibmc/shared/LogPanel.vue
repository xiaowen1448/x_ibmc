<script setup lang="ts">
import { onMounted, ref, useTemplateRef } from 'vue';

import { IconifyIcon } from '@vben/icons';
import { Button, Checkbox, InputNumber } from 'ant-design-vue';

import { useLogStream } from '#/composables/useLogStream';
import { usePolling } from '#/composables/usePolling';

/**
 * 终端风格日志面板。
 * 对应旧版 PXE 服务日志（`#lp-log-output`）与远端服务日志（`#pxe-log-output`）：
 * 行数控制 + 实时刷新开关 + 深色等宽渲染。
 */
interface Props {
  /** 拉取日志的函数，返回 string[] 或 { logs: {level,message,time}[] } */
  fetcher: (limit: number) => Promise<any>;
  /** 轮询间隔，默认 2000（与旧版一致） */
  interval?: number;
  defaultLimit?: number;
  height?: string;
}

const props = withDefaults(defineProps<Props>(), {
  interval: 2000,
  defaultLimit: 100,
  height: '420px',
});

const scrollRef = useTemplateRef<HTMLElement>('scroll');
const { entries, appendMany, clear } = useLogStream({ scrollTarget: scrollRef });
const limit = ref(props.defaultLimit);
const live = ref(false);

function toLines(data: any): string[] {
  const fmt = (item: any) =>
    typeof item === 'string'
      ? item
      : `[${item?.level ?? 'info'}] ${item?.message ?? ''}`;
  if (Array.isArray(data)) return data.map(fmt);
  if (Array.isArray(data?.logs)) return data.logs.map(fmt);
  // 后端偶发返回对象 / 字符串（例如 { detail } 错误体被当成日志），不要在这里抛异常
  if (data && typeof data === 'object') {
    if (typeof data.detail === 'string') return [`[err] ${data.detail}`];
    return [];
  }
  return [];
}

async function load() {
  let data: any;
  try {
    data = await props.fetcher(limit.value);
  } catch (error: any) {
    clear();
    appendMany([`[err] 日志拉取失败：${error?.message ?? '未知错误'}`]);
    return;
  }
  clear();
  appendMany(toLines(data));
}

usePolling(load, { interval: props.interval, enabled: live });

onMounted(load);
</script>

<template>
  <div class="flex flex-col gap-2">
    <div class="flex flex-wrap items-center gap-3">
      <span class="flex items-center gap-1 text-xs text-gray-500">
        行数
        <InputNumber
          v-model:value="limit"
          :max="500"
          :min="10"
          :step="10"
          class="!w-24"
          size="small"
          @change="load"
        />
      </span>
      <Checkbox v-model:checked="live">实时刷新</Checkbox>
      <Button size="small" @click="load">刷新日志</Button>
      <Button size="small" type="text" @click="clear">
        <template #icon>
          <IconifyIcon icon="lucide:eraser" />
        </template>
        清空
      </Button>
    </div>
    <div
      ref="scroll"
      class="overflow-auto rounded-md bg-[#18181b] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"
      :style="{ height }"
    >
      <div v-for="line in entries" :key="line.id">
        <span class="text-[#6a9955]">{{ line.time }}</span>
        <span v-if="line.source" class="text-[#569cd6]"> [{{ line.source }}]</span>
        <span :class="line.level === 'err' ? 'text-[#f48771]' : line.level === 'ok' ? 'text-[#4ec9b0]' : ''">
          {{ line.text }}
        </span>
        <pre
          v-if="line.detail"
          class="text-[#9cdcfe]"
        >{{ line.detail }}</pre>
      </div>
      <div v-if="!entries.length" class="text-gray-500">暂无日志</div>
    </div>
  </div>
</template>
