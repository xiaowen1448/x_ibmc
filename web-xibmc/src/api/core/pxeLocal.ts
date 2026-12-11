/**
 * 本机 PXE 服务相关接口。
 *
 * 覆盖旧前端 web/js/pxe-local.js、pxe-provision.js、pxe-image-plan.js、
 * pxe-menu-builder.js、pxe-clients.js 用到的全部 /api/pxe-local/* 端点，
 * 以及 Go 引擎接入后的后端切换与透传端点。
 */

import { requestClient } from '#/api/request';

// ---------------- 服务生命周期 / 配置 ----------------

export interface PxeBootFile {
  arch: string;
  file: string;
  size: number;
  size_human?: string;
  candidates: string[];
  ready: boolean;
  required: boolean;
  [k: string]: any;
}

/** ISO 目录 catalog 条目 */
export interface PxeIsoItem {
  id: string;
  filename: string;
  display_name: string;
  os_family: string;
  os_variant?: string;
  version?: string;
  arch?: string;
  size_bytes: number;
  status: string;
  boot_strategy?: string;
  is_default?: boolean;
  dist?: {
    kernel?: string;
    initrd?: string;
    repo?: string;
    strategy?: string;
    files_ready?: boolean;
    missing_files?: string[];
  };
  [k: string]: any;
}

/** 已解压镜像版本 */
export interface PxeImageVersion {
  os_type: string;
  version: string;
  image_key: string;
  relative_dir?: string;
  [k: string]: any;
}

/** 菜单模板条目 */
export interface PxeMenuTemplateEntry {
  label: string;
  group: string;
  iso_id?: string;
  builtin?: string;
  /** 镜像版本（已解压目录 key，如 ubuntu-24.04）；空 = 按 ISO 记录推断 */
  image_key?: string;
  /** 无人值守脚本文件名（无人值守目录下的文件）；空 = 自动猜测 */
  answer_file?: string;
  /** 绑定的装机方案 id（配置页维护）；由前端渲染成脚本后写进 answer_file */
  plan_id?: string;
  kernel_args: string;
  enabled: boolean;
  order: number;
}

/** iPXE 菜单模板 */
export interface PxeMenuTemplate {
  id: string;
  name: string;
  description: string;
  is_default: boolean;
  entries: PxeMenuTemplateEntry[];
  global_settings: Record<string, any>;
  created_at: string;
  updated_at: string;
  [k: string]: any;
}

/** PXE 客户端注册表条目 */
export interface PxeClient {
  mac: string;
  hostname: string;
  ip_address: string;
  group_name: string;
  assigned_iso_id: string | null;
  assigned_iso_name?: string;
  assigned_template_id: string | null;
  assigned_template_name?: string;
  arch: string;
  boot_count: number;
  last_boot_at: string | null;
  install_status: string;
  notes: string;
  first_seen_at: string;
  updated_at: string;
  [k: string]: any;
}

/** DHCP 租约 / MAC 静态绑定 */
export interface PxeLease {
  mac: string;
  ip: string;
  hostname: string;
  arch: string;
  is_static: boolean;
  expires: string;
  seen_at: string;
  [k: string]: any;
}

/** 机器档案（无人值守应答文件按序列号渲染的依据） */
export interface PxeMachine {
  serial_number: string;
  device_label: string;
  hostname: string;
  bmc_id: string | null;
  ipmi_ip: string;
  ipmi_mask: string;
  ipmi_gw: string;
  mg_ip: string;
  mg_mask: string;
  mg_gw: string;
  dns: string;
  mg_nic_mac: string;
  model: string;
  os_id: string;
  raid_spec_json: unknown;
  network_json: unknown;
  install_status: string;
  stage: string;
  last_error: string;
  ks_request_count: number;
  nics_json: unknown;
  created_at: string;
  updated_at: string;
  [k: string]: any;
}

export async function getPxeLocalStatusApi(): Promise<any> {
  return requestClient.get('/pxe-local/status');
}

export async function getPxeLocalConfigApi(): Promise<any> {
  return requestClient.get('/pxe-local/config');
}

export async function savePxeLocalConfigApi(data: any): Promise<any> {
  return requestClient.put('/pxe-local/config', data);
}

export async function startPxeLocalApi(): Promise<any> {
  return requestClient.post('/pxe-local/start');
}

export async function stopPxeLocalApi(): Promise<any> {
  return requestClient.post('/pxe-local/stop');
}

export async function restartPxeLocalApi(): Promise<any> {
  return requestClient.post('/pxe-local/restart');
}

export async function listPxeLocalLogsApi(limit = 100): Promise<any> {
  return requestClient.get('/pxe-local/logs', { params: { limit } });
}

export async function listPxeLocalTransfersApi(limit = 50): Promise<any> {
  return requestClient.get('/pxe-local/transfers', { params: { limit } });
}

export async function listPxeLocalDirApi(
  role: 'tftp' | 'images' | 'unattended' | 'soft',
): Promise<any> {
  return requestClient.get(`/pxe-local/dirs/${role}`);
}

// ---------------- 引导固件 / 菜单 / 租约 ----------------

export async function listBootFilesApi(): Promise<any> {
  return requestClient.get('/pxe-local/boot-files');
}

/** 分发角色（soft）下的引导辅助文件（wimboot 等） */
export async function listPxeSoftFilesApi(): Promise<any> {
  return requestClient.get('/pxe-local/soft-files');
}

/** netboot.xyz 产物就绪状态 + 当前菜单形态 / 上游菜单配置 */
export async function getNetbootxyzStatusApi(): Promise<any> {
  return requestClient.get('/pxe-local/netbootxyz');
}

export async function downloadPxeSoftFileApi(key: string): Promise<any> {
  return requestClient.post('/pxe-local/soft-files/download', { key });
}

export async function downloadBootFileApi(arch: string): Promise<any> {
  return requestClient.post('/pxe-local/boot-files/download', { arch });
}

export async function getPxeMenuApi(): Promise<any> {
  return requestClient.get('/pxe-local/menu');
}

export async function savePxeMenuApi(
  menu: string,
  allowNonAscii = false,
): Promise<any> {
  return requestClient.put('/pxe-local/menu', {
    menu,
    allow_non_ascii: allowNonAscii,
  });
}

export async function previewPxeMenuApi(): Promise<any> {
  return requestClient.post('/pxe-local/menu/preview');
}

export async function listPxeLeasesApi(): Promise<any> {
  return requestClient.get('/pxe-local/leases');
}

export async function saveStaticBindingApi(data: {
  mac: string;
  ip: string;
  hostname?: string;
}): Promise<any> {
  return requestClient.put('/pxe-local/static-binding', data);
}

export async function listExtractedImagesApi(): Promise<any> {
  return requestClient.get('/pxe-local/images');
}

// ---------------- ISO 目录 catalog ----------------

export async function listIsosApi(): Promise<any> {
  return requestClient.get('/pxe-local/isos');
}

export async function scanIsosApi(): Promise<any> {
  return requestClient.post('/pxe-local/isos/scan');
}

export async function importIsoApi(data: {
  filename: string;
  source?: string;
}): Promise<any> {
  return requestClient.post('/pxe-local/isos/import', data);
}

export async function reimportIsoApi(isoId: string): Promise<any> {
  return requestClient.post(`/pxe-local/isos/${isoId}/import`);
}

export async function importAllIsosApi(): Promise<any> {
  return requestClient.post('/pxe-local/isos/import-all');
}

export async function getIsoApi(isoId: string): Promise<any> {
  return requestClient.get(`/pxe-local/isos/${isoId}`);
}

export async function deleteIsoApi(isoId: string, cleanup = true): Promise<any> {
  return requestClient.delete(`/pxe-local/isos/${isoId}`, {
    params: { cleanup },
  });
}

// ---------------- eiso 虚拟寻址（直启架构：按需读 ISO 内部文件） ----------------

/**
 * eiso 寻址表：每个 ISO 的数字 ID 与 PMD5（netboot.xyz 式虚拟寻址）。
 * 客户端按 /pxe/eiso/id/<n>/<内部路径> 或 /pxe/eiso/pmd5/<md5>/<内部路径>
 * 取内核 / initrd / 引导文件，不再整盘解包。ID 重新扫描后会变，
 * 要稳定地址用 pmd5（= ISO 相对路径 MD5）。
 */
export async function listEisoApi(): Promise<any> {
  return requestClient.get('/pxe-local/eiso');
}

/** 重新扫描 ISO 目录并丢弃句柄池（新增/删除 ISO 后调用）。 */
export async function refreshEisoApi(): Promise<any> {
  return requestClient.post('/pxe-local/eiso/refresh');
}

// ---------------- 菜单模板 ----------------

export async function listMenuTemplatesApi(): Promise<any> {
  return requestClient.get('/pxe-local/templates');
}

export async function createMenuTemplateApi(data: any): Promise<any> {
  return requestClient.post('/pxe-local/templates', data);
}

export async function getMenuTemplateApi(tplId: string): Promise<any> {
  return requestClient.get(`/pxe-local/templates/${tplId}`);
}

export async function updateMenuTemplateApi(
  tplId: string,
  data: any,
): Promise<any> {
  return requestClient.put(`/pxe-local/templates/${tplId}`, data);
}

export async function deleteMenuTemplateApi(tplId: string): Promise<any> {
  return requestClient.delete(`/pxe-local/templates/${tplId}`);
}

export async function validateMenuTemplateApi(entries: any[]): Promise<any> {
  return requestClient.post('/pxe-local/templates/validate', { entries });
}

export async function previewMenuTemplateApi(tplId: string): Promise<any> {
  return requestClient.get(`/pxe-local/templates/${tplId}/preview`);
}

export async function autoBuildMenuTemplateApi(name?: string): Promise<any> {
  return requestClient.post('/pxe-local/templates/auto-build', { name });
}

/** 不落库渲染：构建器里边改边预览 */
export async function previewMenuEntriesApi(
  entries: any[],
  globalSettings?: Record<string, any>,
): Promise<any> {
  return requestClient.post('/pxe-local/templates/preview', {
    entries,
    global_settings: globalSettings ?? {},
  });
}

/** 读一个无人值守脚本（菜单构建器「编辑脚本」用；本地目录） */
export async function getLocalUnattendedFileApi(name: string): Promise<any> {
  return requestClient.get(`/pxe-local/unattended/${encodeURIComponent(name)}`);
}

/** 写入 / 新建一个无人值守脚本（本地目录） */
export async function saveLocalUnattendedFileApi(
  name: string,
  content: string,
): Promise<any> {
  return requestClient.put(`/pxe-local/unattended/${encodeURIComponent(name)}`, {
    content,
  });
}

// ---------------- 操作系统自动安装（按 OS 家族配无人值守脚本） ----------------

/** 家族总览：每个 os_type 的就绪 ISO、将使用的无人值守脚本、绑定的装机方案 */
export async function getAutoInstallOverviewApi(): Promise<any> {
  return requestClient.get('/pxe-local/auto-install/overview');
}

/** 脚本库列表（带"被哪些家族引用"） */
export async function listUnattendedScriptsApi(): Promise<any> {
  return requestClient.get('/pxe-local/unattended-scripts');
}

/** 新建无人值守脚本（重名 409） */
export async function createUnattendedScriptApi(data: {
  name: string;
  content: string;
}): Promise<any> {
  return requestClient.post('/pxe-local/unattended-scripts', data);
}

/** 删除无人值守脚本（被菜单引用时返回 referenced_by） */
export async function deleteUnattendedScriptApi(name: string): Promise<any> {
  return requestClient.delete(
    `/pxe-local/unattended-scripts/${encodeURIComponent(name)}`,
  );
}

/** 菜单 ↔ ISO 对应关系核查（双向孤儿检测） */
export async function getMenuIsoMapApi(): Promise<any> {
  return requestClient.get('/pxe-local/menu-iso-map');
}

/** 按当前 ISO 目录重建模板条目（保留已配的脚本/参数/启用状态） */
export async function syncMenuTemplateIsosApi(tplId: number): Promise<any> {
  return requestClient.post(`/pxe-local/templates/${tplId}/sync-isos`);
}

// ---------------- 客户端注册表 ----------------

export async function listPxeClientsApi(group?: string): Promise<any> {
  return requestClient.get('/pxe-local/clients', { params: { group } });
}

/** 主动扫描 DHCP 地址池，找出当前在网的主机（TCP 端口探测）
 *
 * 超时单独放到 3 分钟：扫描是逐地址逐端口做 TCP 探测，一个 /24 的地址池
 * 实测要十几秒到几十秒；请求客户端默认 10s 超时会把扫描掐断，表现为
 * 「点了扫描网络客户端什么都没发生」（服务端其实已经跑完并返回 200）。
 */
export async function scanPxeClientsApi(data?: {
  start?: string;
  end?: string;
}): Promise<any> {
  return requestClient.post('/pxe-local/clients/scan', data ?? {}, {
    timeout: 180_000,
  });
}

export async function listClientGroupsApi(): Promise<any> {
  return requestClient.get('/pxe-local/clients/groups');
}

export async function bulkAssignClientsApi(data: {
  macs: string[];
  iso_id?: string;
  template_id?: string;
}): Promise<any> {
  return requestClient.post('/pxe-local/clients/bulk-assign', data);
}

export async function getPxeClientApi(mac: string): Promise<any> {
  return requestClient.get(`/pxe-local/clients/${encodeURIComponent(mac)}`);
}

export async function updatePxeClientApi(mac: string, data: any): Promise<any> {
  return requestClient.put(
    `/pxe-local/clients/${encodeURIComponent(mac)}`,
    data,
  );
}

export async function deletePxeClientApi(mac: string): Promise<any> {
  return requestClient.delete(`/pxe-local/clients/${encodeURIComponent(mac)}`);
}

/**
 * 清理历史客户端记录（「客户端与监控 → 删除历史记录」）。
 * mode=offline（默认）只删当前离线；mode=all 清空全部。
 * older_than_days 仅 offline 模式生效：再要求 last_boot_at 早于 N 天。
 */
export async function purgePxeClientsApi(data?: {
  mode?: 'offline' | 'all';
  older_than_days?: number;
}): Promise<any> {
  return requestClient.post('/pxe-local/clients/purge', data ?? {}, {
    timeout: 60_000,
  });
}

// ---------------- 机器档案 / 装机方案 ----------------

export async function listSerialsApi(): Promise<any> {
  return requestClient.get('/pxe-local/sns');
}

export async function getMachineColumnsApi(): Promise<any> {
  return requestClient.get('/pxe-local/machines/column-names');
}

export async function getMachinesSummaryApi(): Promise<any> {
  return requestClient.get('/pxe-local/machines/summary');
}

export async function listMachinesApi(status?: string): Promise<any> {
  return requestClient.get('/pxe-local/machines', { params: { status } });
}

export async function createMachineApi(data: any): Promise<any> {
  return requestClient.post('/pxe-local/machines', data);
}

export async function getMachineApi(serial: string): Promise<any> {
  return requestClient.get(`/pxe-local/machines/${encodeURIComponent(serial)}`);
}

export async function updateMachineApi(serial: string, data: any): Promise<any> {
  return requestClient.put(
    `/pxe-local/machines/${encodeURIComponent(serial)}`,
    data,
  );
}

export async function deleteMachineApi(serial: string): Promise<any> {
  return requestClient.delete(
    `/pxe-local/machines/${encodeURIComponent(serial)}`,
  );
}

export async function bindMachineBmcApi(serial: string, bmcId: string): Promise<any> {
  return requestClient.post(
    `/pxe-local/machines/${encodeURIComponent(serial)}/bind-bmc`,
    { bmc_id: bmcId },
  );
}

export async function syncMachineFromBmcApi(data: {
  bmc_id: string;
  serial?: string;
}): Promise<any> {
  return requestClient.post('/pxe-local/machines/sync-from-bmc', data);
}

export async function batchUpdateMachinesApi(data: {
  serials: string[];
  patch: Record<string, any>;
}): Promise<any> {
  return requestClient.post('/pxe-local/machines/batch-update', data);
}

export async function getProvisionDefaultsApi(): Promise<any> {
  return requestClient.get('/pxe-local/provision/defaults');
}

export async function saveProvisionDefaultsApi(data: any): Promise<any> {
  return requestClient.put('/pxe-local/provision/defaults', data);
}

export async function previewInstallScriptApi(data: any): Promise<any> {
  return requestClient.post('/pxe-local/install-script/preview', data);
}

export async function saveInstallScriptApi(data: any): Promise<any> {
  return requestClient.post('/pxe-local/install-script/save', data);
}

export async function validateRaidPlanApi(plan: any): Promise<any> {
  return requestClient.post('/pxe-local/raid/validate', plan);
}

export async function previewRaidScriptApi(data: any): Promise<any> {
  return requestClient.post('/pxe-local/raid/preview', data);
}

export async function validateBmcNetworkApi(plan: any): Promise<any> {
  return requestClient.post('/pxe-local/bmc-network/validate', plan);
}

export async function previewBmcNetworkApi(data: any): Promise<any> {
  return requestClient.post('/pxe-local/bmc-network/preview', data);
}

export async function createProvisionJobsApi(data: {
  serials: string[];
  timeout_minutes?: number;
  restore_boot?: boolean;
  skip_raid?: boolean;
}): Promise<any> {
  return requestClient.post('/pxe-local/provision/jobs', data);
}

export async function listProvisionJobsApi(limit = 50): Promise<any> {
  return requestClient.get('/pxe-local/provision/jobs', { params: { limit } });
}

export async function getProvisionStatusApi(): Promise<any> {
  return requestClient.get('/pxe-local/provision/status');
}

// ---------------- 后端切换（local / remote / go） ----------------

export async function listPxeBackendsApi(): Promise<any> {
  return requestClient.get('/pxe-local/backends');
}

export async function switchPxeBackendApi(kind: string): Promise<any> {
  return requestClient.post('/pxe-local/backend', { kind });
}

/** Go 引擎透传（薄代理到 netboot /api/v1） */
export async function getGoPxeStatusApi(): Promise<any> {
  return requestClient.get('/pxe-local/go/status');
}

export async function getGoPxeConfigApi(): Promise<any> {
  return requestClient.get('/pxe-local/go/config');
}

export async function saveGoPxeConfigApi(data: any): Promise<any> {
  return requestClient.put('/pxe-local/go/config', data);
}

export async function getGoPxeLogsApi(limit = 100): Promise<any> {
  return requestClient.get('/pxe-local/go/logs', { params: { limit } });
}

export async function listGoPxeClientsApi(): Promise<any> {
  return requestClient.get('/pxe-local/go/clients');
}

export async function listGoPxeFilesApi(path?: string): Promise<any> {
  return requestClient.get('/pxe-local/go/files', { params: { path } });
}

export async function getGoPxeFirmwareApi(): Promise<any> {
  return requestClient.get('/pxe-local/go/firmware');
}
