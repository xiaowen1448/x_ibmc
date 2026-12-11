<script setup lang="ts">
import { Button, Space, Tag } from 'ant-design-vue';

defineProps<{ running: boolean; loading?: boolean }>();
const emit = defineEmits<{
  refresh: [];
  start: [];
  stop: [];
  restart: [];
}>();
</script>

<template>
  <div class="flex flex-wrap items-center justify-between gap-3">
    <Space wrap>
      <Tag :color="running ? 'green' : 'default'">{{ running ? '运行中' : '已停止' }}</Tag>
      <slot name="summary" />
    </Space>
    <Space wrap>
      <Button :loading="loading" @click="emit('refresh')">刷新</Button>
      <Button :disabled="running" :loading="loading" type="primary" @click="emit('start')">启动</Button>
      <Button :disabled="!running" :loading="loading" @click="emit('restart')">重启</Button>
      <Button :disabled="!running" :loading="loading" danger @click="emit('stop')">停止</Button>
    </Space>
  </div>
</template>
