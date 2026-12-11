<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';

import { useRoute } from 'vue-router';

import { Page } from '@vben/common-ui';

import { Tabs } from 'ant-design-vue';

import GpuConfig from './config.vue';
import GpuList from './list.vue';

defineOptions({ name: 'XibmcGpu' });

const route = useRoute();
const activeTab = ref('list');

function syncTab() {
  activeTab.value = route.query.tab === 'config' ? 'config' : 'list';
}

watch(() => route.query.tab, syncTab);
onMounted(syncTab);
</script>

<template>
  <Page description="GPU 驱动主机配置、安装任务与执行日志统一管理。" title="GPU 驱动">
    <Tabs v-model:active-key="activeTab">
      <Tabs.TabPane key="list" tab="配置列表">
        <GpuList embedded />
      </Tabs.TabPane>
      <Tabs.TabPane key="config" tab="新建配置 / 安装">
        <GpuConfig embedded />
      </Tabs.TabPane>
    </Tabs>
  </Page>
</template>
