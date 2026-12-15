import { requestClient } from '#/api/request';

export interface OsConfigRecord {
  id: string;
  name: string;
  host: string;
  port: number;
  username: string;
  system: Record<string, any>;
  ipmi: { binary?: string; error?: string; sections: Record<string, { ok: boolean; output: string }> };
  hardware_summary: Record<string, any>;
  logs: string[];
  created_at: number;
  duration_sec: number;
  template?: Record<string, any>;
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
}

export async function listOsConfigRecordsApi(): Promise<{ records: OsConfigRecord[] }> {
  return requestClient.get('/os-config/records');
}

export async function scanOsConfigHostsApi(data: { targets: { mode: 'cidr' | 'range'; cidr?: string; start?: string; end?: string }[]; port: number; timeout: number }): Promise<{ hosts: { host: string; port: number }[]; count: number }> {
  return requestClient.post('/os-config/scan', data, { timeout: 120_000 });
}

export async function collectOsConfigApi(data: { name: string; host: string; port: number; username: string; password: string; use_ipmi: boolean }): Promise<{ record: OsConfigRecord }> {
  return requestClient.post('/os-config/collect', data, { timeout: 900_000 });
}

export async function installOsIpmiApi(data: { host: string; port: number; username: string; password: string }): Promise<{ ok: boolean; binary: string; version: string }> {
  return requestClient.post('/os-config/install-ipmi', data, { timeout: 900_000 });
}

export async function getOsConfigRecordApi(recordId: string): Promise<{ record: OsConfigRecord }> {
  return requestClient.get(`/os-config/records/${encodeURIComponent(recordId)}`);
}

export async function deleteOsConfigRecordApi(recordId: string): Promise<any> {
  return requestClient.delete(`/os-config/records/${encodeURIComponent(recordId)}`);
}

export async function listOsConfigTemplatesApi(): Promise<{ templates: OsConfigTemplate[] }> {
  return requestClient.get('/os-config/templates');
}

export async function saveOsConfigTemplateApi(recordId: string, name: string): Promise<any> {
  return requestClient.post(`/os-config/records/${encodeURIComponent(recordId)}/template`, { name });
}

export async function updateOsConfigTemplateApi(templateId: string, name: string): Promise<any> {
  return requestClient.put(`/os-config/templates/${encodeURIComponent(templateId)}`, { name });
}

export async function deleteOsConfigTemplateApi(templateId: string): Promise<any> {
  return requestClient.delete(`/os-config/templates/${encodeURIComponent(templateId)}`);
}
