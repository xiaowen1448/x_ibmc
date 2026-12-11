<script setup lang="ts">
import type { IdentifyResult } from '#/api';

import { computed, onUnmounted, ref } from 'vue';

import { Page } from '@vben/common-ui';

import {
  Alert,
  Button,
  Card,
  Descriptions,
  DescriptionsItem,
  Drawer,
  Dropdown,
  Empty,
  Menu,
  MenuDivider,
  MenuItem,
  Space,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';

import { useVbenVxeGrid, type VxeGridProps } from '#/adapter/vxe-table';

import {
  consoleBmcApi,
  deleteBmcApi,
  getBmcStateApi,
  getBmcHardwareApi,
  identifyBmcApi,
  listBmcsApi,
  listTasksApi,
  getTaskApi,
  listVendorsApi,
  batchPowerApi,
  createBmcApi,
  type BmcItem,
  type BmcHardware,
  type DiscoveredHost,
  type TaskItem,
} from '#/api';
import { downloadFile } from '#/api/download';

import { confirmDialog } from '../shared/confirm';
import StatusTag from '../shared/StatusTag.vue';
import BmcActionModals from './bmc-action-modals.vue';
import BmcFormModal from './bmc-form-modal.vue';
import InstallModal from './install-modal.vue';
import ScanModal from './scan-modal.vue';
import ScanResultPanel from './scan-result-panel.vue';
import HardwareInfoTabs from './hardware-info-tabs.vue';
import InspurHardwareInfo from './inspur-hardware-info.vue';

defineOptions({ name: 'XibmcServers' });

interface VendorInfo {
  label: string;
  default_username: string;
  ports: number[];
}

interface Row extends BmcItem {
  model?: string;
  power_state?: string;
  /** 装机状态列展示用（由装机任务镜像过来，触发表格重绘） */
  install_state?: string;
}

const POWER_LABELS: Record<string, string> = {
  on: '开机',
  off: '关机',
  reset: '重启',
  cycle: '电源循环',
};

const vendors = ref<Record<string, VendorInfo>>({});
const rows = ref<Row[]>([]);
const selected = ref<Row[]>([]);
const loading = ref(false);
const busy = ref(false);
const identify = ref<IdentifyResult | null>(null);
const identifyTarget = ref('');
const identifyLoading = ref(false);
const hardware = ref<BmcHardware | null>(null);
const hardwareOpen = ref(false);
const hardwareLoading = ref(false);
const hardwareExporting = ref(false);
const hardwareTarget = ref('');
const hardwareTargetId = ref('');
const hardwareVendor = ref('');
const addOpen = ref(false);
const scanOpen = ref(false);
const installOpen = ref(false);
const scanHosts = ref<DiscoveredHost[]>([]);
const actionKind = ref<'' | 'media' | 'raid' | 'firmware' | 'bios'>('');
const actionTarget = ref<Row | null>(null);

const selectedIds = computed(() => selected.value.map((row) => row.id));

const gridOptions: VxeGridProps<Row> = {
  columns: [
    { type: 'checkbox', width: 44, fixed: 'left' as const },
    { field: 'name', title: '名称', minWidth: 130, fixed: 'left' as const },
    { field: 'host', title: '地址', minWidth: 140 },
    { field: 'vendor', title: '厂商', minWidth: 110, slots: { default: 'vendor' } },
    { field: 'model', title: '机型', minWidth: 150, slots: { default: 'model' } },
    { field: 'power_state', title: '电源', minWidth: 90, slots: { default: 'power' } },
    {
      field: 'install_state',
      title: '装机状态',
      minWidth: 150,
      slots: { default: 'install' },
    },
    {
      title: '操作',
      minWidth: 260,
      fixed: 'right' as const,
      slots: { default: 'action' },
    },
  ],
  keepSource: true,
  pagerConfig: { enabled: false },
  height: 'auto',
  rowConfig: { height: 40 },
  checkboxConfig: { reserve: true },
};

const [Grid, gridApi] = useVbenVxeGrid<Row>({ gridOptions });

async function loadBmcs() {
  loading.value = true;
  try {
    const list = await listBmcsApi();
    rows.value = list;
    gridApi.grid?.loadData(list);
    void refreshStates(list);
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

/**
 * 逐台拉取电源/机型。离开页面或重新加载时 abort 掉在途请求，
 * 否则切走后仍会继续打 /bmcs/{id}/state，离线设备会刷出一串 502。
 */
let stateController: AbortController | null = null;

async function refreshStates(list: Row[]) {
  stateController?.abort();
  const controller = new AbortController();
  stateController = controller;

  for (const bmc of list) {
    if (controller.signal.aborted) return;
    try {
      const state = await getBmcStateApi(bmc.id, controller.signal);
      bmc.model = state.model || '';
      bmc.power_state = state.power_state || '';
    } catch {
      bmc.model = '';
      bmc.power_state = '';
    }
  }
  if (!controller.signal.aborted) gridApi.grid?.loadData(rows.value);
}

onUnmounted(() => {
  stateController?.abort();
  if (installTimer) window.clearInterval(installTimer);
});

async function loadVendors() {
  try {
    vendors.value = await listVendorsApi();
  } catch {
    /* 忽略：厂商下拉退化为原始 key */
  }
}

function onSelectionChange(event?: { records?: Row[]; reserves?: Row[] }) {
  const records = event
    ? [...(event.records || []), ...(event.reserves || [])]
    : gridApi.grid?.getCheckboxRecords() ?? [];
  const unique = new Map<string, Row>();
  for (const row of records as Row[]) {
    if (row?.id) unique.set(row.id, row);
  }
  selected.value = [...unique.values()];
}

function ensureSelected(action: string): boolean {
  if (!selectedIds.value.length) onSelectionChange();
  if (selectedIds.value.length) return true;
  message.warning(`请先勾选服务器再执行「${action}」`);
  return false;
}

async function runBatch(action: string, fn: () => Promise<unknown>) {
  if (!ensureSelected(action)) return;
  busy.value = true;
  try {
    await fn();
    message.success(`${action} 已提交，可在「任务」页查看进度`);
  } finally {
    busy.value = false;
  }
}

async function doPower(action: string) {
  await runBatch(POWER_LABELS[action] ?? action, () =>
    batchPowerApi(selectedIds.value, action),
  );
}

async function doIdentify() {
  if (!ensureSelected('识别机型')) return;
  identifyLoading.value = true;
  identify.value = null;
  try {
    for (const bmc of selected.value) {
      identifyTarget.value = bmc.name;
      identify.value = await identifyBmcApi(bmc.id);
    }
  } finally {
    identifyLoading.value = false;
  }
}

async function doIdentifyRow(row: Row) {
  identifyTarget.value = row.name;
  identify.value = null;
  identifyLoading.value = true;
  try {
    identify.value = await identifyBmcApi(row.id);
  } finally {
    identifyLoading.value = false;
  }
}

async function openHardware(row: Row) {
  hardwareTargetId.value = row.id;
  hardwareVendor.value = row.vendor;
  hardwareTarget.value = row.name;
  hardwareOpen.value = true;
  hardwareLoading.value = true;
  hardware.value = null;
  try {
    const res = await getBmcHardwareApi(row.id);
    hardware.value = res.hardware;
  } finally {
    hardwareLoading.value = false;
  }
}

async function exportHardwareDetail() {
  if (!hardwareTargetId.value || hardwareExporting.value) return;
  hardwareExporting.value = true;
  try {
    await downloadFile(`/bmcs/${hardwareTargetId.value}/hardware/export`, {
      method: 'GET',
      timeout: 240_000,
    });
    message.success('硬件详情已开始下载');
  } catch (error) {
    message.error((error as Error).message || '导出失败');
  } finally {
    hardwareExporting.value = false;
  }
}

async function doExportReport() {
  try {
    await downloadFile('/reports/export', {
      method: 'POST',
      data: { bmc_ids: selectedIds.value, archive: false },
      filename: `x_ibmc-硬件报表-${Date.now()}.xlsx`,
    });
    message.success('报表已开始下载');
  } catch (error) {
    message.error((error as Error).message);
  }
}

// ---------------- IBMC 装机状态（按 bmc_id 展示在表格「装机状态」列） ----------------
interface InstallState {
  /** running / ok / failed / stopped */
  status: 'failed' | 'ok' | 'running' | 'stopped';
  /** 后端阶段：cd_boot_prepared / installing / completed */
  phase?: string;
  label: string;
  color: string;
  iso?: string;
  detail?: string;
  updatedAt?: string;
}

const INSTALL_META: Record<string, { label: string; color: string }> = {
  cd_boot_prepared: { label: '已挂载 ISO', color: 'blue' },
  installing: { label: '安装中', color: 'blue' },
  completed: { label: '已完成', color: 'green' },
  pxe_boot_prepared: { label: '已设 PXE 引导', color: 'blue' },
};

const installStates = ref<Record<string, InstallState>>({});
const installTaskId = ref('');
let installTimer: number | undefined;

const INSTALL_TERMINAL = new Set(['failed', 'partial', 'stopped', 'success']);

function installDetail(per: Record<string, any>): string {
  const parts: string[] = [];
  if (per.iso_name) parts.push(`ISO：${per.iso_name}`);
  if (per.iso_url) parts.push(`地址：${per.iso_url}`);
  if (per.boot_method) parts.push(`引导：${per.boot_method}`);
  if (per.power_action) parts.push(`电源动作：${per.power_action}`);
  if (per.boot_parameter) parts.push(`启动参数：${per.boot_parameter}`);
  if (per.unattended?.config_url) parts.push(`应答文件：${per.unattended.config_url}`);
  if (per.unattended_error) parts.push(`应答文件生成失败：${per.unattended_error}`);
  if (per.cleanup) parts.push(`清理：${per.cleanup}`);
  return parts.join('\n');
}

/** 装机状态列的悬浮详情。 */
function installDetailText(state?: InstallState): string {
  if (!state) return '';
  const lines = [`状态：${state.label}`];
  if (state.iso) lines.push(`ISO：${state.iso}`);
  if (state.detail) lines.push(state.detail);
  if (state.updatedAt) lines.push(`更新时间：${state.updatedAt}`);
  return lines.join('\n');
}

/** 从任务消息里摘出该 BMC 的失败原因（形如 "成功 0 / 失败 1；<id前8位>: 失败：…"）。 */
function failureFromMessage(message: string, bmcId: string): string {
  const text = String(message || '');
  const prefix = `${bmcId.slice(0, 8)}:`;
  const idx = text.indexOf(prefix);
  if (idx < 0) return '';
  let rest = text.slice(idx + prefix.length);
  // 截到下一台设备（<8位id>: ）或结尾
  const next = rest.search(/[0-9a-f]{8}: /i);
  if (next > 0) rest = rest.slice(0, next);
  return rest.trim().replace(/[|；]\s*$/, '');
}

function applyInstallTask(task: TaskItem) {
  const perBmc: Record<string, any> = task.result?.per_bmc ?? {};
  for (const id of task.targets ?? []) {
    const per = perBmc[id];
    if (per) {
      const meta = INSTALL_META[String(per.phase)] ?? { label: '进行中', color: 'blue' };
      installStates.value[id] = {
        status: per.phase === 'completed' ? 'ok' : 'running',
        phase: per.phase,
        label: meta.label,
        color: meta.color,
        iso: per.iso_name,
        detail: installDetail(per),
        updatedAt: task.updated_at,
      };
      continue;
    }
    const running = task.status === 'pending' || task.status === 'running';
    if (running) {
      installStates.value[id] = {
        status: 'running',
        label: '进行中',
        color: 'blue',
        updatedAt: task.updated_at,
      };
    } else if (task.status === 'stopped') {
      installStates.value[id] = {
        status: 'stopped',
        label: '已停止',
        color: 'orange',
        detail: task.message,
        updatedAt: task.updated_at,
      };
    } else if (task.status === 'success') {
      installStates.value[id] = {
        status: 'ok',
        label: '已完成',
        color: 'green',
        updatedAt: task.updated_at,
      };
    } else {
      installStates.value[id] = {
        status: 'failed',
        label: '失败',
        color: 'red',
        detail: failureFromMessage(task.message, id) || task.message,
        updatedAt: task.updated_at,
      };
    }
  }
  // 镜像到行数据，触发表格重绘（vxe 单元格不随父组件重绘）
  let changed = false;
  for (const row of rows.value) {
    const label = installStates.value[row.id]?.label ?? '';
    if (row.install_state !== label) {
      row.install_state = label;
      changed = true;
    }
  }
  if (changed) gridApi.grid?.loadData(rows.value);
}

async function refreshInstallTask() {
  if (!installTaskId.value) return;
  try {
    const task = await getTaskApi(installTaskId.value);
    applyInstallTask(task);
    if (INSTALL_TERMINAL.has(task.status)) {
      installTaskId.value = '';
      if (installTimer) {
        window.clearInterval(installTimer);
        installTimer = undefined;
      }
    }
  } catch {
    installTaskId.value = '';
    if (installTimer) {
      window.clearInterval(installTimer);
      installTimer = undefined;
    }
  }
}

function onInstallStarted(task: TaskItem) {
  installTaskId.value = task.id;
  applyInstallTask(task);
  if (installTimer) window.clearInterval(installTimer);
  installTimer = window.setInterval(refreshInstallTask, 2000);
}

/** 进页面时回填最近的装机任务，刷新后「装机状态」列不清空。 */
async function loadRecentInstalls() {
  try {
    const tasks = await listTasksApi({ kind: 'provision', limit: 5 });
    for (const task of [...tasks].reverse()) applyInstallTask(task);
  } catch {
    /* 忽略 */
  }
}

// ---------------- iBMC 扫描结果（展示在本页，可一键入库） ----------------
async function onScanned(hosts: DiscoveredHost[]) {
  scanHosts.value = hosts;
  let saved = 0;
  for (const host of hosts) {
    try {
      await createBmcApi({
        name: host.suggested?.serial || host.config?.serial || host.host,
        host: host.host,
        vendor: host.suggested?.vendor || host.vendor,
        username: host.suggested?.username,
        port: host.suggested?.port,
      });
      saved += 1;
    } catch {
      /* 单台写入失败不阻断其他扫描结果 */
    }
  }
  await loadBmcs();
  if (saved) message.success(`扫描结果已写入服务器列表：${saved} 台`);
}

function clearScanned() {
  scanHosts.value = [];
}

async function doDelete(bmc: Row) {
  const ok = await confirmDialog({
    title: '删除 BMC',
    content: `确认删除「${bmc.name}」（${bmc.host}）？该操作不可恢复。`,
    danger: true,
  });
  if (!ok) return;
  await deleteBmcApi(bmc.id);
  message.success('已删除');
  await loadBmcs();
}

async function openConsole(bmc: Row) {
  try {
    const { url } = await consoleBmcApi(bmc.id);
    window.open(url, '_blank', 'noopener');
  } catch {
    /* 拦截器已提示 */
  }
}

function openAction(kind: 'media' | 'raid' | 'firmware' | 'bios', row?: Row) {
  actionKind.value = kind;
  actionTarget.value = row ?? selected.value[0] ?? null;
}

// ---------------- 库存描述（对齐旧版 showIdentifyResult） ----------------
const join = (parts: unknown[]) => parts.filter(Boolean).join(' ');

function describeCpu(inv: any): string {
  const cpu = inv?.cpu ?? {};
  const parts: string[] = [];
  if (cpu.count) parts.push(`${cpu.count} 颗`);
  if (cpu.model) parts.push(cpu.model);
  if (cpu.total_cores) parts.push(`${cpu.total_cores} 核 / ${cpu.total_threads} 线程`);
  if (cpu.max_speed_mhz) parts.push(`睿频 ${cpu.max_speed_mhz} MHz`);
  return parts.join(' / ') || '—';
}

function describeMemory(inv: any): string {
  const mem = inv?.memory ?? {};
  const parts: string[] = [];
  if (mem.total_gb != null) parts.push(`总 ${mem.total_gb} GB`);
  if (mem.dimm_count) parts.push(`${mem.dimm_count} 条`);
  return parts.join(' / ') || '—';
}

const describeDimm = (d: any) =>
  join([d.name, `${d.capacity_gb}G`, d.type, d.speed_mhz && `${d.speed_mhz}MHz`]);
const describeDrive = (d: any) =>
  join([d.name, d.capacity_gb != null && `${d.capacity_gb}G`, d.media]);
const describeNic = (n: any) =>
  join([n.name, n.mac, n.speed_mbps && `${n.speed_mbps}M`, n.link_status]);
const describePci = (p: any) => join([p.name, p.model, p.manufacturer]);
const describePsu = (p: any) =>
  join([p.model, p.capacity_w && `${p.capacity_w}W`, p.output_w != null && `当前 ${p.output_w}W`]);
const describeFirmware = (f: any) =>
  join([f.name || f.id, f.version && `v${f.version}`, f.health === 'OK' ? '' : f.health]);

loadBmcs();
loadVendors();
loadRecentInstalls();
</script>

<template>
  <Page
    description="服务器带外（BMC）资产台账：批量电源、启动项、虚拟媒体、RAID、BIOS 与固件操作；执行结果在「任务」页跟踪。"
    title="服务器配置"
  >
    <template #extra>
      <Space wrap>
        <Button type="primary" @click="scanOpen = true">iBMC 扫描</Button>
        <Button @click="addOpen = true">新增 BMC</Button>
        <Button :loading="loading" @click="loadBmcs">刷新</Button>
      </Space>
    </template>

    <Card class="mb-4" size="small" title="批量操作">
      <Space wrap>
        <Button :disabled="busy" @click="doPower('on')">开机</Button>
        <Button :disabled="busy" danger @click="doPower('off')">关机</Button>
        <Button :disabled="busy" @click="doPower('reset')">重启</Button>
        <Button :disabled="busy" @click="doPower('cycle')">电源循环</Button>
        <Button :disabled="busy" @click="openAction('media')">挂载 / 卸载 ISO</Button>
        <Button :disabled="busy" @click="openAction('raid')">配置 RAID</Button>
        <Button :disabled="busy" @click="openAction('bios')">设置 BIOS</Button>
        <Button :disabled="busy" danger @click="openAction('firmware')">固件升级</Button>
        <Button :disabled="busy" @click="doIdentify">识别机型</Button>
        <Button :disabled="busy" @click="installOpen = true">IBMC 装机</Button>
        <Button :disabled="busy" @click="doExportReport">导出报表</Button>
      </Space>
    </Card>

    <ScanResultPanel
      v-if="scanHosts.length"
      :hosts="scanHosts"
      @cleared="clearScanned"
      @imported="loadBmcs"
    />
    <Card size="small" :title="`服务器（${rows.length}）`">
      <Grid @checkbox-change="onSelectionChange" @checkbox-all="onSelectionChange">
        <template #vendor="{ row }">
          {{ vendors[row.vendor]?.label ?? row.vendor }}
        </template>
        <template #model="{ row }">
          <span v-if="row.model">{{ row.model }}</span>
          <span v-else class="text-gray-400">—</span>
        </template>
        <template #power="{ row }">
          <StatusTag :status="row.power_state" />
        </template>
        <template #install="{ row }">
          <span v-if="!installStates[row.id]" class="text-gray-400">—</span>
          <Tooltip v-else>
            <template #title>
              <div style="white-space: pre-line">{{ installDetailText(installStates[row.id]) }}</div>
            </template>
            <Tag :color="installStates[row.id]!.color">
              {{ installStates[row.id]!.label }}
            </Tag>
          </Tooltip>
        </template>
        <template #action="{ row }">
          <Space :size="4" wrap>
            <Button size="small" type="link" @click="loadBmcs">状态</Button>
            <Button size="small" type="link" @click="openHardware(row)">硬件详情</Button>
            <Dropdown placement="bottomRight">
              <Button size="small" type="link">更多</Button>
              <template #overlay>
                <Menu>
                  <MenuItem key="identify" @click="doIdentifyRow(row)">识别</MenuItem>
                  <MenuItem key="media" @click="openAction('media', row)">挂载</MenuItem>
                  <MenuItem key="raid" @click="openAction('raid', row)">RAID</MenuItem>
                  <MenuItem key="firmware" @click="openAction('firmware', row)">固件</MenuItem>
                  <MenuItem key="bios" @click="openAction('bios', row)">BIOS</MenuItem>
                  <MenuItem key="console" @click="openConsole(row)">控制台</MenuItem>
                  <MenuDivider />
                  <MenuItem key="delete" danger @click="doDelete(row)">删除</MenuItem>
                </Menu>
              </template>
            </Dropdown>
          </Space>
        </template>
      </Grid>
    </Card>

    <Card
      class="mt-4"
      size="small"
      :title="identifyTarget ? `识别结果 · ${identifyTarget}` : '识别结果'"
    >
      <div v-if="identifyLoading" class="py-6 text-center text-gray-500">
        正在识别机型并采集库存…
      </div>
      <div v-else-if="!identify" class="py-6">
        <Empty description="勾选服务器后点「识别机型」查看机型配置与实机库存" />
      </div>
      <div v-else class="flex flex-col gap-3">
        <Descriptions bordered :column="2" size="small">
          <DescriptionsItem label="机型">{{ identify.state?.model || '—' }}</DescriptionsItem>
          <DescriptionsItem label="厂商">{{ identify.state?.manufacturer || '—' }}</DescriptionsItem>
          <DescriptionsItem label="序列号">{{ identify.state?.serial || '—' }}</DescriptionsItem>
          <DescriptionsItem label="电源">
            <StatusTag :status="identify.state?.power_state" />
          </DescriptionsItem>
          <DescriptionsItem label="BIOS 版本">{{ identify.state?.bios_version || '—' }}</DescriptionsItem>
          <DescriptionsItem label="BMC 版本">{{ identify.state?.bmc_version || '—' }}</DescriptionsItem>
          <DescriptionsItem v-if="identify.state?.hostname" label="主机名">
            {{ identify.state.hostname }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.state?.uuid" label="UUID">
            {{ identify.state.uuid }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.state?.part_number" label="部件号">
            {{ identify.state.part_number }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.state?.total_memory_gb != null" label="装机内存">
            {{ identify.state.total_memory_gb }} GB
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.state?.processor_count" label="处理器颗数">
            {{ identify.state.processor_count }}
          </DescriptionsItem>
        </Descriptions>

        <Alert
          v-if="identify.model_match?.matched && identify.model_match?.detail"
          type="info"
        >
          <template #message>
            <span class="font-medium">
              匹配机型：{{ identify.model_match.detail.name }}（{{ identify.model_match.detail.vendor }}）
              {{ identify.model_match.detail.form_factor || '' }}
            </span>
          </template>
          <template #description>
            <div class="flex flex-col gap-1 text-xs">
              <span v-if="identify.model_match.detail.cpu">
                CPU：{{ identify.model_match.detail.cpu.sockets }} 路 /
                {{ identify.model_match.detail.cpu.platform }}
              </span>
              <span v-if="identify.model_match.detail.memory">
                内存：{{ identify.model_match.detail.memory.slots }} 槽 /
                {{ identify.model_match.detail.memory.type }} / 最大
                {{ identify.model_match.detail.memory.max_gb }} GB
              </span>
              <span v-if="identify.model_match.detail.raid?.controllers">
                RAID 卡：{{ identify.model_match.detail.raid.controllers.join('、') }}（带外 RAID：
                {{ identify.model_match.detail.raid.out_of_band ? '支持' : '不支持' }}）
              </span>
              <span v-if="identify.model_match.detail.os_support?.length">
                支持系统：{{ identify.model_match.detail.os_support.join('；') }}
              </span>
              <span v-if="identify.model_match.detail.notes">
                注意：{{ identify.model_match.detail.notes }}
              </span>
            </div>
          </template>
        </Alert>
        <Alert v-else type="warning" message="未匹配到机型库条目。" />

        <Descriptions
          v-if="identify.inventory"
          bordered
          :column="1"
          size="small"
          title="实机库存"
        >
          <DescriptionsItem label="CPU">{{ describeCpu(identify.inventory) }}</DescriptionsItem>
          <DescriptionsItem label="内存">{{ describeMemory(identify.inventory) }}</DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.dimms?.length" label="内存明细">
            {{ identify.inventory.dimms.map(describeDimm).join('；') }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.controllers?.length" label="RAID 卡">
            {{ identify.inventory.controllers.map((c: any) => join([c.name, c.model])).join('；') }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.drives?.length" label="硬盘">
            {{ identify.inventory.drives.length }} 块：
            {{ identify.inventory.drives.map(describeDrive).join('；') }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.nics?.length" label="网卡">
            {{ identify.inventory.nics.map(describeNic).join('；') }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.pci_devices?.length" label="PCIe 设备">
            {{ identify.inventory.pci_devices.map(describePci).join('；') }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.psus?.length" label="电源">
            {{ identify.inventory.psus.map(describePsu).join('；') }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.firmware?.length" label="固件清单">
            {{ identify.inventory.firmware.map(describeFirmware).join('；') }}
          </DescriptionsItem>
          <DescriptionsItem
            v-if="identify.inventory.sensors?.temperatures?.some((t: any) => t.celsius != null)"
            label="温度"
          >
            {{
              identify.inventory.sensors.temperatures
                .filter((t: any) => t.celsius != null)
                .map((t: any) => `${t.name} ${t.celsius}°C`)
                .join('；')
            }}
          </DescriptionsItem>
          <DescriptionsItem v-if="identify.inventory.sensors?.fans?.length" label="风扇">
            {{ identify.inventory.sensors.fans.length }} 个：
            {{
              identify.inventory.sensors.fans
                .slice(0, 4)
                .map((f: any) => `${f.name} ${f.reading}${f.unit || ''}`)
                .join('；')
            }}
          </DescriptionsItem>
        </Descriptions>

        <Alert
          v-if="identify.inventory.warnings?.length"
          class="mt-2"
          type="warning"
          message="以下分区采集不完整（多为主机下电或设备未返回数据），不代表设备没有该部件"
          show-icon
        >
          <template #description>
            <ul class="mb-0 list-disc pl-4 text-xs">
              <li v-for="(w, i) in identify.inventory.warnings" :key="i">{{ w }}</li>
            </ul>
          </template>
        </Alert>
      </div>
    </Card>

    <ScanModal v-model:open="scanOpen" @scanned="onScanned" />
    <Drawer
      v-model:open="hardwareOpen"
      :title="`硬件详情 · ${hardwareTarget}`"
      placement="right"
      width="1080px"
    >
      <template #extra>
        <Button
          size="small"
          :loading="hardwareExporting"
          :disabled="hardwareLoading || !hardwareTargetId"
          @click="exportHardwareDetail"
        >
          导出详细配置
        </Button>
      </template>
      <InspurHardwareInfo
        v-if="hardwareVendor === 'inspur'"
        :hardware="hardware"
        :loading="hardwareLoading"
      />
      <HardwareInfoTabs v-else :hardware="hardware" :loading="hardwareLoading" />
    </Drawer>
    <InstallModal
      v-model:open="installOpen"
      :selected-ids="selectedIds"
      @started="onInstallStarted"
    />
    <BmcActionModals
      v-model:kind="actionKind"
      :selected-ids="selectedIds"
      :target="actionTarget"
      @done="loadBmcs"
    />
    <BmcFormModal v-model:open="addOpen" @added="loadBmcs" />
  </Page>
</template>
