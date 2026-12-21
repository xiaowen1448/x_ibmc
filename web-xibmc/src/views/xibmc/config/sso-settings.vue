<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Alert, Button, Card, Checkbox, Form, Input, message } from 'ant-design-vue';

import { getSsoConfigApi, saveSsoConfigApi, type SsoConfig } from '#/api';

defineOptions({ name: 'XibmcSsoSettings' });

const loading = ref(false);
const saving = ref(false);
const clientSecret = ref('');
const form = ref<SsoConfig>({
  enabled: false,
  provider: '企业单点登录',
  client_id: '',
  has_client_secret: false,
  authorization_url: '',
  token_url: '',
  userinfo_url: '',
  redirect_uri: '',
  scope: 'openid profile email',
  username_claim: 'preferred_username',
  real_name_claim: 'name',
});

async function load() {
  loading.value = true;
  try {
    form.value = await getSsoConfigApi();
  } finally {
    loading.value = false;
  }
}

async function save() {
  saving.value = true;
  try {
    form.value = await saveSsoConfigApi({ ...form.value, client_secret: clientSecret.value || undefined });
    clientSecret.value = '';
    message.success('单点登录配置已保存');
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <Card size="small" title="单点登录（SSO）" :loading="loading">
    <Alert class="mb-4" type="info" show-icon message="支持通用 OIDC/OAuth2 授权码流程。客户端密钥仅保存在服务端，保存后不会回传。" />
    <Form layout="vertical">
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Form.Item label="启用单点登录"><Checkbox v-model:checked="form.enabled">登录页显示单点登录入口</Checkbox></Form.Item>
        <Form.Item label="显示名称"><Input v-model:value="form.provider" placeholder="企业单点登录" /></Form.Item>
        <Form.Item label="Client ID" required><Input v-model:value="form.client_id" /></Form.Item>
        <Form.Item label="Client Secret">
          <Input.Password v-model:value="clientSecret" :placeholder="form.has_client_secret ? '已配置，留空表示不修改' : '请输入客户端密钥'" />
        </Form.Item>
        <Form.Item label="授权地址" required><Input v-model:value="form.authorization_url" placeholder="https://sso.example.com/authorize" /></Form.Item>
        <Form.Item label="令牌地址" required><Input v-model:value="form.token_url" placeholder="https://sso.example.com/token" /></Form.Item>
        <Form.Item label="用户信息地址" required><Input v-model:value="form.userinfo_url" placeholder="https://sso.example.com/userinfo" /></Form.Item>
        <Form.Item label="回调地址"><Input v-model:value="form.redirect_uri" placeholder="留空使用当前登录页地址" /></Form.Item>
        <Form.Item label="Scope"><Input v-model:value="form.scope" placeholder="openid profile email" /></Form.Item>
        <Form.Item label="用户名字段"><Input v-model:value="form.username_claim" placeholder="preferred_username" /></Form.Item>
        <Form.Item label="显示名字段"><Input v-model:value="form.real_name_claim" placeholder="name" /></Form.Item>
      </div>
      <Button :loading="saving" type="primary" @click="save">保存单点登录配置</Button>
    </Form>
  </Card>
</template>
