/** BMC 资产台账相关接口（/api/bmcs、/api/power、/api/boot、/api/media、/api/bios、/api/firmware）。 */

import { requestClient, silentRequestClient } from '#/api/request';

export interface BmcItem {
  id: string;
  name: string;
  host: string;
  vendor: string;
  username: string;
  port: number;
  tags: string[];
  capabilities: string[];
  created_at: string;
  last_seen: string | null;
}

export interface BmcState {
  power_state: string;
  model: string;
  product_name?: string | null;
  manufacturer: string;
  serial: string;
  bios_version: string;
  bmc_version: string;
  /** 硬件信息补全字段：老固件取不到时为 null */
  hostname?: string | null;
  uuid?: string | null;
  part_number?: string | null;
  total_memory_gb?: number | null;
  processor_count?: number | null;
  raw?: Record<string, any>;
}

/** 库存里的一个固件条目（BMC / BIOS / RAID 卡 / 背板固件版本）。 */
export interface FirmwareItem {
  id?: string;
  name?: string;
  version?: string;
  updateable?: boolean;
  health?: string;
  release_date?: string;
}

export interface IdentifyResult {
  bmc_id: string;
  state: BmcState;
  model_match: null | Record<string, any>;
  inventory: Record<string, any>;
}

export interface BmcHardware {
  model: string;
  manufacturer: string;
  serial: string;
  hostname: string;
  uuid: string;
  part_number: string;
  power_state: string;
  bios_version: string;
  bmc_version: string;
  cpu: Record<string, any>;
  memory: Record<string, any>;
  dimms: Record<string, any>[];
  disks: Record<string, any>[];
  raid_controllers: Record<string, any>[];
  power_supplies: Record<string, any>[];
  fans: Record<string, any>[];
  temperatures: Record<string, any>[];
  nics: Record<string, any>[];
  pci_devices: Record<string, any>[];
  firmware: Record<string, any>[];
  warnings: string[];
}

export interface ServerModelMatch {
  key: string;
  name: string;
  [k: string]: any;
}

export async function listBmcsApi(): Promise<BmcItem[]> {
  return requestClient.get<BmcItem[]>('/bmcs');
}

export async function createBmcApi(data: {
  name: string;
  host: string;
  vendor: string;
  username?: string;
  password?: string;
  port?: number;
  tags?: string[];
}): Promise<BmcItem> {
  return requestClient.post<BmcItem>('/bmcs', data);
}

export async function deleteBmcApi(bmcId: string): Promise<{ deleted: boolean }> {
  return requestClient.delete<{ deleted: boolean }>(`/bmcs/${bmcId}`);
}

export async function getBmcLogsApi(bmcId: string): Promise<{ logs: { id: string; timestamp: number; method: string; path: string; status: number; duration_ms: number; message: string }[] }> {
  return requestClient.get(`/bmcs/${encodeURIComponent(bmcId)}/logs`);
}

/**
 * 逐台电源/机型探测。用静默客户端：设备离线时后端返回 502
 * （ConnectError: 无法建立连接…），这是常态，不应弹全局错误提示。
 */
export async function getBmcStateApi(
  bmcId: string,
  signal?: AbortSignal,
): Promise<BmcState> {
  return silentRequestClient.get<BmcState>(`/bmcs/${bmcId}/state`, { signal });
}

export async function identifyBmcApi(bmcId: string): Promise<IdentifyResult> {
  return requestClient.post<IdentifyResult>(`/bmcs/${bmcId}/identify`, {}, { timeout: 240_000 });
}

export async function getBmcHardwareApi(bmcId: string): Promise<{
  ok: boolean;
  state: BmcState;
  model_match: Record<string, any>;
  hardware: BmcHardware;
}> {
  return requestClient.get(`/bmcs/${bmcId}/hardware`, { timeout: 240_000 });
}

export async function powerBmcApi(bmcId: string, action: string): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/power`, { action });
}

export async function bootBmcApi(
  bmcId: string,
  device: string,
  once = true,
): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/boot`, { device, once });
}

export async function mediaBmcApi(
  bmcId: string,
  payload: { iso_url?: string; eject?: boolean },
): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/media`, payload);
}

export async function getBmcBootOrderApi(bmcId: string): Promise<{ order: string[] }> {
  return silentRequestClient.get(`/bmcs/${bmcId}/boot-order`);
}

export async function setBmcBootOrderApi(bmcId: string, order: string[]): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/boot-order`, { order });
}

export async function batchSetBootOrderApi(bmcIds: string[], order: string[]): Promise<any> {
  return requestClient.post('/boot-order', { bmc_ids: bmcIds, order });
}

export async function storageBmcApi(bmcId: string): Promise<any> {
  return requestClient.get(`/bmcs/${bmcId}/storage`);
}

export async function raidBmcApi(bmcId: string, spec: any): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/raid`, { spec });
}

export async function firmwareBmcApi(bmcId: string, url: string): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/firmware`, { url });
}

export async function getBiosApi(bmcId: string): Promise<Record<string, any>> {
  return requestClient.get(`/bmcs/${bmcId}/bios`);
}

export async function setBiosApi(
  bmcId: string,
  attributes: Record<string, any>,
): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/bios`, { attributes });
}

export async function consoleBmcApi(bmcId: string): Promise<{ url: string }> {
  return requestClient.get<{ url: string }>(`/bmcs/${bmcId}/console`);
}

export async function collectBmcApi(bmcId: string): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/collect`);
}

export async function provisionBmcApi(bmcId: string, data: any): Promise<any> {
  return requestClient.post(`/bmcs/${bmcId}/provision`, data);
}

/** 批量操作（后端统一返回一个任务对象） */
export async function batchPowerApi(
  bmcIds: string[],
  action: string,
): Promise<any> {
  return requestClient.post('/power', { bmc_ids: bmcIds, action });
}

export async function batchBootApi(
  bmcIds: string[],
  device: string,
  once = true,
): Promise<any> {
  return requestClient.post('/boot', { bmc_ids: bmcIds, device, once });
}

export async function batchMediaApi(
  bmcIds: string[],
  isoUrl: string,
  eject = false,
): Promise<any> {
  return requestClient.post('/media', {
    bmc_ids: bmcIds,
    iso_url: isoUrl,
    eject,
  });
}

export async function batchBiosApi(
  bmcIds: string[],
  attributes: Record<string, any>,
): Promise<any> {
  return requestClient.post('/bios', { bmc_ids: bmcIds, attributes });
}

export async function batchFirmwareApi(
  bmcIds: string[],
  url: string,
): Promise<any> {
  return requestClient.post('/firmware', { bmc_ids: bmcIds, url });
}

export async function batchRaidApi(bmcIds: string[], spec: any): Promise<any> {
  return requestClient.post('/raid', { bmc_ids: bmcIds, spec });
}

export async function batchCollectApi(bmcIds: string[]): Promise<any> {
  return requestClient.post('/collect', { bmc_ids: bmcIds });
}

export async function batchProvisionApi(data: any): Promise<any> {
  return requestClient.post('/provision', data);
}

export async function threeStageInstallApi(data: any): Promise<any> {
  return requestClient.post('/three-stage-install', data);
}

export async function healthApi(): Promise<{ status: string }> {
  return requestClient.get<{ status: string }>('/health');
}
