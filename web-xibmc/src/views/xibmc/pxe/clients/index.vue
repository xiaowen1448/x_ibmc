<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Button,
  Card,
  Checkbox,
  Descriptions,
  DescriptionsItem,
  Empty,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'ant-design-vue';

import { useVbenVxeGrid, type VxeGridProps } from '#/adapter/vxe-table';

import {
  bulkAssignClientsApi,
  deletePxeClientApi,
  listClientGroupsApi,
  listIsosApi,
  listMenuTemplatesApi,
  listPxeClientsApi,
  scanPxeClientsApi,
  listPxeLeasesApi,
  listPxeLocalLogsApi,
  listPxeLocalTransfersApi,
  saveStaticBindingApi,
  updatePxeClientApi,
  type PxeClient,
  type PxeIsoItem,
  type PxeMenuTemplate,
} from '#/api';
import { confirmDialog, promptDialog } from '../../shared/confirm';
import StatusTag from '../../shared/StatusTag.vue';

defineOptions({ name: 'XibmcPxeClients' });

// ---------------- 客户端识别与绑定（DHCP 租约） ----------------

const leasesLoading = ref(false);
const bindingBusy = ref(false);

// ---------------- 装机编排（客户端注册表） ----------------

const clients = ref<PxeClient[]>([]);
const groups = ref<string[]>([]);
const isos = ref<PxeIsoItem[]>([]);
const templates = ref<PxeMenuTemplate[]>([]);
const clientsLoading = ref(false);
const selected = ref<PxeClient[]>([]);
const assignGroup = ref('');
const assignIso = ref('');
const assignTemplate = ref('');

// ---------------- 传输监控 ----------------



const transfers = ref<Record<string, any> | null>(null);


function humanSize(bytes?: number): string {
  if (!bytes) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}


/** 实时监控：真实客户端表（DHCP 租约 + 注册表合并） */
const liveColumns = [
  { dataIndex: 'mac', title: 'MAC / 主机名', width: 200, fixed: 'left' as const },
  { dataIndex: 'ip', title: 'IP', width: 140 },
  { dataIndex: 'arch', title: '固件', width: 80 },
  { dataIndex: 'online', title: '在线', width: 80 },
  { dataIndex: 'source', title: '来源', width: 110 },
  { dataIndex: 'kind', title: '类型', width: 100 },
  { dataIndex: 'boot_count', title: '引导次数', width: 90 },
  { dataIndex: 'last_boot_at', title: '最近引导', width: 170 },
  { dataIndex: 'binding', title: '当前绑定', width: 160, ellipsis: true },
  { dataIndex: 'install_status', title: '装机状态', width: 100 },
  { dataIndex: 'downloading', title: '正在下载', width: 220, ellipsis: true },
  { dataIndex: 'actions', title: '操作', width: 130, fixed: 'right' as const },
];

async function loadLeases() {
  /** 兼容旧调用点：实时表已合并租约，这里只做一次轻量刷新。*/
  leasesLoading.value = true;
  try {
    await loadMonitor();
  } finally {
    leasesLoading.value = false;
  }
}

async function bindLease(lease: any) {
  const ip = await promptDialog({
    title: '静态绑定',
    label: `为 ${lease.mac} 指定固定 IP（留空解除绑定）`,
    defaultValue: lease.ip ?? '',
  });
  if (ip === null) return;
  bindingBusy.value = true;
  try {
    await saveStaticBindingApi({ mac: lease.mac, ip: ip.trim(), hostname: lease.hostname });
    message.success(ip.trim() ? '已绑定' : '已解除绑定');
    await loadLeases();
  } finally {
    bindingBusy.value = false;
  }
}

/** 主动扫描 DHCP 地址池：发现"在线但还没来引导过"的机器。*/
async function scanClients() {
  scanning.value = true;
  try {
    const res = await scanPxeClientsApi();
    scanResult.value = {
      scanned: res.scanned ?? 0,
      range: res.range ?? '',
      duration: res.duration ?? 0,
      unknown: (res.unknown ?? []) as string[],
    };
    scannedIps.value = new Set((res.alive ?? []).map((a: any) => String(a.ip)));
    // MAC → IP：扫描命中同时带上 ARP 反查到的 MAC 与 IP。除了判在线，
    // 还用来回填租约里 IP 还是 0.0.0.0 的行（ProxyDHCP 模式下初始
    // DISCOVER 的 ciaddr 是 0.0.0.0，续课前看不到真实地址）。
    scannedMacs.value = new Map(
      (res.alive ?? [])
        .filter((a: any) => String(a.mac || '').trim())
        .map((a: any) => [String(a.mac).toLowerCase(), String(a.ip)] as [string, string]),
    );
    message.success(
      `扫描完成：${res.range} 共 ${res.scanned} 个地址，在网 ${(res.alive ?? []).length} 台`
      + ((res.unknown ?? []).length ? `（其中 ${res.unknown.length} 台不在租约中）` : ''),
    );
    await Promise.all([loadMonitor(), loadClients()]);
  } catch {
    /* 拦截器已提示 */
  } finally {
    scanning.value = false;
  }
}

const clientGridOptions: VxeGridProps<PxeClient> = {
  columns: [
    { type: 'checkbox', width: 44 },
    { field: 'mac', title: 'MAC / 主机名', minWidth: 200, fixed: 'left' as const },
    { field: 'ip_address', title: 'IP', minWidth: 130 },
    { field: 'group_name', title: '分组', minWidth: 110 },
    { field: 'binding', title: '当前绑定', minWidth: 180, slots: { default: 'binding' } },
    { field: 'install_status', title: '装机状态', minWidth: 120, slots: { default: 'status' } },
    { field: 'boot_count', title: '引导次数', minWidth: 90 },
    { field: 'last_boot_at', title: '最近引导', minWidth: 170 },
    {
      title: '操作',
      minWidth: 180,
      fixed: 'right' as const,
      slots: { default: 'action' },
    },
  ],
  keepSource: true,
  pagerConfig: { enabled: false },
  height: 'auto',
  checkboxConfig: { reserve: true },
};

const [Grid, gridApi] = useVbenVxeGrid<PxeClient>({ gridOptions: clientGridOptions });

const selectedMacs = computed(() => selected.value.map((c) => c.mac));

async function loadClients() {
  clientsLoading.value = true;
  try {
    const res = await listPxeClientsApi(assignGroup.value || undefined);
    clients.value = (res.items ?? []) as PxeClient[];
    groups.value = (res.groups ?? []) as string[];
    gridApi.grid?.loadData(clients.value);
  } catch {
    /* 拦截器已提示 */
  } finally {
    clientsLoading.value = false;
  }
}

async function loadGroups() {
  try {
    const res = await listClientGroupsApi();
    groups.value = (res.groups ?? []) as string[];
  } catch {
    /* 忽略 */
  }
}

async function loadMeta() {
  try {
    const [isoRes, tplRes] = await Promise.all([
      listIsosApi(),
      listMenuTemplatesApi(),
    ]);
    isos.value = (isoRes.items ?? []) as PxeIsoItem[];
    templates.value = (tplRes.items ?? []) as PxeMenuTemplate[];
  } catch {
    /* 忽略 */
  }
}

function onSelectionChange() {
  selected.value = (gridApi.grid?.getCheckboxRecords() ?? []) as PxeClient[];
}

function ensureSelected(action: string): boolean {
  if (selectedMacs.value.length) return true;
  message.warning(`请先勾选客户端再执行「${action}」`);
  return false;
}

async function bulkAssign() {
  if (!ensureSelected('批量分配')) return;
  const body: Record<string, any> = { macs: selectedMacs.value };
  if (assignIso.value) body.iso_id = assignIso.value;
  if (assignTemplate.value) body.template_id = assignTemplate.value;
  if (!assignIso.value && !assignTemplate.value) {
    const ok = await confirmDialog({
      title: '清除绑定',
      content: '未选择 ISO 或模板，将清除所选客户端的绑定，确认继续？',
    });
    if (!ok) return;
  }
  await bulkAssignClientsApi(body as any);
  message.success('已分配');
  await loadClients();
}

async function markInstalled() {
  if (!ensureSelected('标记已装机')) return;
  for (const mac of selectedMacs.value) {
    await updatePxeClientApi(mac, { install_status: 'installed' });
  }
  message.success('已标记');
  await loadClients();
}

async function clearBinding() {
  if (!ensureSelected('清除绑定')) return;
  await bulkAssignClientsApi({ macs: selectedMacs.value });
  message.success('已清除绑定');
  await loadClients();
}

async function removeClient(client: PxeClient) {
  const ok = await confirmDialog({
    title: '删除客户端',
    content: `确认删除客户端 ${client.mac}？`,
    danger: true,
  });
  if (!ok) return;
  await deletePxeClientApi(client.mac);
  message.success('已删除');
  await loadClients();
}

async function editClient(client: PxeClient) {
  const group = await promptDialog({
    title: '编辑客户端',
    label: '分组',
    defaultValue: client.group_name ?? '',
  });
  if (group === null) return;
  const patch: Record<string, any> = { group };
  const binding = await promptDialog({
    title: '编辑客户端',
    label: '绑定 ISO id 或 t:模板id（留空清除）',
    defaultValue: '',
  });
  if (binding === null) return;
  if (binding.startsWith('t:')) patch.template_id = binding.slice(2);
  else if (binding) patch.iso_id = binding;
  await updatePxeClientApi(client.mac, patch);
  message.success('已更新');
  await loadClients();
}

async function loadTransfers() {
  try {
    transfers.value = await listPxeLocalTransfersApi(50);
  } catch {
    /* 轮询失败保留上一次数据：清空会让整个卡片闪成"暂无数据" */
  }
}

/** 传输记录归一化：TFTP 记录是 {file,bytes}，HTTP 记录是 {role,path,size}。*/
const normalizedTransfers = computed(() =>
  ((transfers.value?.transfers ?? []) as any[]).map((r, index) => ({
    id: `${r.finished_at ?? r.at ?? index}-${r.client ?? ''}-${r.path ?? r.file ?? ''}`,
    file: r.file || (r.role ? `${r.role}/${r.path}` : r.path) || '—',
    client: r.client,
    size: r.size ?? r.bytes ?? 0,
    ok: r.ok !== false,
  })),
);

function bindingLabel(client: PxeClient): string {
  if (client.assigned_template_name) return `模板：${client.assigned_template_name}`;
  if (client.assigned_iso_name) return `ISO：${client.assigned_iso_name}`;
  if (client.assigned_iso_id) return `ISO：${client.assigned_iso_id}`;
  return '—';
}

// ---------------- 实时监控：真实客户端 / 动态 ----------------

/** 真实客户端 = DHCP 租约（在网真相）+ 注册表（引导次数/绑定/装机状态）按 MAC 合并 */
const liveClients = ref<any[]>([]);
const activity = ref<any[]>([]);
const monitorLoading = ref(false);
const autoRefresh = ref(true);
const scanning = ref(false);
const scanResult = ref<{ scanned: number; range: string; duration: number; unknown: string[] } | null>(null);
const scannedIps = ref<Set<string>>(new Set());
/** 扫描命中的 MAC → IP（ARP 反查）。两个用途：
 *  1. 初始引导阶段租约里 IP 还是 0.0.0.0（ProxyDHCP 模式下首包
 *     ciaddr=0.0.0.0），按 IP 匹配不上，靠 MAC 兜底认定为在线；
 *  2. 用扫描到的真实 IP **回填**这些行的 IP 列——否则监控面上
 *     在线设备显示成 0.0.0.0。 */
const scannedMacs = ref<Map<string, string>>(new Map());

function leaseOnline(expires?: number): boolean {
  return Number(expires || 0) > Date.now() / 1000;
}

/** 这一行算"在线"：租约还有效（DHCP 观测 TTL 内出现过），或最近一次主动扫描
 *  按 IP / MAC 命中过它（初始引导阶段租约 IP 还是 0.0.0.0，靠 MAC 兜底）。 */
function rowOnline(row: any): boolean {
  if (row.online) return true;
  if (row.ip && scannedIps.value.has(String(row.ip))) return true;
  return scannedMacs.value.has(String(row.mac || '').toLowerCase());
}

/** 展示用 IP：租约/注册表里的 IP 是空或 0.0.0.0 时，用最近一次扫描
 *  按 MAC 命中的真实 IP 回填（ProxyDHCP 模式下首包看不到客户端地址）。 */
function displayIp(mac: string, ip?: string): string {
  const known = String(ip || '').trim();
  if (known && known !== '0.0.0.0') return known;
  return scannedMacs.value.get(String(mac || '').toLowerCase()) || known;
}

/**
 * 表格只展示**在线**设备：租约有效（最近一次 DHCP 观测）或最近一次扫描
 * 打到过。历史记录（观测过但已下线的旧 MAC）不占版面——需要时它们的
 * 绑定信息仍在下方「装机编排」注册表里可查可管。
 */
const visibleClients = computed(() => liveClients.value.filter(rowOnline));

function clockTime(epoch?: number): string {
  if (!epoch) return '—';
  return new Date(epoch * 1000).toLocaleTimeString();
}

async function loadMonitor() {
  monitorLoading.value = true;
  try {
    const [leaseRes, clientRes, transferRes] = await Promise.all([
      listPxeLeasesApi(),
      listPxeClientsApi(),
      listPxeLocalTransfersApi(50),
    ]);
    // 正在下载：IP → 文件（传输监控的进行中条目）
    const downloading: Record<string, string> = {};
    for (const t of transferRes.active ?? []) {
      downloading[String(t.client)] = `${t.role ? `${t.role}/` : ''}${t.path}`;
    }
    const registry = new Map<string, any>(
      (clientRes.items ?? []).map((c: PxeClient) => [String(c.mac).toLowerCase(), c]),
    );

    // 租约为准：真实在网的机器
    const rows: any[] = (leaseRes.leases ?? []).map((l: any) => {
      const reg = registry.get(String(l.mac).toLowerCase());
      const ip = displayIp(l.mac, l.ip);
      return {
        mac: l.mac,
        ip,
        hostname: l.hostname || reg?.hostname || '',
        arch: l.arch,
        is_static: Boolean(l.static),
        online: leaseOnline(l.expires),
        boot_count: reg?.boot_count ?? 0,
        last_boot_at: reg?.last_boot_at ?? '',
        install_status: reg?.install_status ?? 'unknown',
        binding: reg ? bindingLabel(reg) : '—',
        downloading: downloading[ip] ?? downloading[String(l.ip)] ?? '',
        scanned:
          scannedIps.value.has(String(l.ip)) ||
          scannedMacs.value.has(String(l.mac || '').toLowerCase()),
      };
    });
    // 注册表里有、租约里没有的（已下线）也并进来，由 visibleClients 统一
    // 按“在线”过滤——监控面只展示在网设备，历史记录不占版面
    const seen = new Set(rows.map((r) => String(r.mac).toLowerCase()));
    for (const c of (clientRes.items ?? []) as PxeClient[]) {
      if (seen.has(String(c.mac).toLowerCase())) continue;
      rows.push({
        mac: c.mac, ip: displayIp(c.mac, c.ip_address), hostname: c.hostname,
        arch: '', is_static: false, online: false, boot_count: c.boot_count,
        last_boot_at: c.last_boot_at, install_status: c.install_status,
        binding: bindingLabel(c), downloading: '',
        scanned: scannedMacs.value.has(String(c.mac || '').toLowerCase()),
      });
    }
    liveClients.value = rows;
  } catch {
    /* 拦截器已提示 */
  } finally {
    monitorLoading.value = false;
  }
}

/** 实时动态：服务日志里与客户端相关的行（DHCP 引导请求 / 传输 / 菜单）。

  轮询只做**增量追加**：记住已见过的 (time,message)，新行插到最前面，
  老行不动——否则整表重渲染会闪跳，也没法像实时日志那样"往下长"。
*/
const seenActivity = new Set<string>();

async function loadActivity() {
  try {
    const res = await listPxeLocalLogsApi(150);
    const rows = (res.logs ?? []).filter((l: any) => {
      const text = String(l.message ?? '');
      return /客户端|传输|菜单|应答|PXEClient|引导|已启动|已停止|失败|错误/.test(text);
    });
    const fresh = rows
      .slice(-80)
      .reverse()
      .filter((l: any) => {
        const key = `${l.time}|${l.level}|${l.message}`;
        if (seenActivity.has(key)) return false;
        seenActivity.add(key);
        return true;
      });
    if (fresh.length) activity.value = [...fresh, ...activity.value].slice(0, 80);
  } catch {
    /* 忽略轮询失败 */
  }
}

let monitorTimer: ReturnType<typeof setInterval> | undefined;
let activityTimer: ReturnType<typeof setInterval> | undefined;
let transferTimer: ReturnType<typeof setInterval> | undefined;

function startMonitors() {
  stopMonitors();
  if (!autoRefresh.value) return;
  monitorTimer = setInterval(() => void loadMonitor(), 4000);
  activityTimer = setInterval(() => void loadActivity(), 2000);
  // 传输与带宽：2 秒一刷。带宽窗口是 5 秒，这个节奏能让速率数字平滑
  // 走动，又不会把请求打太密（数据是进程内观测，很轻）
  transferTimer = setInterval(() => void loadTransfers(), 2000);
}

function stopMonitors() {
  if (monitorTimer) clearInterval(monitorTimer);
  if (activityTimer) clearInterval(activityTimer);
  if (transferTimer) clearInterval(transferTimer);
  monitorTimer = activityTimer = transferTimer = undefined;
}

function toggleAutoRefresh() {
  if (autoRefresh.value) {
    startMonitors();
  } else {
    stopMonitors();
  }
}

onUnmounted(stopMonitors);
onMounted(async () => {
  await Promise.all([
    loadClients(),
    loadGroups(),
    loadMeta(),
    loadTransfers(),
    loadMonitor(),
    loadActivity(),
  ]);
  startMonitors();
});
</script>
<template>
  <Page
    description="真实客户端实时监控（只展示当前在网设备：DHCP 观测 TTL 内出现过或扫描命中）、PXE 实时动态与传输带宽。完整服务日志见 logs/xibmc_&lt;端口&gt;.log。"
    title="客户端与监控"
  >
    <!-- ============ 1. 真实客户端（DHCP 观测 + 注册表合并 + 主动扫描） ============ -->
    <Card class="mb-4" size="small" title="真实客户端（实时）">
      <template #extra>
        <Space wrap>
          <Checkbox v-model:checked="autoRefresh" @change="toggleAutoRefresh">自动刷新</Checkbox>
          <Button :loading="monitorLoading" @click="loadMonitor">刷新</Button>
          <Button :loading="scanning" type="primary" @click="scanClients">
            扫描网络客户端
          </Button>
        </Space>
      </template>

      <div class="mb-2 flex flex-wrap items-center gap-3 text-xs text-gray-500">
        <span>在网 {{ liveClients.filter((c) => c.online).length }} 台</span>
        <span>正在下载 {{ liveClients.filter((c) => c.downloading).length }} 台</span>
        <span>已装机 {{ liveClients.filter((c) => c.install_status === 'installed').length }} 台</span>
        <span v-if="scanResult" class="text-blue-600">
          上次扫描：{{ scanResult.range }} 共 {{ scanResult.scanned }} 个地址，在网 {{ scannedIps.size }} 台，
          用时 {{ scanResult.duration }}s
          <template v-if="scanResult.unknown.length">
            （{{ scanResult.unknown.length }} 台不在租约中：{{ scanResult.unknown.join('、') }}）
          </template>
        </span>
      </div>

      <Table
        :columns="liveColumns"
        :data-source="visibleClients"
        :loading="monitorLoading"
        :pagination="false"
        row-key="mac"
        size="small"
        :scroll="{ x: 1500 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'mac'">
            <div class="font-medium">{{ record.mac }}</div>
            <div class="text-xs text-gray-400">{{ record.hostname || '—' }}</div>
          </template>
          <template v-else-if="column.dataIndex === 'online'">
            <Tag :color="record.online ? 'green' : 'default'">
              {{ record.online ? '在线' : '离线' }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'source'">
            <Space :size="4" wrap>
              <Tag color="blue">DHCP</Tag>
              <Tag v-if="record.scanned" color="purple">扫描</Tag>
            </Space>
          </template>
          <template v-else-if="column.dataIndex === 'kind'">
            <Tag :color="record.is_static ? 'blue' : 'default'">
              {{ record.is_static ? '静态绑定' : '动态' }}
            </Tag>
          </template>
          <template v-else-if="column.dataIndex === 'downloading'">
            <span v-if="record.downloading" class="text-xs text-blue-600">
              ↓ {{ record.downloading }}
            </span>
            <span v-else class="text-xs text-gray-400">—</span>
          </template>
          <template v-else-if="column.dataIndex === 'install_status'">
            <StatusTag :status="record.install_status" />
          </template>
          <template v-else-if="column.dataIndex === 'last_boot_at'">
            {{ record.last_boot_at ? new Date(record.last_boot_at).toLocaleString() : '—' }}
          </template>
          <template v-else-if="column.dataIndex === 'actions'">
            <Button :loading="bindingBusy" size="small" type="link" @click="bindLease(record)">
              {{ record.is_static ? '解除绑定' : '绑定此地址' }}
            </Button>
          </template>
        </template>
      </Table>
      <Empty v-if="!visibleClients.length && !monitorLoading" description="还没有客户端连上来" />
    </Card>

    <!-- ============ 2. PXE 实时动态 ============ -->
      <!-- 实时动态 -->
      <Card size="small" title="PXE 实时动态">
        <template #extra>
          <Space wrap>
            <span class="text-xs text-gray-400">每 2 秒增量刷新</span>
            <Button size="small" @click="loadActivity">刷新</Button>
          </Space>
        </template>
        <Empty v-if="!activity.length" :image="false" description="暂无动态" />
        <div v-else class="max-h-96 overflow-y-auto rounded border border-dashed p-2">
          <div
            v-for="(item, index) in activity"
            :key="index"
            class="flex gap-2 border-b border-dashed py-1 text-xs last:border-0"
          >
            <span class="shrink-0 font-mono text-gray-400">{{ clockTime(item.time) }}</span>
            <Tag
              class="!mr-0 shrink-0"
              :color="item.level === 'error' ? 'red' : item.level === 'warn' ? 'orange' : 'blue'"
            >
              {{ item.level }}
            </Tag>
            <span class="break-all" :class="item.level === 'error' ? 'text-red-600' : ''">
              {{ item.message }}
            </span>
          </div>
        </div>
      </Card>

    <!-- ============ 3. 装机编排（客户端注册表） ============ -->
    <Card class="mb-4" size="small" title="装机编排（客户端注册表）">
      <template #extra>
        <Space wrap>
          <Button :loading="clientsLoading" @click="loadClients">刷新</Button>
          <Button type="primary" @click="bulkAssign">批量分配</Button>
          <Button @click="markInstalled">标记已装机</Button>
          <Button @click="clearBinding">清除绑定</Button>
        </Space>
      </template>

      <div class="mb-3 flex flex-wrap items-end gap-3">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">分组</span>
          <Select
            v-model:value="assignGroup"
            :options="[{ label: '全部', value: '' }, ...groups.map((g) => ({ label: g, value: g }))]"
            class="!w-40"
            @change="loadClients"
          />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">绑定 ISO</span>
          <Select
            v-model:value="assignIso"
            :options="[
              { label: '（不指定）', value: '' },
              ...isos.filter((i) => i.status === 'ready').map((i) => ({ label: i.display_name || i.filename, value: i.id })),
            ]"
            class="!w-56"
          />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">绑定模板</span>
          <Select
            v-model:value="assignTemplate"
            :options="[
              { label: '（不指定）', value: '' },
              ...templates.map((t) => ({ label: t.name, value: t.id })),
            ]"
            class="!w-56"
          />
        </div>
      </div>

      <Grid @checkbox-change="onSelectionChange" @checkbox-all="onSelectionChange">
        <template #mac="{ row }">
          <div class="font-medium">{{ row.mac }}</div>
          <div class="text-xs text-gray-400">{{ row.hostname || '—' }}</div>
        </template>
        <template #binding="{ row }">
          {{ bindingLabel(row) }}
        </template>
        <template #status="{ row }">
          <StatusTag :status="row.install_status" />
        </template>
        <template #action="{ row }">
          <Space :size="4">
            <Button size="small" type="link" @click="editClient(row)">分组/绑定</Button>
            <Button danger size="small" type="link" @click="removeClient(row)">删除</Button>
          </Space>
        </template>
      </Grid>
    </Card>

    <!-- ============ 4. 传输与带宽（整行，内含三张表） ============ -->
    <div class="mb-4">
      <Card size="small" title="传输与带宽">
        <template #extra>
          <Button size="small" @click="loadTransfers">刷新</Button>
        </template>
        <Empty v-if="!transfers" description="暂无数据" />

        <template v-else>
          <Descriptions bordered :column="3" size="small">
            <DescriptionsItem label="累计请求">
              {{ transfers.bandwidth?.total_requests ?? 0 }}
            </DescriptionsItem>
            <DescriptionsItem label="累计流量">
              {{ humanSize(transfers.bandwidth?.total_bytes) }}
            </DescriptionsItem>
            <DescriptionsItem label="平均速率">
              {{ humanSize(transfers.bandwidth?.avg_rate) }}/s
            </DescriptionsItem>
            <DescriptionsItem :label="`窗口(${transfers.bandwidth?.window ?? 0}s)流量`">
              {{ humanSize(transfers.bandwidth?.bytes) }}
            </DescriptionsItem>
            <DescriptionsItem label="窗口速率">
              {{ humanSize(transfers.bandwidth?.rate) }}/s
            </DescriptionsItem>
            <DescriptionsItem label="进行中">
              {{ (transfers.active ?? []).length }}
            </DescriptionsItem>
            <DescriptionsItem label="TFTP 请求/成功/失败">
              {{ transfers.stats?.requests ?? 0 }} / {{ transfers.stats?.ok ?? 0 }} /
              {{ transfers.stats?.errors ?? 0 }}
            </DescriptionsItem>
            <DescriptionsItem label="TFTP 流量">
              {{ humanSize(transfers.stats?.bytes) }}
            </DescriptionsItem>
            <DescriptionsItem label="错误总数">
              {{ transfers.bandwidth?.total_errors ?? 0 }}
            </DescriptionsItem>
          </Descriptions>

          <div class="mt-3 text-xs font-medium">按客户端（窗口内）</div>
          <Table
            v-if="(transfers.by_client ?? []).length"
            :columns="[
              { dataIndex: 'client', title: '客户端' },
              { dataIndex: 'bytes', title: '窗口流量', width: 120 },
              { dataIndex: 'rate', title: '速率', width: 110 },
              { dataIndex: 'requests', title: '完成数', width: 90 },
              { dataIndex: 'active', title: '进行中', width: 90 },
            ]"
            :data-source="(transfers.by_client ?? []) as any[]"
            :pagination="false"
            row-key="client"
            size="small"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'bytes'">
                {{ humanSize(record.bytes) }}
              </template>
              <template v-else-if="column.dataIndex === 'rate'">
                {{ humanSize(record.rate) }}/s
              </template>
            </template>
          </Table>
          <div v-else class="mt-1 text-xs text-gray-400">窗口内没有客户端流量</div>

          <div class="mt-3 text-xs font-medium">进行中</div>
          <Table
            v-if="(transfers.active ?? []).length"
            :columns="[
              { dataIndex: 'client', title: '客户端', width: 150 },
              { dataIndex: 'file', title: '文件' },
              { dataIndex: 'size', title: '体积', width: 110 },
              { dataIndex: 'started_at', title: '开始于', width: 190 },
            ]"
            :data-source="(transfers.active ?? []) as any[]"
            :pagination="false"
            row-key="path"
            size="small"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'file'">
                {{ record.role ? `${record.role}/${record.path}` : record.path }}
              </template>
              <template v-else-if="column.dataIndex === 'size'">
                {{ humanSize(record.size) }}
              </template>
            </template>
          </Table>
          <div v-else class="mt-1 text-xs text-gray-400">当前没有进行中的传输</div>
          <div class="mt-3 text-xs font-medium">最近传输</div>
          <Table
            :columns="[
              { dataIndex: 'file', title: '文件' },
              { dataIndex: 'client', title: '客户端', width: 150 },
              { dataIndex: 'size', title: '体积', width: 110 },
              { dataIndex: 'result', title: '结果', width: 90 },
            ]"
            :data-source="normalizedTransfers"
            :pagination="{ pageSize: 8, size: 'small', hideOnSinglePage: true }"
            row-key="id"
            size="small"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.dataIndex === 'size'">
                {{ humanSize(record.size) }}
              </template>
              <template v-else-if="column.dataIndex === 'result'">
                <Tag :color="record.ok === false ? 'red' : 'green'">
                  {{ record.ok === false ? '失败' : '成功' }}
                </Tag>
              </template>
            </template>
          </Table>
          <div v-if="!normalizedTransfers.length" class="mt-1 text-xs text-gray-400">
            暂无传输记录
          </div>
        </template>
      </Card>
    </div>

    <!-- 服务日志已改为后台文件日志：logs/xibmc_<端口>.log（页面不再展示） -->
  </Page>
</template>
