<script lang="ts" setup>
import type { VbenFormSchema } from '@vben/common-ui';

import { computed, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { AuthenticationLogin, z } from '@vben/common-ui';
import { $t } from '@vben/locales';
import { Button, message } from 'ant-design-vue';

import { exchangeSsoCodeApi, getSsoConfigApi, getSsoLoginUrlApi, type SsoConfig } from '#/api';
import { useAuthStore } from '#/store';

defineOptions({ name: 'Login' });

const authStore = useAuthStore();
const route = useRoute();
const router = useRouter();
const ssoConfig = ref<SsoConfig | null>(null);
const ssoLoading = ref(false);

const formSchema = computed((): VbenFormSchema[] => [
  {
    component: 'VbenInput',
    componentProps: { placeholder: $t('authentication.usernameTip') },
    fieldName: 'username',
    label: $t('authentication.username'),
    defaultValue: 'x_ibmc',
    rules: z.string().min(1, { message: $t('authentication.usernameTip') }),
  },
  {
    component: 'VbenInputPassword',
    componentProps: { placeholder: $t('authentication.passwordTip') },
    fieldName: 'password',
    label: $t('authentication.password'),
    defaultValue: 'x_ibmc',
    rules: z.string().min(1, { message: $t('authentication.passwordTip') }),
  },
]);

function redirectUri() {
  return ssoConfig.value?.redirect_uri || `${window.location.origin}/#/auth/login`;
}

async function ssoLogin() {
  ssoLoading.value = true;
  try {
    const result = await getSsoLoginUrlApi(redirectUri());
    sessionStorage.setItem('XIBMC_SSO_STATE', result.state);
    window.location.assign(result.url);
  } catch (error: any) {
    message.error(error?.message || '单点登录跳转失败');
  } finally {
    ssoLoading.value = false;
  }
}

async function finishLogin(target = '/xibmc/overview') {
  const redirect = typeof route.query.redirect === 'string' ? decodeURIComponent(route.query.redirect) : target;
  await router.replace(redirect || target);
}

async function handleSsoCallback() {
  const code = typeof route.query.code === 'string' ? route.query.code : '';
  const state = typeof route.query.state === 'string' ? route.query.state : '';
  if (!code || !state) return;
  ssoLoading.value = true;
  try {
    const result = await exchangeSsoCodeApi({ code, state, redirect_uri: redirectUri() });
    sessionStorage.removeItem('XIBMC_SSO_STATE');
    await authStore.authSsoLogin(result.user);
    await finishLogin();
  } catch (error: any) {
    message.error(error?.message || '单点登录失败');
  } finally {
    ssoLoading.value = false;
  }
}

onMounted(async () => {
  ssoConfig.value = await getSsoConfigApi().catch(() => null);
  await handleSsoCallback();
});
</script>

<template>
  <AuthenticationLogin
    :form-schema="formSchema"
    :loading="authStore.loginLoading || ssoLoading"
    :show-code-login="false"
    :show-forget-password="false"
    :show-qrcode-login="false"
    :show-register="false"
    :show-third-party-login="false"
    @submit="authStore.authLogin"
  >
    <template #third-party-login>
      <Button v-if="ssoConfig?.enabled" :loading="ssoLoading" block class="mt-3" @click="ssoLogin">
        {{ ssoConfig.provider || '单点登录' }}
      </Button>
    </template>
  </AuthenticationLogin>
</template>
