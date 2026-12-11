/**
 * 二进制下载助手。
 *
 * x_ibmc 的报表（xlsx）、日志归档（zip）、ISO、模板等接口直接返回文件流，
 * 且错误体是 FastAPI 的 `{ detail }`。axios 在 `responseType:'blob'` 下会把错误体
 * 也包成 Blob，这里统一读出来再抛，保证错误提示可读。
 */

import { requestClient } from '#/api/request';

export interface DownloadOptions {
  /** 下载后的文件名（不含路径） */
  filename?: string;
  /** 额外查询参数 */
  params?: Record<string, any>;
  /** 请求体（POST 下载，如报表导出） */
  data?: any;
  method?: 'GET' | 'POST';
  /** 请求超时（毫秒），实时采集导出需要覆盖默认的 10 秒 */
  timeout?: number;
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.style.display = 'none';
  document.body.append(link);
  link.click();
  link.remove();
  // 给浏览器一点时间真正发起下载再回收
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function filenameFromDisposition(
  disposition?: string,
  fallback = 'download',
): string {
  if (!disposition) return fallback;
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (utf8) {
    try {
      return decodeURIComponent(utf8[1] ?? '');
    } catch {
      /* 忽略解码失败，退回普通匹配 */
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(disposition);
  return plain?.[1] ?? fallback;
}

async function readBlobError(blob: Blob): Promise<string> {
  try {
    const text = await blob.text();
    const parsed = JSON.parse(text) as { detail?: unknown };
    if (typeof parsed.detail === 'string') return parsed.detail;
    return text.slice(0, 200);
  } catch {
    return '';
  }
}

/**
 * 下载文件并触发浏览器保存。
 * 抛出 Error 时 message 为后端可读错误信息。
 */
export async function downloadFile(
  url: string,
  options: DownloadOptions = {},
): Promise<void> {
  const { filename, params, data, method = 'GET', timeout } = options;
  try {
    const response = await requestClient.instance.request({
      url,
      method,
      params,
      data,
      responseType: 'blob',
      responseReturn: 'raw',
      timeout,
    } as any);
    const disposition = response.headers?.['content-disposition'] as
      | string
      | undefined;
    const blob: Blob = response.data instanceof Blob
      ? response.data
      : new Blob([response.data]);
    saveBlob(blob, filename ?? filenameFromDisposition(disposition));
  } catch (error: any) {
    const raw = error?.response?.data;
    if (raw instanceof Blob) {
      const detail = await readBlobError(raw);
      if (detail) throw new Error(detail);
    }
    throw new Error(error?.message ?? '下载失败');
  }
}

/** 直接在新标签打开（用于后端已带 Content-Disposition 的简单下载）。 */
export function openDownload(url: string): void {
  window.open(url, '_blank');
}
