import type { RouteRecordRaw } from 'vue-router';

import { $t } from '#/locales';

/**
 * x_ibmc 控制台路由。
 * 「总览」是系统主页（介绍本系统做什么 + 各模块入口 + 实时状态）。
 * 菜单自上而下顺序：总览 / 服务器配置 / 接口配置 / 镜像库 / PXE服务端 /
 *   任务 / 配置 / 默认密码 / GPU驱动 / 压力测试 / 日志拉取 / 记录 / 售后技术支持。
 * 注意：vben 的菜单按 meta.order **升序**排列（order 小的显示在上方），
 * 因此本文件中越靠上的菜单 order 越小；数组书写顺序与显示顺序保持一致。
 * 旧版「PXE服务端」内的本机/远程模式 chips 在这里展开为二级菜单。
 */
const xibmcRoutes: RouteRecordRaw[] = [
  {
    meta: {
      icon: 'lucide:layout-dashboard',
      order: 890,
      title: $t('page.xibmc.overview'),
    },
    name: 'XibmcOverview',
    path: '/xibmc/overview',
    component: () => import('#/views/xibmc/home/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:server',
      order: 900,
      title: $t('page.xibmc.servers'),
    },
    name: 'XibmcServers',
    path: '/xibmc/servers',
    component: () => import('#/views/xibmc/servers/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:plug-zap',
      order: 910,
      title: $t('page.xibmc.apitest'),
    },
    name: 'XibmcApitest',
    path: '/xibmc/apitest',
    component: () => import('#/views/xibmc/apitest/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:hard-drive-download',
      order: 920,
      title: $t('page.xibmc.images'),
    },
    name: 'XibmcImages',
    path: '/xibmc/images',
    component: () => import('#/views/xibmc/images/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:server',
      order: 930,
      title: $t('page.xibmc.pxe'),
    },
    name: 'XibmcPxe',
    path: '/xibmc/pxe',
    redirect: '/xibmc/pxe/service',
    children: [
      {
        meta: { title: $t('page.xibmc.pxeService') },
        name: 'XibmcPxeService',
        path: '/xibmc/pxe/service',
        component: () => import('#/views/xibmc/pxe/service/index.vue'),
      },
      {
        meta: { title: $t('page.xibmc.pxeMenu') },
        name: 'XibmcPxeMenu',
        path: '/xibmc/pxe/menu',
        component: () => import('#/views/xibmc/pxe/menu/index.vue'),
      },
      {
        meta: { title: $t('page.xibmc.pxeClients') },
        name: 'XibmcPxeClients',
        path: '/xibmc/pxe/clients',
        component: () => import('#/views/xibmc/pxe/clients/index.vue'),
      },
    ],
  },
  {
    meta: {
      icon: 'lucide:network',
      order: 932,
      title: $t('page.xibmc.dhcp'),
    },
    name: 'XibmcDhcp',
    path: '/xibmc/dhcp',
    component: () => import('#/views/xibmc/dhcp/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:folder-sync',
      order: 934,
      title: $t('page.xibmc.tftp'),
    },
    name: 'XibmcTftp',
    path: '/xibmc/tftp',
    component: () => import('#/views/xibmc/tftp/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:settings',
      order: 950,
      title: $t('page.xibmc.config'),
    },
    name: 'XibmcConfig',
    path: '/xibmc/config',
    component: () => import('#/views/xibmc/config/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:key-round',
      order: 960,
      title: $t('page.xibmc.cred'),
    },
    name: 'XibmcCred',
    path: '/xibmc/cred',
    component: () => import('#/views/xibmc/cred/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:cpu',
      order: 970,
      title: $t('page.xibmc.gpu'),
    },
    name: 'XibmcGpu',
    path: '/xibmc/gpu',
    redirect: '/xibmc/gpu/config',
    children: [
      {
        meta: { title: '安装配置' },
        name: 'XibmcGpuConfig',
        path: '/xibmc/gpu/config',
        component: () => import('#/views/xibmc/gpu/index.vue'),
      },
      {
        meta: { title: '配置列表' },
        name: 'XibmcGpuList',
        path: '/xibmc/gpu/list',
        component: () => import('#/views/xibmc/gpu/list.vue'),
      },
    ],
  },
  {
    meta: {
      icon: 'lucide:database',
      order: 972,
      title: $t('page.xibmc.database'),
    },
    name: 'XibmcDatabase',
    path: '/xibmc/database',
    redirect: '/xibmc/database/config',
    children: [
      {
        meta: { title: '安装配置' },
        name: 'XibmcDatabaseConfig',
        path: '/xibmc/database/config',
        component: () => import('#/views/xibmc/database/index.vue'),
      },
      {
        meta: { title: '安装列表' },
        name: 'XibmcDatabaseList',
        path: '/xibmc/database/list',
        component: () => import('#/views/xibmc/database/list.vue'),
      },
    ],
  },
  {
    meta: {
      icon: 'lucide:gauge',
      order: 975,
      title: $t('page.xibmc.stress'),
    },
    name: 'XibmcStress',
    path: '/xibmc/stress',
    alias: ['/xibmc/stress/local', '/xibmc/stress/remote', '/xibmc/stress/records'],
    component: () => import('#/views/xibmc/stress/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:file-text',
      order: 980,
      title: $t('page.xibmc.logpull'),
    },
    name: 'XibmcLogpull',
    path: '/xibmc/logpull',
    component: () => import('#/views/xibmc/logpull/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:life-buoy',
      order: 1000,
      title: $t('page.xibmc.support'),
    },
    name: 'XibmcSupport',
    path: '/xibmc/support',
    redirect: '/xibmc/support/query',
    children: [
      {
        meta: { title: $t('page.xibmc.supportQuery') },
        name: 'XibmcSupportQuery',
        path: '/xibmc/support/query',
        component: () => import('#/views/xibmc/support/query/index.vue'),
      },
      {
        meta: { title: $t('page.xibmc.supportEntry') },
        name: 'XibmcSupportEntry',
        path: '/xibmc/support/entry',
        component: () => import('#/views/xibmc/support/entry/index.vue'),
      },
    ],
  },
  {
    meta: {
      icon: 'lucide:table-2',
      order: 1010,
      title: $t('page.xibmc.implementation'),
    },
    name: 'XibmcImplementation',
    path: '/xibmc/implementation',
    component: () => import('#/views/xibmc/implementation/index.vue'),
  },
];

export default xibmcRoutes;
