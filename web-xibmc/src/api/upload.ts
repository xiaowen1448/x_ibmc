/**
 * 文件上传助手。
 *
 * x_ibmc 有三类上传，路径前缀不同：
 * - `/api/media/iso/upload`：ISO 上传（旧前端 catalog.js 用的是根路径 `/media/iso/upload`，
 *   与 pxe-local.js 的 `/api/media/iso/upload` 不一致；两者后端都注册了，这里统一走 /api）；
 * - `/api/pxe-local/files/{role}`：安装源文件（images / unattended / soft）；
 * - `/api/pxe-local/machines/import`：机器档案 Excel/CSV 导入。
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

export async function uploadPxeFile(
  role: 'images' | 'unattended' | 'soft',
  file: File,
  onProgress?: (percent: number) => void,
): Promise<any> {
  return uploadFile(`/pxe-local/files/${role}`, file, { onProgress });
}

export async function importMachines(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<any> {
  return uploadFile('/pxe-local/machines/import', file, { onProgress });
}
