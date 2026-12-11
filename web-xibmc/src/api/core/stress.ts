/** 压力测试接口（/stress/*）：CPU / 内存 / GPU，客户端与远程两种方式。 */

import { requestClient } from '#/api/request';

export type StressOs = 'windows' | 'linux';
export type StressMode = 'local' | 'remote';
export type StressKind = 'cpu' | 'memory' | 'gpu';

export interface StressRunSummary {
  id: string;
  mode: StressMode;
  os: StressOs;
  kind: StressKind;
  host: string;
  duration_min: number;
  status: string;
  command: string;
  started_at: number;
  finished_at: number;
  result: Record<string, any>;
}

export interface StressHost {
  id: string;
  name: string;
  host: string;
  port: number;
  username: string;
  os: StressOs;
  transport: 'ssh' | 'winrm';
  note: string;
  connection_status: 'not_logged_in' | 'connecting' | 'connected' | 'disconnected';
  message: string;
  tools: Record<string, any>;
  last_login_at: number;
}

export interface StressRuntimePayload {
  mode: StressMode;
  host_id?: string;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  workers?: number;
  cpu_method?: string;
  mem_mb?: number;
  gpu_index?: number;
  exe_path?: string;
  tool?: string;
}

export interface StressMetric {
  timestamp: number;
  cpu_percent: number;
  memory_total_bytes: number;
  memory_used_bytes: number;
  memory_available_bytes: number;
  gpus: {
    index: number;
    utilization: number;
    memory_used_mb: number;
    memory_total_mb: number;
    temperature_c: number;
  }[];
}

export interface StressRuntimeRun extends StressRunSummary {
  host_id: string;
  hostname: string;
  kinds: StressKind[];
  metrics: StressMetric[];
  log_count: number;
  tool: string;
  parameter_summary?: Record<string, any>;
  stop_requested_at?: number;
  stop_reason?: string;
  elapsed_sec?: number;
}

export interface StressTask {
  id: string;
  name: string;
  mode: StressMode;
  host_id: string;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  workers: number;
  cpu_method: string;
  mem_mb: number;
  gpu_index: number;
  tool: string;
  exe_path: string;
  last_run_id?: string;
  last_status?: string;
  created_at: number;
  updated_at: number;
}

export async function listStressHostsApi(): Promise<{ hosts: StressHost[] }> {
  return requestClient.get('/stress/hosts');
}

export async function saveStressHostApi(data: Partial<StressHost>): Promise<any> {
  return requestClient.post('/stress/hosts', data);
}

export async function updateStressHostApi(hostId: string, data: Partial<StressHost>): Promise<any> {
  return requestClient.put(`/stress/hosts/${encodeURIComponent(hostId)}`, data);
}

export async function deleteStressHostApi(hostId: string): Promise<any> {
  return requestClient.delete(`/stress/hosts/${encodeURIComponent(hostId)}`);
}

export async function loginStressHostApi(hostId: string): Promise<any> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/login`);
}

export async function disconnectStressHostApi(hostId: string): Promise<any> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/disconnect`);
}

export async function startStressRuntimeApi(payload: StressRuntimePayload): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post('/stress/v2/run', payload);
}

export async function listStressRuntimeRunsApi(limit = 50): Promise<{ runs: StressRuntimeRun[] }> {
  return requestClient.get('/stress/v2/runs', { params: { limit } });
}

export async function getStressRuntimeRunApi(runId: string): Promise<any> {
  return requestClient.get(`/stress/v2/runs/${encodeURIComponent(runId)}`);
}

export async function stopStressRuntimeRunApi(runId: string): Promise<any> {
  return requestClient.post(`/stress/v2/runs/${encodeURIComponent(runId)}/stop`);
}

export async function listStressTasksApi(): Promise<{ tasks: StressTask[] }> {
  return requestClient.get('/stress/tasks');
}

export async function saveStressTaskApi(data: Partial<StressTask>): Promise<any> {
  return requestClient.post('/stress/tasks', data);
}

export async function updateStressTaskApi(taskId: string, data: Partial<StressTask>): Promise<any> {
  return requestClient.put(`/stress/tasks/${encodeURIComponent(taskId)}`, data);
}

export async function deleteStressTaskApi(taskId: string): Promise<any> {
  return requestClient.delete(`/stress/tasks/${encodeURIComponent(taskId)}`);
}

export async function startStressTaskApi(taskId: string): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post(`/stress/tasks/${encodeURIComponent(taskId)}/start`);
}

export async function previewStressRuntimeApi(payload: StressRuntimePayload): Promise<{
  parameter_summary: Record<string, any>;
  commands: Record<string, string>;
}> {
  return requestClient.post('/stress/v2/preview', payload);
}
