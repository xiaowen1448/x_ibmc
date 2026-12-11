/**
 * x_ibmc 请求客户端。
 *
 * 与 vben 默认示例的差异：
 * 1. 后端返回原始 JSON（无 { code, data } 信封），用 responseReturn: 'body' 直接取 body；
 * 2. 无账号体系，不注入 Authorization、不做 refresh token；
 * 3. 错误提示优先展示 FastAPI 的 { detail } 字段（与旧版前端一致）。
 */
import type { RequestClientOptions } from '@vben/request';

import { useAppConfig } from '@vben/hooks';
import {
  defaultResponseInterceptor,
  errorMessageResponseInterceptor,
  RequestClient,
} from '@vben/request';

import { message } from 'ant-design-vue';

const { apiURL } = useAppConfig(import.meta.env, import.meta.env.PROD);

/**
 * 后端适配层会把 httpx 异常压成 `<异常类名>: <面向运维的说明>`，
 * 例如 "ConnectError: 无法建立连接（设备离线、端口不通或 TLS 握手失败）"。
 * 弹窗里只保留可读文案，异常类名降为副标题，避免裸抛类名吓到用户。
 */
function splitDetail(detail: unknown): { text: string; hint?: string } {
  if (typeof detail !== 'string' || !detail) return { text: '' };
  const m = /^([A-Za-z][A-Za-z0-9_]*(?:Error|Timeout|Exception)):\s*(.+)$/s.exec(
    detail.trim(),
  );
  if (m) return { text: m[2]!.trim(), hint: m[1] };
  return { text: detail };
}

function createRequestClient(baseURL: string, options?: RequestClientOptions) {
  const client = new RequestClient({
    ...options,
    baseURL,
    responseReturn: 'body',
  });

  // 状态 2xx/3xx 时直接返回响应体（x_ibmc 接口没有统一 code 字段）
  client.addResponseInterceptor(
    defaultResponseInterceptor({
      codeField: 'code',
      dataField: 'data',
      successCode: 0,
    }),
  );

  // 通用错误提示：FastAPI 异常体为 { detail: "..." }
  client.addResponseInterceptor(
    errorMessageResponseInterceptor((_msg, error) => {
      const { text, hint } = splitDetail(error?.response?.data?.detail);
      if (!text) {
        message.error(_msg);
        return;
      }
      if (hint) {
        message.error(`${text}（${hint}）`, 6);
      } else {
        message.error(text, 6);
      }
    }),
  );

  return client;
}

export const requestClient = createRequestClient(apiURL);

export const baseRequestClient = new RequestClient({
  baseURL: apiURL,
  responseReturn: 'body',
});

/**
 * 后台探测专用客户端：失败时只 reject，不弹全局错误提示。
 * 用于逐台拉取 BMC 电源/机型这类"离线是常态"的轮询——
 * 台账里每台离线设备都会 502，用 requestClient 会按台数刷屏报错。
 */
const silentClient = new RequestClient({
  baseURL: apiURL,
  responseReturn: 'body',
});
silentClient.addResponseInterceptor(
  defaultResponseInterceptor({
    codeField: 'code',
    dataField: 'data',
    successCode: 0,
  }),
);
export const silentRequestClient = silentClient;
