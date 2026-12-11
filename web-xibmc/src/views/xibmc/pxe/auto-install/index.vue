<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Col,
  Empty,
  Input,
  message,
  Modal,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Textarea,
} from 'ant-design-vue';

import {
  createUnattendedScriptApi,
  deleteUnattendedScriptApi,
  getAutoInstallOverviewApi,
  getLocalUnattendedFileApi,
  getMenuIsoMapApi,
  getMenuTemplateApi,
  listInstallPlansApi,
  listUnattendedScriptsApi,
  saveLocalUnattendedFileApi,
  syncMenuTemplateIsosApi,
  updateMenuTemplateApi,
} from '#/api';

defineOptions({ name: 'XibmcPxeAutoInstall' });

interface Family {
  family: string;
  label: string;
  versions: string[];
  iso_count: number;
  isos: { id: number; filename: string; version: string }[];
  answer_files: string[];
  answer_ready: boolean;
  plan: { id: number; name: string } | null;
  kernel_preview: string;
  expected_names: string[];
}

interface ScriptItem {
  name: string;
  size: number;
  modified: number;
  used_by: string[];
  used: boolean;
}

interface MapEntry {
  ident: string;
  label: string;
  iso_id: number | null;
  status: string;
  filename?: string;
  os_family?: string;
  version?: string;
  answer_file?: string;
  detail?: string;
}

/** $$NBX_*$$ 变量速查（与 xibmc/pxe_local/nbx.py 的 NBX_VARIABLES 对齐）
 *  存量脚本里的 $$VT_*$$ 会按 VT_TO_NBX 自动迁移，等价可用 */
const VT_VARS = [
  { name: '$$NBX_CLIENT_MAC_COLON_LOWER$$', desc: '引导网卡 MAC（aa:bb:… 小写）' },
  { name: '$$NBX_CLIENT_MAC_DASH_LOWER$$', desc: 'MAC 短横线形式（aa-bb-…）' },
  { name: '$$NBX_SERVER_IP$$', desc: '控制台 IP（客户端可达的那个）' },
  { name: '$$NBX_CLIENT_IP$$', desc: '客户端自己的 IP' },
  { name: '$$NBX_NET_MASK$$ / $$NBX_NET_MASK_LEN$$', desc: '子网掩码 / 前缀长度' },
  { name: '$$NBX_GATEWAY$$', desc: '网关' },
  { name: '$$NBX_ISO_ID$$ / $$NBX_ISO_PMD5$$', desc: '镜像的 eiso 数字 ID / PMD5' },
  { name: '$$NBX_ISO_URL$$ / $$NBX_ISO_FILE_URL$$', desc: '镜像 eiso 根地址 / 整块 ISO 地址' },
];

const families = ref<Family[]>([]);
const scripts = ref<ScriptItem[]>([]);
const plans = ref<any[]>([]);
const selected = ref('');
const loading = ref(false);

const mapData = ref<any>(null);
const mapLoading = ref(false);
const syncing = ref(false);

const current = computed<Family | undefined>(
  () => families.value.find((f) => f.family === selected.value),
);

/** 家族卡上选的脚本（初始化为该家族当前在用的那个；空 = 自动猜测） */
const scriptChoice = ref('');
const applying = ref(false);

/** 脚本下拉的中文标签（单独函数：模板里嵌中文全角括号 + 嵌套模板字面量
 *  曾把 vue-tsc 的表达式解析器搞懵，收敛到这里最稳） */
function scriptLabel(s: ScriptItem): string {
  if (s.used) return s.name + '（' + s.used_by.join('/') + ' 在用）';
  return s.name;
}

const scriptOptions = computed(() => [
  { label: '自动（按 ISO 家族 / 版本猜）', value: '' },
  ...scripts.value.map((s) => ({ label: scriptLabel(s), value: s.name })),
]);

const STATUS_META: Record<string, { label: string; color: string }> = {
  ok: { label: '对应正常', color: 'green' },
  builtin: { label: '内置项', color: 'default' },
  'iso-missing': { label: 'ISO 已不存在', color: 'red' },
  'iso-not-ready': { label: 'ISO 未就绪', color: 'orange' },
  'file-missing': { label: 'ISO 文件不在磁盘', color: 'red' },
  'answer-missing': { label: '脚本缺失', color: 'orange' },
  'bad-iso-id': { label: 'iso_id 非法', color: 'red' },
};

const mapEntries = computed<MapEntry[]>(() =>
  ((mapData.value?.entries ?? []) as MapEntry[]).filter(
    (e) => e.status !== 'builtin',
  ),
);

const mapSourceLabel = computed(() => {
  const d = mapData.value;
  if (!d) return '';
  return d.source === 'template' ? `模板「${d.template_name}」` : '内置生成器（实时跟随 ISO 目录）';
});

async function loadAll() {
  loading.value = true;
  try {
    const [ov, sc, pl] = await Promise.all([
      getAutoInstallOverviewApi(),
      listUnattendedScriptsApi(),
      listInstallPlansApi(),
    ]);
    families.value = (ov.families ?? []) as Family[];
    scripts.value = (sc.items ?? []) as ScriptItem[];
    plans.value = (pl.items ?? []) as any[];
    if (!selected.value && families.value.length) {
      selected.value = families.value[0]!.family;
    }
    syncScriptChoice();
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
  await loadMap();
}

/** 切换家族时把脚本选择对齐到该家族当前在用的脚本 */
function syncScriptChoice() {
  scriptChoice.value = current.value?.answer_files[0] ?? '';
}

async function loadMap() {
  mapLoading.value = true;
  try {
    mapData.value = await getMenuIsoMapApi();
  } catch {
    /* 拦截器已提示 */
  } finally {
    mapLoading.value = false;
  }
}

async function syncMenu() {
  const tplId = mapData.value?.template_id;
  if (!tplId) {
    message.warning('当前没有默认菜单模板，请先到「启动菜单 → 菜单构建器」建一个');
    return;
  }
  syncing.value = true;
  try {
    const res = await syncMenuTemplateIsosApi(tplId);
    message.success(res?.message ?? '已按 ISO 目录重建菜单条目');
    await loadMap();
  } catch {
    /* 拦截器已提示 */
  } finally {
    syncing.value = false;
  }
}

// ---------------- 脚本编辑器 ----------------
const editorOpen = ref(false);
const editorName = ref('');
const editorContent = ref('');
const editorSaving = ref(false);
const createOpen = ref(false);
const createName = ref('');

/** 把选中的脚本套用到「默认模板里该家族的所有条目」（按 OS 家族挂应答脚本） */
async function applyScriptToFamily() {
  const fam = current.value;
  if (!fam) return;
  const tplId = mapData.value?.template_id;
  if (!tplId) {
    message.warning('当前没有默认菜单模板，请先到「启动菜单 → 菜单构建器」建一个');
    return;
  }
  applying.value = true;
  try {
    const tpl = await getMenuTemplateApi(String(tplId));
    const isoIds = new Set(fam.isos.map((i) => i.id));
    const entries = ((tpl.entries ?? []) as any[]).map((e) => {
      if (e.iso_id && isoIds.has(Number(e.iso_id)) && !e.builtin) {
        // manual 孪生条目不挂脚本（交互式不能带应答文件）
        if (String(e.ident).endsWith('-manual')) return e;
        return { ...e, answer_file: scriptChoice.value };
      }
      return e;
    });
    await updateMenuTemplateApi(String(tplId), { entries });
    message.success(
      scriptChoice.value
        ? `已将 ${scriptChoice.value} 套用到「${fam.label}」的菜单条目`
        : `已将「${fam.label}」的菜单条目恢复为自动猜测`,
    );
    await loadAll();
  } catch {
    /* 拦截器已提示 */
  } finally {
    applying.value = false;
  }
}const createContent = ref('');

async function openScript(name: string) {
  if (!name) {
    message.info('该家族当前没有显式脚本（走自动猜测）；先「新建脚本」再选');
    return;
  }
  try {
    const res = await getLocalUnattendedFileApi(name);
    editorName.value = res.name ?? name;
    editorContent.value = res.content ?? '';
    editorOpen.value = true;
  } catch {
    /* 拦截器已提示 */
  }
}

async function saveEditor() {
  editorSaving.value = true;
  try {
    await saveLocalUnattendedFileApi(editorName.value, editorContent.value);
    message.success(`已保存 ${editorName.value}`);
    editorOpen.value = false;
    await loadAll();
  } catch {
    /* 拦截器已提示 */
  } finally {
    editorSaving.value = false;
  }
}

async function createScript() {
  const name = createName.value.trim();
  if (!name) {
    message.warning('填写脚本文件名');
    return;
  }
  try {
    await createUnattendedScriptApi({ name, content: createContent.value });
    message.success(`已创建 ${name}`);
    createOpen.value = false;
    createName.value = '';
    createContent.value = '';
    await loadAll();
  } catch {
    /* 拦截器已提示 */
  }
}

async function removeScript(name: string) {
  try {
    const res = await deleteUnattendedScriptApi(name);
    if (res?.referenced_by?.length) {
      message.warning(res.message);
    } else {
      message.success(`已删除 ${name}`);
    }
    await loadAll();
  } catch {
    /* 拦截器已提示 */
  }
}

const mapColumns = [
  { dataIndex: 'ident', title: '菜单条目', width: 220, ellipsis: true },
  { dataIndex: 'filename', title: 'ISO', ellipsis: true },
  { dataIndex: 'answer_file', title: '无人值守脚本', width: 200 },
  { dataIndex: 'status', title: '对应状态', width: 130 },
  { dataIndex: 'detail', title: '说明', ellipsis: true },
];

onMounted(loadAll);
</script>

<template>
  <Page title="操作系统自动安装">
    <Alert
      class="mb-3"
      type="info"
      show-icon
      message="按操作系统家族配置无人值守脚本：同一家族的多个版本共用一套脚本命名规则，菜单条目留空脚本时按家族+版本自动命中；装机方案（分区/密码/IP）在「配置 → 装机方案」维护，按 os_type+version 自动解析。"
    />

    <!-- 对应关系总览 -->
    <Card class="mb-4" size="small" title="引导菜单 ↔ ISO 对应关系">
      <template #extra>
        <Space wrap>
          <Button :loading="mapLoading" size="small" @click="loadMap">刷新</Button>
          <Button
            :loading="syncing"
            size="small"
            type="primary"
            @click="syncMenu"
          >
            按 ISO 目录同步菜单条目
          </Button>
        </Space>
      </template>

      <div v-if="mapData" class="mb-3 flex flex-wrap items-center gap-2">
        <Tag :color="mapData.summary.healthy ? 'green' : 'red'">
          {{ mapData.summary.healthy ? '一一对应' : '存在不对应' }}
        </Tag>
        <Tag>就绪 ISO {{ mapData.summary.ready_isos }}</Tag>
        <Tag>菜单条目 {{ mapData.summary.menu_entries }}</Tag>
        <Tag color="blue">匹配 {{ mapData.summary.matched }}</Tag>
        <Tag v-if="mapData.summary.orphan_entries" color="red">
          孤儿条目 {{ mapData.summary.orphan_entries }}
        </Tag>
        <Tag v-if="mapData.summary.uncovered_isos" color="orange">
          未覆盖 ISO {{ mapData.summary.uncovered_isos }}
        </Tag>
        <span class="text-xs text-gray-400">
          菜单来源：{{ mapSourceLabel }}
        </span>
      </div>

      <Alert
        v-if="mapData && !mapData.summary.healthy"
        class="mb-3"
        type="warning"
        show-icon
        message="有 ISO 与菜单条目对不上：孤儿条目指向已删除的 ISO（客户端点到会失败），未覆盖 ISO 没有入口（客户端装不了）。点右上角「按 ISO 目录同步菜单条目」一键修复。"
      />

      <Table
        :columns="mapColumns"
        :data-source="mapEntries"
        :loading="mapLoading"
        :pagination="{ pageSize: 10, size: 'small', hideOnSinglePage: true }"
        row-key="ident"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'filename'">
            <span class="text-xs">{{ record.filename || '—' }}</span>
            <span class="ml-1 text-xs text-gray-400">
              {{ record.os_family }} {{ record.version ?? '' }}
            </span>
          </template>
          <template v-else-if="column.dataIndex === 'answer_file'">
            {{ record.answer_file || '自动猜测' }}
          </template>
          <template v-else-if="column.dataIndex === 'status'">
            <Tag :color="STATUS_META[record.status]?.color ?? 'default'">
              {{ STATUS_META[record.status]?.label ?? record.status }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'detail'">
            <span class="text-xs">{{ record.detail || '—' }}</span>
          </template>
        </template>
      </Table>
    </Card>

    <Row :gutter="[12, 12]">
      <!-- 左：OS 家族 -->
      <Col :xs="24" :lg="9">
        <Card size="small" title="操作系统家族" class="min-h-0">
          <Empty v-if="!families.length" :image="false" description="ISO 目录为空" />
          <div v-else class="flex max-h-[34rem] flex-col gap-2 overflow-y-auto pr-1">
            <div
              v-for="f in families"
              :key="f.family"
              class="cursor-pointer rounded border border-transparent p-2 text-xs hover:border-blue-400"
              :class="{ 'border-blue-400 bg-blue-50': selected === f.family }"
              @click="selected = f.family; syncScriptChoice()"
            >
              <div class="flex items-center gap-2">
                <span class="font-medium leading-5">{{ f.label }}</span>
                <Tag :color="f.answer_ready ? 'green' : 'orange'" class="!text-[11px]">
                  {{ f.answer_ready ? '脚本就绪' : '缺脚本' }}
                </Tag>
                <span class="ml-auto text-gray-400">{{ f.iso_count }} 个 ISO</span>
              </div>
              <div class="mt-1 text-[11px] leading-4 text-gray-400">
                版本：{{ f.versions.join(' / ') || '—' }} ·
                脚本：{{ f.answer_files.join(' / ') || '未配置' }}
                <span v-if="f.plan"> · 方案：{{ f.plan.name }}</span>
              </div>
            </div>
          </div>
        </Card>
      </Col>

      <!-- 右：家族配置 -->
      <Col :xs="24" :lg="15">
        <Card v-if="current" size="small" :title="`${current.label} · 无人值守配置`">
          <div class="mb-3 flex flex-wrap items-end gap-2">
            <div class="flex flex-col gap-1">
              <span class="text-xs text-gray-500">无人值守脚本</span>
              <Select
                v-model:value="scriptChoice"
                :options="scriptOptions"
                class="!w-72"
                size="small"
              />
            </div>
            <Button
              :loading="applying"
              size="small"
              type="primary"
              @click="applyScriptToFamily"
            >
              套用到该家族的菜单条目
            </Button>
            <Button
              size="small"
              :disabled="!scriptChoice"
              @click="openScript(scriptChoice)"
            >
              编辑脚本
            </Button>
            <Button size="small" @click="createOpen = true">新建脚本</Button>
            <Button
              v-if="scriptChoice"
              danger
              size="small"
              type="link"
              @click="removeScript(scriptChoice)"
            >
              删除脚本
            </Button>
          </div>

          <div class="mb-3 text-xs text-gray-400">
            当前生效：{{ current.answer_files.join(' / ') || '自动猜测（按家族+版本）' }}
            · 家族候选名：{{ current.expected_names.join(' / ') || '—' }}
            · 装机方案：{{ current.plan?.name ?? '未绑定（用全局默认）' }}
          </div>

          <div class="mb-3">
            <div class="mb-1 text-xs text-gray-500">
              内核参数预览（菜单条目实际下发的内容）
            </div>
            <Textarea
              :rows="3"
              :value="current.kernel_preview || '（工具盘：整块 ISO 直启，无需应答文件）'"
              class="font-mono"
              readonly
            />
          </div>

          <div class="mb-1 text-xs text-gray-500">
            该家族的 ISO（{{ current.iso_count }} 个）
          </div>
          <Table
            :columns="[
              { dataIndex: 'filename', title: '文件' },
              { dataIndex: 'version', title: '版本', width: 100 },
              { dataIndex: 'id', title: '目录 ID', width: 90 },
            ]"
            :data-source="current.isos"
            :pagination="false"
            row-key="id"
            size="small"
          />
        </Card>
        <Card v-else size="small" title="无人值守配置">
          <Empty :image="false" description="左侧选一个操作系统家族" />
        </Card>
      </Col>
    </Row>

    <!-- 脚本编辑器 -->
    <Modal
      v-model:open="editorOpen"
      :footer="null"
      :title="`编辑无人值守脚本：${editorName}`"
      width="860px"
    >
      <div class="mb-2 flex flex-wrap gap-2">
        <Tag v-for="v in VT_VARS" :key="v.name" class="!text-[11px]" :title="v.desc">
          {{ v.name }}
        </Tag>
      </div>
      <Textarea
        v-model:value="editorContent"
        :rows="22"
        class="font-mono"
        placeholder="#cloud-config / # kickstart / # preseed …"
      />
      <div class="mt-2 flex items-center gap-2">
        <Button :loading="editorSaving" type="primary" @click="saveEditor">
          保存
        </Button>
        <span class="text-xs text-gray-400">
          保存后菜单条目下次引导即用新内容；$$NBX_*$$ 变量在按机器渲染时展开
        </span>
      </div>
    </Modal>

    <!-- 新建脚本 -->
    <Modal
      v-model:open="createOpen"
      :footer="null"
      title="新建无人值守脚本"
      width="720px"
    >
      <div class="mb-2 text-xs text-gray-500">
        文件名建议与家族候选名一致（如 centos.ks / user-data / autounattend.xml），
        带版本可用 &lt;os_type&gt;-&lt;version&gt;-&lt;后缀&gt;（如 ubuntu-24.04-user-data）。
      </div>
      <Input v-model:value="createName" class="mb-2" placeholder="centos.ks" />
      <Textarea
        v-model:value="createContent"
        :rows="14"
        class="font-mono"
        placeholder="脚本内容（支持 $$NBX_*$$ 变量）"
      />
      <div class="mt-2">
        <Button type="primary" @click="createScript">创建</Button>
      </div>
    </Modal>
  </Page>
</template>
