/**
 * 镜像库接口（/api/image-lib）：本地目录配置 / 可用镜像 / 联网下载 / 手动下载。
 *
 * 目录与「PXE 服务 → 镜像分发配置」共用同一个设置项（pxe.iso_dir）；
 * 登记与导入走 pxe-local 的 ISO 目录接口（登记即就绪，无需解包）。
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
  version: string;
  arch: string;
  boot_strategy: string;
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
}): Promise<any> {
  return requestClient.post('/image-lib/download', data);
}

export async function getImageDownloadApi(): Promise<ImageDownloadState> {
  return requestClient.get('/image-lib/download');
}

export async function cancelImageDownloadApi(): Promise<any> {
  return requestClient.post('/image-lib/download/cancel');
}
