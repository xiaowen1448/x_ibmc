/** 压力测试接口（/stress/*）：CPU / 内存 / GPU，客户端与远程两种方式。 */

import { requestClient } from '#/api/request';
import { downloadFile } from '#/api/download';

export type StressOs = 'windows' | 'linux';
export type StressMode = 'local' | 'remote';
export type StressKind = 'cpu' | 'x86cpu' | 'armcpu' | 'memory' | 'disk' | 'gpu';

export interface StressRunSummary {
  id: string;
  mode: StressMode;
  os: StressOs;
  system_type: 'windows' | 'linux' | 'adaptive';
  distro: string;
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
    system_type: 'windows' | 'linux' | 'adaptive';
  distro: string;
  detected_distro: string;
  detected_system: string;
  os_version: string;
  transport: 'ssh' | 'winrm';
  note: string;
  connection_status: 'not_logged_in' | 'connecting' | 'connected' | 'disconnected';
  message: string;
  tools: Record<string, any>;
  last_login_at: number;
  task_status: string;
  active_run_id: string;
  last_run_id: string;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  workers: number;
  cpu_method: string;
  mem_mb: number;
  gpu_index: number;
  tool: string;
  exe_path: string;
  parameter_id: string;
}

export type StressHostPayload = Partial<StressHost> & { password?: string };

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

export interface StressTool {
  id: string;
  name: string;
  description: string;
  system_types: string[];
  dependencies: string;
  hardware_types: string[];
  command: string;
  kind_commands: Record<string, string>;
  build_command: string;
  install_script: string;
  uninstall_script: string;
  install_timeout: number;
  uninstall_timeout: number;
  source_name: string;
  source_text: string;
  binary_name: string;
  has_source: boolean;
  has_binary: boolean;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  workers: number;
  cpu_method: string;
  gpu_index: number;
  result_fields: string[];
  builtin_tool: string;
  source_id: string;
  host_id: string;
}

export interface StressSource {
  id: string;
  name: string;
  type: 'local' | 'archive' | 'url' | 'git';
  location: string;
  file_count: number;
  size_bytes: number;
  kinds: StressKind[];
  system_types: string[];
  dependencies: string;
  build_command: string;
  kind_commands: Record<string, string>;
  result_fields: string[];
  created_at: number;
}

export interface StressInstallJob {
  id: string;
  host_id: string;
  tool_id: string;
  status: 'running' | 'done' | 'failed';
  progress: number;
  current_step: string;
  logs: string[];
  steps: {
    key: string;
    title: string;
    status: 'pending' | 'running' | 'done' | 'failed' | 'skipped';
    started_at: number;
    finished_at: number;
  }[];
  tools: Record<string, any>;
  error: string;
  created_at: number;
  updated_at: number;
}

export interface OperationLog {
  id: string;
  timestamp: number;
  method: string;
  path: string;
  status: number;
  duration_ms: number;
  message: string;
}

export interface StressToolPreset {
  id: string;
  name: string;
  kinds: StressKind[];
  tool: string;
  duration_min: number;
  percent: number;
  workers?: number;
  cpu_method?: string;
  gpu_index?: number;
  system_types: string[];
  dependencies: string;
  hardware_types: string[];
  command: string;
  result_fields: string[];
  sample_result: Record<string, any>;
  source_log: string;
}

export async function listStressHostsApi(): Promise<{ hosts: StressHost[] }> {
  return requestClient.get('/stress/hosts');
}

export async function getStressHostCredentialApi(hostId: string): Promise<{ username: string; password: string }> {
  return requestClient.get(`/stress/hosts/${encodeURIComponent(hostId)}/credential`);
}

export async function scanStressHostsApi(data: { targets: { mode: 'cidr' | 'range'; cidr?: string; start?: string; end?: string }[]; ports: number[]; timeout: number }): Promise<{ ok: boolean; hosts: { host: string; open_ports: number[]; transport: 'ssh' | 'winrm'; port: number }[]; count: number }> {
  return requestClient.post('/stress/hosts/scan', data, { timeout: 600_000 });
}

export async function saveStressHostApi(data: StressHostPayload): Promise<any> {
  return requestClient.post('/stress/hosts', data);
}

export async function updateStressHostApi(hostId: string, data: StressHostPayload): Promise<any> {
  return requestClient.put(`/stress/hosts/${encodeURIComponent(hostId)}`, data);
}

export async function deleteStressHostApi(hostId: string): Promise<any> {
  return requestClient.delete(`/stress/hosts/${encodeURIComponent(hostId)}`);
}

export async function loginStressHostApi(hostId: string): Promise<any> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/login`);
}

export async function installStressHostToolsApi(hostId: string): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/install-tools`);
}

export async function checkStressHostToolsApi(hostId: string): Promise<{
  ok: boolean;
  available: boolean;
  checks: { name: string; ok: boolean; required?: boolean; detail: string }[];
  tools?: { name: string; ok: boolean; detail: string }[];
  display_checks?: { name: string; ok: boolean; detail: string }[];
}> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/check-tools`, undefined, { timeout: 120_000 });
}

export async function getStressHostMetricsApi(hostId: string): Promise<StressMetric> {
  return requestClient.get(`/stress/hosts/${encodeURIComponent(hostId)}/metrics`, { timeout: 60_000 });
}

export async function getStressInstallJobApi(jobId: string): Promise<StressInstallJob> {
  return requestClient.get(`/stress/install-jobs/${encodeURIComponent(jobId)}`);
}

export async function listStressInstallJobsApi(hostId = ''): Promise<{ jobs: StressInstallJob[] }> {
  return requestClient.get('/stress/install-jobs', { params: { host_id: hostId } });
}

export async function stopStressInstallJobApi(jobId: string): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/stress/install-jobs/${encodeURIComponent(jobId)}/stop`);
}

export async function listOperationLogsApi(limit = 200): Promise<{ logs: OperationLog[] }> {
  return requestClient.get('/stress/operation-logs', { params: { limit } });
}

export async function listStressSourcesApi(): Promise<{ sources: StressSource[] }> {
  return requestClient.get('/stress/sources');
}

export async function importStressSourceApi(data: { name: string; type: string; location: string; kinds?: StressKind[] }): Promise<any> {
  return requestClient.post('/stress/sources', data);
}

export async function deleteStressSourceApi(sourceId: string): Promise<any> {
  return requestClient.delete(`/stress/sources/${encodeURIComponent(sourceId)}`);
}

export async function updateStressSourceTypesApi(sourceId: string, kinds: StressKind[]): Promise<any> {
  return requestClient.put(`/stress/sources/${encodeURIComponent(sourceId)}`, { kinds });
}

export async function disconnectStressHostApi(hostId: string): Promise<any> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/disconnect`);
}

export async function startStressHostTaskApi(hostId: string): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/start`);
}

export async function stopStressHostTaskApi(hostId: string): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/stop`);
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

export async function getStressToolsApi(): Promise<{ tools: { value: string; label: string; custom: boolean }[] }> {
  return requestClient.get('/stress/tools');
}

export async function getStressToolPresetsApi(): Promise<{ presets: StressToolPreset[] }> {
  return requestClient.get('/stress/tool-presets');
}

export async function listStressToolConfigsApi(): Promise<{ tools: StressTool[] }> {
  return requestClient.get('/stress/tool-configs');
}

export async function saveStressToolApi(data: Record<string, any>, sourceFile?: File, binaryFile?: File): Promise<any> {
  if (!sourceFile && !binaryFile) return requestClient.post('/stress/tools', data);
  const form = new FormData();
  for (const [key, value] of Object.entries(data)) {
    if (Array.isArray(value)) form.append(key, value.join(','));
    else if (value !== undefined && value !== null) form.append(key, String(value));
  }
  if (sourceFile) form.append('source_file', sourceFile);
  if (binaryFile) form.append('binary_file', binaryFile);
  return requestClient.post('/stress/tools', form);
}

export async function updateStressToolApi(toolId: string, data: Record<string, any>, sourceFile?: File, binaryFile?: File): Promise<any> {
  if (!sourceFile && !binaryFile) return requestClient.put(`/stress/tools/${encodeURIComponent(toolId)}`, data);
  const form = new FormData();
  for (const [key, value] of Object.entries(data)) {
    if (Array.isArray(value)) form.append(key, value.join(','));
    else if (value !== undefined && value !== null) form.append(key, String(value));
  }
  if (sourceFile) form.append('source_file', sourceFile);
  if (binaryFile) form.append('binary_file', binaryFile);
  return requestClient.put(`/stress/tools/${encodeURIComponent(toolId)}`, form);
}

export async function updateStressToolScriptsApi(toolId: string, data: {
  install_script: string;
  uninstall_script: string;
  install_timeout: number;
  uninstall_timeout: number;
}): Promise<{ ok: boolean; tool: StressTool }> {
  return requestClient.put(`/stress/tools/${encodeURIComponent(toolId)}/scripts`, data);
}

export async function deleteStressToolApi(toolId: string): Promise<any> {
  return requestClient.delete(`/stress/tools/${encodeURIComponent(toolId)}`);
}

export async function deleteStressToolPresetApi(presetId: string): Promise<any> {
  return requestClient.delete(`/stress/tool-presets/${encodeURIComponent(presetId)}`);
}

export async function installStressToolApi(toolId: string, hostId: string): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/stress/tools/${encodeURIComponent(toolId)}/install`, { host_id: hostId });
}

export async function checkStressToolApi(toolId: string, hostId: string): Promise<{
  ok: boolean;
  available: boolean;
  checks: { name: string; ok: boolean; detail: string }[];
}> {
  return requestClient.post(`/stress/tools/${encodeURIComponent(toolId)}/check`, { host_id: hostId });
}

export async function uninstallStressToolApi(toolId: string, hostId: string): Promise<{ ok: boolean; removed_paths: string[] }> {
  return requestClient.post(`/stress/tools/${encodeURIComponent(toolId)}/uninstall`, { host_id: hostId });
}

export async function exportStressHostResultApi(hostId: string): Promise<void> {
  await downloadFile(`/stress/hosts/${encodeURIComponent(hostId)}/export`, { filename: `stress-result-${hostId}.json` });
}

export async function previewStressRuntimeApi(payload: StressRuntimePayload): Promise<{
  parameter_summary: Record<string, any>;
  commands: Record<string, string>;
}> {
  return requestClient.post('/stress/v2/preview', payload);
}
