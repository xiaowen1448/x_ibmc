<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import { Button, Card, Input, Tabs, message } from 'ant-design-vue';

import { getBrandSettingsApi, getCredentialsApi, listStressSourcesApi, saveBrandSettingsApi, uploadBrandLogoApi, deleteBrandLogoApi } from '#/api';
import { applyBrandToPreferences } from '#/brand';

import CredPanel from '../cred/index.vue';
import SourceManager from '../stress/source-manager.vue';
import ButtonFunctionConfig from '../stress/button-function-config.vue';
import ModelManager from './model-manager.vue';
import SsoSettings from './sso-settings.vue';

defineOptions({ name: 'XibmcConfig' });

type ConfigSection = 'brand' | 'credentials' | 'models' | 'tools' | 'buttons' | 'sso';

const activeSection = ref<ConfigSection>('brand');
const brand = ref({
  name: '', title: '', logo_url: '', has_logo: false,
  default_name: 'Admin', default_title: 'Admin',
});
const brandSaving = ref(false);
const brandLogoUploading = ref(false);
const credSummary = ref<{ total: number; customized: number } | null>(null);
const toolSources = ref<any[]>([]);

async function loadBrand() {
  try {
    brand.value = await getBrandSettingsApi();
  } catch {
    /* 表单留空，用户仍可填写后保存 */
  }
}

async function saveBrand() {
  brandSaving.value = true;
  try {
    brand.value = await saveBrandSettingsApi({ name: brand.value.name, title: brand.value.title });
    applyBrandToPreferences(brand.value);
    message.success('界面品牌已保存，左上角已更新');
  } catch (error) {
    message.error((error as Error)?.message || '保存失败');
  } finally {
    brandSaving.value = false;
  }
}

async function onBrandLogo(file: File) {
  brandLogoUploading.value = true;
  try {
    brand.value = await uploadBrandLogoApi(file);
    applyBrandToPreferences(brand.value);
    message.success('logo 已更新');
  } catch (error) {
    message.error((error as Error)?.message || 'logo 上传失败');
  } finally {
    brandLogoUploading.value = false;
  }
}

async function removeBrandLogo() {
  brandLogoUploading.value = true;
  try {
    brand.value = await deleteBrandLogoApi();
    applyBrandToPreferences(brand.value);
    message.success('已恢复默认 logo');
  } catch (error) {
    message.error((error as Error)?.message || '删除失败');
  } finally {
    brandLogoUploading.value = false;
  }
}

async function loadCredSummary() {
  try {
    const items = await getCredentialsApi();
    credSummary.value = { total: items.length, customized: items.filter((item) => item.customized).length };
  } catch {
    /* 忽略 */
  }
}

async function loadToolSources() {
  const result = await listStressSourcesApi();
  toolSources.value = result.sources ?? [];
}

onMounted(() => Promise.all([loadBrand(), loadCredSummary(), loadToolSources()]));
</script>

<template>
  <Page title="配置">
    <Tabs v-model:active-key="activeSection">
      <Tabs.TabPane key="brand" tab="界面品牌">
        <Card size="small" title="界面品牌（左上角 logo 与文字）">
          <div class="flex flex-col gap-3">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">左上角名称（留空恢复默认）</span>
              <Input v-model:value="brand.name" :placeholder="brand.default_name" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">控制台标题（浏览器标签）</span>
              <Input v-model:value="brand.title" :placeholder="brand.default_title" />
            </div>
            <div>
              <Button :loading="brandSaving" type="primary" @click="saveBrand">保存</Button>
              <Button class="ml-2" @click="loadBrand">放弃修改</Button>
            </div>
          </div>
          <div class="mt-4 border-t pt-3">
            <div class="mb-2 text-xs text-gray-500">左上角 logo（png / jpg / webp / svg / ico，≤2MB）</div>
            <div class="flex items-center gap-3">
              <img :src="brand.logo_url || '/logo.svg'" alt="logo 预览" class="h-10 w-10 rounded border bg-white object-contain" />
              <div class="flex flex-col gap-1">
                <input accept="image/*" type="file" @change="(event) => { const file = (event.target as HTMLInputElement).files?.[0]; if (file) onBrandLogo(file); }" />
                <Button v-if="brand.has_logo" danger size="small" @click="removeBrandLogo">删除，恢复默认图标</Button>
              </div>
            </div>
          </div>
        </Card>
      </Tabs.TabPane>

      <Tabs.TabPane key="credentials" tab="默认密码">
        <CredPanel embedded />
      </Tabs.TabPane>

      <Tabs.TabPane key="models" tab="机型库">
        <ModelManager />
      </Tabs.TabPane>

      <Tabs.TabPane key="tools" tab="工具配置">
        <SourceManager :sources="toolSources" @refresh="loadToolSources" />
      </Tabs.TabPane>

      <Tabs.TabPane key="buttons" tab="按钮功能配置">
        <ButtonFunctionConfig />
      </Tabs.TabPane>

      <Tabs.TabPane key="sso" tab="单点登录">
        <SsoSettings />
      </Tabs.TabPane>
    </Tabs>
  </Page>
</template>
