/**
 * 文件上传助手。
 *
 * x_ibmc 有三类上传，路径前缀不同：
 * - `/media/iso/upload`：ISO 上传；
 * ISO 上传使用根路径 `/media/iso/upload`。
 */

import { requestClient } from '#/api/request';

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
  return requestClient.instance.request({
    url,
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

export async function uploadImageFile(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<any> {
  return uploadFile('/media/iso/upload', file, { onProgress });
}
