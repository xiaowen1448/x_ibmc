<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';

import { useRoute } from 'vue-router';

import { Page } from '@vben/common-ui';

import { Tabs } from 'ant-design-vue';

import DomesticGpuEnvironment from './domestic-environment.vue';
import NvidiaGpuEnvironment from './nvidia-environment.vue';

defineOptions({ name: 'XibmcGpu' });

const route = useRoute();
const activeTab = ref('nvidia');

function syncTab() {
  activeTab.value = route.query.tab === 'domestic' || route.query.tab === 'config' || route.query.tab === 'list' ? 'domestic' : 'nvidia';
}

watch(() => route.query, syncTab, { deep: true });
onMounted(syncTab);
</script>

<template>
  <Page description="GPU 驱动主机配置、安装任务与执行日志统一管理。" title="GPU驱动管理">
    <Tabs v-model:active-key="activeTab">
      <Tabs.TabPane key="nvidia" tab="NVIDIA GPU驱动管理">
        <NvidiaGpuEnvironment />
      </Tabs.TabPane>
      <Tabs.TabPane key="domestic" tab="昇腾GPU驱动管理">
        <DomesticGpuEnvironment />
      </Tabs.TabPane>
    </Tabs>
  </Page>
</template>
