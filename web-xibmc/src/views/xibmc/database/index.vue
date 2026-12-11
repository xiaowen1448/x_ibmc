<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';

import { useRoute } from 'vue-router';

import { Page } from '@vben/common-ui';

import { Tabs } from 'ant-design-vue';

import DatabaseConfig from './config.vue';
import DatabaseList from './list.vue';

defineOptions({ name: 'XibmcDatabase' });

const route = useRoute();
const activeTab = ref('list');

function syncTab() {
  activeTab.value = route.query.tab === 'config' ? 'config' : 'list';
}

watch(() => route.query.tab, syncTab);
onMounted(syncTab);
</script>

<template>
  <Page description="openGauss 新建主机、安装配置、任务列表与日志统一管理。" title="数据库安装">
    <Tabs v-model:active-key="activeTab">
      <Tabs.TabPane key="list" tab="安装列表">
        <DatabaseList embedded />
      </Tabs.TabPane>
      <Tabs.TabPane key="config" tab="新建主机 / 安装配置">
        <DatabaseConfig embedded />
      </Tabs.TabPane>
    </Tabs>
  </Page>
</template>
