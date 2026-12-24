/**
 * 镜像库接口（/api/image-lib）：本地目录配置 / 可用镜像 / 联网下载 / 手动下载。
 *
 * 目录与媒体配置共用同一个设置项；登记与导入走镜像库接口。
 */

import { requestClient } from '#/api/request';

export interface ImageSource {
  key: string;
  name: string;
  os_family: string;
  version: string;
  arch: string;
  url: string;
  size_hint: string;
  note: string;
}

export interface ImageLibFile {
  name: string;
  size: number;
  modified: number;
  /** 是否已登记进 ISO 目录 */
  registered: boolean;
  iso_id: number | null;
  /** unregistered / pending / ready / error */
  status: string;
  os_family: string;
  display_name?: string;
  version: string;
  arch: string;
  boot_strategy: string;
}

export interface ImageListEntry {
  id: string;
  name: string;
  filename?: string;
  url?: string;
  os_family: string;
  version: string;
  arch: string;
  size: number;
  status: string;
  source: 'manual' | 'file';
  iso_id: number | null;
  created_at: number;
  note?: string;
  storage_mode?: 'copy' | 'reference';
  source_path?: string;
  local_path?: string;
  source_url?: string;
  validation?: string;
  valid?: boolean;
  bootable?: boolean;
  validation_message?: string;
  upload?: {
    id: string;
    offset: number;
    size: number;
    received?: number;
    total?: number;
    percent: number;
    speed?: number;
    eta_seconds?: number;
    kind?: string;
    status: string;
  };
}

export async function listImageEntriesApi(): Promise<{ items: ImageListEntry[] }> {
  return requestClient.get('/image-lib/entries');
}

export interface ImageDraft {
  filename?: string;
  source_path?: string;
  size?: number;
  os_family: string;
  version: string;
  arch: string;
  display_name?: string;
  note?: string;
  storage_mode?: 'copy' | 'reference';
  pending_upload?: boolean;
  source_url?: string;
}

export async function createImageEntryApi(data: {
  os_family: string;
  version: string;
  arch: string;
  name?: string;
  note?: string;
}): Promise<{ item: ImageListEntry }> {
  return requestClient.post('/image-lib/entries', data);
}

export async function deleteImageEntryApi(entryId: string): Promise<any> {
  return requestClient.delete(`/image-lib/entries/${encodeURIComponent(entryId)}`);
}

export async function updateImageEntryApi(entryId: string, data: {
  name?: string;
  note?: string;
  os_family?: string;
  version?: string;
  arch?: string;
}): Promise<any> {
  return requestClient.put(`/image-lib/entries/${encodeURIComponent(entryId)}`, data);
}

export async function analyzeIsosApi(data: {
  directory?: string;
  paths?: string[];
}): Promise<{ items: Array<ImageDraft & { filename: string; volume_label?: string }>; errors: string[] }> {
  return requestClient.post('/image-lib/isos/analyze', data);
}

export async function registerIsosApi(items: ImageDraft[]): Promise<{
  items: IsoRecordItem[];
  errors: Array<{ name: string; error: string }>;
}> {
  return requestClient.post('/image-lib/isos/register', { items });
}

export async function validateIsoApi(isoId: string): Promise<any> {
  return requestClient.post(`/image-lib/isos/${isoId}/validate`, {});
}

export async function updateIsoApi(isoId: string, data: {
  filename?: string;
  note?: string;
  os_family?: string;
  version?: string;
  arch?: string;
  display_name?: string;
}): Promise<any> {
  return requestClient.put(`/image-lib/isos/${isoId}`, data);
}

export interface ImageDownloadState {
  busy: boolean;
  status: 'idle' | 'downloading' | 'done' | 'error';
  url: string;
  filename: string;
  received: number;
  total: number;
  percent: number;
  speed: number;
  error: string;
  started_at: number;
  finished_at: number;
}

export async function listImageSourcesApi(): Promise<{ sources: ImageSource[] }> {
  return requestClient.get('/image-lib/sources');
}

export async function getImageLibDirApi(): Promise<any> {
  return requestClient.get('/image-lib/dir');
}

export async function saveImageLibDirApi(isoDir: string): Promise<any> {
  return requestClient.put('/image-lib/dir', { iso_dir: isoDir });
}

export async function startImageDownloadApi(data: {
  url: string;
  filename?: string;
  iso_id?: number;
}): Promise<any> {
  return requestClient.post('/image-lib/download', data);
}

export async function getImageDownloadApi(): Promise<ImageDownloadState> {
  return requestClient.get('/image-lib/download');
}

export async function cancelImageDownloadApi(): Promise<any> {
  return requestClient.post('/image-lib/download/cancel');
}

export async function pauseImageDownloadApi(): Promise<any> {
  return requestClient.post('/image-lib/download/pause');
}

export async function resumeImageDownloadApi(): Promise<any> {
  return requestClient.post('/image-lib/download/resume');
}

export async function scanIsosApi(): Promise<any> {
  return requestClient.post('/image-lib/isos/scan');
}

export async function importIsoApi(data: { filename: string }): Promise<any> {
  return requestClient.post('/image-lib/isos/import', data);
}

export async function reimportIsoApi(isoId: string): Promise<any> {
  return requestClient.post(`/image-lib/isos/${isoId}/import`);
}

export async function deleteIsoApi(isoId: string, deleteFile = false): Promise<any> {
  return requestClient.delete(`/image-lib/isos/${isoId}`, {
    params: { delete_file: deleteFile },
  });
}

export interface IsoRecordItem {
  id: number;
  filename: string;
  display_name: string;
  os_family: string;
  version: string;
  arch: string;
  status: string;
}

export async function listIsosApi(): Promise<{ items: IsoRecordItem[] }> {
  return requestClient.get('/image-lib/isos');
}
