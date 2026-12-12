import { createApp, watchEffect } from 'vue';

import { registerAccessDirective } from '@vben/access';
import { registerLoadingDirective } from '@vben/common-ui/es/loading';
import { preferences } from '@vben/preferences';
import { initStores } from '@vben/stores';
import '@vben/styles';
import '@vben/styles/antd';

import '#/styles/global.css';

import { useTitle } from '@vueuse/core';

import { $t, setupI18n } from '#/locales';

import { initComponentAdapter } from './adapter/component';
import { initSetupVbenForm } from './adapter/form';
import App from './app.vue';
import { router } from './router';

async function bootstrap(namespace: string) {
  // 初始化组件适配器
  await initComponentAdapter();

  // 初始化表单组件
  await initSetupVbenForm();

  // // 设置弹窗的默认配置
  // setDefaultModalProps({
  //   fullscreenButton: false,
  // });
  // // 设置抽屉的默认配置
  // setDefaultDrawerProps({
  //   zIndex: 1020,
  // });

  const app = createApp(App);

  // 注册v-loading指令
  registerLoadingDirective(app, {
    loading: 'loading', // 在这里可以自定义指令名称，也可以明确提供false表示不注册这个指令
    spinning: 'spinning',
  });

  // 国际化 i18n 配置
  await setupI18n(app);

  // 配置 pinia-tore
  await initStores(app, { namespace });

  // x_ibmc 无账号体系：预置本地访问令牌，路由守卫直接放行
  const { useAccessStore, useUserStore } = await import('@vben/stores');
  const accessStore = useAccessStore();
  const userStore = useUserStore();
  if (!accessStore.accessToken) {
    accessStore.setAccessToken('local');
    accessStore.setAccessCodes(['*']);
  }
  if (!userStore.userInfo) {
    userStore.setUserInfo({
      avatar: '',
      desc: '本地运维身份',
      homePath: '/xibmc/overview',
      realName: 'x_ibmc',
      roles: ['super'],
      token: 'local',
      userId: 'local',
      username: 'x_ibmc',
    });
  }

  // 安装权限指令
  registerAccessDirective(app);

  // 初始化 tippy
  const { initTippy } = await import('@vben/common-ui/es/tippy');
  initTippy(app);

  // 配置路由及路由守卫
  app.use(router);

  // 配置Motion插件
  const { MotionPlugin } = await import('@vben/plugins/motion');
  app.use(MotionPlugin);

  // 界面品牌（左上角 logo / 名称 / 标题）：后端可自定义，启动时写进 preferences。
  // 放在 mount 之前，避免先闪一下默认值；失败不阻塞启动。
  const { initBrand, brandTitle } = await import('./brand');
  await initBrand();

  // 动态更新标题
  watchEffect(() => {
    if (preferences.app.dynamicTitle) {
      const routeTitle = router.currentRoute.value.meta?.title;
      const pageTitle =
        (routeTitle ? `${$t(routeTitle)} - ` : '') + brandTitle();
      useTitle(pageTitle);
    }
  });

  app.mount('#app');
}

export { bootstrap };
