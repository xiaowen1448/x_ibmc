import { requestClient, silentRequestClient } from '#/api/request';

export interface OsConfigRecord {
  id: string;
  name: string;
  host: string;
  port: number;
  username: string;
  system: Record<string, any>;
  ipmi: { binary?: string; error?: string; sections: Record<string, { ok: boolean; output: string }> };
  hardware_summary: Record<string, any>;
  hardware?: Record<string, any>;
  logs: string[];
  created_at: number;
  duration_sec: number;
  template?: Record<string, any>;
  status?: 'connected' | 'collected' | 'failed';
  connection_status?: 'connected' | 'disconnected' | 'connecting';
  connection_message?: string;
  connection_checked_at?: number;
  collection_config?: Partial<OsTemplateConfig>;
  ipmi_client?: { installed: boolean; binary: string; version: string; checked_at: number; ibmc?: { present: boolean; version: string } | null };
  has_password?: boolean;
  template_id?: string;
  template_name?: string;
  ipmi_enabled?: boolean;
  gpu_info?: {
    models: string[];
    profile_id: string;
    profile_name: string;
    driver_version: string;
    cuda_version: string;
    cann_version?: string;
    nvidia_driver_version?: string;
    nvidia_cuda_version?: string;
    ascend_driver_version?: string;
    ascend_cann_version?: string;
    ascend_firmware_version?: string;
    driver_installed: boolean;
    cuda_installed: boolean;
    firmware_installed?: boolean;
    firmware_version?: string;
    ascend_driver_installed?: boolean;
    ascend_cann_installed?: boolean;
    vendor?: string;
    checked_at: number;
    stress_host_id: string;
    last_job_id?: string;
    environment_error?: string;
    profile_mismatch?: boolean;
    last_detection?: { action: string; vendor: string; component: string; ok: boolean; version: string; detail: string };
    profiles?: { id: string; name: string; driver_version: string; cuda_version?: string; cann_version?: string; vendor?: string; gpu_models: string[]; systems: string[]; arch: string }[];
  };
  json_path?: string;
  log_files?: string[];
  log_jobs?: Array<{ id: string; files: string[]; created_at: number }>;
  last_log_job_id?: string;
  saved_at?: number;
}

export interface OsCollectJob {
  id: string;
  record_id: string;
  name: string;
  host: string;
  status: 'running' | 'done' | 'failed';
  progress: number;
  logs: string[];
  error: string;
  result?: OsConfigRecord | null;
  created_at: number;
  updated_at: number;
  finished_at: number;
}

export interface OsConfigTemplate {
  id: string;
  name: string;
  record_id: string;
  host: string;
  system: Record<string, any>;
  hardware_summary: Record<string, any>;
  created_at: number;
  temporary: boolean;
  collection_config?: Partial<OsTemplateConfig>;
  is_default?: boolean;
  json_path?: string;
}

export interface OsTemplateConfig {
  system: boolean;
  ip_address: boolean;
  analysis: boolean;
  disk: boolean;
  partitions: boolean;
  cpu: boolean;
  memory: boolean;
  network: boolean;
  gpu: boolean;
  log_collect: boolean;
  users: boolean;
  ipmi_version: boolean;
  ipmi_fru: boolean;
  ipmi_lan: boolean;
  ipmi_chassis: boolean;
  ipmi_sensors: boolean;
  ipmi_sel: boolean;
  ipmi_cpu: boolean;
  ipmi_pci: boolean;
  ipmi_mc: boolean;
  ipmi_sdr: boolean;
  ipmi_channels: boolean;
  ipmi_sessions: boolean;
  ipmi_users: boolean;
  ipmi_power: boolean;
  ipmi_firmware: boolean;
  ipmi_memory: boolean;
  ipmi_disk: boolean;
  ipmi_raid: boolean;
  ipmi_network: boolean;
  ipmi_gpu: boolean;
  ibmc: boolean;
  ibmc_supported: boolean;
}

export interface OsTemplateField {
  key: keyof OsTemplateConfig;
  label: string;
  description: string;
  default: boolean;
}

export async function listOsConfigRecordsApi(): Promise<{ records: OsConfigRecord[] }> {
  return requestClient.get('/os-config/records');
}

export async function scanOsConfigHostsApi(data: { targets: { mode: 'cidr' | 'range'; cidr?: string; start?: string; end?: string }[]; port?: number; ports?: number[]; timeout: number }): Promise<{ hosts: { host: string; port: number; open_ports?: number[] }[]; count: number }> {
  return requestClient.post('/os-config/scan', data, { timeout: 120_000 });
}

export async function collectOsConfigApi(data: { name: string; host: string; port: number; username: string; password: string; use_ipmi: boolean; collection_config?: Partial<OsTemplateConfig>; record_id?: string }): Promise<{ record: OsConfigRecord }> {
  return requestClient.post('/os-config/collect', data, { timeout: 900_000 });
}

export async function startOsCollectJobApi(data: { name: string; host: string; port: number; username: string; password: string; use_ipmi: boolean; collection_config?: Partial<OsTemplateConfig>; record_id?: string }): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post('/os-config/collect/job', data, { timeout: 30_000 });
}

export async function listOsCollectJobsApi(limit = 100): Promise<{ jobs: OsCollectJob[] }> {
  return requestClient.get('/os-config/collect/jobs', { params: { limit } });
}

export async function getOsCollectJobApi(jobId: string): Promise<{ ok: boolean; job: OsCollectJob }> {
  return requestClient.get(`/os-config/collect/jobs/${encodeURIComponent(jobId)}`, { timeout: 15_000 });
}

export async function connectOsConfigHostApi(data: { name: string; host: string; port: number; username: string; password: string }): Promise<{ record: OsConfigRecord }> {
  return silentRequestClient.post('/os-config/connect', data, { timeout: 60_000 });
}

export async function setOsConfigSshApi(recordId: string, action: 'connect' | 'disconnect', silent = false): Promise<{ ok: boolean; record: OsConfigRecord }> {
  const client = silent ? silentRequestClient : requestClient;
  return client.post(`/os-config/records/${encodeURIComponent(recordId)}/ssh/${action}`, undefined, { timeout: 60_000 });
}

export async function installOsIpmiApi(data: { host: string; port: number; username: string; password: string }): Promise<{ ok: boolean; binary: string; version: string }> {
  return requestClient.post('/os-config/install-ipmi', data, { timeout: 900_000 });
}

export async function manageOsIpmiApi(action: 'check' | 'install' | 'uninstall', data: { record_id: string; password: string }): Promise<{ ok: boolean; installed: boolean; binary: string; version: string; checked_at: number; ibmc?: { present: boolean; version: string } | null }> {
  return requestClient.post(`/os-config/ipmi/${action}`, data, { timeout: 900_000 });
}

export async function startOsIpmiJobApi(action: 'check' | 'install' | 'uninstall', data: { record_id: string; password: string }): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/os-config/ipmi/${action}/job`, data, { timeout: 30_000 });
}

export interface OsIpmiJob {
  id: string;
  record_id: string;
  name: string;
  host: string;
  action: 'check' | 'install' | 'uninstall';
  status: 'running' | 'done' | 'failed';
  progress: number;
  logs: string[];
  error: string;
  created_at: number;
  updated_at: number;
  finished_at: number;
  result?: { installed: boolean; binary: string; version: string; checked_at: number; ibmc?: { present: boolean; version: string } | null };
}

export async function getOsIpmiJobApi(jobId: string): Promise<OsIpmiJob> {
  return requestClient.get(`/os-config/ipmi/jobs/${encodeURIComponent(jobId)}`, { timeout: 15_000 });
}

export async function listOsIpmiJobsApi(limit = 100): Promise<{ ok: boolean; jobs: OsIpmiJob[] }> {
  return requestClient.get('/os-config/ipmi/jobs', { params: { limit }, timeout: 15_000 });
}

export async function getOsConfigRecordApi(recordId: string): Promise<{ record: OsConfigRecord }> {
  return requestClient.get(`/os-config/records/${encodeURIComponent(recordId)}`);
}

export async function getOsConfigRecordCredentialApi(recordId: string): Promise<{ username: string; password: string }> {
  return requestClient.get(`/os-config/records/${encodeURIComponent(recordId)}/credential`);
}

export async function saveDefaultOsConfigTemplateApi(data: { name: string; collection_config: Partial<OsTemplateConfig> }): Promise<{ template: OsConfigTemplate }> {
  return requestClient.post('/os-config/templates/default', data);
}

export async function setDefaultOsConfigTemplateApi(templateId: string): Promise<{ template: OsConfigTemplate }> {
  return requestClient.post(`/os-config/templates/${encodeURIComponent(templateId)}/default`);
}

export async function updateOsConfigRecordApi(recordId: string, data: Record<string, any>): Promise<{ record: OsConfigRecord }> {
  return requestClient.put(`/os-config/records/${encodeURIComponent(recordId)}`, data);
}

export async function deleteOsConfigRecordApi(recordId: string): Promise<any> {
  return requestClient.delete(`/os-config/records/${encodeURIComponent(recordId)}`);
}

export async function detectOsConfigGpuApi(recordId: string, vendor = '', component = ''): Promise<{ ok: boolean; record: OsConfigRecord; gpu_info: NonNullable<OsConfigRecord['gpu_info']>; detection?: { ok: boolean; version: string; detail: string } }> {
  return requestClient.post(`/os-config/records/${encodeURIComponent(recordId)}/gpu/detect`, { vendor, component }, { timeout: 120_000 });
}

export async function installOsConfigGpuApi(recordId: string, profileId: string, components: ('driver' | 'cuda' | 'firmware' | 'cann')[] = ['driver', 'cuda'], vendor = ''): Promise<{ ok: boolean; job_id: string; gpu_info: NonNullable<OsConfigRecord['gpu_info']> }> {
  return requestClient.post(`/os-config/records/${encodeURIComponent(recordId)}/gpu/install`, { profile_id: profileId, components, vendor }, { timeout: 120_000 });
}

export async function selectOsConfigGpuProfileApi(recordId: string, profileId: string): Promise<{ ok: boolean; record: OsConfigRecord; gpu_info: NonNullable<OsConfigRecord['gpu_info']> }> {
  return requestClient.post(`/os-config/records/${encodeURIComponent(recordId)}/gpu/profile`, { profile_id: profileId }, { timeout: 60_000 });
}

export async function uninstallOsConfigGpuApi(recordId: string, components: ('driver' | 'cuda' | 'firmware' | 'cann')[] = ['driver', 'cuda'], vendor = ''): Promise<{ ok: boolean; job_id: string; gpu_info: NonNullable<OsConfigRecord['gpu_info']> }> {
  return requestClient.post(`/os-config/records/${encodeURIComponent(recordId)}/gpu/uninstall`, { components, vendor }, { timeout: 120_000 });
}

export async function listOsConfigTemplatesApi(): Promise<{ templates: OsConfigTemplate[] }> {
  return requestClient.get('/os-config/templates');
}

export async function saveOsConfigTemplateApi(recordId: string, name: string): Promise<any> {
  return requestClient.post(`/os-config/records/${encodeURIComponent(recordId)}/template`, { name });
}

export async function updateOsConfigTemplateApi(templateId: string, data: { name: string; collection_config?: Partial<OsTemplateConfig> }): Promise<any> {
  return requestClient.put(`/os-config/templates/${encodeURIComponent(templateId)}`, data);
}

export async function deleteOsConfigTemplateApi(templateId: string): Promise<any> {
  return requestClient.delete(`/os-config/templates/${encodeURIComponent(templateId)}`);
}

export async function getOsConfigTemplateConfigApi(): Promise<{ config: OsTemplateConfig; fields: OsTemplateField[] }> {
  return requestClient.get('/os-config/template-config');
}

export async function saveOsConfigTemplateConfigApi(config: OsTemplateConfig): Promise<{ config: OsTemplateConfig }> {
  return requestClient.put('/os-config/template-config', config);
}

export interface LogCollectionConfig {
  categories: Array<{
    key: string;
    label: string;
    enabled: boolean;
    items: Array<{ key: string; label: string; path?: string; command?: string; note?: string }>;
  }>;
  sources: string[];
}

export async function getOsConfigLogCollectionApi(): Promise<LogCollectionConfig> {
  return requestClient.get('/os-config/log-collection');
}

export async function saveOsConfigLogCollectionApi(categories: Record<string, boolean>): Promise<LogCollectionConfig> {
  return requestClient.put('/os-config/log-collection', { categories });
}

export async function previewOsConfigTemplateApi(config: OsTemplateConfig, name: string): Promise<{ preview: Record<string, any> }> {
  return requestClient.post('/os-config/template-preview', { config, name });
}
