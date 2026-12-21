/**
 * 文件上传助手。
 *
 * x_ibmc 有三类上传，路径前缀不同：
 * - `/media/iso/upload`：ISO 上传；
 * ISO 上传使用根路径 `/media/iso/upload`。
 */

import { requestClient } from '#/api/request';

function mediaUrl(path: string) {
  return `${window.location.origin}${path}`;
}

async function mediaRequest<T>(config: {
  data?: unknown;
  headers?: Record<string, string>;
  method: 'GET' | 'POST' | 'PUT';
  timeout?: number;
  url: string;
}): Promise<T> {
  const { url, ...requestConfig } = config;
  return requestClient.request<T>(mediaUrl(url), requestConfig);
}

export interface UploadOptions {
  /** 表单里的其它字段 */
  fields?: Record<string, string>;
  /** 上传进度回调（0-100） */
  onProgress?: (percent: number) => void;
}

export async function uploadFile(
  url: string,
  file: File,
  options: UploadOptions = {},
): Promise<any> {
  const form = new FormData();
  form.append('file', file);
  for (const [key, value] of Object.entries(options.fields ?? {})) {
    form.append(key, value);
  }
  return requestClient.request(
    mediaUrl(url),
    {
    method: 'POST',
    data: form,
    // 让浏览器自动带上 multipart boundary
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
    onUploadProgress: (event: { loaded: number; total?: number }) => {
      if (!options.onProgress || !event.total) return;
      options.onProgress(
        Math.min(100, Math.round((event.loaded / event.total) * 100)),
      );
    },
  });
}

export async function uploadIso(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<any> {
  return uploadFile('/media/iso/upload', file, { onProgress });
}

export interface ResumableUploadState {
  id: string;
  iso_id: number;
  filename: string;
  size: number;
  offset: number;
  percent: number;
  status: string;
  chunk_size?: number;
  path?: string;
  item?: any;
}

export async function pauseIsoUpload(uploadId: string): Promise<ResumableUploadState> {
  return mediaRequest<ResumableUploadState>({
    method: 'POST',
    url: `/media/iso/uploads/${uploadId}/pause`,
    data: {},
  });
}

export async function resumeIsoUpload(uploadId: string): Promise<ResumableUploadState> {
  return mediaRequest<ResumableUploadState>({
    method: 'POST',
    url: `/media/iso/uploads/${uploadId}/resume`,
    data: {},
  });
}

export async function uploadIsoResumable(
  file: File,
  onProgress?: (percent: number) => void,
  isoId?: number,
): Promise<ResumableUploadState> {
  const key = `xibmc-iso-upload:${file.name}:${file.size}:${file.lastModified}`;
  let upload = null as ResumableUploadState | null;
  const savedId = localStorage.getItem(key);
  if (savedId) {
    try {
      upload = await mediaRequest<ResumableUploadState>({
        method: 'GET',
        url: `/media/iso/uploads/${savedId}`,
      });
    } catch {
      localStorage.removeItem(key);
    }
  }
  if (!upload) {
    upload = await mediaRequest<ResumableUploadState>({
      method: 'POST',
      url: '/media/iso/uploads',
      data: {
        filename: file.name,
        size: file.size,
        iso_id: isoId || 0,
      },
    });
  }
  if (upload.status === 'paused') {
    upload = await resumeIsoUpload(upload.id);
  }
  if (!upload?.id) throw new Error('创建上传任务失败');
  const uploadId = upload.id;
  localStorage.setItem(key, uploadId);
  if (upload.status === 'done') {
    localStorage.removeItem(key);
    onProgress?.(100);
    return upload;
  }
  let offset = upload.offset;
  onProgress?.(upload.percent);
  while (offset < file.size) {
    const end = Math.min(file.size, offset + (upload?.chunk_size || 4 * 1024 * 1024));
    const chunk = await file.slice(offset, end).arrayBuffer();
    let lastError: unknown;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        const state = await mediaRequest<ResumableUploadState>({
          url: `/media/iso/uploads/${uploadId}`,
          method: 'PUT',
          data: chunk,
          headers: {
            'Content-Type': 'application/octet-stream',
            'Upload-Offset': String(offset),
          },
          timeout: 120_000,
        });
        offset = state.offset;
        upload = state;
        onProgress?.(state.percent);
        lastError = null;
        break;
      } catch (error) {
        lastError = error;
        const state = await mediaRequest<ResumableUploadState>({
          method: 'GET',
          url: `/media/iso/uploads/${uploadId}`,
        });
        upload = state;
        offset = state.offset;
        if (state.status === 'paused') return state;
        if (attempt === 2) throw error;
      }
    }
    if (lastError) throw lastError;
  }
  const latest = await mediaRequest<ResumableUploadState>({
    method: 'GET',
    url: `/media/iso/uploads/${uploadId}`,
  });
  if (latest.status === 'paused') return latest;
  const completed = await mediaRequest<ResumableUploadState>({
    method: 'POST',
    url: `/media/iso/uploads/${uploadId}/complete`,
    data: {},
  });
  localStorage.removeItem(key);
  onProgress?.(100);
  return completed;
}

export async function uploadImageFile(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<any> {
  return uploadFile('/media/iso/upload', file, { onProgress });
}
