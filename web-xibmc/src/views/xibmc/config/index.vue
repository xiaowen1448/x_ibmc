<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';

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
  Progress,
  Row,
  Select,
  Table,
  message,
} from 'ant-design-vue';

import {
  createAssetApi,
  deleteAssetApi,
  getModelApi,
  getPxeSettingsApi,
  listAssetsApi,
  listGpuDriversApi,
  listModelsApi,
  getPxeLocalStatusApi,
  savePxeSettingsApi,
  getBrandSettingsApi,
  saveBrandSettingsApi,
  uploadBrandLogoApi,
  deleteBrandLogoApi,
  type AssetItem,
} from '#/api';
import { uploadIso } from '#/api/upload';
import { applyBrandToPreferences } from '#/brand';
import CredPanel from '../cred/index.vue';

defineOptions({ name: 'XibmcConfig' });

type ConfigSection = 'assets' | 'pxe' | 'brand' | 'credentials' | 'models' | 'server' | 'gpu';
const activeSection = ref<ConfigSection>('assets');
const sectionOpen = ref(false);

const ASSET_KINDS = [
  { kind: 'image', label: '镜像库' },
  { kind: 'driver', label: '驱动库' },
  { kind: 'tool', label: '工具库' },
] as const;

type AssetKind = (typeof ASSET_KINDS)[number]['kind'];

const assets = reactive<Record<AssetKind, AssetItem[]>>({
  image: [],
  driver: [],
  tool: [],
});
const assetForm = reactive<Record<AssetKind, { name: string; path: string }>>({
  image: { name: '', path: '' },
  driver: { name: '', path: '' },
  tool: { name: '', path: '' },
});

const assetColumns = [
  { dataIndex: 'name', title: '名称' },
  { dataIndex: 'path', title: '路径 / URL' },
  { dataIndex: 'actions', title: '操作', width: 80, fixed: 'right' as const },
];

// ---------------- PXE 配置 + ISO 上传 ----------------

const pxe = ref({ iso_dir: '', media_base_url: '', default_iso_dir: '' });
const pxeImages = ref<{ name: string; size_gb: number }[]>([]);
const pxeSaving = ref(false);

const uploadPercent = ref(-1);
const uploadName = ref('');

async function loadPxe() {
  try {
    const data = await getPxeSettingsApi();
    pxe.value = {
      iso_dir: data.iso_dir ?? '',
      media_base_url: data.media_base_url ?? '',
      default_iso_dir: data.default_iso_dir ?? '',
    };
    pxeImages.value = data.images ?? [];
  } catch {
    /* 拦截器已提示 */
  }
}

async function savePxe() {
  pxeSaving.value = true;
  try {
    await savePxeSettingsApi({
      iso_dir: pxe.value.iso_dir,
      media_base_url: pxe.value.media_base_url,
    });
    message.success('PXE 配置已保存');
    await loadPxe();
  } finally {
    pxeSaving.value = false;
  }
}

async function onUpload(file: File) {
  if (!/\.(iso|img)$/i.test(file.name)) {
    message.error('只支持 .iso / .img 文件');
    return;
  }
  uploadName.value = file.name;
  uploadPercent.value = 0;
  try {
    await uploadIso(file, (percent) => {
      uploadPercent.value = percent;
    });
    message.success('镜像上传完成');
    await loadPxe();
  } catch (error) {
    message.error((error as Error).message);
  } finally {
    setTimeout(() => {
      uploadPercent.value = -1;
      uploadName.value = '';
    }, 1500);
  }
}

// ---------------- 机型库 ----------------

const models = ref<{ key: string; name: string }[]>([]);
const modelKey = ref('');
const modelDetail = ref<Record<string, any> | null>(null);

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

// ---------------- PXE 服务端控制台（远程模式状态徽章） ----------------

const serverStatus = ref<Record<string, any> | null>(null);

async function loadServerStatus() {
  try {
    serverStatus.value = await getPxeLocalStatusApi();
  } catch {
    serverStatus.value = null;
  }
}

// ---------------- GPU 驱动目录 ----------------

const gpuDir = ref('');

async function loadGpuDir() {
  try {
    const data = await listGpuDriversApi();
    gpuDir.value = data.dir ?? '';
  } catch {
    /* 忽略 */
  }
}

// ---------------- 凭据摘要 ----------------

const credSummary = ref<{ total: number; customized: number } | null>(null);

async function loadCredSummary() {
  try {
    const { getCredentialsApi } = await import('#/api');
    const items = await getCredentialsApi();
    credSummary.value = {
      total: items.length,
      customized: items.filter((i) => i.customized).length,
    };
  } catch {
    /* 忽略 */
  }
}

async function loadAssets() {
  for (const { kind } of ASSET_KINDS) {
    try {
      assets[kind] = await listAssetsApi(kind);
    } catch {
      assets[kind] = [];
    }
  }
}

async function addAsset(kind: AssetKind) {
  const form = assetForm[kind];
  if (!form.name || !form.path) {
    message.warning('请填写名称与路径');
    return;
  }
  await createAssetApi({ kind, name: form.name, path: form.path });
  message.success('已登记');
  form.name = '';
  form.path = '';
  await loadAssets();
}

async function removeAsset(_kind: AssetKind, id: string) {
  await deleteAssetApi(id);
  message.success('已删除');
  await loadAssets();
}

// ---------------- 界面品牌（左上角 logo / 名称 / 标题） ----------------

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

async function loadBrand() {
  try {
    brand.value = await getBrandSettingsApi();
  } catch {
    /* 忽略：表单留空，用户仍可填写后保存 */
  }
}

async function saveBrand() {
  brandSaving.value = true;
  try {
    brand.value = await saveBrandSettingsApi({
      name: brand.value.name,
      title: brand.value.title,
    });
    // 左上角由 preferences（持久化）驱动，保存后立即套用，不用刷新页面
    applyBrandToPreferences(brand.value);
    message.success('界面品牌已保存，左上角已更新');
  } catch (e) {
    message.error((e as Error)?.message || '保存失败');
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
  } catch (e) {
    message.error((e as Error)?.message || 'logo 上传失败');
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
  } catch (e) {
    message.error((e as Error)?.message || '删除失败');
  } finally {
    brandLogoUploading.value = false;
  }
}

const configItems = computed(() => [
  {
    key: 'assets' as const,
    title: '资源库',
    description: '镜像库、驱动库、工具库的路径登记与维护。',
    summary: `镜像 ${assets.image.length} · 驱动 ${assets.driver.length} · 工具 ${assets.tool.length}`,
    action: '管理资源',
  },
  {
    key: 'pxe' as const,
    title: 'PXE 配置与镜像上传',
    description: 'ISO 目录、媒体基础地址以及 ISO/IMG 上传。',
    summary: pxe.value.iso_dir || '未设置 ISO 目录',
    action: '配置 PXE',
  },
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
    summary: credSummary.value ? `${credSummary.value.total} 个厂商 · ${credSummary.value.customized} 个已自定义` : '密码与凭据管理',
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
    key: 'server' as const,
    title: 'PXE 服务端状态',
    description: '查看本机 PXE 服务运行状态。',
    summary: serverStatus.value?.running ? '运行中' : '已停止',
    action: '查看状态',
  },
  {
    key: 'gpu' as const,
    title: 'GPU 驱动目录',
    description: '查看驱动文件目录配置。',
    summary: gpuDir.value || '未配置',
    action: '查看目录',
  },
]);
const activeSectionTitle = computed(() => configItems.value.find((item) => item.key === activeSection.value)?.title ?? '配置');

function openSection(section: ConfigSection) {
  activeSection.value = section;
  sectionOpen.value = true;
}

onMounted(async () => {
  await Promise.all([
    loadAssets(),
    loadPxe(),
    loadModels(),
    loadServerStatus(),
    loadGpuDir(),
    loadCredSummary(),
    loadBrand(),
  ]);
});
</script>

<template>
  <Page
    description="配置项按行展示，点击后在子窗体中管理详情。"
    title="配置"
  >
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

    <Modal v-model:open="sectionOpen" :title="activeSectionTitle" width="1100px" :footer="null">
    <Row :gutter="[12, 12]">
      <Col v-for="item in ASSET_KINDS" :key="item.kind" :xs="24" :lg="24" v-show="activeSection === 'assets'">
        <Card :title="`${item.label}配置`" size="small">
          <template #extra>
            <span class="text-xs text-gray-400">
              {{ assets[item.kind].length }} 条
            </span>
          </template>
          <div class="mb-3 flex flex-wrap items-end gap-2">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">名称</span>
              <Input
                v-model:value="assetForm[item.kind].name"
                class="!w-40"
                placeholder="名称"
              />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">路径 / URL</span>
              <Input
                v-model:value="assetForm[item.kind].path"
                class="!w-64"
                placeholder="/data/xxx 或 http://…"
              />
            </div>
            <Button type="primary" @click="addAsset(item.kind)">登记</Button>
          </div>
          <Table
            :columns="assetColumns"
            :data-source="assets[item.kind]"
            :pagination="false"
            row-key="id"
            size="small"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'actions'">
                <Button
                  danger
                  size="small"
                  type="link"
                  @click="removeAsset(item.kind, record.id)"
                >
                  删除
                </Button>
              </template>
            </template>
          </Table>
        </Card>
      </Col>

      <Col :xs="24" :lg="24" v-show="activeSection === 'pxe'">
        <Card size="small" title="PXE 配置">
          <div class="flex flex-col gap-3">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">ISO 镜像目录</span>
              <Input v-model:value="pxe.iso_dir" placeholder="D:/iso" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">媒体基础 URL</span>
              <Input
                v-model:value="pxe.media_base_url"
                placeholder="http://192.168.10.1:8787"
              />
            </div>
            <div>
              <Button :loading="pxeSaving" type="primary" @click="savePxe">
                保存 PXE 配置
              </Button>
            </div>

            <div v-if="pxeImages.length" class="text-xs text-gray-500">
              可用镜像：{{ pxeImages.map((i) => i.name).join('、') }}
            </div>
          </div>

          <div class="mt-4 border-t pt-3">
            <div class="mb-2 text-xs text-gray-500">上传镜像（.iso / .img）</div>
            <input
              :accept="'.iso,.img'"
              type="file"
              @change="(e) => { const f = (e.target as HTMLInputElement).files?.[0]; if (f) onUpload(f); }"
            />
            <div v-if="uploadPercent >= 0" class="mt-2">
              <div class="mb-1 text-xs text-gray-500">
                正在上传 {{ uploadName }}（{{ uploadPercent }}%）
              </div>
              <Progress :percent="uploadPercent" />
            </div>
          </div>
        </Card>
      </Col>

      <Col :xs="24" :lg="24" v-show="activeSection === 'brand'">
        <Card size="small" title="界面品牌（左上角 logo 与文字）">
          <div class="flex flex-col gap-3">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">
                左上角名称（侧边栏 logo 旁，留空恢复默认）
              </span>
              <Input v-model:value="brand.name" :placeholder="brand.default_name" />
            </div>
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">
                控制台标题（浏览器标签，留空恢复默认）
              </span>
              <Input v-model:value="brand.title" :placeholder="brand.default_title" />
            </div>
            <div>
              <Button :loading="brandSaving" type="primary" @click="saveBrand">
                保存
              </Button>
              <Button class="ml-2" @click="loadBrand">放弃修改</Button>
            </div>
          </div>

          <div class="mt-4 border-t pt-3">
            <div class="mb-2 text-xs text-gray-500">
              左上角 logo（png / jpg / webp / svg / ico，≤2MB，建议方形）
            </div>
            <div class="flex items-center gap-3">
              <img
                :src="brand.logo_url || '/logo.svg'"
                alt="logo 预览"
                class="h-10 w-10 rounded border bg-white object-contain"
              />
              <div class="flex flex-col gap-1">
                <input
                  accept="image/*"
                  type="file"
                  @change="(e) => { const f = (e.target as HTMLInputElement).files?.[0]; if (f) onBrandLogo(f); }"
                />
                <Button
                  v-if="brand.has_logo"
                  danger
                  size="small"
                  @click="removeBrandLogo"
                >
                  删除，恢复默认图标
                </Button>
              </div>
            </div>
          </div>
        </Card>
      </Col>

      <Col :xs="24" :lg="24" v-show="activeSection === 'credentials'">
        <CredPanel embedded />
      </Col>

      <Col :xs="24" :lg="24" v-show="activeSection === 'models'">
        <Card size="small" title="机型配置获取">
          <Select
            v-model:value="modelKey"
            class="mb-3 !w-full"
            :options="models.map((m) => ({ label: m.name, value: m.key }))"
            placeholder="选择机型"
            show-search
            @change="(v: any) => showModel(String(v ?? ''))"
          />
          <div v-if="modelDetail">
            <Descriptions bordered :column="2" size="small">
              <DescriptionsItem label="名称">{{ modelDetail.name }}</DescriptionsItem>
              <DescriptionsItem label="厂商">{{ modelDetail.vendor }}</DescriptionsItem>
              <DescriptionsItem label="形态">{{ modelDetail.form_factor || '—' }}</DescriptionsItem>
              <DescriptionsItem v-if="modelDetail.cpu" label="CPU">
                {{ modelDetail.cpu.sockets }} 路 / {{ modelDetail.cpu.platform }}
              </DescriptionsItem>
              <DescriptionsItem v-if="modelDetail.memory" label="内存">
                {{ modelDetail.memory.slots }} 槽 / {{ modelDetail.memory.type }} /
                最大 {{ modelDetail.memory.max_gb }} GB
              </DescriptionsItem>
              <DescriptionsItem v-if="modelDetail.raid?.controllers" label="RAID 卡">
                {{ modelDetail.raid.controllers.join('、') }}
              </DescriptionsItem>
              <DescriptionsItem
                v-if="modelDetail.os_support?.length"
                :span="2"
                label="支持系统"
              >
                {{ modelDetail.os_support.join('；') }}
              </DescriptionsItem>
              <DescriptionsItem v-if="modelDetail.notes" :span="2" label="注意">
                {{ modelDetail.notes }}
              </DescriptionsItem>
            </Descriptions>
          </div>
          <Empty v-else description="选择机型查看规格" />
        </Card>
      </Col>

      <Col :xs="24" :lg="24" v-show="activeSection === 'server'">
        <Card size="small" title="PXE 服务端控制台">
          <div v-if="serverStatus" class="text-xs text-gray-500">
            本机 PXE 服务：
            {{ serverStatus.running ? '运行中' : '已停止' }}
          </div>
        </Card>
      </Col>

      <Col :xs="24" :lg="24" v-show="activeSection === 'gpu'">
        <Card size="small" title="GPU 驱动配置">
          <div class="flex flex-col gap-1">
            <span class="text-xs text-gray-500">驱动目录</span>
            <Input :value="gpuDir" readonly />
          </div>
        </Card>
      </Col>
    </Row>
    </Modal>
  </Page>
</template>
