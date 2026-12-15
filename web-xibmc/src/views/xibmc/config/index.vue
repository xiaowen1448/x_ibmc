<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Button,
  Alert,
  Card,
  Checkbox,
  Col,
  Descriptions,
  DescriptionsItem,
  Empty,
  Input,
  Modal,
  Row,
  Select,
  Space,
  Tag,
  message,
} from 'ant-design-vue';

import {
  deleteBrandLogoApi,
  getBrandSettingsApi,
  getCredentialsApi,
  getDismClientApi,
  getModelApi,
  getIpmiClientApi,
  importIpmiSourceApi,
  importDismSourceApi,
  listModelsApi,
  detectIpmiClientApi,
  detectDismClientApi,
  saveBrandSettingsApi,
  saveIpmiClientApi,
  saveDismClientApi,
  uploadBrandLogoApi,
} from '#/api';
import { applyBrandToPreferences } from '#/brand';

import CredPanel from '../cred/index.vue';

defineOptions({ name: 'XibmcConfig' });

type ConfigSection = 'brand' | 'credentials' | 'models' | 'ipmi-client' | 'dism-client';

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
  default_name: 'Admin',
  default_title: 'Admin',
});
const brandSaving = ref(false);
const brandLogoUploading = ref(false);

const models = ref<{ key: string; name: string }[]>([]);
const modelKey = ref('');
const modelDetail = ref<Record<string, any> | null>(null);
const credSummary = ref<{ total: number; customized: number } | null>(null);
const ipmiSettings = ref<any>(null);
const ipmiStatus = ref<any>(null);
const ipmiSaving = ref(false);
const ipmiImporting = ref(false);
const ipmiDetecting = ref(false);
const dismSettings = ref<any>(null);
const dismStatus = ref<any>(null);
const dismSaving = ref(false);
const dismImporting = ref(false);
const dismDetecting = ref(false);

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

async function loadIpmiClient() {
  try {
    const result = await getIpmiClientApi();
    ipmiSettings.value = result.settings;
    ipmiStatus.value = result.status;
  } catch {
    /* 后端未更新时保留其他配置项可用 */
  }
}

async function saveIpmiClient() {
  ipmiSaving.value = true;
  try {
    await saveIpmiClientApi(ipmiSettings.value);
    message.success('通用 IPMI 客户端配置已保存');
    await loadIpmiClient();
  } finally {
    ipmiSaving.value = false;
  }
}

async function detectIpmiClient() {
  ipmiDetecting.value = true;
  try {
    ipmiStatus.value = await detectIpmiClientApi();
    message.success(ipmiStatus.value.available ? '已检测到可用 IPMI 客户端' : '未检测到可用 IPMI 客户端');
  } finally {
    ipmiDetecting.value = false;
  }
}

async function importIpmiSource() {
  ipmiImporting.value = true;
  try {
    const result = await importIpmiSourceApi();
    ipmiStatus.value = result;
    message.success('ipmitool 客户端源码已导入');
  } finally {
    ipmiImporting.value = false;
  }
}

async function loadDismClient() {
  try {
    const result = await getDismClientApi();
    dismSettings.value = result.settings;
    dismStatus.value = result.status;
  } catch {
    /* 后端未更新时保留其他配置项可用 */
  }
}

async function saveDismClient() {
  dismSaving.value = true;
  try {
    await saveDismClientApi(dismSettings.value);
    message.success('DISM 工具配置已保存');
    await loadDismClient();
  } finally {
    dismSaving.value = false;
  }
}

async function detectDismClient() {
  dismDetecting.value = true;
  try {
    dismStatus.value = await detectDismClientApi();
    message.success(dismStatus.value.available ? '已检测到可用 DISM 工具' : '未检测到可用 DISM 工具');
  } finally {
    dismDetecting.value = false;
  }
}

async function importDismSource() {
  dismImporting.value = true;
  try {
    const result = await importDismSourceApi();
    dismStatus.value = result;
    message.success('DISM 客户端源码已导入');
  } finally {
    dismImporting.value = false;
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
  {
    key: 'ipmi-client' as const,
    title: '通用 IPMI 客户端',
    description: '配置 ipmitool 源码、分支、本地二进制和构建命令。',
    summary: ipmiStatus.value?.available ? `已检测 · ${ipmiStatus.value.version || 'ipmitool'}` : 'ipmitool · 待配置 / 检测',
    action: '配置客户端',
  },
  {
    key: 'dism-client' as const,
    title: 'DISM 工具',
    description: '配置 Dism-Multi-language 源码、本地程序、架构和验证命令。',
    summary: dismStatus.value?.available ? `已检测 · ${dismStatus.value.version || 'DISM'}` : 'DISM · 待配置 / 检测',
    action: '配置工具',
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
  await Promise.all([loadBrand(), loadModels(), loadCredSummary(), loadIpmiClient(), loadDismClient()]);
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

        <Col v-show="activeSection === 'ipmi-client'" :xs="24" :lg="24">
          <Card v-if="ipmiSettings" size="small" title="通用 IPMI 客户端（ipmitool）">
            <Alert class="mb-3" type="info" show-icon message="源码来源：https://github.com/ipmitool/ipmitool" />
            <Space class="mb-3" wrap>
              <Tag :color="ipmiSettings.enabled ? 'success' : 'default'">{{ ipmiSettings.enabled ? '已启用' : '已停用' }}</Tag>
              <Tag :color="ipmiStatus?.available ? 'success' : 'error'">{{ ipmiStatus?.available ? '客户端可用' : '依赖缺失' }}</Tag>
              <Tag v-if="ipmiStatus?.source_imported" color="blue">源码已导入</Tag>
              <span v-if="ipmiStatus?.version" class="text-xs text-gray-500">{{ ipmiStatus.version }}</span>
            </Space>
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div><div class="mb-1 text-xs text-gray-500">启用客户端</div><Checkbox v-model:checked="ipmiSettings.enabled">启用通用 IPMI 客户端</Checkbox></div>
              <div><div class="mb-1 text-xs text-gray-500">源码分支</div><Input v-model:value="ipmiSettings.branch" placeholder="master" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">客户端源码地址</div><Input v-model:value="ipmiSettings.source_url" placeholder="https://github.com/ipmitool/ipmitool" /></div>
              <div><div class="mb-1 text-xs text-gray-500">本地二进制路径</div><Input v-model:value="ipmiSettings.binary_path" placeholder="留空自动检测 PATH 中的 ipmitool" /></div>
              <div><div class="mb-1 text-xs text-gray-500">远端安装路径</div><Input v-model:value="ipmiSettings.install_path" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">构建依赖</div><Input v-model:value="ipmiSettings.dependencies" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">配置命令</div><Input v-model:value="ipmiSettings.configure_command" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">编译命令</div><Input v-model:value="ipmiSettings.build_command" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">安装命令</div><Input v-model:value="ipmiSettings.install_command" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">验证命令</div><Input v-model:value="ipmiSettings.verify_command" /></div>
            </div>
            <Alert v-if="ipmiStatus?.error" class="mt-3" type="warning" show-icon :message="ipmiStatus.error" />
            <div class="mt-4 flex flex-wrap gap-2">
              <Button :loading="ipmiSaving" type="primary" @click="saveIpmiClient">保存配置</Button>
              <Button :loading="ipmiDetecting" @click="detectIpmiClient">检测本地客户端</Button>
              <Button :loading="ipmiImporting" @click="importIpmiSource">导入客户端源码</Button>
              <Button @click="loadIpmiClient">刷新状态</Button>
            </div>
          </Card>
        </Col>

        <Col v-show="activeSection === 'dism-client'" :xs="24" :lg="24">
          <Card v-if="dismSettings" size="small" title="DISM 工具（Dism-Multi-language）">
            <Alert class="mb-3" type="info" show-icon message="源码来源：https://github.com/Chuyu-Team/Dism-Multi-language" />
            <Space class="mb-3" wrap>
              <Tag :color="dismSettings.enabled ? 'success' : 'default'">{{ dismSettings.enabled ? '已启用' : '已停用' }}</Tag>
              <Tag :color="dismStatus?.available ? 'success' : 'error'">{{ dismStatus?.available ? '工具可用' : '依赖缺失' }}</Tag>
              <Tag v-if="dismStatus?.source_imported" color="blue">源码已导入</Tag>
              <span v-if="dismStatus?.version" class="text-xs text-gray-500">{{ dismStatus.version }}</span>
            </Space>
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div><div class="mb-1 text-xs text-gray-500">启用工具</div><Checkbox v-model:checked="dismSettings.enabled">启用 DISM 工具</Checkbox></div>
              <div><div class="mb-1 text-xs text-gray-500">源码分支</div><Input v-model:value="dismSettings.branch" placeholder="master" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">源码地址</div><Input v-model:value="dismSettings.source_url" placeholder="https://github.com/Chuyu-Team/Dism-Multi-language" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">本地程序路径</div><Input v-model:value="dismSettings.binary_path" placeholder="留空自动检测 PATH 或 Windows System32" /></div>
              <div><div class="mb-1 text-xs text-gray-500">程序架构</div><Select v-model:value="dismSettings.architecture" :options="[{ label: 'x64', value: 'x64' }, { label: 'x86', value: 'x86' }, { label: 'ARM64', value: 'arm64' }]" /></div>
              <div><div class="mb-1 text-xs text-gray-500">工作目录</div><Input v-model:value="dismSettings.working_directory" placeholder="留空使用程序所在目录" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">日志路径</div><Input v-model:value="dismSettings.log_path" placeholder="可选，例如 C:\Logs\dism.log" /></div>
              <div class="sm:col-span-2"><div class="mb-1 text-xs text-gray-500">验证命令参数</div><Input v-model:value="dismSettings.verify_command" placeholder="/?" /></div>
            </div>
            <Alert v-if="dismStatus?.error" class="mt-3" type="warning" show-icon :message="dismStatus.error" />
            <div class="mt-4 flex flex-wrap gap-2">
              <Button :loading="dismSaving" type="primary" @click="saveDismClient">保存配置</Button>
              <Button :loading="dismDetecting" @click="detectDismClient">检测本地工具</Button>
              <Button :loading="dismImporting" @click="importDismSource">导入客户端源码</Button>
              <Button @click="loadDismClient">刷新状态</Button>
            </div>
          </Card>
        </Col>
      </Row>
    </Modal>
  </Page>
</template>
