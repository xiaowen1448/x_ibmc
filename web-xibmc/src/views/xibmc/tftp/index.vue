<script setup lang="ts">
import { ref } from 'vue';

import { Page } from '@vben/common-ui';

import { TabPane, Tabs } from 'ant-design-vue';

import DhcpTab from './DhcpTab.vue';
import DnsTab from './DnsTab.vue';
import SntpTab from './SntpTab.vue';
import SyslogTab from './SyslogTab.vue';
import TftpClientTab from './TftpClientTab.vue';
import TftpServerTab from './TftpServerTab.vue';

defineOptions({ name: 'XibmcTftp' });

const activeTab = ref('tftp');
</script>

<template>
  <Page
    description="tftpd64 风格网络服务控制台：统一管理 TFTP、DHCP、DNS、SNTP、Syslog 服务器与 TFTP 客户端，所有服务与 PXE 配置隔离。"
    title="TFTP 服务"
  >
    <Tabs v-model:activeKey="activeTab" class="network-service-tabs">
      <TabPane key="tftp" tab="TFTP 服务器">
        <TftpServerTab />
      </TabPane>
      <TabPane key="dhcp" tab="DHCP 服务器">
        <DhcpTab />
      </TabPane>
      <TabPane key="dns" tab="DNS 服务器">
        <DnsTab />
      </TabPane>
      <TabPane key="sntp" tab="SNTP 服务器">
        <SntpTab />
      </TabPane>
      <TabPane key="syslog" tab="Syslog 服务器">
        <SyslogTab />
      </TabPane>
      <TabPane key="client" tab="TFTP 客户端">
        <TftpClientTab />
      </TabPane>
    </Tabs>
  </Page>
</template>

<style scoped>
.network-service-tabs :deep(.ant-tabs-nav) {
  margin-bottom: 16px;
}
</style>
