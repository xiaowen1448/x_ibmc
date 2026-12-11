<script setup lang="ts">
import { Result } from 'ant-design-vue';

defineOptions({ name: 'XibmcPlaceholder' });
</script>

<template>
  <div class="p-5">
    <Result status="info" title="页面迁移中">
      <template #subTitle>
        该页面正在从旧版界面迁移到 vben-admin，将在后续阶段完成。
      </template>
    </Result>
  </div>
</template>
