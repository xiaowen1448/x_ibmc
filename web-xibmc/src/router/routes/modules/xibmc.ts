import type { RouteRecordRaw } from 'vue-router';

import { $t } from '#/locales';

/**
 * x_ibmc 控制台路由。
 * 「总览」是系统主页，仅展示系统能力模块入口。
 * 菜单自上而下顺序：总览 / IBMC配置 / 镜像库 / 网络服务 /
 *   任务 / 配置 / 压力测试 / 实施信息表。
 * 注意：vben 的菜单按 meta.order **升序**排列（order 小的显示在上方），
 * 因此本文件中越靠上的菜单 order 越小；数组书写顺序与显示顺序保持一致。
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
      icon: 'lucide:settings-2',
      order: 910,
      title: '操作系统配置',
    },
    name: 'XibmcServersOsConfig',
    path: '/xibmc/servers/os-config',
    component: () => import('#/views/xibmc/servers/os-config.vue'),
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
      icon: 'lucide:cpu',
      order: 925,
      title: 'GPU驱动管理',
    },
    name: 'XibmcGpuManagement',
    path: '/xibmc/gpu',
    component: () => import('#/views/xibmc/gpu/index.vue'),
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
      icon: 'lucide:database',
      order: 972,
      title: $t('page.xibmc.database'),
    },
    name: 'XibmcDatabase',
    path: '/xibmc/database',
    alias: ['/xibmc/database/config', '/xibmc/database/list'],
    component: () => import('#/views/xibmc/database/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:gauge',
      order: 951,
      title: $t('page.xibmc.stress'),
    },
    name: 'XibmcStress',
    path: '/xibmc/stress',
    alias: ['/xibmc/stress/local', '/xibmc/stress/remote', '/xibmc/stress/records'],
    component: () => import('#/views/xibmc/stress/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:table-2',
      order: 952,
      title: $t('page.xibmc.implementation'),
    },
    name: 'XibmcImplementation',
    path: '/xibmc/implementation',
    component: () => import('#/views/xibmc/implementation/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:scroll-text',
      order: 946,
      title: $t('page.xibmc.execution'),
    },
    name: 'XibmcExecutionLogs',
    path: '/xibmc/execution',
    component: () => import('#/views/xibmc/execution/index.vue'),
  },
  {
    meta: {
      icon: 'lucide:users',
      order: 947,
      title: $t('page.xibmc.users'),
    },
    name: 'XibmcUsers',
    path: '/xibmc/users',
    component: () => import('#/views/xibmc/users/index.vue'),
  },
];

export default xibmcRoutes;
