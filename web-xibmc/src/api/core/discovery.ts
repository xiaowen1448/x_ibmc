/** 发现 / 扫描 / 网卡接口（/api/local-nics、/api/discovery/scan、/api/discovery/scan-batch）。 */

import { requestClient } from '#/api/request';

export interface NicItem {
  name: string;
  ip: string;
  netmask?: string;
  cidr: string;
  prefix?: number;
  virtual: boolean;
  /** 该网卡的默认网关；探测不到时为空串 */
  gateway?: string;
  /** 建议的 DHCP 地址池起止（按该网段推导） */
  pool_start?: string;
  pool_end?: string;
  [k: string]: any;
}

export interface ScanRequest {
  mode: 'cidr' | 'range';
  cidr?: string;
  start?: string;
  end?: string;
  vendor: string;
  model?: string;
  timeout?: number;
  resolve_vendor?: boolean;
}

/** 批量扫描的单个目标：一个网段或一段 IP 范围 */
export interface ScanTarget {
  mode: 'cidr' | 'range';
  cidr?: string;
  start?: string;
  end?: string;
}

export interface ScanBatchRequest {
  /** 至少一个目标；单个不超过 4096 台，合计也不超过 */
  targets: ScanTarget[];
  ports?: number[];
  timeout?: number;
  /** 深度探测：默认凭据自动登录 + 抓状态与配置摘要 */
  deep?: boolean;
  deep_timeout?: number;
  /** 是否额外采集完整硬件库存；默认只采状态和型号 */
  collect_inventory?: boolean;
}

/** 深度探测结果：自动登录 / 状态 / 配置摘要 */
export interface DiscoveredLogin {
  ok: boolean;
  username: string;
  vendor: string;
  error?: string;
}

export interface DiscoveredStatus {
  power_state?: string;
  health?: string;
  hostname?: string;
  uuid?: string;
  sensors?: {
    total?: number;
    abnormal?: number;
    abnormal_items?: {
      name?: string;
      reading?: unknown;
      status?: string;
      unit?: string;
    }[];
  };
}

export interface DiscoveredConfig {
  model?: string;
  serial?: string;
  manufacturer?: string;
  bmc_firmware?: string;
  bios_version?: string;
  vendor_text?: string;
  hostname?: string;
  uuid?: string;
  part_number?: string;
  total_memory_gb?: number;
  processor_count?: number;
  cpu_count?: number;
  cpu_model?: string;
  cpu_cores?: number;
  cpu_threads?: number;
  memory_gb?: number;
  dimm_count?: number;
  disk_count?: number;
  disk_total_gb?: number;
  nic_count?: number;
  psu_count?: number;
  raid_controllers?: number;
  firmware_count?: number;
  sensor_total?: number;
  sensor_abnormal?: number;
  /** 固件版本一行摘要（BMC/BIOS/RAID 卡/背板），后端 _summarize_inventory 生成 */
  firmware_summary?: string;
}

export interface DiscoveredHost {
  host: string;
  ports: number[];
  vendor: string;
  /** 深度探测：是否已用默认密码自动登录 */
  login_ok?: boolean;
  login?: DiscoveredLogin;
  status?: DiscoveredStatus;
  config?: DiscoveredConfig;
  /** 采集告警：哪些分区因设备侧异常为空（下电 / 读取超时 / 未插盘） */
  warnings?: string[];
  suggested?: {
    vendor: string;
    username: string;
    model?: string;
    serial?: string;
    port?: number;
  };
  [k: string]: any;
}

/**
 * 扫描接口的超时单独放到 10 分钟。
 *
 * 请求客户端默认 10s，而批量扫描是「逐地址 TCP 探测 + 每台命中设备深度探测
 * （自动登录 + 抓状态/配置）」：实测一个 /24 就要 20 秒左右，地址范围再大或
 * 命中设备更多时轻松超过 10s，请求会被客户端掐断，表现为
 * 「批量扫描请求超时，请稍后再试」（服务端其实已经跑完并返回 200）。
 */
const SCAN_TIMEOUT = 600_000;

export async function listLocalNicsApi(): Promise<{ nics: NicItem[] }> {
  return requestClient.get<{ nics: NicItem[] }>('/local-nics');
}

export async function scanDiscoveryApi(data: ScanRequest): Promise<any> {
  return requestClient.post('/discovery/scan', data, { timeout: SCAN_TIMEOUT });
}

export async function scanDiscoveryBatchApi(
  data: ScanBatchRequest,
): Promise<{
  count: number;
  hosts: DiscoveredHost[];
  deep: boolean;
  login_ok: number;
  elapsed_seconds?: number;
}> {
  return requestClient.post('/discovery/scan-batch', data, {
    timeout: SCAN_TIMEOUT,
  });
}
