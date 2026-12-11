<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue';

import {
  Alert,
  Button,
  Card,
  Checkbox,
  Col,
  Empty,
  Input,
  Modal,
  Row,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import {
  createInstallPlanApi,
  deleteInstallPlanApi,
  listExtractedImagesApi,
  listInstallPlansApi,
  listIsosApi,
  setDefaultInstallPlanApi,
  updateInstallPlanApi,
  type InstallPlan,
  type PxeIsoItem,
  type PxeImageVersion,
} from '#/api';

import PartitionEditor, {
  type PartitionModel,
  type PartitionRow,
} from '../shared/PartitionEditor.vue';
import RaidPreForm, { type RaidModel } from '../shared/RaidPreForm.vue';
import ScriptPreview from '../shared/ScriptPreview.vue';

defineOptions({ name: 'XibmcInstallPlansCard' });

/** 前端可选的适用系统；与后端 install_plans._KNOWN_OS_TYPES 对齐 */
const OS_TYPES = [
  { label: 'Ubuntu / Debian 系', options: [
    { label: 'ubuntu', value: 'ubuntu' },
    { label: 'debian', value: 'debian' },
  ] },
  { label: 'RHEL 系', options: [
    { label: 'centos', value: 'centos' },
    { label: 'rhel', value: 'rhel' },
    { label: 'rocky', value: 'rocky' },
    { label: 'almalinux', value: 'almalinux' },
    { label: 'anolis', value: 'anolis' },
    { label: 'fedora', value: 'fedora' },
  ] },
  { label: '国产系统', options: [
    { label: 'kylin', value: 'kylin' },
    { label: 'openeuler', value: 'openeuler' },
    { label: 'euler', value: 'euler' },
    { label: 'uos', value: 'uos' },
  ] },
  { label: '其它', options: [
    { label: 'suse', value: 'suse' },
    { label: 'esxi', value: 'esxi' },
    { label: 'windows', value: 'windows' },
    { label: 'windows-server', value: 'windows-server' },
    { label: 'generic（通用兜底）', value: 'generic' },
  ] },
];

interface Form {
  id: number;
  name: string;
  os_type: string;
  version: string;
  is_default: boolean;
  enabled: boolean;
  admin_password: string;
  username: string;
  timezone: string;
  dns: string;
  script_os_id: string;
  dhcp: boolean;
  ip: string;
  mask: string;
  gateway: string;
  net_dns: string;
}

const plans = ref<InstallPlan[]>([]);
const bindings = ref<Record<string, number>>({});
const loading = ref(false);
const saving = ref(false);
const editing = ref(false);
/** 列表加载失败时的常驻提示；空表格会被误读成「方案丢了」，必须可区分 */
const loadError = ref('');

const images = ref<PxeImageVersion[]>([]);
const isos = ref<PxeIsoItem[]>([]);

const partition = reactive<PartitionModel>({
  auto: true,
  disk: 'sda',
  wipe: true,
  partitions: [] as PartitionRow[],
});

const raid = reactive<RaidModel>({
  level: '',
  drives: '',
  hotspare: '',
  tool: 'auto',
  write_cache: '',
});

function emptyForm(): Form {
  return {
    id: 0,
    name: '',
    os_type: '',
    version: '',
    is_default: false,
    enabled: true,
    admin_password: '',
    username: '',
    timezone: 'Asia/Shanghai',
    dns: '',
    script_os_id: '',
    dhcp: true,
    ip: '',
    mask: '255.255.255.0',
    gateway: '',
    net_dns: '',
  };
}

const form = ref<Form>(emptyForm());

const partitionRef = ref<InstanceType<typeof PartitionEditor>>();
const raidRef = ref<InstanceType<typeof RaidPreForm>>();

/** 已解压镜像 + ISO 目录里出现过的 os_type，用于给「适用系统」加数据提示 */
const knownOsTypes = computed(() => {
  const set = new Set<string>();
  for (const img of images.value) if (img.os_type) set.add(img.os_type);
  for (const iso of isos.value) if (iso.os_family) set.add(iso.os_family);
  return [...set].sort();
});

const versionOptions = computed(() => {
  const set = new Set<string>();
  for (const img of images.value) {
    if (img.os_type === form.value.os_type && img.version) set.add(img.version);
  }
  for (const iso of isos.value) {
    if (iso.os_family === form.value.os_type && iso.version) set.add(iso.version);
  }
  return [
    { label: '（该 OS 全部版本）', value: '' },
    ...[...set].sort().map((v) => ({ label: v, value: v })),
  ];
});

/** 安装脚本预览用的「目标镜像」选项：取已解压镜像的 os_type */
const scriptOsOptions = computed(() => {
  const seen = new Set<string>();
  for (const img of images.value) if (img.os_type) seen.add(img.os_type);
  for (const iso of isos.value) if (iso.os_family) seen.add(iso.os_family);
  return [...seen].sort().map((v) => ({ label: v, value: v }));
});

const planColumns = [
  { dataIndex: 'name', title: '方案', width: 220, ellipsis: true },
  { dataIndex: 'os_type', title: '适用系统', width: 110 },
  { dataIndex: 'version', title: '版本', width: 90 },
  { dataIndex: 'partition', title: '分区', width: 110 },
  { dataIndex: 'network', title: '网络', width: 110 },
  { dataIndex: 'is_default', title: '默认', width: 70 },
  { dataIndex: 'actions', title: '操作', width: 190, fixed: 'right' as const },
];

function partitionLabel(plan: InstallPlan): string {
  const p = plan.partition_plan;
  if (!p) return '自动';
  if (p.partitions?.length) return `${p.partitions.length} 个分区`;
  return p.method === 'custom' ? '自定义' : '自动';
}

function networkLabel(plan: InstallPlan): string {
  const n = plan.network;
  if (!n) return '按档案';
  return n.dhcp === false && n.ip ? n.ip : 'DHCP';
}

async function load() {
  loading.value = true;
  loadError.value = '';
  try {
    const [planRes, imgRes, isoRes] = await Promise.all([
      listInstallPlansApi(),
      listExtractedImagesApi(),
      listIsosApi(),
    ]);
    plans.value = planRes.items ?? [];
    bindings.value = planRes.bindings ?? {};
    images.value = (imgRes.images ?? []) as PxeImageVersion[];
    isos.value = (isoRes.items ?? []) as PxeIsoItem[];
  } catch {
    // 拦截器的 toast 6 秒后会消失，之后只剩空表格，会被读成「方案没保存」。
    // 这里留一条常驻错误，让「加载失败」和「确实没有方案」可区分。
    loadError.value =
      '装机方案列表加载失败（服务端未就绪、端口不通，或前端与服务端版本不匹配）。点「刷新」重试；若刚更新过代码，请重启服务后再试。';
  } finally {
    loading.value = false;
  }
}

function newPlan() {
  form.value = emptyForm();
  partition.auto = true;
  partition.disk = 'sda';
  partition.wipe = true;
  partition.partitions = [];
  raid.level = '';
  raid.drives = '';
  raid.hotspare = '';
  raid.tool = 'auto';
  raid.write_cache = '';
  editing.value = true;
}

function editPlan(plan: InstallPlan) {
  form.value = {
    id: plan.id,
    name: plan.name,
    os_type: plan.os_type,
    version: plan.version ?? '',
    is_default: plan.is_default,
    enabled: plan.enabled,
    admin_password: '',
    username: plan.username ?? '',
    timezone: plan.timezone ?? 'Asia/Shanghai',
    dns: plan.dns ?? '',
    script_os_id: plan.script_os_id ?? '',
    dhcp: plan.network ? plan.network.dhcp !== false : true,
    ip: plan.network?.ip ?? '',
    mask: plan.network?.mask ?? '255.255.255.0',
    gateway: plan.network?.gateway ?? '',
    net_dns: plan.network?.dns ?? '',
  };
  editing.value = true;
  // 子窗体内容在打开后才挂载，等下一 tick 再把方案值灌进子组件
  void nextTick(() => {
    partitionRef.value?.load(plan.partition_plan);
    raidRef.value?.load(plan.raid_spec);
  });
}

async function save() {
  const f = form.value;
  if (!f.name.trim()) {
    message.warning('请填写方案名称');
    return;
  }
  if (!f.os_type) {
    message.warning('请选择适用系统');
    return;
  }
  if (f.admin_password && f.admin_password.length < 6) {
    message.warning('root 密码至少 6 位');
    return;
  }

  const raidSpec = raidRef.value?.collect();
  const body: Record<string, any> = {
    name: f.name.trim(),
    os_type: f.os_type,
    version: f.version,
    is_default: f.is_default,
    enabled: f.enabled,
    username: f.username.trim(),
    timezone: f.timezone.trim(),
    dns: f.dns.trim(),
    script_os_id: f.script_os_id,
    partition_plan: partitionRef.value?.collect() ?? { method: 'automatic' },
    network: f.dhcp
      ? { dhcp: true }
      : {
          dhcp: false,
          ip: f.ip.trim(),
          mask: f.mask.trim() || '255.255.255.0',
          gateway: f.gateway.trim(),
          dns: f.net_dns.trim(),
        },
    raid_spec: raidSpec,
  };
  if (f.admin_password) body.admin_password = f.admin_password;
  if (!raidSpec) delete body.raid_spec;

  saving.value = true;
  try {
    if (f.id) {
      await updateInstallPlanApi(f.id, body);
      message.success('方案已更新');
      editing.value = false;
    } else {
      const res = await createInstallPlanApi(body);
      // 新建后不关窗体：拿到方案 id，「生成的安装脚本」才能预览 / 写入 / 下载
      f.id = res.plan?.id ?? 0;
      message.success('方案已创建，可直接在下方预览生成的安装脚本');
    }
    await load();
  } catch {
    /* 拦截器已提示 */
  } finally {
    saving.value = false;
  }
}

async function remove(plan: InstallPlan) {
  await deleteInstallPlanApi(plan.id);
  message.success('已删除');
  if (form.value.id === plan.id) editing.value = false;
  await load();
}

async function makeDefault(plan: InstallPlan) {
  await setDefaultInstallPlanApi(plan.id);
  message.success(plan.is_default ? '已取消默认' : '已设为默认');
  await load();
}

function bindingCount(): number {
  return Object.keys(bindings.value).length;
}

onMounted(load);
</script>

<template>
  <Card size="small" title="装机方案">
    <template #extra>
      <Space>
        <Button :loading="loading" @click="load">刷新</Button>
        <Button type="primary" @click="newPlan">新建方案</Button>
      </Space>
    </template>

    <Alert
      class="mb-3"
      type="info"
      show-icon
      message="方案按「系统镜像版本」组织：一条方案声明适用的 os_type（+ 可选版本），装机时自动选用。"
      description="选用顺序：PXE 服务页「镜像版本选择」里绑定的方案 → 版本精确匹配 → 该系统通用方案 → 默认方案 → 全局默认值。都没配到时退回全局默认值，行为与以前一致。"
    />

    <Alert
      v-if="loadError"
      class="mb-3"
      type="error"
      show-icon
      message="装机方案加载失败"
      :description="loadError"
    />

    <Table
      :columns="planColumns"
      :data-source="plans"
      :loading="loading"
      :pagination="{ pageSize: 8, size: 'small', hideOnSinglePage: true }"
      row-key="id"
      size="small"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'os_type'">
          <Tag>{{ record.os_type }}</Tag>
        </template>
        <template v-else-if="column.dataIndex === 'version'">
          {{ record.version || '全部' }}
        </template>
        <template v-else-if="column.dataIndex === 'partition'">
          {{ partitionLabel(record as InstallPlan) }}
        </template>
        <template v-else-if="column.dataIndex === 'network'">
          {{ networkLabel(record as InstallPlan) }}
        </template>
        <template v-else-if="column.dataIndex === 'is_default'">
          <Tag v-if="record.is_default" color="blue">默认</Tag>
          <span v-else>—</span>
        </template>
        <template v-else-if="column.dataIndex === 'actions'">
          <Space :size="4" wrap>
            <Button size="small" type="link" @click="editPlan(record as InstallPlan)">编辑</Button>
            <Button size="small" type="link" @click="makeDefault(record as InstallPlan)">
              {{ record.is_default ? '取消默认' : '设为默认' }}
            </Button>
            <Button danger size="small" type="link" @click="remove(record as InstallPlan)">
              删除
            </Button>
          </Space>
        </template>
      </template>
    </Table>

    <div v-if="!plans.length && !loading && !loadError" class="py-4">
      <Empty description="还没有装机方案，点「新建方案」创建" />
    </div>

    <div v-if="bindings && bindingCount()" class="mt-2 text-xs text-gray-500">
      已在「PXE 服务 → 镜像版本选择」里绑定 {{ bindingCount() }} 个系统的方案。
    </div>

    <!-- ---------------- 方案编辑器（子窗体） ---------------- -->
    <Modal
      v-model:open="editing"
      :footer="null"
      destroy-on-close
      :title="form.id ? `编辑方案：${form.name}` : '新建方案'"
      width="900px"
      @cancel="editing = false"
    >
      <div class="max-h-[62vh] overflow-y-auto pr-1">
        <div class="flex flex-col gap-5">
          <!-- 基本信息 -->
          <div>
            <div class="mb-2 text-sm font-medium">基本信息</div>
            <Row :gutter="[12, 12]">
              <Col :xs="24" :md="8">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">方案名称</span>
                  <Input v-model:value="form.name" placeholder="如：Ubuntu 24.04 静态 IP + 自定义分区" />
                </div>
              </Col>
              <Col :xs="24" :md="8">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">适用系统（os_type）</span>
                  <Select
                    v-model:value="form.os_type"
                    :options="OS_TYPES"
                    show-search
                    placeholder="选择系统"
                  />
                  <span v-if="knownOsTypes.length" class="text-[11px] text-gray-400">
                    当前镜像库里出现过：{{ knownOsTypes.join('、') }}
                  </span>
                </div>
              </Col>
              <Col :xs="24" :md="8">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">版本（留空 = 该 OS 全部版本）</span>
                  <Select v-model:value="form.version" :options="versionOptions" show-search />
                </div>
              </Col>
              <Col :xs="24" :md="8">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">安装脚本目标镜像</span>
                  <Select
                    v-model:value="form.script_os_id"
                    :options="[
                      { label: '按适用系统自动判断', value: '' },
                      ...scriptOsOptions,
                    ]"
                    show-search
                  />
                </div>
              </Col>
              <Col :xs="24" :md="16" class="flex items-end gap-4 pb-1">
                <Checkbox v-model:checked="form.is_default">设为默认方案</Checkbox>
                <Checkbox v-model:checked="form.enabled">启用</Checkbox>
              </Col>
            </Row>
          </div>

          <!-- 分区定义 -->
          <div>
            <div class="mb-2 text-sm font-medium">分区定义</div>
            <PartitionEditor ref="partitionRef" v-model="partition" />
          </div>

          <!-- 用户密码 -->
          <div>
            <div class="mb-2 text-sm font-medium">用户密码（安装系统的登录口令）</div>
            <Row :gutter="[12, 12]">
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">root 密码</span>
                  <Input
                    v-model:value="form.admin_password"
                    placeholder="留空 = 用全局默认密码"
                    type="password"
                  />
                </div>
              </Col>
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">普通用户名（可选）</span>
                  <Input v-model:value="form.username" placeholder="留空只建 root" />
                </div>
              </Col>
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">时区</span>
                  <Input v-model:value="form.timezone" placeholder="Asia/Shanghai" />
                </div>
              </Col>
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">DNS</span>
                  <Input v-model:value="form.dns" placeholder="留空用网络配置里的" />
                </div>
              </Col>
            </Row>
          </div>

          <!-- 网络 -->
          <div>
            <div class="mb-2 text-sm font-medium">网络（业务网 IP）</div>
            <div class="mb-2">
              <Checkbox v-model:checked="form.dhcp">使用 DHCP</Checkbox>
              <span class="ml-2 text-xs text-gray-400">
                档案里填了业务 IP 的机器仍优先用自己的 IP
              </span>
            </div>
            <Row v-if="!form.dhcp" :gutter="[12, 12]">
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">IP 地址</span>
                  <Input v-model:value="form.ip" placeholder="192.168.1.50" />
                </div>
              </Col>
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">子网掩码</span>
                  <Input v-model:value="form.mask" placeholder="255.255.255.0" />
                </div>
              </Col>
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">网关</span>
                  <Input v-model:value="form.gateway" placeholder="192.168.1.1" />
                </div>
              </Col>
              <Col :xs="24" :md="6">
                <div class="flex flex-col gap-1">
                  <span class="text-xs text-gray-500">DNS</span>
                  <Input v-model:value="form.net_dns" placeholder="192.168.1.10" />
                </div>
              </Col>
            </Row>
          </div>

          <!-- RAID %pre -->
          <div>
            <div class="mb-2 text-sm font-medium">RAID %pre 脚本</div>
            <RaidPreForm ref="raidRef" v-model="raid" />
          </div>

          <!-- 安装脚本预览 -->
          <div>
            <div class="mb-2 text-sm font-medium">生成的安装脚本</div>
            <div v-if="!form.id" class="mb-2 text-xs text-orange-500">
              新建方案需先保存，保存后即可在此预览 / 写入 unattended 目录 / 下载。
            </div>
            <ScriptPreview
              :plan-id="form.id"
              :os-id="form.script_os_id"
              :os-options="scriptOsOptions"
            />
          </div>

          <div class="flex gap-2 border-t pt-3">
            <Button :loading="saving" type="primary" @click="save">
              {{ form.id ? '保存修改' : '创建方案' }}
            </Button>
            <Button @click="editing = false">取消</Button>
          </div>
        </div>
      </div>
    </Modal>
  </Card>
</template>
