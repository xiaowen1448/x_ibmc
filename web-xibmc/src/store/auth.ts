import type { Recordable, UserInfo } from '@vben/types';

import { ref } from 'vue';
import { useRouter } from 'vue-router';

import { LOGIN_PATH } from '@vben/constants';
import { resetAllStores, useAccessStore, useUserStore } from '@vben/stores';

import { defineStore } from 'pinia';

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
    params: Recordable<any>,
    onSuccess?: () => Promise<void> | void,
  ) {
    const username = String(params?.username || 'x_ibmc').trim() || 'x_ibmc';
    const userInfo: UserInfo = {
      ...LOCAL_USER,
      username,
      realName: username,
      desc: '本地运维身份',
    };
    accessStore.setAccessToken('local');
    userStore.setUserInfo(userInfo);
    accessStore.setAccessCodes(['*']);
    if (onSuccess) {
      await onSuccess();
    } else {
      await router.push('/xibmc/overview');
    }
    return { userInfo };
  }

  async function authSsoLogin(
    ssoUser: { username: string; realName: string; desc?: string },
    onSuccess?: () => Promise<void> | void,
  ) {
    const userInfo: UserInfo = {
      ...LOCAL_USER,
      username: ssoUser.username,
      realName: ssoUser.realName || ssoUser.username,
      desc: ssoUser.desc || '单点登录用户',
      token: 'sso',
    };
    accessStore.setAccessToken('sso');
    userStore.setUserInfo(userInfo);
    accessStore.setAccessCodes(['*']);
    if (onSuccess) {
      await onSuccess();
    } else {
      await router.push('/xibmc/overview');
    }
    return { userInfo };
  }

  async function logout(redirect: boolean = true) {
    resetAllStores();
    if (redirect) {
      await router.replace({ path: LOGIN_PATH });
    }
  }

  async function fetchUserInfo() {
    const current = userStore.userInfo || LOCAL_USER;
    userStore.setUserInfo(current);
    return current;
  }

  function $reset() {
    loginLoading.value = false;
  }

  return {
    $reset,
    authLogin,
    authSsoLogin,
    fetchUserInfo,
    loginLoading,
    logout,
  };
});
