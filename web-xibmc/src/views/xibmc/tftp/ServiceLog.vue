<script setup lang="ts">
withDefaults(defineProps<{ logs: any[]; height?: string }>(), { height: '220px' });
</script>

<template>
  <div
    class="overflow-auto rounded-md bg-[#18181b] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"
    :style="{ height }"
  >
    <div v-for="(item, index) in logs" :key="index">
      <span class="text-[#6a9955]">{{ new Date(item.time * 1000).toLocaleTimeString() }}</span>
      <span :class="item.level === 'error' ? 'text-[#f48771]' : item.level === 'warn' ? 'text-[#dcdcaa]' : ''">
        [{{ item.level }}] {{ item.message }}
      </span>
    </div>
    <div v-if="!logs.length" class="text-gray-500">暂无日志</div>
  </div>
</template>
