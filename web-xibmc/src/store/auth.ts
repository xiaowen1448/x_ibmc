import type { Recordable, UserInfo } from '@vben/types';

import { ref } from 'vue';
import { useRouter } from 'vue-router';

import { LOGIN_PATH } from '@vben/constants';
import { resetAllStores, useAccessStore, useUserStore } from '@vben/stores';

import { defineStore } from 'pinia';

/**
 * x_ibmc 为内网运维工具，没有账号体系。
 * 这里用本地固定身份绕过 vben 的登录/权限流程：
 * 所有路由对“超级管理员”可见，登出只是清空本地存储。
 */
const LOCAL_USER: UserInfo = {
  avatar: '',
  desc: '本地运维身份',
  homePath: '/xibmc/overview',
  realName: 'x_ibmc',
  roles: ['super'],
  token: 'local',
  userId: 'local',
  username: 'x_ibmc',
};

export const useAuthStore = defineStore('auth', () => {
  const accessStore = useAccessStore();
  const userStore = useUserStore();
  const router = useRouter();

  const loginLoading = ref(false);

  async function authLogin(
    _params: Recordable<any>,
    onSuccess?: () => Promise<void> | void,
  ) {
    accessStore.setAccessToken('local');
    userStore.setUserInfo(LOCAL_USER);
    accessStore.setAccessCodes(['*']);
    if (onSuccess) {
      await onSuccess();
    } else {
      await router.push('/xibmc/overview');
    }
    return { userInfo: LOCAL_USER };
  }

  async function logout(redirect: boolean = true) {
    resetAllStores();
    if (redirect) {
      await router.replace({ path: LOGIN_PATH });
    }
  }

  async function fetchUserInfo() {
    userStore.setUserInfo(LOCAL_USER);
    return LOCAL_USER;
  }

  function $reset() {
    loginLoading.value = false;
  }

  return {
    $reset,
    authLogin,
    fetchUserInfo,
    loginLoading,
    logout,
  };
});
