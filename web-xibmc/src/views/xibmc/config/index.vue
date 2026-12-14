<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Button,
  Card,
  Col,
  Descriptions,
  DescriptionsItem,
  Empty,
  Input,
  Modal,
  Row,
  Select,
  message,
} from 'ant-design-vue';

import {
  deleteBrandLogoApi,
  getBrandSettingsApi,
  getCredentialsApi,
  getModelApi,
  listModelsApi,
  saveBrandSettingsApi,
  uploadBrandLogoApi,
} from '#/api';
import { applyBrandToPreferences } from '#/brand';

import CredPanel from '../cred/index.vue';

defineOptions({ name: 'XibmcConfig' });

type ConfigSection = 'brand' | 'credentials' | 'models';

const activeSection = ref<ConfigSection>('brand');
const sectionOpen = ref(false);

interface BrandForm {
  name: string;
  title: string;
  logo_url: string;
  has_logo: boolean;
  default_name: string;
  default_title: string;
}

const brand = ref<BrandForm>({
  name: '',
  title: '',
  logo_url: '',
  has_logo: false,
  default_name: 'x_ibmc',
  default_title: '',
});
const brandSaving = ref(false);
const brandLogoUploading = ref(false);

const models = ref<{ key: string; name: string }[]>([]);
const modelKey = ref('');
const modelDetail = ref<Record<string, any> | null>(null);
const credSummary = ref<{ total: number; customized: number } | null>(null);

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
    brand.value = await saveBrandSettingsApi({
      name: brand.value.name,
      title: brand.value.title,
    });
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

async function loadModels() {
  try {
    models.value = await listModelsApi();
  } catch {
    /* 忽略 */
  }
}

async function showModel(key: string) {
  modelKey.value = key;
  if (!key) {
    modelDetail.value = null;
    return;
  }
  try {
    modelDetail.value = await getModelApi(key);
  } catch {
    modelDetail.value = null;
  }
}

async function loadCredSummary() {
  try {
    const items = await getCredentialsApi();
    credSummary.value = {
      total: items.length,
      customized: items.filter((item) => item.customized).length,
    };
  } catch {
    /* 忽略 */
  }
}

const configItems = computed(() => [
  {
    key: 'brand' as const,
    title: '界面品牌',
    description: '左上角名称、浏览器标题和 Logo。',
    summary: brand.value.name || brand.value.default_name,
    action: '配置界面',
  },
  {
    key: 'credentials' as const,
    title: '默认密码',
    description: '系统用户密码与厂商带外密码统一管理。',
    summary: credSummary.value
      ? `${credSummary.value.total} 个厂商 · ${credSummary.value.customized} 个已自定义`
      : '密码与凭据管理',
    action: '管理密码',
  },
  {
    key: 'models' as const,
    title: '机型库',
    description: '查看机型 CPU、内存、RAID 与支持系统。',
    summary: `${models.value.length} 个机型`,
    action: '查看机型',
  },
]);

const activeSectionTitle = computed(
  () => configItems.value.find((item) => item.key === activeSection.value)?.title ?? '配置',
);

function openSection(section: ConfigSection) {
  activeSection.value = section;
  sectionOpen.value = true;
}

onMounted(async () => {
  await Promise.all([loadBrand(), loadModels(), loadCredSummary()]);
});
</script>

<template>
  <Page description="配置项按行展示，点击后在子窗体中管理详情。" title="配置">
    <Card size="small">
      <div
        v-for="item in configItems"
        :key="item.key"
        class="flex flex-wrap items-center justify-between gap-3 border-b border-gray-100 py-3 last:border-b-0 dark:border-gray-800"
      >
        <div class="min-w-0 flex-1">
          <div class="font-medium">{{ item.title }}</div>
          <div class="mt-1 text-xs text-gray-500">{{ item.description }}</div>
          <div class="mt-1 truncate text-xs text-gray-400">{{ item.summary }}</div>
        </div>
        <Button type="link" @click="openSection(item.key)">{{ item.action }}</Button>
      </div>
    </Card>

    <Modal v-model:open="sectionOpen" :title="activeSectionTitle" width="900px" :footer="null">
      <Row :gutter="[12, 12]">
        <Col v-show="activeSection === 'brand'" :xs="24" :lg="24">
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
        </Col>

        <Col v-show="activeSection === 'credentials'" :xs="24" :lg="24">
          <CredPanel embedded />
        </Col>

        <Col v-show="activeSection === 'models'" :xs="24" :lg="24">
          <Card size="small" title="机型配置获取">
            <Select
              v-model:value="modelKey"
              class="mb-3 !w-full"
              :options="models.map((model) => ({ label: model.name, value: model.key }))"
              placeholder="选择机型"
              show-search
              @change="(value: any) => showModel(String(value ?? ''))"
            />
            <div v-if="modelDetail">
              <Descriptions bordered :column="2" size="small">
                <DescriptionsItem label="名称">{{ modelDetail.name }}</DescriptionsItem>
                <DescriptionsItem label="厂商">{{ modelDetail.vendor }}</DescriptionsItem>
                <DescriptionsItem label="形态">{{ modelDetail.form_factor || '—' }}</DescriptionsItem>
                <DescriptionsItem v-if="modelDetail.cpu" label="CPU">{{ modelDetail.cpu.sockets }} 路 / {{ modelDetail.cpu.platform }}</DescriptionsItem>
                <DescriptionsItem v-if="modelDetail.memory" label="内存">{{ modelDetail.memory.slots }} 槽 / {{ modelDetail.memory.type }} / 最大 {{ modelDetail.memory.max_gb }} GB</DescriptionsItem>
                <DescriptionsItem v-if="modelDetail.raid?.controllers" label="RAID 卡">{{ modelDetail.raid.controllers.join('、') }}</DescriptionsItem>
                <DescriptionsItem v-if="modelDetail.os_support?.length" label="支持系统" :span="2">{{ modelDetail.os_support.join('；') }}</DescriptionsItem>
                <DescriptionsItem v-if="modelDetail.notes" label="注意" :span="2">{{ modelDetail.notes }}</DescriptionsItem>
              </Descriptions>
            </div>
            <Empty v-else description="选择机型查看规格" />
          </Card>
        </Col>
      </Row>
    </Modal>
  </Page>
</template>
