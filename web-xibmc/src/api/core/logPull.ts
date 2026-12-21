/** 远端 Linux / Windows 日志拉取接口，对应旧前端 web/js/logpull.js。 */

import { requestClient } from '#/api/request';

export type LogPullOs = 'auto' | 'linux' | 'windows';
export type LogPullTransport = 'auto' | 'ssh' | 'winrm';

export interface LogSourceGroup {
  group: string;
  items: {
    key: string;
    label: string;
    os: string;
    default: boolean;
    [k: string]: any;
  }[];
}

export interface LogPullJob {
  id: string;
  name: string;
  host: string;
  port: number;
  os_family: string;
  transport: string;
  transport_used: string;
  status: string;
  message: string;
  files: any[];
  file_count: number;
  total_bytes: number;
  archive: string;
  record_id?: string;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

/** 推送模式说明：后端返回 { upload_path, server, windows:{name,hint}, linux:{...} } */
export interface LogPushInfo {
  upload_path: string;
  server: string;
  windows: { name: string; hint: string };
  linux: { name: string; hint: string };
}

export async function listLogSourcesApi(osFamily?: LogPullOs): Promise<any> {
  return requestClient.get('/log-pull/sources', {
    params: { os_family: osFamily },
  });
}

export async function listLogPullJobsApi(params?: {
  limit?: number;
  status?: string;
}): Promise<any> {
  return requestClient.get('/log-pull/jobs', { params });
}

export async function createLogPullJobApi(data: {
  name?: string;
  host?: string;
  serial?: string;
  port?: number;
  os_family?: LogPullOs;
  username?: string;
  password?: string;
  transport?: LogPullTransport;
  sources: string[];
  limits?: { max_bytes: number; max_files: number };
  record_id?: string;
}): Promise<any> {
  return requestClient.post('/log-pull/jobs', data);
}

/** 任务详情：后端返回 { ok, job } */
export async function getLogPullJobApi(jobId: string): Promise<LogPullJob> {
  const res = await requestClient.get<{ job: LogPullJob }>(
    `/log-pull/jobs/${jobId}`,
  );
  return res?.job ?? ({} as LogPullJob);
}

export async function retryLogPullJobApi(jobId: string): Promise<any> {
  return requestClient.post(`/log-pull/jobs/${jobId}/retry`);
}

export async function cancelLogPullJobApi(jobId: string): Promise<any> {
  return requestClient.post(`/log-pull/jobs/${jobId}/cancel`);
}

export async function deleteLogPullJobApi(jobId: string): Promise<any> {
  return requestClient.delete(`/log-pull/jobs/${jobId}`);
}

export async function probeLogPullApi(data: {
  host: string;
  port?: number;
  os_family?: LogPullOs;
  transport?: LogPullTransport;
}): Promise<any> {
  return requestClient.post('/log-pull/probe', data);
}

export async function getLogPullPushInfoApi(): Promise<any> {
  return requestClient.get('/log-pull/push-info');
}

export async function getLogPullExecutorApi(): Promise<any> {
  return requestClient.get('/log-pull/status');
}

/** 单文件文本预览（后端限 512KB，直接取纯文本） */
export async function previewLogFileApi(
  jobId: string,
  path: string,
): Promise<string> {
  return requestClient.get<string>(`/log-pull/jobs/${jobId}/file`, {
    params: { path },
  });
}
