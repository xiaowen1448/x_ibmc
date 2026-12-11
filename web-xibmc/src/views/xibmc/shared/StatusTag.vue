<script setup lang="ts">
import { computed } from 'vue';

import { Tag } from 'ant-design-vue';

/**
 * 状态徽章。
 * 旧版前端靠 `.status-badge` / `.badge` 两套 class + 手写映射，
 * 这里按 x_ibmc 的实际状态词表统一映射到 antd Tag 颜色。
 */
interface Props {
  status?: null | string;
  /** 覆盖自动映射的颜色 */
  color?: null | string;
  size?: 'small' | 'default';
}

const props = withDefaults(defineProps<Props>(), {
  status: '',
  size: 'default',
});

const COLOR_MAP: Record<string, string> = {
  // 通用
  ok: 'success',
  success: 'success',
  ready: 'success',
  running: 'processing',
  active: 'success',
  done: 'success',
  finished: 'success',
  completed: 'success',
  installed: 'success',
  pending: 'default',
  unknown: 'default',
  idle: 'default',
  stopped: 'default',
  disabled: 'default',
  // 进行中
  booting: 'processing',
  installing: 'processing',
  queued: 'processing',
  // 警告
  raid_ok: 'cyan',
  waiting: 'orange',
  warn: 'warning',
  partial: 'warning',
  // 失败
  error: 'error',
  failed: 'error',
  failure: 'error',
  // 其它
  online: 'success',
  offline: 'default',
  on: 'success',
  off: 'default',
};

const LABEL_MAP: Record<string, string> = {
  ok: '正常',
  success: '成功',
  ready: '就绪',
  running: '运行中',
  active: '已启用',
  done: '已完成',
  finished: '已完成',
  completed: '已完成',
  installed: '已装机',
  pending: '待处理',
  unknown: '未知',
  idle: '空闲',
  stopped: '已停止',
  disabled: '已禁用',
  booting: '引导中',
  installing: '安装中',
  queued: '排队中',
  raid_ok: 'RAID就绪',
  waiting: '等待中',
  error: '错误',
  failed: '失败',
  online: '在线',
  offline: '离线',
  on: '上电',
  off: '下电',
};

const tagColor = computed(() => props.color ?? COLOR_MAP[props.status ?? ''] ?? 'default');
const label = computed(() => LABEL_MAP[props.status ?? ''] ?? props.status ?? '—');
</script>

<template>
  <Tag :color="tagColor" class="!mx-0">
    {{ label }}
  </Tag>
</template>
